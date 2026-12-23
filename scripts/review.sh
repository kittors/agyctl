#!/bin/zsh
# 只读独立审核脚本：按 settings.py role reviewer 开一个干净会话（不 resume），
# 结合批次说明、汇报、check.py 静态检查、精简 diff 和截图路径输出审核结论。
# 结论写入 <状态目录>/<批次>.review.md（严格 <= 40 行），同步更新被审批次 .rec。
# 审核前后校验仓库快照，若被改动强制降级为「结论：问老板」并报警；
# 审核出错、限流、输出为空或结论第一行无法识别时同样降级为「结论：问老板」。
# 用法：
#   review.sh <批次> [--parent-code <code>] [--base <rev>] [--prev-review-rev <rev>] [--prev-review <file>] [--inline]
{
set -u
SKILL=${0:A:h:h}
source "$SKILL/scripts/lib.zsh"
if [[ -n ${AGY_INNER:-} ]]; then
  adopt "$AGY_INNER"; rm -f "$AGY_INNER"; unset AGY_INNER
  rec pid $$
else
  B=""
  PARENT_CODE=""
  BASE_REV=""
  PREV_REVIEW_REV=""
  PREV_REVIEW=""
  IS_INLINE=0
  while (( $# > 0 )); do
    case $1 in
      --parent-code)
        [[ $# -ge 2 ]] || { print -r -- "--parent-code 缺少参数"; exit 2; }
        PARENT_CODE=$2; shift 2 ;;
      --base)
        [[ $# -ge 2 ]] || { print -r -- "--base 缺少参数"; exit 2; }
        BASE_REV=$2; shift 2 ;;
      --prev-review-rev)
        [[ $# -ge 2 ]] || { print -r -- "--prev-review-rev 缺少参数"; exit 2; }
        PREV_REVIEW_REV=$2; shift 2 ;;
      --prev-review)
        [[ $# -ge 2 ]] || { print -r -- "--prev-review 缺少参数"; exit 2; }
        PREV_REVIEW=$2; shift 2 ;;
      --inline)
        IS_INLINE=1; shift ;;
      --*)
        print -r -- "不认识的参数：$1"; exit 2 ;;
      *)
        [[ -z $B ]] || { print -r -- "多余的参数：$1"; exit 2; }
        B=$1; shift ;;
    esac
  done
  [[ -n $B ]] || { print -r -- "用法：review.sh <批次> [--parent-code <code>] [--base <rev>] [--prev-review-rev <rev>] [--prev-review <file>] [--inline]"; exit 2; }
  [[ -z ${AGY_STATE:-} && -n ${AGY_STATE_DIR:-} ]] && AGY_STATE=$AGY_STATE_DIR
  resolve_state

  role_json=$(python3 -I "$SKILL/scripts/settings.py" role reviewer --json --state "$STATE" --root "$ROOT") || {
    print -r -- "解析审核设置失败"; exit 2
  }
  parsed_role=$(python3 -I -c '
import json, sys
d = json.loads(sys.argv[1])
print(d.get("tool", ""))
print(d.get("model", ""))
print(d.get("effort", ""))
' "$role_json")
  role_lines=("${(@f)parsed_role}")
  REVIEWER=${${role_lines[1]:-}:l}
  MODEL=${role_lines[2]:-}
  EFFORT=${role_lines[3]:-}

  if [[ $REVIEWER == boss ]]; then
    print -r -- "审核设为跟随老板（boss），由当前老板会话自己审核"
    exit 2
  fi
  case $REVIEWER in
    agy|codex|claude) ;;
    *)
      print -r -- "reviewer 必须是 boss、agy、codex 或 claude（当前：$REVIEWER）"
      exit 2 ;;
  esac

  if [[ -z $PARENT_CODE ]]; then
    PARENT_CODE=$(python3 -I - "$RUNS" "$B" <<'PY'
import glob, os, sys
runs, batch = sys.argv[1], sys.argv[2]
best = None
for p in glob.glob(os.path.join(runs, "*.rec")):
    d = {}
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                k, sep, v = line.rstrip("\n").partition("=")
                if sep:
                    d[k] = v
    except OSError:
        continue
    if d.get("kind") == "agy" and d.get("batch") == batch:
        code = os.path.basename(p)[:-4]
        try:
            start = int(d.get("start") or 0)
        except ValueError:
            start = 0
        try:
            num = int(code[1:])
        except ValueError:
            num = 0
        cand = (start, num, code)
        if best is None or cand > best:
            best = cand
print(best[2] if best else "")
PY
)
  fi

  if [[ -z $BASE_REV && -n $PARENT_CODE && -f $RUNS/$PARENT_CODE.rec ]]; then
    BASE_REV=$(sed -n 's/^base=//p' "$RUNS/$PARENT_CODE.rec" | tail -1)
  fi

  who_am_i
  CODE=$(new_code c)
  now=$(date +%s)
  PROJ=${$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null):h:t}
  if [[ -z $PROJ ]]; then PROJ=${ROOT:t}; elif [[ $PROJ != ${ROOT:t} ]]; then PROJ=$PROJ/${ROOT:t}; fi
  for kv in kind=review role=review "parent=$PARENT_CODE" "client=$CLIENT" "group=$GROUP" "by=$BY" "via=$VIA" "host=$HOST" \
    "batch=$B" "proj=$PROJ" "root=$ROOT" "state=$STATE" "start=$now" "run=$now" "model=$MODEL" "effort=$EFFORT" \
    "reviewer=$REVIEWER"; do
    print -r -- "$kv" >> "$RUNS/$CODE.rec"
  done
  if (( IS_INLINE )); then
    rec pid $$
  else
    print -r -- "审核编号 $CODE（${REVIEWER}，被审 ${PARENT_CODE:-$B}）"
    hand_off "${0:A}" ROOT STATE B PARENT_CODE BASE_REV PREV_REVIEW_REV PREV_REVIEW REVIEWER MODEL EFFORT CODE IS_INLINE
  fi
fi

# 仅独立运行时防睡眠；--inline 由外层 agy-run.sh 统一保活，避免重复调 caffeinate
(( IS_INLINE )) || keep_awake "$$"

trap 'grep -q "^end=" "$RUNS/$CODE.rec" 2>/dev/null || { rec end "$(date +%s)"; rec rc "${final_rc:-130}"; }' EXIT
trap 'exit 130' INT TERM
cd "$ROOT" || exit 1
block_push

LOG="$STATE/$B.review.log"
DIFF_FILE="$STATE/$B.review.diff"
CHECK_FILE="$STATE/$B.check.txt"
CHECK_JSON="$STATE/.$B.check.json.tmp.$$"
REVIEW_FILE="$STATE/$B.review.md"
BRIEF_FILE="$STATE/$B.md"
OUT_FILE="$STATE/$B.out.md"

CHECK_BASE="$BASE_REV"
IS_REREVIEW=0
if [[ -n $PREV_REVIEW_REV ]] && git -C "$ROOT" merge-base --is-ancestor "$PREV_REVIEW_REV" HEAD 2>/dev/null; then
  CHECK_BASE="$PREV_REVIEW_REV"
  IS_REREVIEW=1
elif [[ -n $PREV_REVIEW && -f $PREV_REVIEW ]]; then
  IS_REREVIEW=1
fi

CHECK_ARGS=(--repo "$ROOT" --out "$DIFF_FILE")
[[ -n $CHECK_BASE ]] && CHECK_ARGS+=(--base "$CHECK_BASE")
[[ -n $PARENT_CODE ]] && CHECK_ARGS+=(--parent-code "$PARENT_CODE" --runs "$RUNS")
python3 -I "$SKILL/scripts/check.py" "${CHECK_ARGS[@]}" --json > "$CHECK_JSON" 2>"$CHECK_FILE" || true

CHECK_META=$(python3 -I - "$CHECK_JSON" "$CHECK_FILE" "$SKILL/scripts" <<'PY'
import json, sys
cj, cf, sdir = sys.argv[1:4]
sys.path.insert(0, sdir)
import check as check_mod
try:
    with open(cj, encoding="utf-8") as f:
        res = json.load(f)
except Exception:
    print("deep\n无法解析静态检查结果\n\n-U15")
    sys.exit(0)
if isinstance(res, dict) and res.get("ok"):
    with open(cf, "w", encoding="utf-8") as f:
        f.write(check_mod.format_report(res))
tier = res.get("review_tier") if res.get("review_tier") in ("fast", "deep") else "deep"
reason = " ".join(str(res.get("review_tier_reason") or "").split())
head = str(res.get("head") or "").strip()
dmode = str(res.get("diff_mode") or "-W").strip()
for v in (tier, reason, head, dmode):
    print(v)
PY
)
meta_lines=("${(@f)CHECK_META}")
REVIEW_TIER=${meta_lines[1]:-deep}
REVIEW_TIER_REASON=${meta_lines[2]:-}
HEAD_REV=${meta_lines[3]:-}
DIFF_MODE=${meta_lines[4]:--W}
[[ $REVIEW_TIER == fast ]] || REVIEW_TIER=deep
rm -f "$CHECK_JSON"
# 返工后要判断上次为什么没改好，改动再小也细审
if [[ $REVIEW_TIER == fast ]] && { (( IS_REREVIEW )) || [[ $B == *-fix<->* ]] }; then
  REVIEW_TIER=deep
  REVIEW_TIER_REASON="返工后的复审"
fi

if [[ $REVIEW_TIER == fast ]]; then
  fast_json=$(python3 -I "$SKILL/scripts/settings.py" role reviewer-fast --json --state "$STATE" --root "$ROOT") || fast_json=""
  if [[ -n $fast_json ]]; then
    fast_lines=("${(@f)$(python3 -I -c '
import json, sys
d = json.loads(sys.argv[1])
print(d.get("model", ""))
print(d.get("effort", ""))
' "$fast_json")}")
    MODEL=${fast_lines[1]:-}
    EFFORT=${fast_lines[2]:-}
    rec model "$MODEL"
    rec effort "$EFFORT"
  fi
fi
TIER_LABEL="快审"
[[ $REVIEW_TIER == deep ]] && TIER_LABEL="细审"
rec review_tier "$REVIEW_TIER"
rec review_tier_reason "$REVIEW_TIER_REASON"
rec diff_mode "$DIFF_MODE"

PROMPT=$(python3 -I - "$SKILL/references/review-rules.md" "$BRIEF_FILE" "$OUT_FILE" "$CHECK_FILE" "$DIFF_FILE" "$STATE" "$ROOT" "$B" "$REVIEWER" "$IS_REREVIEW" "$PREV_REVIEW" "$TIER_LABEL" "$REVIEW_TIER_REASON" "$DIFF_MODE" "$SKILL/scripts" <<'PY'
import os, re, sys

(
    rules_p, brief_p, out_p, check_p, diff_p, state, root, batch, reviewer,
    is_re_s, prev_rev_p, tier_lbl, tier_reason, diff_mode, scripts_dir
) = sys.argv[1:16]
sys.path.insert(0, scripts_dir)
import rework
is_rereview = is_re_s == "1"

def read_limited(path, limit=24000):
    if not path or not os.path.exists(path):
        return "（文件不存在）"
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return "（读取失败）"
    if len(txt) > limit:
        return txt[:limit] + f"\n...（已截断，完整内容见 {path}）"
    return txt.strip() or "（为空）"

shots = []
seen = set()
img_ext = (".png", ".jpg", ".jpeg", ".webp")

def add_shot(p):
    if not p:
        return
    cand = p if os.path.isabs(p) else os.path.join(root, p)
    real = os.path.normpath(cand)
    if real in seen:
        return
    if os.path.isfile(real) and real.lower().endswith(img_ext):
        seen.add(real)
        shots.append(real)

img_re = re.compile(r"[^\s`'\"()\[\],;<>]+\.(?:png|jpg|jpeg|webp)", re.IGNORECASE)
for src in (brief_p, out_p):
    if os.path.exists(src):
        try:
            with open(src, encoding="utf-8", errors="replace") as f:
                for m in img_re.finditer(f.read()):
                    add_shot(m.group(0))
        except OSError:
            pass

for dname in (batch, f"{batch}-shots", "shots"):
    dpath = os.path.join(state, dname)
    if os.path.isdir(dpath):
        for cur_root, _, files in os.walk(dpath):
            for fn in sorted(files):
                if fn.lower().endswith(img_ext):
                    add_shot(os.path.join(cur_root, fn))
            if len(shots) >= 30:
                break

shots = shots[:30]
shots_block = "\n".join(f"- {p}" for p in shots) if shots else "无"

parts = [
    read_limited(rules_p, 12000),
    f"\n---\n## 审核档位\n{tier_lbl}（{tier_reason}）",
]
if is_rereview:
    prev_must = "\n".join(rework.must_fix(prev_rev_p)) or "（见上一轮审核文件）"
    parts.append(
        "\n---\n## 返工后的复审（重要）\n"
        "本次只看两件事：\n"
        "1. 上一轮「必须改」的改好了没有；没改好的，先查清上次的改法为什么没起作用，再给一种不同的改法；\n"
        "2. 新改动有没有弄坏别的。\n"
        "下面的 diff 已从上一轮审核时的提交算起，不要从头再审一遍。\n\n"
        "### 上一轮必须改\n" + prev_must
    )
parts.extend([
    "\n---\n## 批次说明\n" + f"路径：{brief_p}\n\n" + read_limited(brief_p, 20000),
    "\n---\n## 干活汇报\n" + f"路径：{out_p}\n\n" + read_limited(out_p, 20000),
    "\n---\n## 静态检查（check.py）\n" + read_limited(check_p, 12000),
    "\n---\n## 代码 diff（" + diff_mode + "，已备齐）\n" + f"路径：{diff_p}（不够时再按需只读单个文件）\n\n" + read_limited(diff_p, 36000),
    "\n---\n## 截图路径\n" + shots_block,
])
if reviewer == "claude":
    parts.append("\n只能读文件和查资料，不能运行命令。")
elif reviewer == "agy":
    parts.append("\n严格只读：不要修改、创建或删除任何文件，不要运行会改动仓库的命令。")

print("\n".join(parts))
PY
)

repo_snapshot() {
  python3 -I - "$ROOT" "$STATE" <<'PY'
import hashlib, os, subprocess, sys
root, state = os.path.realpath(sys.argv[1]), os.path.realpath(sys.argv[2])
rel_state = ""
try:
    cand = os.path.relpath(state, root)
    if cand and not cand.startswith(".."):
        rel_state = cand.replace(os.sep, "/")
except ValueError:
    rel_state = ""

def git_out(*args):
    p = subprocess.run(["git", "-C", root, *args], capture_output=True)
    return p.stdout if p.returncode == 0 else b""

h = hashlib.sha256()
h.update(b"HEAD\0" + git_out("rev-parse", "HEAD") + b"\0")
st = git_out("status", "--porcelain=v1", "-uall").decode("utf-8", "replace").splitlines()
kept = []
for line in st:
    if len(line) >= 4:
        path_part = line[3:]
        if " -> " in path_part:
            path_part = path_part.split(" -> ", 1)[1]
        norm = path_part.strip('"')
        if rel_state and (norm == rel_state or norm.startswith(rel_state + "/")):
            continue
    kept.append(line)
h.update(b"ST\0" + "\n".join(sorted(kept)).encode("utf-8") + b"\0")
h.update(b"DIFF\0" + git_out("diff") + b"\0")
h.update(b"CACHED\0" + git_out("diff", "--cached") + b"\0")
print(h.hexdigest())
PY
}

SNAP_BEFORE=$(repo_snapshot)
RAW_OUT="$STATE/.$B.review-raw.tmp.$$"
: > "$RAW_OUT"
tool_rc=0
tok="?"
conv=""
print -r -- "start $(date '+%F %T') code=$CODE reviewer=$REVIEWER parent=${PARENT_CODE:-无} model=$MODEL effort=$EFFORT" > "$LOG"

if [[ $REVIEWER == claude ]]; then
  NEW_SID=$(python3 -I -c 'import uuid; print(uuid.uuid4())')
  conv=$NEW_SID
  RAW_TMP="$STATE/.$B.review-claude.tmp.$$"
  READONLY_ALLOWED=(Read Grep Glob WebSearch WebFetch)
  READONLY_DENIED=(Edit Write NotebookEdit Bash)
  CLAUDE_CLEAN_EXEC=(python3 -I -c $'import os, sys\nfor k in list(os.environ):\n    if k.startswith(("CLAUDE_CODE_", "CLAUDE_AGENT_SDK_")) or k == "CLAUDE_EFFORT":\n        if not any(t in k.upper() for t in ("TOKEN", "KEY", "AUTH", "CRED")):\n            os.environ.pop(k, None)\nos.execvp(sys.argv[1], sys.argv[1:])')
  CLAUDE_ARGS=(-p --permission-mode default)
  [[ -n $MODEL ]] && CLAUDE_ARGS+=(--model "$MODEL")
  [[ -n $EFFORT ]] && CLAUDE_ARGS+=(--effort "$EFFORT")
  CLAUDE_ARGS+=(--output-format json --session-id "$NEW_SID" --allowedTools "${READONLY_ALLOWED[@]}" --disallowedTools "${READONLY_DENIED[@]}")
  print -r -- "session id: $NEW_SID" >> "$LOG"
  printf '%s' "$PROMPT" | env -u AGY_CODE -u AGY_ROLE -u AGY_BATCH "${CLAUDE_CLEAN_EXEC[@]}" claude "${CLAUDE_ARGS[@]}" > "$RAW_TMP" 2>> "$LOG"
  tool_rc=$?
  parsed=$(python3 -I - "$RAW_TMP" "$RAW_OUT" "$NEW_SID" "$tool_rc" <<'PY'
import json, sys
raw_tmp, raw_out, expected_sid, rc_s = sys.argv[1:5]
rc = int(rc_s)
raw = ""
try:
    with open(raw_tmp, encoding="utf-8", errors="replace") as f:
        raw = f.read()
except OSError:
    raw = ""
tok = "?"
sid = expected_sid
text = raw
try:
    obj = json.loads(raw)
except ValueError:
    obj = None
if isinstance(obj, dict):
    if isinstance(obj.get("result"), str):
        text = obj["result"]
    actual_sid = obj.get("session_id")
    if isinstance(actual_sid, str) and actual_sid.strip():
        sid = actual_sid.strip()
    usage = obj.get("usage")
    if isinstance(usage, dict):
        keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        nums = [usage.get(k) for k in keys if isinstance(usage.get(k), (int, float)) and not isinstance(usage.get(k), bool)]
        if nums:
            tok = str(int(sum(nums)))
if rc == 0:
    with open(raw_out, "w", encoding="utf-8") as f:
        f.write(text)
elif raw.strip():
    with open(raw_out, "w", encoding="utf-8") as f:
        f.write(text)
print(f"{tok}\t{sid}")
PY
)
  tok=${parsed%%$'\t'*}
  conv=${parsed#*$'\t'}
  rm -f "$RAW_TMP"

elif [[ $REVIEWER == codex ]]; then
  CODEX_ARGS=(exec)
  [[ -n $MODEL ]] && CODEX_ARGS+=(-m "$MODEL")
  [[ -n $EFFORT ]] && CODEX_ARGS+=(-c "model_reasoning_effort=\"$EFFORT\"")
  CODEX_ARGS+=(-s read-only -C "$ROOT" -o "$RAW_OUT" "$PROMPT")
  env -u AGY_CODE -u AGY_ROLE -u AGY_BATCH codex "${CODEX_ARGS[@]}" < /dev/null >> "$LOG" 2>&1
  tool_rc=$?
  tok=$(grep -A1 'tokens used' "$LOG" 2>/dev/null | tail -1 | tr -cd '0-9')
  [[ -n $tok ]] || tok="?"
  conv=$(sed -n 's/^session id: *//p' "$LOG" 2>/dev/null | tail -1)

else
  RAW_JSON="$STATE/.$B.review-agy.json.tmp.$$"
  MAX_NET_RETRIES=${AGY_NET_MAX_RETRIES:-3}
  net_retries=0
  net_exhausted=0
  net_note_msg=""
  cur_prompt="$PROMPT"
  rev_conv=""
  export PATH="$SKILL/scripts/bin:$PATH"
  while true; do
    AGY_ARGS=(-p "$cur_prompt")
    [[ -n $MODEL ]] && AGY_ARGS+=(--model "$MODEL")
    [[ -n $EFFORT ]] && AGY_ARGS+=(--effort "$EFFORT")
    AGY_ARGS+=(--mode auto --dangerously-skip-permissions --print-timeout 0s --output-format stream-json)
    [[ -n $rev_conv ]] && AGY_ARGS+=(--conversation "$rev_conv")
    python3 -I "$SKILL/scripts/watch.py" --exec-guard \
      --json "$RAW_JSON" --runs "$RUNS" --code "$CODE" --log "$LOG" -- \
      env -u AGY_CODE -u AGY_ROLE -u AGY_BATCH agy "${AGY_ARGS[@]}"
    tool_rc=$?
    if (( tool_rc == 0 )); then
      break
    fi
    is_net=0
    nline=""
    if (( tool_rc == 124 )); then
      is_net=1
      stall_lbl=$(python3 -I "$SKILL/scripts/watch.py" --stall-label 2>/dev/null || print -r -- "6 分钟")
      nline="NET"$'\t'"模型等待超过 ${stall_lbl}无动静"
    else
      nline=$(AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/gate.py" net-note "$LOG" --rec "$RUNS/$CODE.rec" 2>/dev/null || true)
      [[ $nline == NET$'\t'* ]] && is_net=1
    fi
    if (( ! is_net )); then
      break
    fi
    if (( net_retries >= MAX_NET_RETRIES )); then
      net_exhausted=1
      net_note_msg="审核断网中断，已自动接 ${net_retries} 次仍失败"
      rec net_exhausted 1
      break
    fi
    net_retries=$((net_retries + 1))
    rec net_retries "$net_retries"
    print -r -- "net retry $net_retries ($nline)" >> "$LOG"
    AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/gate.py" net-wait $$ "$RUNS/$CODE.rec" >> "$LOG" 2>&1
    nw_rc=$?
    if (( nw_rc >= 128 )); then
      tool_rc=$nw_rc
      break
    fi
    if (( nw_rc != 0 )); then
      net_exhausted=1
      net_note_msg="审核断网等待超时（15 分钟内未恢复），已自动接 $((net_retries - 1)) 次"
      rec net_exhausted 1
      break
    fi
    print -r -- "--- net retry $net_retries ---" >> "$LOG"
    rev_conv=$(python3 -I - "$RAW_JSON" "$RUNS/$CODE.rec" <<'PY'
import json, os, sys
rj, rc_p = sys.argv[1:3]
conv = ""
if os.path.exists(rj):
    try:
        conv = str(json.load(open(rj, encoding="utf-8")).get("conversation_id") or "").strip()
    except Exception:
        conv = ""
if not conv and os.path.exists(rc_p):
    for ln in open(rc_p, encoding="utf-8", errors="replace"):
        if ln.startswith("conv="):
            v = ln.split("=", 1)[1].strip()
            if v and v != "?":
                conv = v
print(conv)
PY
)
    if [[ -n $rev_conv ]]; then
      cur_prompt="刚才断网中断，接着完成审核并按原格式输出结论。"
    else
      cur_prompt="$PROMPT"
    fi
  done
  if [[ -s $RAW_JSON ]]; then
    parsed=$(python3 -I - "$RAW_JSON" "$RAW_OUT" <<'PY'
import json, sys
raw_json, raw_out = sys.argv[1:3]
try:
    d = json.load(open(raw_json, encoding="utf-8"))
except Exception:
    print("?\t")
    sys.exit(0)
conv = str(d.get("conversation_id") or "").strip()
u = d.get("usage") or {}
tok = u.get("total_tokens")
tok_s = str(int(tok)) if isinstance(tok, (int, float)) and not isinstance(tok, bool) else "?"
resp = (d.get("response") or "").strip()
last = (d.get("last_response") or "").strip()
if "结论" in last:
    text = last
elif "结论" in resp:
    text = resp
else:
    text = last or resp
with open(raw_out, "w", encoding="utf-8") as f:
    f.write(text)
print(f"{tok_s}\t{conv}")
PY
)
    tok=${parsed%%$'\t'*}
    conv=${parsed#*$'\t'}
  fi
  rm -f "$RAW_JSON"
fi

SNAP_AFTER=$(repo_snapshot)
dirty_repo=0
if [[ $SNAP_BEFORE != "$SNAP_AFTER" ]]; then
  dirty_repo=1
  print -r -- "WARN repo modified during read-only review run" >> "$LOG"
fi

verdict_info=$(python3 -I - "$RAW_OUT" "$LOG" "$REVIEW_FILE" "$tool_rc" "$dirty_repo" "$REVIEWER" "$TIER_LABEL" "$REVIEW_TIER_REASON" "${net_exhausted:-0}" "${net_note_msg:-}" "$B" <<'PY'
import os, re, sys

raw_out, log_path, review_file, tool_rc_s, dirty_s, reviewer, tier_lbl, tier_reason, net_ex_s, net_msg, batch = sys.argv[1:12]
tool_rc = int(tool_rc_s)
dirty = dirty_s == "1"
net_ex = net_ex_s == "1"
tier_line = f"档位：{tier_lbl}" + (f"（{tier_reason}）" if tier_reason else "")

raw_text = ""
if os.path.exists(raw_out):
    try:
        with open(raw_out, encoding="utf-8", errors="replace") as f:
            raw_text = f.read()
    except OSError:
        raw_text = ""

log_text = ""
if os.path.exists(log_path):
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            log_text = f.read()
    except OSError:
        log_text = ""

rate_re = re.compile(r"(429|rate[ _-]?limit|quota|resource_exhausted|too many requests|限流)", re.IGNORECASE)
first_re = re.compile(r"^(?:\*\*)?结论[：:]\s*(通过|返工|问老板)(?:\*\*)?\s*$")

verdict = "ask"
suggest_count = 0
lines = []

def _is_none_line(s):
    return re.sub(r"^[-*•]\s*", "", s.strip()).strip() in ("", "无")

def _normalize_sections(body_lines):
    """统计必须改有效条目、把建议（不返工）截断到最多 5 条。"""
    must_items = []
    sug_count = 0
    out = []
    cur_sec = ""
    sec_re = re.compile(r"^(?:\*\*)?(必须改|需要老板看|建议(?:（不返工）|\(不返工\))?)(?:\*\*)?[：:]?\s*$")
    stop_sec_re = re.compile(r"^(?:#{1,6}\s+|---\s*$|(?:\*\*)?(?:核验依据|验收核验|审核依据|证据|检查结果|说明|备注|补充|总结|结论|档位)(?:\*\*)?[：:])")
    for raw_ln in body_lines:
        st = raw_ln.strip()
        m_sec = sec_re.match(st)
        if m_sec:
            name = m_sec.group(1)
            if name.startswith("建议"):
                cur_sec = "sug"
                out.append("建议（不返工）：")
            elif name == "必须改":
                cur_sec = "must"
                out.append("必须改：")
            else:
                cur_sec = "boss"
                out.append("需要老板看：")
            continue
        if stop_sec_re.match(st):
            cur_sec = ""
            out.append(raw_ln)
            continue
        if cur_sec == "must" and st and not _is_none_line(st):
            must_items.append(raw_ln)
        elif cur_sec == "sug" and st:
            if _is_none_line(st):
                if sug_count == 0:
                    out.append(raw_ln)
                continue
            if sug_count >= 5:
                continue
            sug_count += 1
        out.append(raw_ln)
    return out, must_items, sug_count

if dirty:
    verdict = "ask"
    lines = [
        "结论：问老板",
        tier_line,
        "必须改：",
        "- 无",
        "需要老板看：",
        f"- 警告：审核（{reviewer}）运行期间仓库被修改，结果不可信，请立即检查 git status 和 git diff。",
    ]
elif tool_rc != 0:
    verdict = "ask"
    if net_ex:
        reason = f"{net_msg or '审核断网中断'}；网通后重审：review.sh {batch}"
    else:
        is_rate = bool(rate_re.search(log_text + "\n" + raw_text))
        reason = f"审核（{reviewer}）触发限流（exit={tool_rc}），请稍后重审或改为老板审核。" if is_rate else f"审核（{reviewer}）运行出错（exit={tool_rc}），请看日志：{log_path}"
    snippet = [x.strip()[:160] for x in (log_text.splitlines()[-3:] if log_text.strip() else raw_text.splitlines()[:3]) if x.strip()]
    lines = [
        "结论：问老板",
        tier_line,
        "必须改：",
        "- 无",
        "需要老板看：",
        f"- {reason}",
    ]
    for s in snippet[:3]:
        lines.append(f"- 摘录：{s}")
elif not raw_text.strip():
    verdict = "ask"
    lines = [
        "结论：问老板",
        tier_line,
        "必须改：",
        "- 无",
        "需要老板看：",
        f"- 审核（{reviewer}）输出为空，请看日志：{log_path}",
    ]
else:
    non_empty = [x.rstrip("\n") for x in raw_text.splitlines() if x.strip()]
    first = non_empty[0].strip() if non_empty else ""
    m = first_re.match(first)
    if not m:
        verdict = "ask"
        lines = [
            "结论：问老板",
            tier_line,
            "必须改：",
            "- 无",
            "需要老板看：",
            f"- 审核（{reviewer}）结论第一行无法识别：{first[:120]}",
        ]
        for s in non_empty[:4]:
            lines.append(f"- 原始输出：{s.strip()[:160]}")
    else:
        word = m.group(1)
        cleaned = [x.rstrip("\n") for x in raw_text.splitlines()]
        body = []
        skipped_first = False
        for x in cleaned:
            if not skipped_first and x.strip():
                skipped_first = True
                continue
            # 若模型自己写了档位行，避免重复
            if not body and x.strip().startswith("档位："):
                continue
            body.append(x)
        norm_body, must_items, suggest_count = _normalize_sections(body)
        # 只有建议、没有必须改时不返工；必须改和建议都空着，多半格式写乱了，算问老板
        if word == "返工" and not must_items:
            if suggest_count > 0:
                word = "通过"
            else:
                word = "问老板"
                note = "- 审核判了返工，但「必须改」和「建议」都为空，可能格式异常，请人工核对。"
                boss_idx = next((i for i, ln in enumerate(norm_body) if ln.strip() == "需要老板看："), None)
                if boss_idx is None:
                    norm_body.extend(["需要老板看：", note])
                else:
                    next_pos = boss_idx + 1
                    while next_pos < len(norm_body) and not norm_body[next_pos].strip():
                        next_pos += 1
                    if next_pos < len(norm_body) and _is_none_line(norm_body[next_pos]):
                        norm_body[next_pos] = note
                    else:
                        norm_body.insert(boss_idx + 1, note)
        verdict = {"通过": "pass", "返工": "rework", "问老板": "ask"}[word]
        lines = [f"结论：{word}", tier_line, *norm_body][:80]

tmp = f"{review_file}.tmp.{os.getpid()}"
with open(tmp, "w", encoding="utf-8") as f:
    f.write("\n".join(lines[:80]).rstrip("\n") + "\n")
os.replace(tmp, review_file)
print(f"{verdict}\t{suggest_count}\t{lines[0]}")
PY
)
VERDICT=${verdict_info%%$'\t'*}
_verdict_rest=${verdict_info#*$'\t'}
SUGGEST_COUNT=${_verdict_rest%%$'\t'*}
HEADLINE=${_verdict_rest#*$'\t'}
rm -f "$RAW_OUT"

final_rc=$tool_rc
if (( dirty_repo && final_rc == 0 )); then
  final_rc=3
fi

print -r -- "end $(date '+%F %T') exit=$final_rc verdict=$VERDICT tier=$REVIEW_TIER suggestions=${SUGGEST_COUNT:-0}" >> "$LOG"
rec end "$(date +%s)"
rec rc "$final_rc"
rec tokens "${tok:-?}"
[[ -n $conv ]] && rec conv "$conv"
rec review_verdict "$VERDICT"
rec review_file "$REVIEW_FILE"
rec review_suggestions "${SUGGEST_COUNT:-0}"
[[ -n $HEAD_REV ]] && rec review_rev "$HEAD_REV"
(( dirty_repo )) && rec dirty_repo 1

if [[ -n $PARENT_CODE && -f $RUNS/$PARENT_CODE.rec ]]; then
  {
    print -r -- "review_code=$CODE"
    print -r -- "review_verdict=$VERDICT"
    print -r -- "review_file=$REVIEW_FILE"
    print -r -- "review_tier=$REVIEW_TIER"
    print -r -- "review_suggestions=${SUGGEST_COUNT:-0}"
    [[ -n $HEAD_REV ]] && print -r -- "review_rev=$HEAD_REV"
  } >> "$RUNS/$PARENT_CODE.rec"
fi

sug_note=""
(( ${SUGGEST_COUNT:-0} > 0 )) && sug_note="（另有 ${SUGGEST_COUNT} 条建议）"
ledger review "$B" "$final_rc" "${tok:-?}" "$CODE $REVIEWER $REVIEW_TIER $VERDICT${${dirty_repo:#0}:+ 仓库被改}"
(( dirty_repo )) && print -r -- "警告：审核（${CODE}）期间仓库被修改，已强制改为「结论：问老板」。"
print -r -- "审核 ${B}（${CODE}，${REVIEWER}，${TIER_LABEL}）${HEADLINE}${sug_note} token=${tok:-?} exit=${final_rc}"
print -r -- "审核文件：${REVIEW_FILE}"
exit $final_rc
}
