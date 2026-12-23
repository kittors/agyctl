#!/bin/zsh
# 只读查询脚本：把问题交给干活角色的工具和模型（默认强度 high，可由 ask-effort 设置）去读代码和日志，
# 老板只看不超过 15 行的短结论；全文存 <状态目录>/ask/<编号>.md。
# 不占目录锁（同目录有别的 agy 在干活时也能查）；全机同时最多 3 个查询，多的排队。
# 用法：
#   ask.sh '<问题>' ['<问题2>' …]
#   ask.sh -f <文件> [-f <文件2> …]
#   ask.sh --resume <编号> '<追问>'
#   ask.sh --resume <编号> -f <文件>
{
set -u
SKILL=${0:A:h:h}
source "$SKILL/scripts/lib.zsh"

ASK_MAX_SLOTS=3

probe_repo_state() {
  local lk
  lk=$(root_lock_dir "$ROOT")
  python3 -I - "$ROOT" "$STATE" "$RUNS" "$lk" "$CODE" <<'PY'
import glob, hashlib, os, subprocess, sys
root, state = os.path.realpath(sys.argv[1]), os.path.realpath(sys.argv[2])
runs_dir, lock_dir, self_code = sys.argv[3:6]

def alive(pid_s):
    try:
        pid = int(str(pid_s).strip())
        if pid <= 0:
            return False
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (TypeError, ValueError, OSError):
        return False

other = "0"
pid_file = os.path.join(lock_dir, "pid")
if os.path.isfile(pid_file):
    try:
        with open(pid_file, encoding="utf-8") as f:
            if alive(f.read()):
                other = "1"
    except OSError:
        pass
if other == "0":
    for p in glob.glob(os.path.join(runs_dir, "*.rec")):
        code = os.path.basename(p)[:-4]
        if code == self_code:
            continue
        d = {}
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                for line in f:
                    k, sep, v = line.rstrip("\n").partition("=")
                    if sep:
                        d[k] = v
        except OSError:
            continue
        if "end" in d or d.get("kind") in ("ask", "review"):
            continue
        r_root = d.get("root") or ""
        if not r_root:
            continue
        try:
            same = os.path.realpath(r_root) == root
        except OSError:
            same = False
        if same and alive(d.get("pid", "")):
            other = "1"
            break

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
if kept:
    h.update(b"DIFF\0" + git_out("diff") + b"\0")
    h.update(b"CACHED\0" + git_out("diff", "--cached") + b"\0")
print(f"{other}\t{h.hexdigest()}")
PY
}

take_ask_slot() {
  local who=$1 slot dir pid
  while true; do
    for slot in $(seq 1 "$ASK_MAX_SLOTS"); do
      dir="$AGY_HOME/locks/ask-slot-$slot"
      if mkdir "$dir" 2>/dev/null; then
        print $$ > "$dir/pid"
        print -r -- "$who" > "$dir/who"
        HELD_SLOT="$dir"
        return 0
      fi
      pid=$(cat "$dir/pid" 2>/dev/null)
      if [[ -n $pid ]] && ! kill -0 "$pid" 2>/dev/null; then
        rm -rf "$dir"
        continue
      fi
      if [[ -z $pid && -n $(find "$dir" -maxdepth 0 -mmin +1 2>/dev/null) ]]; then
        rm -rf "$dir"
        continue
      fi
    done
    sleep 0.08
  done
}

run_worker() {
  rec pid $$
  keep_awake "$$"

  HELD_SLOT=""
  final_rc=130
  cleanup_worker() {
    [[ -n $HELD_SLOT ]] && drop_lock "$HELD_SLOT"
    if [[ -f $RUNS/$CODE.rec ]]; then
      grep -q '^end=' "$RUNS/$CODE.rec" 2>/dev/null || {
        rec end "$(date +%s)"
        rec rc "${final_rc:-130}"
      }
    fi
  }
  trap cleanup_worker EXIT
  trap 'exit 130' INT TERM

  cd "$ROOT" || {
    print -r -- "查询 ${CODE} 失败：无法进入仓库目录 ${ROOT}" > "$SUMMARY_FILE"
    final_rc=1
    exit 1
  }
  block_push

  take_ask_slot "$CODE"
  local run_start=$(date +%s)
  rec run "$run_start"
  local ask_dir="$STATE/ask"
  mkdir -p "$ask_dir"
  local q_text
  q_text=$(cat "$Q_FILE" 2>/dev/null || true)
  local log_file="$ask_dir/$CODE.log"
  local json_file="$ask_dir/$CODE.json"
  local md_file="$ask_dir/$CODE.md"
  local raw_out="$ask_dir/.$CODE.raw.tmp.$$"
  : > "$raw_out"

  local prompt
  if [[ -n $RESUME_CONV ]]; then
    prompt="继续保持只读，按开头的查询规则回答追问（先直接回答，再给依据，总共不超过 15 行，分清「查到的」和「推测的」）。

追问：
${q_text}"
  else
    local rules_text
    rules_text=$(cat "$SKILL/references/ask-rules.md" 2>/dev/null || true)
    prompt="${rules_text}

---
## 问题
${q_text}"
  fi

  local model_warn=""
  if [[ -n $RESUME_CONV && -n $PREV_MODEL_EFFORT && $PREV_MODEL_EFFORT != "$MODEL $EFFORT" ]]; then
    model_warn="注意：追问时模型或强度（${MODEL} ${EFFORT}）和原会话（${PREV_MODEL_EFFORT}）不同，缓存可能失效。"
  fi

  local probe_before other_before snap_before probe_after other_after snap_after other_active=0
  probe_before=$(probe_repo_state)
  other_before=${probe_before%%$'\t'*}
  snap_before=${probe_before#*$'\t'}

  print -r -- "start $(date '+%F %T') code=$CODE kind=ask model=$MODEL effort=$EFFORT resume=${RESUME_FROM:-无}" > "$log_file"

  local agy_args=(-p "$prompt")
  [[ -n $MODEL ]] && agy_args+=(--model "$MODEL")
  [[ -n $EFFORT ]] && agy_args+=(--effort "$EFFORT")
  agy_args+=(--mode auto --dangerously-skip-permissions --print-timeout 0s --output-format stream-json)
  [[ -n $RESUME_CONV ]] && agy_args+=(--conversation "$RESUME_CONV")

  export PATH="$SKILL/scripts/bin:$PATH"
  env -u AGY_CODE -u AGY_ROLE -u AGY_BATCH agy "${agy_args[@]}" < /dev/null 2>> "$log_file" \
    | python3 -I "$SKILL/scripts/stream.py" "$json_file" "$RUNS" "$CODE"
  local tool_rc=${pipestatus[1]}

  probe_after=$(probe_repo_state)
  other_after=${probe_after%%$'\t'*}
  snap_after=${probe_after#*$'\t'}
  if [[ $other_before == 1 || $other_after == 1 ]]; then
    other_active=1
  fi

  local dirty_repo=0
  if [[ $snap_before != "$snap_after" ]]; then
    if (( other_active )); then
      print -r -- "INFO repo changed while another agy is active in same dir" >> "$log_file"
    else
      dirty_repo=1
      print -r -- "WARN repo modified during read-only ask run" >> "$log_file"
    fi
  fi

  local quota_hhmm=""
  if (( tool_rc == 0 )); then
    [[ -f $AGY_HOME/quota ]] && AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/gate.py" quota-clear >/dev/null 2>&1 || true
  else
    local qline
    qline=$(AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/gate.py" quota-note "$log_file" --rec "$RUNS/$CODE.rec" --model "$MODEL" 2>/dev/null || true)
    if [[ $qline == QUOTA$'\t'* ]]; then
      local qrest=${qline#QUOTA$'\t'}
      quota_hhmm=${qrest%%$'\t'*}
    fi
  fi

  local end_ts=$(date +%s)
  local elapsed=$(( end_ts - run_start ))
  (( elapsed < 0 )) && elapsed=0

  local parsed
  parsed=$(python3 -I - "$json_file" "$PREV_JSON" "$raw_out" "$log_file" "$Q_FILE" "$md_file" "$SUMMARY_FILE" \
    "$CODE" "$tool_rc" "$dirty_repo" "$elapsed" "$quota_hhmm" "$RESUME_FROM" "$model_warn" <<'PY'
import json, os, re, sys

(json_file, prev_json, raw_out, log_file, q_file, md_file, summary_file,
 code, tool_rc_s, dirty_s, elapsed_s, quota_hhmm, resume_from, model_warn) = sys.argv[1:15]
tool_rc = int(tool_rc_s)
dirty = dirty_s == "1"
elapsed = max(0, int(elapsed_s))

def fmt_dur(sec):
    if sec < 60:
        return f"{sec}s"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m}m{s}s" if s else f"{m}m"
    h, m = divmod(m, 60)
    return f"{h}h{m}m"

def read_text(path):
    if not path or not os.path.isfile(path):
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""

q_text = read_text(q_file).strip()
log_text = read_text(log_file)
raw_data = {}
if os.path.isfile(json_file):
    try:
        with open(json_file, encoding="utf-8", errors="replace") as f:
            obj = json.load(f)
            if isinstance(obj, dict):
                raw_data = obj
    except (OSError, ValueError):
        raw_data = {}

conv = str(raw_data.get("conversation_id") or "").strip()
u = raw_data.get("usage") if isinstance(raw_data.get("usage"), dict) else {}
prev_u = {}
if prev_json and os.path.isfile(prev_json):
    try:
        with open(prev_json, encoding="utf-8", errors="replace") as f:
            pobj = json.load(f)
            if isinstance(pobj, dict) and pobj.get("conversation_id") == conv:
                if isinstance(pobj.get("usage"), dict):
                    prev_u = pobj["usage"]
    except (OSError, ValueError):
        prev_u = {}

tot = u.get("total_tokens")
if isinstance(tot, (int, float)) and not isinstance(tot, bool):
    ptot = prev_u.get("total_tokens")
    if isinstance(ptot, (int, float)) and not isinstance(ptot, bool) and tot >= ptot:
        tok_s = str(int(tot - ptot))
    else:
        tok_s = str(int(tot))
else:
    tok_s = "?"

last_resp = str(raw_data.get("last_response") or "").strip()
resp = str(raw_data.get("response") or "").strip()
answer = last_resp or resp
if not answer and os.path.isfile(raw_out):
    answer = read_text(raw_out).strip()

rate_re = re.compile(
    r"(429|rate[ _-]?limit|usage limit|quota|resource_exhausted|exhausted your capacity|too many requests|限流)",
    re.IGNORECASE,
)

def one_line_reason():
    candidates = []
    for ln in reversed(log_text.splitlines()):
        s = ln.strip()
        if not s:
            continue
        if re.match(r"^(start|end)\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\b", s):
            continue
        if s.startswith(("INFO ", "WARN repo modified")):
            continue
        candidates.append(s)
    if candidates:
        return re.sub(r"\s+", " ", candidates[0])[:160]
    if answer:
        first = next((x.strip() for x in answer.splitlines() if x.strip()), "")
        if first:
            return re.sub(r"\s+", " ", first)[:160]
    return "未返回具体报错"

# 保存完整问答文件
heading_q = f"追问（接 {resume_from}）" if resume_from else "问题"
md_parts = []
if dirty:
    md_parts.append(f"> 警告：查询 {code} 期间仓库被修改，结果不可信，请检查 git status 和 git diff。")
md_parts.extend([f"# {heading_q}", q_text or "（空）", "", "# 答案"])

is_rate = bool(quota_hhmm or rate_re.search(log_text + "\n" + answer))
err_line = ""
out_lines = []
eff_rc = tool_rc
if tool_rc != 0:
    if is_rate:
        when = f"，约 {quota_hhmm} 恢复" if quota_hhmm else ""
        err_line = f"查询 {code} 触发限流（exit={tool_rc}）{when}，请稍后重试。"
    else:
        err_line = f"查询 {code} 失败（exit={tool_rc}）：{one_line_reason()}"
    md_parts.append(err_line)
    out_lines = [err_line]
    if dirty:
        out_lines.append(f"警告：查询 {code} 期间仓库被修改，结果不可信，请检查 git status 和 git diff。")
elif not answer:
    eff_rc = 1
    err_line = f"查询 {code} 失败：模型没有返回答案。"
    md_parts.append(err_line)
    out_lines = [err_line]
    if dirty:
        out_lines.append(f"警告：查询 {code} 期间仓库被修改，结果不可信，请检查 git status 和 git diff。")
else:
    if dirty:
        eff_rc = 3
    md_parts.append(answer)
    if dirty:
        out_lines.append(f"警告：查询 {code} 期间仓库被修改，结果不可信，请检查 git status 和 git diff。")
    ans_lines = answer.splitlines()
    while ans_lines and not ans_lines[-1].strip():
        ans_lines.pop()
    truncated = len(ans_lines) > 15
    shown = ans_lines[:15] if truncated else ans_lines
    out_lines.extend(shown)
    meta = f"[{code} · 用时 {fmt_dur(elapsed)} · token {tok_s}]"
    if truncated:
        out_lines.append(f"（答案共 {len(ans_lines)} 行，已截到 15 行；全文见 {md_file}）")
    if model_warn:
        out_lines.append(model_warn)
    out_lines.append(meta)

if (tool_rc != 0 or not answer) and model_warn:
    out_lines.append(model_warn)

tmp_md = f"{md_file}.tmp.{os.getpid()}"
with open(tmp_md, "w", encoding="utf-8") as f:
    f.write("\n".join(md_parts).rstrip("\n") + "\n")
os.replace(tmp_md, md_file)

tmp_sum = f"{summary_file}.tmp.{os.getpid()}"
with open(tmp_sum, "w", encoding="utf-8") as f:
    f.write("\n".join(out_lines).rstrip("\n") + "\n")
os.replace(tmp_sum, summary_file)

print(f"{tok_s}\t{conv}\t{eff_rc}")
PY
)
  rm -f "$raw_out"
  local tok=${parsed%%$'\t'*}
  local rest=${parsed#*$'\t'}
  local conv=${rest%%$'\t'*}
  local eff_rc=${rest#*$'\t'}
  if [[ $eff_rc == <-> ]]; then
    final_rc=$eff_rc
  else
    final_rc=${tool_rc:-1}
  fi

  print -r -- "end $(date '+%F %T') exit=$final_rc" >> "$log_file"
  rec end "$end_ts"
  rec rc "$final_rc"
  rec tokens "${tok:-?}"
  [[ -n $conv ]] && rec conv "$conv"
  (( dirty_repo )) && rec dirty_repo 1
  ledger ask "$CODE" "$final_rc" "${tok:-?}" "$CODE${${dirty_repo:#0}:+ 仓库被改}"
  exit "$final_rc"
}

if [[ ${1:-} == --worker ]]; then
  _ask_vars=$2
  _ask_lc=${LC_ALL:-}
  LC_ALL=C.UTF-8
  source "$_ask_vars"
  rm -f "$_ask_vars"
  if [[ -n $_ask_lc ]]; then
    export LC_ALL=$_ask_lc
  else
    unset LC_ALL
  fi
  unset _ask_vars _ask_lc
  run_worker
fi

# ---- 前台入口：解析参数、登记编号、启动 worker（并发上限 3）、按顺序输出 ----
RESUME_ID=""
QUESTIONS=()
while (( $# > 0 )); do
  case $1 in
    --resume|-r)
      [[ $# -ge 2 ]] || { print -r -- "--resume 缺少编号"; exit 2; }
      RESUME_ID=${2:l}; shift 2 ;;
    -f|--file)
      [[ $# -ge 2 ]] || { print -r -- "$1 缺少文件路径"; exit 2; }
      [[ -f $2 ]] || { print -r -- "找不到问题文件：$2"; exit 2; }
      fcontent=$(<"$2")
      [[ -n ${fcontent//[[:space:]]/} ]] || { print -r -- "问题文件是空的：$2"; exit 2; }
      QUESTIONS+=("$fcontent")
      shift 2 ;;
    -h|--help)
      print -r -- "用法：ask.sh '<问题>' ['<问题2>' …] | ask.sh -f <文件> | ask.sh --resume <编号> '<追问>'"
      exit 0 ;;
    --)
      shift
      while (( $# > 0 )); do QUESTIONS+=("$1"); shift; done ;;
    -*)
      print -r -- "不认识的参数：$1"; exit 2 ;;
    *)
      QUESTIONS+=("$1"); shift ;;
  esac
done

if (( ${#QUESTIONS[@]} == 0 )); then
  print -r -- "用法：ask.sh '<问题>' ['<问题2>' …] | ask.sh -f <文件> | ask.sh --resume <编号> '<追问>'"
  exit 2
fi
if [[ -n $RESUME_ID && ${#QUESTIONS[@]} -ne 1 ]]; then
  print -r -- "--resume 一次只能追问一个问题"; exit 2
fi

[[ -z ${AGY_STATE:-} && -n ${AGY_STATE_DIR:-} ]] && AGY_STATE=$AGY_STATE_DIR
resolve_state

RESUME_CONV=""
PREV_JSON=""
PREV_MODEL_EFFORT=""
if [[ -n $RESUME_ID ]]; then
  [[ $RESUME_ID == q<-> ]] || { print -r -- "编号不对：${RESUME_ID}（需要 q 开头的查询编号）"; exit 2; }
  prev_rec="$RUNS/$RESUME_ID.rec"
  [[ -f $prev_rec ]] || { print -r -- "找不到查询记录：${RESUME_ID}"; exit 2; }
  prev_end=$(sed -n 's/^end=//p' "$prev_rec" | tail -1)
  prev_pid=$(sed -n 's/^pid=//p' "$prev_rec" | tail -1)
  if [[ -z $prev_end && -n $prev_pid ]] && kill -0 "$prev_pid" 2>/dev/null; then
    print -r -- "${RESUME_ID} 还在跑，结束后再追问"
    exit 2
  fi
  RESUME_CONV=$(sed -n 's/^conv=//p' "$prev_rec" | tail -1)
  if [[ -z $RESUME_CONV ]]; then
    print -r -- "${RESUME_ID} 没有可续接的会话 ID，请重新提问"
    exit 2
  fi
  prev_state=$(sed -n 's/^state=//p' "$prev_rec" | tail -1)
  prev_model=$(sed -n 's/^model=//p' "$prev_rec" | tail -1)
  prev_effort=$(sed -n 's/^effort=//p' "$prev_rec" | tail -1)
  [[ -n $prev_model || -n $prev_effort ]] && PREV_MODEL_EFFORT="$prev_model $prev_effort"
  [[ -n $prev_state && -f $prev_state/ask/$RESUME_ID.json ]] && PREV_JSON="$prev_state/ask/$RESUME_ID.json"
fi

# 合并一次 Python 调用：解析 worker 模型与强度缓存、会话分组、老板信息、分配 q 编号、写登记与并行发射 worker
ASK_SCRIPT_ABS=${0:A}
ASK_EFFORT_RAW=${AGY_ASK_EFFORT:-auto}
ASK_RAW_MODEL=${AGY_MODEL:-}
ASK_DIR="$STATE/ask"
mkdir -p "$ASK_DIR"
# 直接传参给单次 Python，省去额外序列化与 settings 重复加载
LAUNCH_OUT=$(python3 -I - "$SKILL/scripts" "$ASK_SCRIPT_ABS" "$ROOT" "$STATE" "$AGY_HOME" "$RUNS" "$ASK_RAW_MODEL" "$ASK_EFFORT_RAW" "$RESUME_CONV" "$RESUME_ID" "$PREV_JSON" "$PREV_MODEL_EFFORT" -- "${QUESTIONS[@]}" <<'PY'
import json, os, re, shlex, shutil, subprocess, sys, time

argv = sys.argv[1:]
sep = argv.index("--")
(scripts_dir, script_abs, root, state, agy_home, runs_dir,
 raw_model, ask_effort_raw, resume_conv, resume_from, prev_json, prev_me) = argv[:sep]
questions = argv[sep + 1:]
for q in questions:
    if not str(q).strip():
        sys.stderr.write("问题不能为空\n")
        sys.exit(2)

sys.path.insert(0, scripts_dir)
import boss_info
import session
import settings

raw_eff = (ask_effort_raw or "auto").strip().lower()
effort = "high" if (not raw_eff or raw_eff == "auto") else raw_eff

def resolve_ask_model(model, eff):
    if not model or not eff:
        return model
    suf = settings.infer_agy_effort(model)
    if not suf or suf == eff:
        return model
    base = model[: -(len(suf) + 1)]
    cand_same = f"{base}-{eff}"
    cache_path = os.path.join(agy_home, "ask-models.cache")
    models = None
    try:
        st = os.stat(cache_path)
        if time.time() - st.st_mtime < 3600:
            with open(cache_path, encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, list) and data:
                    models = [str(x) for x in data]
    except (OSError, ValueError):
        models = None
    if models is None:
        try:
            r = subprocess.run(["agy", "models"], capture_output=True, text=True, timeout=25)
            if r.returncode == 0:
                found = []
                for line in (r.stdout or "").splitlines():
                    if "\t" in line:
                        mid = line.split("\t", 1)[0].strip()
                        if mid:
                            found.append(mid)
                    else:
                        parts = line.strip().split(None, 1)
                        if parts and "-" in parts[0] and not parts[0].startswith("Fetching"):
                            found.append(parts[0])
                if found:
                    models = found
                    os.makedirs(agy_home, exist_ok=True)
                    tmp = f"{cache_path}.tmp.{os.getpid()}"
                    with open(tmp, "w", encoding="utf-8") as f:
                        json.dump(models, f)
                    os.replace(tmp, cache_path)
        except Exception:
            models = None
    if models:
        if cand_same in models:
            return cand_same
        if base in models:
            return base
        return model
    if suf in ("low", "medium", "high", "xhigh") and eff in ("low", "medium", "high", "xhigh"):
        return cand_same
    return model

model = resolve_ask_model(raw_model, effort)
who = session.who()
group = who.get("group") or os.environ.get("AGY_GROUP") or "terminal"
by = who.get("sid") or ""
via = who.get("kind") or ""
host = who.get("host") or ""
client = who.get("client") or ("terminal" if group == "terminal" else "")

try:
    cp = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True)
    common = cp.stdout.strip() if cp.returncode == 0 else ""
except Exception:
    common = ""
root_name = os.path.basename(root.rstrip(os.sep)) or root
if common:
    parent_name = os.path.basename(os.path.dirname(common.rstrip(os.sep)))
    proj = parent_name if (not parent_name or parent_name == root_name) else f"{parent_name}/{root_name}"
else:
    proj = root_name

binfo = boss_info.collect_boss(home=agy_home)
if binfo.get("boss_tool") != "terminal":
    boss_info.save_last_boss(binfo, home=agy_home)

def alloc_code(prefix="q"):
    lk = os.path.join(agy_home, "seq.lock")
    i = 0
    while True:
        try:
            os.mkdir(lk)
            break
        except FileExistsError:
            i += 1
            if i > 100:
                shutil.rmtree(lk, ignore_errors=True)
                i = 0
            time.sleep(0.02)
    try:
        seq_p = os.path.join(agy_home, "seq")
        n = 0
        if os.path.isfile(seq_p):
            try:
                with open(seq_p, encoding="utf-8") as f:
                    n = int(f.read().strip() or "0")
            except (OSError, ValueError):
                n = 0
        while True:
            n += 1
            if not os.path.exists(os.path.join(runs_dir, f"{prefix}{n}.rec")):
                break
        with open(seq_p, "w", encoding="utf-8") as f:
            f.write(f"{n}\n")
        code = f"{prefix}{n}"
        open(os.path.join(runs_dir, f"{code}.rec"), "w", encoding="utf-8").close()
        return code
    finally:
        try:
            os.rmdir(lk)
        except OSError:
            pass

ask_dir = os.path.join(state, "ask")
os.makedirs(ask_dir, exist_ok=True)
now = int(time.time())
launched = []
for q_item in questions:
    code = alloc_code("q")
    q_file = os.path.join(ask_dir, f"{code}.q.md")
    md_file = os.path.join(ask_dir, f"{code}.md")
    summary_file = os.path.join(ask_dir, f".{code}.summary")
    with open(q_file, "w", encoding="utf-8") as f:
        f.write(q_item.rstrip("\n") + "\n")
    title = re.sub(r"\s+", " ", q_item).strip()[:40]
    rec_lines = [
        "kind=ask", "role=ask", f"client={client}", f"group={group}", f"by={by}",
        f"via={via}", f"host={host}", f"batch={code}", f"proj={proj}", f"root={root}",
        f"state={state}", f"start={now}", f"model={model}", f"effort={effort}",
        f"title={title}", f"resume={resume_conv}", f"resume_from={resume_from}",
        f"ask_file={md_file}", f"question_file={q_file}",
    ] + [f"{k}={binfo.get(k, '')}" for k in boss_info.LAST_BOSS_FIELDS]
    with open(os.path.join(runs_dir, f"{code}.rec"), "w", encoding="utf-8") as f:
        f.write("\n".join(rec_lines) + "\n")
    vars_file = os.path.join(runs_dir, f"{code}.vars")
    var_map = {
        "ROOT": root, "STATE": state, "AGY_HOME": agy_home, "RUNS": runs_dir,
        "CODE": code, "MODEL": model, "EFFORT": effort, "RESUME_CONV": resume_conv,
        "RESUME_FROM": resume_from, "PREV_JSON": prev_json, "PREV_MODEL_EFFORT": prev_me,
        "Q_FILE": q_file, "SUMMARY_FILE": summary_file,
    }
    with open(vars_file, "w", encoding="utf-8") as f:
        for k, v in var_map.items():
            f.write(f"typeset {k}={shlex.quote(v)}\n")
    subprocess.Popen(
        ["zsh", script_abs, "--worker", vars_file],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    launched.append(f"{code}\t{summary_file}")
print("\n".join(launched))
PY
) || exit $?

CODES=()
SUMMARIES=()
for line in "${(@f)LAUNCH_OUT}"; do
  [[ -n $line ]] || continue
  CODES+=("${line%%$'\t'*}")
  SUMMARIES+=("${line#*$'\t'}")
done

cleanup_parent() {
  local c pid
  for c in "${CODES[@]}"; do
    if ! grep -q '^end=' "$RUNS/$c.rec" 2>/dev/null; then
      pid=$(sed -n 's/^pid=//p' "$RUNS/$c.rec" | tail -1)
      if [[ -n $pid ]]; then
        kill -TERM -- "-$pid" 2>/dev/null || kill -TERM "$pid" 2>/dev/null || true
      fi
    fi
  done
  exit 130
}
trap cleanup_parent INT TERM

# 等待所有查询结束（并发启动后统一等待）
while true; do
  pending=0
  for c in "${CODES[@]}"; do
    if grep -q '^end=' "$RUNS/$c.rec" 2>/dev/null; then
      continue
    fi
    pid=$(sed -n 's/^pid=//p' "$RUNS/$c.rec" | tail -1)
    if [[ -n $pid ]] && ! kill -0 "$pid" 2>/dev/null; then
      sleep 0.05
      if ! grep -q '^end=' "$RUNS/$c.rec" 2>/dev/null; then
        print -r -- "end=$(date +%s)" >> "$RUNS/$c.rec"
        print -r -- "rc=1" >> "$RUNS/$c.rec"
      fi
      continue
    fi
    pending=1
  done
  (( pending == 0 )) && break
  sleep 0.08
done

# 按提问顺序输出
integer overall_rc=0 idx=1
for (( idx=1; idx <= ${#CODES[@]}; idx++ )); do
  c=${CODES[$idx]}
  sf=${SUMMARIES[$idx]}
  (( idx > 1 )) && print -r -- ""
  if [[ -s $sf ]]; then
    cat "$sf"
    rm -f "$sf"
  else
    print -r -- "查询 ${c} 失败：没拿到结果。"
  fi
  crc=$(sed -n 's/^rc=//p' "$RUNS/$c.rec" | tail -1)
  [[ -z $crc ]] && crc=1
  if (( crc != 0 && overall_rc == 0 )); then
    overall_rc=$crc
  fi
done
exit "$overall_rc"
}
