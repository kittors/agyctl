#!/bin/zsh
# 出方案脚本（只读）：按 settings.py role planner 解析工具（agy / codex / claude），
# 读 <状态目录>/<名>.md，方案写到 <名>.plan.md，解析 <!-- BATCH: ... --> 存成 <批次名>.md。
# 登记一个 c 开头的编号，/agy status 里能看到；摘要严格不超过 15 行。
# 用法：
#   plan.sh <名>            出方案
#   plan.sh <名> --resume   接着上次中断的会话做完（会话 ID 从 <名>.codex.log 里取）
#   plan.sh <名> --inline --parent-code <编号>   返工换方案时 agy-run.sh 用：在当前进程里跑完，登记在那个编号下面
# 整个脚本包在一对大括号里：zsh 先读完再执行，运行中改这个文件不会影响正在跑的那次。
{
set -u
SKILL=${0:A:h:h}
source "$SKILL/scripts/lib.zsh"
if [[ -n ${AGY_INNER:-} ]]; then
  adopt "$AGY_INNER"; rm -f "$AGY_INNER"; unset AGY_INNER
  rec pid $$
else
resolve_state
N=${1:?用法：plan.sh <名> [--resume]}
shift
Q=$STATE/$N.md
[[ -s $Q ]] || { print -r -- "缺少问题说明：$Q"; exit 2; }
LOG=$STATE/$N.codex.log
SID=""
NEW_SID=""
IS_RESUME=0
IS_INLINE=0
PARENT_CODE=""
FORCE_PLANNER=""
while (( $# )); do
  case $1 in
    --resume)
      IS_RESUME=1; shift
      prev_planner=$(sed -n 's/.*planner=\([a-z]*\).*/\1/p' "$LOG" 2>/dev/null | tail -1)
      [[ -n $prev_planner ]] && FORCE_PLANNER=$prev_planner
      SID=$(sed -n 's/^session id: *//p' "$LOG" 2>/dev/null | tail -1)
      [[ -n $SID ]] || { print -r -- "找不到上次的 ${FORCE_PLANNER:-planner} 会话：$LOG 里没有 session id"; exit 2; }
      ;;
    --inline) IS_INLINE=1; shift ;;
    --parent-code)
      [[ $# -ge 2 ]] || { print -r -- "--parent-code 缺少参数"; exit 2; }
      PARENT_CODE=$2; shift 2 ;;
    *) print -r -- "不认识的参数：$1"; exit 2 ;;
  esac
done

role_json=$(python3 -I - "$SKILL/scripts" "$STATE" "$ROOT" "$FORCE_PLANNER" <<'PY'
import json, os, sys
scripts_dir, state, root, force_planner = sys.argv[1:5]
sys.path.insert(0, scripts_dir)
import settings
proj, _ = settings.load_project_config(state, root=root)
env = dict(os.environ)
if force_planner:
    env["AGY_PLANNER"] = force_planner
    if isinstance(proj, dict):
        proj = dict(proj)
        proj.pop("AGY_PLANNER", None)
info = settings.resolve_role("planner", env=env, project_values=proj)
print(json.dumps(info, ensure_ascii=False))
PY
) || { print -r -- "解析编排设置失败"; exit 2; }

parsed_role=$(python3 -I -c '
import json, sys
d = json.loads(sys.argv[1])
print(d.get("tool", ""))
print(d.get("model", ""))
print(d.get("effort", ""))
' "$role_json")
role_lines=("${(@f)parsed_role}")
PLANNER=${${role_lines[1]:-}:l}
MODEL=${role_lines[2]:-}
EFFORT=${role_lines[3]:-}

if [[ $PLANNER == boss ]]; then
  print -r -- "编排设为跟随老板（boss），由当前老板会话自己出方案"
  exit 2
fi

case $PLANNER in
  agy|codex|claude) ;;
  *)
    print -r -- "planner 必须是 boss、agy、codex 或 claude（当前：$PLANNER）"
    exit 2
    ;;
esac

BATCH_RULE='方案最后，请把能直接派发的批次说明用标记包裹（可多段；若几块可以同时做，请在各段说明的「并行」里写明）：
<!-- BATCH: '"${N}"'-1 -->
...批次说明...
<!-- END BATCH -->'

if (( IS_RESUME )); then
  PROMPT="上次的方案没出完就停了。接着做完：按原来的要求和格式，给出完整的方案。"$'\n\n'"$BATCH_RULE"
else
  PROMPT="$(<"$SKILL/references/codex-rules.md")"$'\n\n'
  # 返工换方案只要方案本身，返工说明由 agy-run.sh 写，不用再拆批次
  (( IS_INLINE )) || PROMPT+="$BATCH_RULE"$'\n\n'
  PROMPT+="$(<"$Q")"
fi

case $PLANNER in
  claude)
    PROMPT+=$'\n\n'"只能读文件和查资料，不能运行命令。"
    if (( ! IS_RESUME )); then
      NEW_SID=$(python3 -I -c 'import uuid; print(uuid.uuid4())')
    fi
    ;;
  agy)
    PROMPT+=$'\n\n'"严格只读：不要修改、创建或删除任何文件，不要运行会改动仓库的命令，不要执行提交、推送、切分支或清理操作。"
    ;;
esac

who_am_i
CODE=$(new_code c)
now=$(date +%s)
CONV_INIT=${SID:-$NEW_SID}
for kv in kind=codex role=codex "planner=$PLANNER" "client=$CLIENT" "group=$GROUP" "by=$BY" "via=$VIA" "host=$HOST" "batch=$N" "proj=${ROOT:t}" "root=$ROOT" "state=$STATE" \
  "start=$now" "run=$now" "model=$MODEL" "effort=$EFFORT" "resume=$SID"; do
  print -r -- "$kv" >> "$RUNS/$CODE.rec"
done
[[ -n $CONV_INIT ]] && print -r -- "conv=$CONV_INIT" >> "$RUNS/$CODE.rec"
if [[ -n $PARENT_CODE ]]; then
  rec parent "$PARENT_CODE"
  print -r -- "plan_code=$CODE" >> "$RUNS/$PARENT_CODE.rec"
fi
if [[ -f $SKILL/scripts/boss_info.py ]]; then
  python3 -I "$SKILL/scripts/boss_info.py" record "$RUNS/$CODE.rec" 2>/dev/null || true
fi
if (( IS_INLINE )); then
  rec pid $$
else
  print -r -- "$PLANNER 编号 $CODE（组 $GLABEL$VW）"
  hand_off "${0:A}" ROOT STATE N PLANNER MODEL EFFORT LOG SID NEW_SID IS_RESUME IS_INLINE PROMPT CODE
fi
fi
(( ${IS_INLINE:-0} )) || keep_awake "$$"

trap 'grep -q "^end=" "$RUNS/$CODE.rec" || { rec end "$(date +%s)"; rec rc "${rc:-130}"; }' EXIT
trap 'exit 130' INT TERM
cd "$ROOT" || exit 1
block_push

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

dirty_repo=0
tok=""
conv=""
PLAN_FILE="$STATE/$N.plan.md"

if [[ $PLANNER == claude ]]; then
  RAW_TMP="$STATE/.$N.claude-out.tmp.$$"
  READONLY_ALLOWED=(Read Grep Glob WebSearch WebFetch)
  READONLY_DENIED=(Edit Write NotebookEdit Bash)
  CLAUDE_CLEAN_EXEC=(python3 -I -c $'import os, sys\nfor k in list(os.environ):\n    if k.startswith(("CLAUDE_CODE_", "CLAUDE_AGENT_SDK_")) or k == "CLAUDE_EFFORT":\n        if not any(t in k.upper() for t in ("TOKEN", "KEY", "AUTH", "CRED")):\n            os.environ.pop(k, None)\nos.execvp(sys.argv[1], sys.argv[1:])')
  CLAUDE_ARGS=(-p --permission-mode default)
  [[ -n $MODEL ]] && CLAUDE_ARGS+=(--model "$MODEL")
  [[ -n $EFFORT ]] && CLAUDE_ARGS+=(--effort "$EFFORT")
  CLAUDE_ARGS+=(--output-format json)
  if (( IS_RESUME )); then
    print -r -- "resume $(date '+%F %T') code=$CODE planner=claude model=$MODEL effort=$EFFORT session=$SID" >> "$LOG"
    print -r -- "session id: $SID" >> "$LOG"
    CLAUDE_ARGS+=(--resume "$SID")
  else
    print -r -- "start $(date '+%F %T') code=$CODE planner=claude model=$MODEL effort=$EFFORT" > "$LOG"
    print -r -- "session id: $NEW_SID" >> "$LOG"
    CLAUDE_ARGS+=(--session-id "$NEW_SID")
  fi
  CLAUDE_ARGS+=(--allowedTools "${READONLY_ALLOWED[@]}" --disallowedTools "${READONLY_DENIED[@]}")
  printf '%s' "$PROMPT" | "${CLAUDE_CLEAN_EXEC[@]}" claude "${CLAUDE_ARGS[@]}" > "$RAW_TMP" 2>> "$LOG"
  rc=$?
  conv=${SID:-$NEW_SID}
  if (( rc == 0 )); then
    parsed=$(python3 -I - "$RAW_TMP" "$PLAN_FILE" "$conv" "$LOG" <<'PY'
import json, os, sys

raw_path, plan_path, expected_sid, log_path = sys.argv[1:5]
with open(raw_path, encoding="utf-8", errors="replace") as f:
    raw = f.read()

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
        if expected_sid and sid != expected_sid:
            with open(log_path, "a", encoding="utf-8") as lf:
                lf.write(f"session id mismatch: expected={expected_sid} actual={sid}\n")
                lf.write(f"session id: {sid}\n")
    usage = obj.get("usage")
    if isinstance(usage, dict):
        keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens", "output_tokens")
        nums = [usage.get(k) for k in keys if isinstance(usage.get(k), (int, float)) and not isinstance(usage.get(k), bool)]
        if nums:
            tok = str(int(sum(nums)))

tmp_plan = plan_path + f".tmp.{os.getpid()}"
with open(tmp_plan, "w", encoding="utf-8") as f:
    f.write(text)
os.replace(tmp_plan, plan_path)
print(f"{tok}\t{sid}")
PY
)
    tok=${parsed%%$'\t'*}
    conv=${parsed#*$'\t'}
  else
    [[ -s $RAW_TMP ]] && tail -n 20 "$RAW_TMP" >> "$LOG"
  fi
  rm -f "$RAW_TMP"

elif [[ $PLANNER == agy ]]; then
  RAW_JSON="$STATE/.$N.agy-plan.json.tmp.$$"
  SNAP_BEFORE=$(repo_snapshot)
  AGY_ARGS=(-p "$PROMPT")
  [[ -n $MODEL ]] && AGY_ARGS+=(--model "$MODEL")
  [[ -n $EFFORT ]] && AGY_ARGS+=(--effort "$EFFORT")
  AGY_ARGS+=(--mode auto --dangerously-skip-permissions --print-timeout 0s --output-format stream-json)
  if (( IS_RESUME )); then
    print -r -- "resume $(date '+%F %T') code=$CODE planner=agy model=$MODEL effort=$EFFORT session=$SID" >> "$LOG"
    print -r -- "session id: $SID" >> "$LOG"
    AGY_ARGS+=(--conversation "$SID")
  else
    print -r -- "start $(date '+%F %T') code=$CODE planner=agy model=$MODEL effort=$EFFORT" > "$LOG"
  fi
  export PATH="$SKILL/scripts/bin:$PATH"
  env -u AGY_CODE -u AGY_ROLE -u AGY_BATCH agy "${AGY_ARGS[@]}" < /dev/null 2>> "$LOG" \
    | python3 -I "$SKILL/scripts/stream.py" "$RAW_JSON" "$RUNS" "$CODE"
  rc=${pipestatus[1]}
  SNAP_AFTER=$(repo_snapshot)
  if [[ $SNAP_BEFORE != "$SNAP_AFTER" ]]; then
    dirty_repo=1
    print -r -- "WARN repo modified during read-only agy planner run" >> "$LOG"
    rec dirty_repo 1
    (( rc == 0 )) && rc=3
  fi
  conv=${SID:-}
  if [[ -s $RAW_JSON ]]; then
    parsed=$(python3 -I - "$RAW_JSON" "$PLAN_FILE" "$rc" "$LOG" <<'PY'
import json, os, sys
raw_json, plan_path, rc_s, log_path = sys.argv[1:5]
rc = int(rc_s)
try:
    d = json.load(open(raw_json, encoding="utf-8"))
except Exception:
    print("?\t")
    sys.exit(0)
conv = str(d.get("conversation_id") or "").strip()
if conv:
    with open(log_path, "a", encoding="utf-8") as lf:
        lf.write(f"session id: {conv}\n")
u = d.get("usage") or {}
tok = u.get("total_tokens")
tok_s = str(int(tok)) if isinstance(tok, (int, float)) and not isinstance(tok, bool) else "?"
if rc == 0:
    resp = d.get("response") or ""
    last = (d.get("last_response") or "").strip()
    text = last if len(last) >= 80 else (resp if resp.strip() else last)
    tmp_plan = plan_path + f".tmp.{os.getpid()}"
    with open(tmp_plan, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp_plan, plan_path)
print(f"{tok_s}\t{conv}")
PY
)
    tok=${parsed%%$'\t'*}
    conv=${parsed#*$'\t'}
  fi
  rm -f "$RAW_JSON"

else
  CODEX_ARGS=()
  if (( IS_RESUME )); then
    print -r -- "resume $(date '+%F %T') code=$CODE planner=codex model=$MODEL effort=$EFFORT session=$SID" >> "$LOG"
    CODEX_ARGS=(exec resume "$SID")
    [[ -n $MODEL ]] && CODEX_ARGS+=(-m "$MODEL")
    [[ -n $EFFORT ]] && CODEX_ARGS+=(-c "model_reasoning_effort=\"$EFFORT\"")
    CODEX_ARGS+=(-c 'sandbox_mode="read-only"' -o "$PLAN_FILE" "$PROMPT")
  else
    print -r -- "start $(date '+%F %T') code=$CODE planner=codex model=$MODEL effort=$EFFORT" > "$LOG"
    CODEX_ARGS=(exec)
    [[ -n $MODEL ]] && CODEX_ARGS+=(-m "$MODEL")
    [[ -n $EFFORT ]] && CODEX_ARGS+=(-c "model_reasoning_effort=\"$EFFORT\"")
    CODEX_ARGS+=(-s read-only -C "$ROOT" -o "$PLAN_FILE" "$PROMPT")
  fi
  codex "${CODEX_ARGS[@]}" < /dev/null >> "$LOG" 2>&1
  rc=$?
  tok=$(grep -A1 'tokens used' "$LOG" | tail -1 | tr -cd '0-9')
  conv=$(sed -n 's/^session id: *//p' "$LOG" | tail -1)
fi

print -r -- "end $(date '+%F %T') exit=$rc" >> "$LOG"
rec end "$(date +%s)"; rec rc "$rc"; rec tokens "${tok:-?}"
[[ -n $conv ]] && rec conv "$conv"
ledger "$PLANNER" "$N" "$rc" "${tok:-?}" "$CODE${SID:+ 续接}${${dirty_repo:#0}:+ 仓库被改}"

python3 -I - "$PLANNER" "$N" "$CODE" "$rc" "${SID:-}" "${tok:-?}" "$STATE" "$PLAN_FILE" "$LOG" "$dirty_repo" <<'PY'
import os, re, sys

planner, name, code, rc_s, sid, tok, state, plan_path, log_path, dirty_s = sys.argv[1:11]
rc = int(rc_s)
dirty = dirty_s == "1"
valid_name = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
batch_re = re.compile(r"<!--\s*BATCH:\s*([^\s>]+?)\s*-->[ \t]*\r?\n?(.*?)\r?\n?[ \t]*<!--\s*END BATCH\s*-->", re.DOTALL)

created, skipped = [], []
plan_text = ""
if os.path.exists(plan_path):
    try:
        with open(plan_path, encoding="utf-8", errors="replace") as f:
            plan_text = f.read()
    except OSError:
        plan_text = ""

if rc == 0 and plan_text:
    for m in batch_re.finditer(plan_text):
        bname = m.group(1).strip()
        body = m.group(2).strip() + "\n"
        if not valid_name.fullmatch(bname):
            skipped.append(f"{bname}(名非法)")
            continue
        if os.path.exists(os.path.join(state, f"{bname}.json")):
            skipped.append(f"{bname}(已有旧批次)")
            continue
        dst = os.path.join(state, f"{bname}.md")
        tmp = f"{dst}.tmp.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(body)
        os.replace(tmp, dst)
        created.append(f"{bname}.md")

lines = [
    f"{planner} {name}（{code}）exit={rc}{'（续接）' if sid else ''} 合计 token={tok or '?'}",
    f"方案：{plan_path}",
]
if dirty:
    lines.append("警告：编排（agy）运行期间仓库被修改，已停止生成批次文件，请检查 git status。")
if created:
    lines.append("批次：" + ", ".join(created))
if skipped:
    lines.append("跳过：" + ", ".join(skipped))

if rc != 0:
    if not dirty:
        try:
            with open(log_path, encoding="utf-8", errors="replace") as f:
                tail = [x.rstrip("\n") for x in f.read().splitlines() if x.strip()][-3:]
            lines.extend(x[:160] for x in tail)
        except OSError:
            pass
    lines.append(f"没正常结束：用 plan.sh {name} --resume 接着那个会话做完。")
elif plan_text:
    body_no_batch = batch_re.sub("", plan_text)
    excerpt = []
    in_conclusion = False
    for raw in body_no_batch.splitlines():
        s = raw.strip()
        if not s or s.startswith("<!--"):
            continue
        if re.match(r"^#{1,3}\s*1[\.、]?\s*结论", s) or re.match(r"^1[\.、]\s*结论", s):
            in_conclusion = True
            continue
        if in_conclusion and re.match(r"^(#{1,3}\s*)?[2-9][\.、]", s):
            break
        if s.startswith("#"):
            if in_conclusion:
                break
            continue
        if in_conclusion or len(excerpt) < 5:
            excerpt.append(s[:160])
        if len(excerpt) >= 5:
            break
    if excerpt:
        lines.append("核心结论：")
        budget = max(0, 15 - len(lines))
        lines.extend(excerpt[:budget])

sys.stdout.write("\n".join(lines[:15]) + "\n")
PY
exit $rc
}
