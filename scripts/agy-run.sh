#!/bin/zsh
# 派一批或多批活给 agy：登记编号和分组、同一目录排队、实时记下在干啥、按次记账（续接时只记增量）；
# 支持连续派批（a b c）、接着上一批的会话跑、回答 agy 的提问、中途插话、上下文封顶。
# 默认干完后在同一脱离进程里自动跑 review.sh。结论为返工时全程自动，见 rework.py：续接同一会话照审核意见改 AGY_FIX_ROUNDS 轮（默认 1），
# 还没好的少而不严重就带进下一批开头先补，多的、严重的单独排一批 <批次>-rest 清理，都接着往下跑；清理过还不行才交给老板收口。
# AGY_FIX_TOTAL 设得比它大时，中间再换一次方案。
# 干活的觉得一批太大，会切成 <批次>-cut2、-cut3…，自动排在这一批后面。
# 有总清单（goal.md）的，清单做完后自动收尾，见 goal.py：<批次>-final-tidy 收遗留和看得见的小毛病，<批次>-final-check 把成品从头用一遍。
# 干活的提问先让它按自己的建议定；必须用户点头的不做、不绕过，记下来接着跑后面不受影响的批，最后一起列给老板。
# 用法：
#   agy-run.sh <批次> [批次2 …] [--resume <批次|会话ID>] [--no-review] [--more-fix]
#   （--more-fix：用户专门要求接着改同一批时才加，返工轮数重新数）
#   agy-run.sh <批次> --answer [--no-review]
#   agy-run.sh --accept                        老板自己打完勾的，做总验收
#   agy-run.sh path                            打印状态目录
# 整个脚本包在一对大括号里：zsh 先读完再执行，运行中改这个文件不会影响正在跑的那次。
{
set -u
SKILL=${0:A:h:h}
source "$SKILL/scripts/lib.zsh"
# 定这一批用什么模型和强度（见 tier.py），设好 MODEL、EFFORT、TIER，为省额度换了模型的原因放 SAVED。$2 是返工的走法，首批不传
pick_model() {
  local out parent=()
  [[ ${AGY_ROLE:-lead} == worker && -n ${AGY_PARENT:-} ]] && parent=(--parent "$RUNS/$AGY_PARENT.rec")
  out=$(use_own_login; AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/tier.py" pick "$STATE" "$1" --root "$ROOT" --step "${2:-}" "${parent[@]}") || return 1
  local lines=("${(@f)out}")
  MODEL=${lines[1]:-} EFFORT=${lines[2]:-} TIER=${lines[3]:-} SAVED=${lines[4]:-}
}
if [[ -n ${AGY_INNER:-} ]]; then
  # 脱离出去单独运行的后一半（见下面「负责人」）：变量由前一半准备好
  adopt "$AGY_INNER"; rm -f "$AGY_INNER"; unset AGY_INNER
  rec pid $$
else
resolve_state
NO_REVIEW=0
HAS_RESUME=0
RESUME_ARG=""
HAS_ANSWER=0
MORE_FIX=0
ACCEPT=0
BATCHES=()
while (( $# > 0 )); do
  case $1 in
    --no-review) NO_REVIEW=1; shift ;;
    --more-fix) MORE_FIX=1; shift ;;
    --resume)
      [[ $# -ge 2 ]] || { print -r -- "--resume 后面要给批次名或会话 ID"; exit 2; }
      HAS_RESUME=1; RESUME_ARG=$2; shift 2 ;;
    --answer) HAS_ANSWER=1; shift ;;
    --accept) ACCEPT=1; shift ;;
    --) shift; BATCHES+=("$@"); break ;;
    --*) print -r -- "不认识的参数：$1"; exit 2 ;;
    *) BATCHES+=("$1"); shift ;;
  esac
done
[[ ${BATCHES[1]:-} == path && ${#BATCHES[@]} == 1 ]] && { print -r -- "$STATE"; exit 0; }
# agy 里面不能直接再开 agy（同一目录会互相等死）；要并行用 agy-fork
[[ -n ${AGY_CODE:-} ]] && { print "agy 运行中不能再调 agy-run.sh；要并行请用 agy-fork"; exit 2; }
# 老板自己打完勾的，用它做总验收：说明由脚本照总清单写好
if (( ACCEPT && ! ${#BATCHES[@]} )); then
  _m=$(python3 -I "$SKILL/scripts/goal.py" wrap "$STATE")
  [[ -n $_m ]] || { print -r -- "没有总清单（$STATE/goal.md），做不了总验收"; exit 2; }
  BATCHES=("${_m%%$'\n'*}")
fi
(( ${#BATCHES[@]} >= 1 )) || { print -r -- "用法：agy-run.sh <批次> [批次2 …] [--resume <批次|会话ID> | --answer] [--no-review] [--more-fix] | --accept"; exit 2; }

conv_of() {
  python3 -I -c 'import json,sys; print(json.load(open(sys.argv[1], encoding="utf-8")).get("conversation_id", ""))' "$1" 2>/dev/null
}

# 开跑前一次性检查所有参数和批次：有一个不对就一个都不开，一次说全
CHECK_ERRS=()
if (( HAS_ANSWER && HAS_RESUME )); then
  CHECK_ERRS+=("--answer 不能和 --resume 同时使用")
fi
if (( HAS_ANSWER && ${#BATCHES[@]} > 1 )); then
  CHECK_ERRS+=("--answer 只能配单批使用（当前传了 ${#BATCHES[@]} 批：${(j:, :)BATCHES}）")
fi

typeset -A SEEN_BATCH=()
for _b in "${BATCHES[@]}"; do
  if [[ -n ${SEEN_BATCH[$_b]:-} ]]; then
    CHECK_ERRS+=("批次名重复：$_b")
  else
    SEEN_BATCH[$_b]=1
  fi
  _bf="$STATE/$_b.md"
  [[ -s $_bf ]] || CHECK_ERRS+=("缺少批次说明：$_bf")
  if (( HAS_ANSWER && ${#BATCHES[@]} == 1 )); then
    _af="$STATE/$_b.answer.md"
    [[ -s $_af ]] || CHECK_ERRS+=("缺少回答：$_af")
    _ac=$(conv_of "$STATE/$_b.json")
    [[ -n $_ac ]] || CHECK_ERRS+=("找不到这一批的会话：$STATE/$_b.json")
  else
    if [[ -e $STATE/$_b.json ]]; then
      CHECK_ERRS+=("批次名 $_b 已经用过。新任务请换个名字；同一任务接着做请加 --resume $_b")
    fi
  fi
done

RESUME="" ANSWER=""
if (( HAS_RESUME )); then
  if [[ -f $STATE/$RESUME_ARG.json ]]; then
    RESUME=$(conv_of "$STATE/$RESUME_ARG.json")
  else
    RESUME=$RESUME_ARG
  fi
  [[ -n $RESUME ]] || CHECK_ERRS+=("找不到要续接的会话：$RESUME_ARG")
elif (( HAS_ANSWER && ${#BATCHES[@]} == 1 )); then
  ANSWER="$STATE/${BATCHES[1]}.answer.md"
  RESUME=$(conv_of "$STATE/${BATCHES[1]}.json")
fi

if (( ${#CHECK_ERRS[@]} > 0 )); then
  for _e in "${CHECK_ERRS[@]}"; do
    print -r -- "$_e"
  done
  exit 2
fi

B=${BATCHES[1]}
REMAIN_INIT=("${BATCHES[@]:1}")
BRIEF=$STATE/$B.md

MODEL="" EFFORT="" TIER="" SAVED=""
pick_model "$B" || { print -r -- "解析干活角色设置失败"; exit 2 }
_m=$(AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/tier.py" check "$STATE" "${BATCHES[@]}")
[[ -n $_m ]] && { print -r -- "$_m"; exit 2 }
# 模型或强度一变，旧会话的缓存全部作废，等于把整个上下文重付一遍，比新开会话贵。
# 接着做同一批、回答提问、点名某个会话的，照会话原来的模型做；派新的一批就新开会话。
if [[ -n $RESUME && -s $STATE/.conv-$RESUME ]]; then
  _m=$(<"$STATE/.conv-$RESUME")
  if [[ $_m != "$MODEL $EFFORT" ]]; then
    if (( HAS_ANSWER )) || [[ $RESUME_ARG == $RESUME || $B == $RESUME_ARG-* ]]; then
      MODEL=${_m%% *} EFFORT=${_m#* } SAVED=""
    else
      print -r -- "这一批用 $MODEL，和 $RESUME_ARG 的会话（$_m）不一样，新开会话做"
      RESUME=""
    fi
  fi
fi

reviewer_json=$(python3 -I "$SKILL/scripts/settings.py" role reviewer --json --state "$STATE" --root "$ROOT") || {
  print -r -- "解析审核角色设置失败"; exit 2
}
REVIEWER_TOOL=$(python3 -I -c 'import json, sys; print((json.loads(sys.argv[1]).get("tool") or "").lower())' "$reviewer_json")

FIX_ROUNDS=${AGY_FIX_ROUNDS:-1}
FIX_TOTAL=${AGY_FIX_TOTAL:-$FIX_ROUNDS}  # 设得比 FIX_ROUNDS 大，返工没好时会再换一次方案
[[ $FIX_TOTAL == <1-> ]] || FIX_TOTAL=4
BOSS_CONTEXT=${AGY_BOSS_CONTEXT:-150000}
WORKER_CONTEXT=${AGY_WORKER_CONTEXT:-200000}
WORKER_BUDGET=${AGY_WORKER_BUDGET:-3000000}
SELF_CHECK=${AGY_SELF_CHECK:-on}
TIMEOUT=${AGY_TIMEOUT:-0s}
RULES=$STATE/rules.md
[[ -s $RULES ]] || RULES=$SKILL/references/agy-rules.md
ADD=()
if (( ${+AGY_ADD_DIRS} )); then
  for d in ${AGY_ADD_DIRS[@]}; do [[ -d $d ]] && ADD+=(--add-dir "$d"); done
fi
ROLE=${AGY_ROLE:-lead}
if (( ${#BATCHES[@]} > 1 )) && [[ $ROLE == worker ]]; then
  print -r -- "分身不支持一次派多批"
  exit 2
fi
# 返工到上限的批次不再派，打印怎么收口。分身和回答提问不看。
if [[ $ROLE != worker ]] && (( ! HAS_ANSWER )); then
  _act=check
  (( MORE_FIX )) && _act=more
  _m=$(python3 -I "$SKILL/scripts/rework.py" $_act "$STATE" "$FIX_TOTAL" "${BATCHES[@]}")
  if [[ -n $_m ]]; then
    print -r -- "$_m"
    exit 2
  fi
fi
# 要送审的批，说明里得有用例和真实环境验收：审核和脚本都照着它查。缺的一次说全，一个都不派
if [[ $ROLE != worker && $NO_REVIEW != 1 && $REVIEWER_TOOL != boss ]] && (( ! HAS_ANSWER )); then
  _m=$(python3 -I "$SKILL/scripts/selfcheck.py" brief "$STATE" "${BATCHES[@]}")
  if [[ -n $_m ]]; then
    print -r -- "$_m"
    print -r -- "补上再派，写法见 $SKILL/references/batch-template.md；确实用不着的写「不需要：<原因>」"
    exit 2
  fi
fi
WNOTE=""
if [[ $ROLE == worker ]]; then
  WNOTE="你是分身：负责人 ${AGY_PARENT:-?} 拆出来的一块。工作目录 $ROOT，分支 $(git -C "$ROOT" branch --show-current)。按长期规则「分身」一节做。"$'\n\n'
fi
RULES_SUM=$(shasum < "$RULES" | cut -c1-16)

read_title() {
  python3 -I - "$1" <<'PY'
import re, sys
try:
    with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
        for line in f:
            m = re.match(r"^\s*#+\s*(.+?)\s*$", line)
            if m:
                t = re.sub(r"^本批任务[：:]\s*", "", m.group(1)).strip()
                if t:
                    print(t)
                    break
except OSError:
    pass
PY
}

TITLE=$(read_title "$BRIEF")
BASE_REV=$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || true)
IS_MULTI=0
(( ${#BATCHES[@]} > 1 )) && IS_MULTI=1

# 登记：编号、分组（主会话，见 session.py）、发起的会话、项目、进程。分身的编号由 agy-fork 预先分好。
who_am_i
if [[ -n ${AGY_NEW_CODE:-} ]]; then CODE=$AGY_NEW_CODE; else CODE=$(new_code a); fi
unset AGY_NEW_CODE
PROJ=${$(git -C "$ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null):h:t}
if [[ -z $PROJ ]]; then PROJ=${ROOT:t}; elif [[ $PROJ != ${ROOT:t} ]]; then PROJ=$PROJ/${ROOT:t}; fi
for kv in kind=agy "role=$ROLE" "client=$CLIENT" "group=$GROUP" "by=$BY" "via=$VIA" "host=$HOST" "parent=${AGY_PARENT:-}" \
  "from=$(python3 -I "$SKILL/scripts/rework.py" from "$STATE" "$B" 2>/dev/null)" \
  "batch=$B" "proj=$PROJ" "root=$ROOT" "state=$STATE" "start=$(date +%s)" "model=$MODEL" "effort=$EFFORT" "tier=$TIER" "saved=$SAVED" "resume=$RESUME" \
  "title=$TITLE" "base=$BASE_REV"; do
  print -r -- "$kv" >> "$RUNS/$CODE.rec"
done
if (( ${#REMAIN_INIT[@]} > 0 )); then
  print -r -- "queue=${(j:,:)REMAIN_INIT}" >> "$RUNS/$CODE.rec"
fi
if [[ -f $SKILL/scripts/boss_info.py ]]; then
  python3 -I "$SKILL/scripts/boss_info.py" record "$RUNS/$CODE.rec" 2>/dev/null || true
fi
print -r -- "agy 编号 $CODE（组 $GLABEL$VW）"
# 负责人：后一半交给脱离出去的进程跑，这个脚本转去等它（见 lib.zsh 的 hand_off）。
# 分身由 agy-fork 开，本来就单独运行，直接往下跑。
if [[ $ROLE == worker ]]; then
  rec pid $$
else
  hand_off "${0:A}" ROOT STATE B BATCHES IS_MULTI RESUME ANSWER MODEL EFFORT TIER SAVED TIMEOUT RULES RULES_SUM ROLE WNOTE ADD \
    CODE GROUP NO_REVIEW REVIEWER_TOOL FIX_ROUNDS FIX_TOTAL BOSS_CONTEXT WORKER_CONTEXT WORKER_BUDGET SELF_CHECK TITLE BASE_REV CLIENT BY VIA HOST PROJ
fi
fi
keep_awake "$$"

build_batch_prompt() {
  local batch_name=$1 brief_file=$2 use_resume=$3 use_answer=$4
  local paths="这一批的提问写到 @ASK_FILE@，插话看 @INBOX_FILE@，拆分身时说明写到 @FORK_BRIEF@，切到后面几批的说明写到 @CUT_BRIEF@（以这里为准）。"
  local refresh=""
  if [[ -n $use_resume && $(cat "$STATE/.rules-$use_resume" 2>/dev/null) != "$RULES_SUM" ]]; then
    refresh="长期规则更新了，从这一批起以下面这份为准："$'\n\n'"$(<"$RULES")"$'\n\n---\n\n'
  fi
  local p=""
  if [[ -n $use_answer ]]; then
    p="${refresh}这是对你提问的回答："$'\n\n'"$(<"$use_answer")"$'\n\n'"照回答把这一批剩下的做完，汇报格式不变。$paths"
  elif [[ -n $refresh ]]; then
    p="$refresh${paths}下面是新的一批。"$'\n\n'"$(<"$brief_file")"
  elif [[ -n $use_resume ]]; then
    p="继续遵守本会话开头的长期规则。${paths}下面是新的一批。"$'\n\n'"$(<"$brief_file")"
  else
    p="$(<"$RULES")"$'\n\n---\n\n'"$WNOTE$(<"$brief_file")"
  fi
  local said=""
  [[ $ROLE == worker ]] || said=$(python3 -I "$SKILL/scripts/goal.py" said "$STATE" "$batch_name")
  [[ -n $said ]] && p+=$'\n\n'"## 用户原话（这一批要做到的，和上面说法对不上的以它为准）"$'\n'"$said"
  local book=""
  [[ $ROLE == worker || $batch_name == *-fix<->* ]] || book=$(AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/lessons.py" show "$ROOT")
  [[ -n $book ]] && p+=$'\n\n'"## 错题本（这个项目以前被审核退回过的，开工前看一遍，交活前逐条对一遍）"$'\n'"$book"
  local askf="$STATE/$batch_name.ask.md"
  local inbox="$STATE/$batch_name.inbox.md"
  local fb="$STATE/$batch_name-<名>.md"
  p=${p//@ASK_FILE@/$askf}
  p=${p//@INBOX_FILE@/$inbox}
  p=${p//@FORK_BRIEF@/$fb}
  p=${p//@CUT_BRIEF@/$STATE/$batch_name-cut2.md}
  print -rn -- "$p"
}

read_batch_title() {
  python3 -I - "$1" <<'PY'
import re, sys
try:
    with open(sys.argv[1], encoding="utf-8", errors="replace") as f:
        for line in f:
            m = re.match(r"^\s*#+\s*(.+?)\s*$", line)
            if m:
                t = re.sub(r"^本批任务[：:]\s*", "", m.group(1)).strip()
                if t:
                    print(t)
                    break
except OSError:
    pass
PY
}

ORIG_CODE=$CODE
ORIG_B=$B
CUR_CODE=$CODE
CUR_B=$B
OUT_FILE=$(sed -n 's/^out=//p' "$RUNS/$ORIG_CODE.rec" | tail -1)
[[ -n $OUT_FILE ]] || OUT_FILE="$RUNS/$ORIG_CODE.out"
FIRST_CODE=$ORIG_CODE
MY_CODES=("$CODE")  # 这次运行先后用过的编号，停掉其中任何一个都算停掉整条链
MULTI_FILE="$STATE/.multi-$FIRST_CODE.jsonl"
(( IS_MULTI )) && : > "$MULTI_FILE"

HELD=""
QPID=""
PREV=""
finish() {
  local code=$?  # 按真正的退出码记：变量 rc 可能还是上一步的 0，照它写会把被打断记成正常结束
  [[ -n $QPID ]] && kill -TERM "$QPID" 2>/dev/null
  [[ -n $HELD ]] && drop_lock "$HELD"
  [[ -n $PREV ]] && rm -f "$PREV"
  [[ -n ${MULTI_FILE:-} ]] && rm -f "$MULTI_FILE"
  if [[ -n ${CUR_CODE:-} && -f $RUNS/$CUR_CODE.rec ]]; then
    grep -q '^end=' "$RUNS/$CUR_CODE.rec" 2>/dev/null || {
      print -r -- "end=$(date +%s)" >> "$RUNS/$CUR_CODE.rec"
      print -r -- "rc=$code" >> "$RUNS/$CUR_CODE.rec"
    }
  fi
}
trap finish EXIT

# 收到停止信号时先分清是谁要停。agyctl stop 会先写 stopped= 再发信号，照停；没写的是被连带停掉的
# （Claude Code 重启、更新时会把后台进程一起停掉），不退出，由下面各处在原地重来，编号、会话和排着的批次都不变。
# 10 秒内的算同一次；过后两分钟内又收到，说明确实有人要它停，照停。
KNOCKED=0
integer HIT_AT=0
RESUME_WAIT=${AGY_RESUME_WAIT:-5}
on_stop() {
  integer now=$(date +%s)
  [[ -n $QPID ]] && { kill -TERM "$QPID" 2>/dev/null; wait "$QPID" 2>/dev/null; }
  grep -qs '^stopped=' "$RUNS/"${^MY_CODES}.rec && exit 130
  KNOCKED=1
  (( now - HIT_AT <= 10 )) && return 0
  (( now - HIT_AT < 120 )) && exit 130
  HIT_AT=$now
  print -r -- "interrupted=$now" >> "$RUNS/$CUR_CODE.rec"
  print -r -- "$CUR_CODE 被外面停了一下（多半是 Claude Code 重启或更新），马上在原会话接着跑"
  keep_awake "$$"
}
trap on_stop INT TERM HUP

write_prev_snapshot() {
  local prev_file=$1 conv_id=$2
  print '{}' > "$prev_file"
  [[ -n $conv_id ]] || return 0
  python3 -I - "$STATE" "$conv_id" > "$prev_file" <<'PY'
import glob, json, os, sys
state, conv = sys.argv[1], sys.argv[2]
best = {}
for f in glob.glob(os.path.join(state, "*.json")):
    try:
        d = json.load(open(f, encoding="utf-8"))
    except Exception:
        continue
    if d.get("conversation_id") == conv:
        if ((d.get("usage") or {}).get("total_tokens") or 0) >= ((best.get("usage") or {}).get("total_tokens") or 0):
            best = d
print(json.dumps(best))
PY
}

warn=${SAVED:-}

# 限流退避期先等（在拿目录锁之前，避免占着目录挡住别人）
while true; do
  KNOCKED=0
  AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/gate.py" quota-wait $$ "$RUNS/$CODE.rec" &
  QPID=$!
  wait "$QPID"
  qrc=$?
  QPID=""
  (( KNOCKED )) || break
done
(( qrc >= 128 )) && exit $qrc

# 同一个目录同一时间只跑一个 agy；别的目录、别的会话不用等
HELD=$(root_lock_dir "$ROOT")
take_lock "$HELD" "$CODE（$B）"

# 干活的把放不下的切成了 <批次>-cut2、-cut3…：排到这一批后面接着跑，单批也就成了多批
take_cuts() {
  [[ $ROLE != worker ]] || return 0
  local name
  local -a new=()
  for name in ${(f)"$(python3 -I "$SKILL/scripts/rework.py" cuts "$STATE" "$ORIG_B")"}; do
    (( ${BATCHES[(Ie)$name]} )) || new+=("$name")
  done
  (( ${#new} )) || return 0
  print -r -- "cut=${(j:,:)new}" >> "$RUNS/$CUR_CODE.rec"
  queue_next "${new[@]}"
}

# 把几批插到当前这批后面接着跑；单批也就成了多批
queue_next() {
  BATCHES=("${(@)BATCHES[1,bi]}" "$@" "${(@)BATCHES[bi+1,-1]}")
  (( IS_MULTI )) || { IS_MULTI=1; : > "$MULTI_FILE"; }
  queue_changed
}
queue_changed() {
  BATCH_COUNT=${#BATCHES[@]}
  REMAIN_BATCHES=("${BATCHES[@]:$bi}")
  print -r -- "queue=${(j:,:)REMAIN_BATCHES}" >> "$RUNS/$CUR_CODE.rec"
}

# 还在等用户点头的：记下是哪一批、问题在哪；要等答案才能做的后面几批先拿下来，别的照跑
note_ask() {
  local askf="$STATE/$CUR_B.ask.md" name
  local -a stay=() blocked=()
  [[ -s $askf ]] || return 0
  (( ${ASKS[(Ie)$CUR_B]} )) || ASKS+=("$CUR_B")
  blocked=(${(f)"$(python3 -I "$SKILL/scripts/rework.py" blocked "$askf")"})
  for name in "${REMAIN_BATCHES[@]}"; do
    if (( ${blocked[(Ie)$name]} )); then BLOCKED+=("$name"); else stay+=("$name"); fi
  done
  (( ${#stay} == ${#REMAIN_BATCHES} )) && return 0
  BATCHES=("${(@)BATCHES[1,bi]}" "${stay[@]}")
  queue_changed
}

# 干活的提了问：没人在等着回答，除了必须用户点头的，都让它按自己的建议定
own_call() {
  local askf=$1 old=$2 name
  print -r -- "没有人在等着回答。你刚才的提问（已存到 $old）这样处理："
  print -r -- "- 除了下面这几类，都按你自己的建议定，现在接着做完。定了什么、为什么，写进汇报第 6 项，每条用「自己定的：」开头。"
  print -r -- "- 必须用户本人点头的只有这几类：删除用户的数据；改门禁、CI 或上限；放宽白名单；长期规则「不许做」里的其他事；本批说明写明要用户定的。这几类不要做，也不要换个办法绕过去。重新写到 $askf：背景、可选做法、你的建议，一次写全；不受影响的部分照样做完、提交。"
  if (( ${#REMAIN_BATCHES[@]} )); then
    print -r -- "- 后面还排着这几批，会接着跑："
    for name in "${REMAIN_BATCHES[@]}"; do print -r -- "  - $name（$STATE/$name.md）"; done
    print -r -- "  其中要等这个答案才能做的，在 $askf 最后单独写一行「挡住：<批次>、<批次>」；都不影响就不写。"
  fi
  print -r -- "最后按规定格式重写完整汇报：它会替换上一份，前面做过的也要写全。"
}

run_agy_once() {
  local run_code=$1 run_batch=$2 run_prompt=$3 run_prev=$4 run_resume=$5
  shift 5
  local extra_args=("$@")
  local run_log="$STATE/$run_batch.log"
  local max_net_retries=${AGY_NET_MAX_RETRIES:-3}
  local net_retries=0
  local told=""  # 提问时回给它的话；不为空表示已经回过一次
  local first_json="" ck=""  # 自查前的结果、给它的自查说明；first_json 不为空表示已经在自查
  net_exhausted=0
  net_reason=""
  quota_hhmm=""
  print -r -- "start $(date '+%F %T') code=$run_code model=$MODEL effort=$EFFORT worker_context=${WORKER_CONTEXT:-0} timeout=$TIMEOUT resume=${run_resume:-无}" > "$run_log"
  cd "$ROOT" || return 1
  block_push
  export AGY_CODE=$run_code AGY_GROUP=$GROUP AGY_ROLE=$ROLE AGY_STATE_DIR=$STATE AGY_BATCH=$run_batch AGY_ROOT=$ROOT
  export PATH=$SKILL/scripts/bin:$PATH
  print -r -- "run=$(date +%s)" >> "$RUNS/$run_code.rec"
  [[ ${WORKER_BUDGET:-0} == <1-> ]] && print -r -- "budget=$WORKER_BUDGET" >> "$RUNS/$run_code.rec"

  local cur_prompt="$run_prompt"
  local cur_extra=("${extra_args[@]}")
  while true; do
    local agy_args=(-p "$cur_prompt")
    [[ -n $MODEL ]] && agy_args+=(--model "$MODEL")
    [[ -n $EFFORT ]] && agy_args+=(--effort "$EFFORT")
    KNOCKED=0
    agy_args+=(--mode auto --dangerously-skip-permissions --print-timeout "$TIMEOUT" --output-format stream-json)
    agy_args+=("${cur_extra[@]}" "${ADD[@]}")
    use_own_login
    if [[ ${WORKER_CONTEXT:-0} =~ ^[0-9]+$ ]] && (( WORKER_CONTEXT > 0 )); then
      python3 -I "$SKILL/scripts/watch.py" --exec-guard \
        --json "$STATE/$run_batch.json" --runs "$RUNS" --code "$run_code" --log "$run_log" -- \
        env AGY_CLI_AUTO_COMPACT_OVERRIDE="$WORKER_CONTEXT" agy "${agy_args[@]}"
    else
      python3 -I "$SKILL/scripts/watch.py" --exec-guard \
        --json "$STATE/$run_batch.json" --runs "$RUNS" --code "$run_code" --log "$run_log" -- \
        env -u AGY_CLI_AUTO_COMPACT_OVERRIDE agy "${agy_args[@]}"
    fi
    rc=$?
    if (( rc == 0 )); then
      AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/gate.py" quota-clear >/dev/null 2>&1 || true
      if [[ $ROLE != worker && -z $told && -s $STATE/$run_batch.ask.md ]]; then
        local rc_conv=$(sed -n 's/^conv=//p' "$RUNS/$run_code.rec" | tail -1)
        if [[ -n $rc_conv && $rc_conv != "?" ]]; then
          local old_ask="$STATE/$run_batch.ask.$(date '+%m%d-%H%M%S').md"
          mv "$STATE/$run_batch.ask.md" "$old_ask"
          told=$(own_call "$STATE/$run_batch.ask.md" "$old_ask")
          print -r -- "own_call=1" >> "$RUNS/$run_code.rec"
          print -r -- "--- own call ---" >> "$run_log"
          cur_prompt=$told
          cur_extra=(--conversation "$rc_conv")
          net_retries=0
          continue
        fi
      fi
      # 交活前自查一次：同一个会话接着查，还算在这一批里。返工批已经有具体意见，不再自查。
      # 自查关着时，也要看汇报里的证据全不全，缺了先补上再送审
      if [[ -n ${SELF_CHECK_NOW:-} && -z $first_json ]]; then
        ck=$(python3 -I "$SKILL/scripts/selfcheck.py" prompt "$STATE" "$run_batch" "$run_code" "$RUNS" "$ROOT" "$BASE_REV" "$SELF_CHECK_NOW" 2>/dev/null || true)
        if [[ -n $ck ]] && cp -f "$STATE/$run_batch.json" "$STATE/.first-$run_batch.json" 2>/dev/null; then
          first_json="$STATE/.first-$run_batch.json"
          print -r -- "selfcheck=1" >> "$RUNS/$run_code.rec"
          (( ${WORKER_BUDGET:-0} > SELF_CHECK_BUDGET )) && print -r -- "budget=$SELF_CHECK_BUDGET" >> "$RUNS/$run_code.rec"
          print -r -- "--- self check ---" >> "$run_log"
          cur_prompt=$ck
          cur_extra=(--conversation "$(sed -n 's/^conv=//p' "$RUNS/$run_code.rec" | tail -1)")
          net_retries=0
          continue
        fi
      fi
      break
    fi
    local is_net=0 nline="" why=""
    if (( KNOCKED )); then
      why="刚才被打断"
      print -r -- "--- interrupted, resume ---" >> "$run_log"
      sleep "$RESUME_WAIT"  # 等外面停完，免得刚接上又被停
    elif (( rc == 124 )); then
      is_net=1
      local stall_lbl
      stall_lbl=$(python3 -I "$SKILL/scripts/watch.py" --stall-label 2>/dev/null || print -r -- "6 分钟")
      nline="NET"$'\t'"模型等待超过 ${stall_lbl}无动静"
    else
      nline=$(AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/gate.py" net-note "$run_log" --rec "$RUNS/$run_code.rec" 2>/dev/null || true)
      [[ $nline == NET$'\t'* ]] && is_net=1
    fi
    if (( is_net )); then
      if (( net_retries >= max_net_retries )); then
        net_exhausted=1
        net_reason="断网中断（已自动接 ${net_retries} 次仍失败）"
        print -r -- "net_exhausted=1" >> "$RUNS/$run_code.rec"
        break
      fi
      net_retries=$((net_retries + 1))
      print -r -- "net_retries=$net_retries" >> "$RUNS/$run_code.rec"
      print -r -- "net retry $net_retries ($nline)" >> "$run_log"
      local nw_rc=0
      while true; do
        KNOCKED=0
        AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/gate.py" net-wait $$ "$RUNS/$run_code.rec" >> "$run_log" 2>&1
        nw_rc=$?
        (( KNOCKED )) || break
      done
      if (( nw_rc >= 128 )); then
        rc=$nw_rc
        break
      fi
      if (( nw_rc != 0 )); then
        net_exhausted=1
        net_reason="断网等待超时（15 分钟内未恢复，已自动接 $((net_retries - 1)) 次）"
        print -r -- "net_exhausted=1" >> "$RUNS/$run_code.rec"
        break
      fi
      print -r -- "--- net retry $net_retries ---" >> "$run_log"
      [[ $nline == *$'\t'not_started ]] && continue  # agy 没跑起来，这次的说明还没送到，原样再来
      why="刚才断网中断"
    fi
    if [[ -n $why ]]; then
      local rconv
      rconv=$(python3 -I - "$STATE/$run_batch.json" "$RUNS/$run_code.rec" "$run_resume" <<'PY'
import json, os, sys
jp, rp, fallback = sys.argv[1:4]
conv = ""
if os.path.exists(jp):
    try:
        conv = str(json.load(open(jp, encoding="utf-8")).get("conversation_id") or "").strip()
    except Exception:
        conv = ""
if not conv and os.path.exists(rp):
    for ln in open(rp, encoding="utf-8", errors="replace"):
        if ln.startswith("conv="):
            v = ln.split("=", 1)[1].strip()
            if v and v != "?":
                conv = v
print(conv or fallback or "")
PY
)
      if [[ -n $rconv && $rconv != "?" ]]; then
        cur_extra=(--conversation "$rconv")
        cur_prompt="$why，先看 git status 和待办，接着做。"
        [[ -n $told ]] && cur_prompt+=$'\n\n'"$told"
        [[ -n $first_json ]] && cur_prompt="$why，接着自查。"$'\n\n'"$ck"  # 断在说明送到之前，会话里就没有它
      else
        cur_prompt="$why，先看 git status 和待办，接着做。"$'\n\n'"$run_prompt"
      fi
      continue
    fi
    local qline
    qline=$(AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/gate.py" quota-note "$run_log" --rec "$RUNS/$run_code.rec" --model "$MODEL" 2>/dev/null || true)
    if [[ $qline == QUOTA$'\t'* ]]; then
      local qrest=${qline#QUOTA$'\t'}
      quota_hhmm=${qrest%%$'\t'*}
    fi
    break
  done
  if [[ -n $first_json ]]; then
    # 自查没跑成（限流、断网、出错）不连累已经做完的活；被人停掉的照样停
    if (( rc < 128 )); then
      print -r -- "selfcheck_tokens=$(python3 -I "$SKILL/scripts/selfcheck.py" merge "$first_json" "$STATE/$run_batch.json" "$rc" 2>/dev/null)" >> "$RUNS/$run_code.rec"
      (( rc != 0 )) && print -r -- "selfcheck=failed" >> "$RUNS/$run_code.rec"
      rc=0
      net_exhausted=0
      quota_hhmm=""
    fi
    rm -f "$first_json"
  fi
  print -r -- "end $(date '+%F %T') exit=$rc" >> "$run_log"

  local summary
  summary=$(python3 -I - "$STATE/$run_batch.json" "$STATE/$run_batch.out.md" "$run_prev" <<'PY'
import json, sys
src, out, prev = sys.argv[1], sys.argv[2], sys.argv[3]
try:
    d = json.load(open(src, encoding="utf-8"))
except Exception:
    print("?\t?\t没拿到结果，看日志")
    sys.exit(0)
resp = d.get("response") or ""
last = (d.get("last_response") or "").strip()
with open(out, "w", encoding="utf-8") as f:
    f.write(last if len(last) >= 80 else resp)
u = d.get("usage") or {}
try:
    p = json.load(open(prev, encoding="utf-8"))
except Exception:
    p = {}
pu = (p.get("usage") or {}) if p.get("conversation_id") == d.get("conversation_id") else {}
def g(k):
    v = u.get(k)
    if not isinstance(v, (int, float)):
        return "?"
    n = v - (pu.get(k) or 0)
    return n if n >= 0 else "?"
print("{}\t{}\t状态 {}，输入 {}，输出 {}，思考 {}，缓存读 {}".format(
    d.get("conversation_id", "?"), g("total_tokens"), d.get("status", "?"),
    g("input_tokens"), g("output_tokens"), g("thinking_tokens"), g("cache_read_tokens")))
PY
)
  conv=${summary%%$'\t'*}
  local rest=${summary#*$'\t'}
  total=${rest%%$'\t'*}
  detail=${rest#*$'\t'}
  [[ -z $run_resume && $conv != "?" ]] && print -r -- "$MODEL $EFFORT" > "$STATE/.conv-$conv"
  [[ $conv != "?" ]] && print -r -- "$RULES_SUM" > "$STATE/.rules-$conv"

  local subs
  subs=$(sed -n 's/^subagents=//p' "$RUNS/$run_code.rec" | tail -1)
  note=$warn
  [[ -n $subs ]] && note="${note:+$note；}用了 $subs 次自带子代理（规则不允许）"
  grep -q '^over_budget=' "$RUNS/$run_code.rec" && note="${note:+$note；}用量过了上限 $(sed -n 's/^budget=//p' "$RUNS/$run_code.rec" | tail -1)，已叫它收尾"
  grep -q '^nudged=' "$RUNS/$run_code.rec" && note="${note:+$note；}光读不动手，提醒过 $(grep -c '^nudged=' "$RUNS/$run_code.rec") 次"
  asked=0
  [[ -s $STATE/$run_batch.ask.md ]] && asked=1
  {
    print -r -- "end=$(date +%s)"
    print -r -- "rc=$rc"
    print -r -- "tokens=$total"
    [[ $conv != "?" ]] && print -r -- "conv=$conv"
    (( asked )) && print -r -- "ask=1"
  } >> "$RUNS/$run_code.rec"
  local lnote="$run_code $conv${run_resume:+ 续接}${note:+ $note}"
  (( asked )) && lnote="$lnote 提问"
  ledger agy "$run_batch" "$rc" "$total" "$lnote"
  (( rc == 0 )) && take_cuts
  (( rc == 0 && asked )) && [[ $ROLE != worker ]] && note_ask
  if (( ! IS_MULTI )); then
    print -r -- "agy $run_batch（$run_code）exit=$rc 会话=$conv${run_resume:+（续接）} 模型=$MODEL${TIER:+（${${${${TIER/hard/难}/normal/普通}/easy/简单}/named/点名}）} 本次 token=$total（$detail）${note:+ 注意：$note}"
    print -r -- "汇报：$STATE/$run_batch.out.md"
    local ws=(${(f)"$(grep -lx "parent=$run_code" "$RUNS"/*.rec 2>/dev/null)"})
    if (( ${#ws} )); then
      local line="分身：" f
      for f in $ws; do
        line+="${f:t:r} $(sed -n 's/^name=//p' "$f" | tail -1) exit=$(sed -n 's/^rc=//p' "$f" | tail -1) token=$(sed -n 's/^tokens=//p' "$f" | tail -1)；"
      done
      print -r -- "$line"
    fi
    (( asked )) && print -r -- "agy 有事等用户点头：$STATE/$run_batch.ask.md"
    [[ -e $STATE/$run_batch.inbox.md ]] && print -r -- "插话还没被读到：$STATE/$run_batch.inbox.md"
    if (( rc != 0 )); then
      tail -5 "$run_log"
      if (( ${net_exhausted:-0} )); then
        print -r -- "${net_reason}；网通后用：agy-run.sh ${run_batch}-cont --resume $run_batch"
      elif [[ -n $quota_hhmm ]]; then
        print -r -- "这是限流不是出错，约 $quota_hhmm 恢复；现在 --resume $run_batch 会自动等到点再开始。"
      else
        print -r -- "没正常结束（被停掉、中断或出错）。先看 git status，再用 --resume $run_batch 让它接着做；连续两次都这样就停下告诉用户。"
      fi
    fi
  fi
}

# 结论末尾给老板的几行：等用户点头的、遗留、总进度、老板自己的花费
boss_hint() {
  local b
  local -a out=()
  for b in "${ASKS[@]}"; do
    out+=("等用户点头：$STATE/$b.ask.md（有答案后写进 $STATE/$b.answer.md，跑 agy-run.sh $b --answer）")
  done
  (( ${#BLOCKED} )) && out+=("要等这个答案的批先没跑：${(j:、:)BLOCKED}（答完用 agy-run.sh ${(j: :)BLOCKED} --resume ${ASKS[-1]} 接着派）")
  [[ -n $REWORK_NOTE ]] && out+=("$REWORK_NOTE")
  [[ -n $GOAL_NOTE ]] && out+=("$GOAL_NOTE")
  if [[ -f $SKILL/scripts/boss_info.py ]]; then
    out+=("$(python3 -I "$SKILL/scripts/boss_info.py" calls-hint "$FIRST_CODE" 2>/dev/null || true)")
    out+=("$(python3 -I "$SKILL/scripts/boss_info.py" context-hint "$BOSS_CONTEXT" 2>/dev/null || true)")
  fi
  BOSS_HINT=${(F)${out:#}}
}

integer SELF_CHECK_BUDGET=600000  # 自查最多用这么多 token，超了也叫它收尾
STOPPED_AT=""
STOP_REASON=""
STOP_REMAIN=()
BATCH_COUNT=${#BATCHES[@]}
CUR_CONV=$RESUME
FIRST_USE_RESUME=$RESUME
FIRST_USE_ANSWER=$ANSWER
FINAL_EXIT=0
REWORK_NOTE=""
GOAL_NOTE=""
ASKS=()     # 有事等用户点头的批
BLOCKED=()  # 要等答案才能做、先拿下来的批
REVIEW_WAIT=${AGY_REVIEW_RETRY_WAIT:-60}

for (( bi = 1; bi <= BATCH_COUNT; bi++ )); do
  ORIG_B=${BATCHES[$bi]}
  REMAIN_BATCHES=("${BATCHES[@]:$bi}")
  BRIEF="$STATE/$ORIG_B.md"
  ASKF="$STATE/$ORIG_B.ask.md"
  INBOX="$STATE/$ORIG_B.inbox.md"

  if (( bi > 1 )); then
    # 防御性检查：若上一批已被 agyctl stop 标记停止，绝不开下一批
    if grep -q '^stopped=' "$RUNS/$CUR_CODE.rec" 2>/dev/null; then
      FINAL_EXIT=130
      break
    fi
    if [[ -z $CUR_CONV || $CUR_CONV == "?" ]]; then
      STOPPED_AT=$ORIG_B
      STOP_REASON="上一批未返回有效会话 ID，无法续接"
      STOP_REMAIN=("$ORIG_B" "${REMAIN_BATCHES[@]}")
      FINAL_EXIT=1
      break
    fi
    _m="$MODEL $EFFORT"
    pick_model "$ORIG_B"
    [[ $_m == "$MODEL $EFFORT" ]] || CUR_CONV=""  # 换了模型就新开会话
    BASE_REV=$(git -C "$ROOT" rev-parse HEAD 2>/dev/null || true)
    TITLE=$(read_batch_title "$BRIEF")
    NEXT_B_CODE=$(new_code a)
    now_b=$(date +%s)
    # 先清空上一批的 queue=、建好下一批登记，再往上一批写 next=（避免 watch.py 追丢）
    print -r -- "queue=" >> "$RUNS/$CUR_CODE.rec"
    for kv in kind=agy "role=$ROLE" "client=$CLIENT" "group=$GROUP" "by=$BY" "via=$VIA" "host=$HOST" \
      "from=$(python3 -I "$SKILL/scripts/rework.py" from "$STATE" "$ORIG_B" 2>/dev/null)" \
      "batch=$ORIG_B" "title=$TITLE" "proj=$PROJ" "root=$ROOT" "state=$STATE" \
      "start=$now_b" "run=$now_b" "model=$MODEL" "effort=$EFFORT" "tier=$TIER" "saved=$SAVED" "resume=$CUR_CONV" "conv=$CUR_CONV" \
      "base=$BASE_REV" "pid=$$" "out=$OUT_FILE"; do
      print -r -- "$kv" >> "$RUNS/$NEXT_B_CODE.rec"
    done
    if (( ${#REMAIN_BATCHES[@]} > 0 )); then
      print -r -- "queue=${(j:,:)REMAIN_BATCHES}" >> "$RUNS/$NEXT_B_CODE.rec"
    fi
    if [[ -f $SKILL/scripts/boss_info.py ]]; then
      python3 -I "$SKILL/scripts/boss_info.py" record "$RUNS/$NEXT_B_CODE.rec" 2>/dev/null || true
    fi
    print -r -- "next=$NEXT_B_CODE" >> "$RUNS/$CUR_CODE.rec"

    ORIG_CODE=$NEXT_B_CODE
    CUR_CODE=$NEXT_B_CODE
    MY_CODES+=("$CUR_CODE")
    CUR_B=$ORIG_B
    FIRST_USE_RESUME=$CUR_CONV
    FIRST_USE_ANSWER=""
    warn=$SAVED
  fi

  # 旧的提问和已用过的回答归档，免得和这次混在一起
  stamp=$(date '+%m%d-%H%M%S')
  [[ -e $ASKF ]] && mv "$ASKF" "$STATE/$ORIG_B.ask.$stamp.md"
  [[ -n $FIRST_USE_ANSWER ]] && mv "$FIRST_USE_ANSWER" "$STATE/$ORIG_B.answer.$stamp.md"

  CHAIN_CODES=("$CUR_CODE")
  CHAIN_START=$(date +%s)
  PROMPT=$(build_batch_prompt "$ORIG_B" "$BRIEF" "$FIRST_USE_RESUME" "$FIRST_USE_ANSWER")
  EXTRA=()
  [[ -n $FIRST_USE_RESUME ]] && EXTRA=(--conversation "$FIRST_USE_RESUME")

  [[ -n $PREV ]] && rm -f "$PREV"
  PREV="$STATE/.prev-$CUR_B.json"
  write_prev_snapshot "$PREV" "$FIRST_USE_RESUME"
  # 只有要送审的首批才自查；分身由负责人看，不送审的由老板看
  SELF_CHECK_NOW=""
  if [[ $ROLE != worker && $NO_REVIEW != 1 && $REVIEWER_TOOL != boss ]]; then
    SELF_CHECK_NOW=evidence
    [[ $SELF_CHECK == on ]] && SELF_CHECK_NOW=full
  fi
  run_agy_once "$CUR_CODE" "$CUR_B" "$PROMPT" "$PREV" "$FIRST_USE_RESUME" "${EXTRA[@]}"
  SELF_CHECK_NOW=""
  [[ $conv != "?" && -n $conv ]] && CUR_CONV=$conv

  # 单批模式下若不符合自动审核条件，保持原行为直接结束
  if [[ $ROLE == worker || $NO_REVIEW == 1 || $REVIEWER_TOOL == boss || $rc != 0 ]]; then
    if (( ! IS_MULTI )); then
      exit $rc
    fi
    # 多批模式下：不审核且成功就记录并继续；否则停在这批
    if (( rc == 0 )) && [[ $NO_REVIEW == 1 || $REVIEWER_TOOL == boss ]]; then
      BATCH_VERDICT=pass
      print -r -- "final_verdict=pass" >> "$RUNS/$ORIG_CODE.rec"
      print -r -- "fix_rounds=0" >> "$RUNS/$ORIG_CODE.rec"
      python3 -I - "$MULTI_FILE" "$ORIG_CODE" "$ORIG_B" "$CUR_B" "$BASE_REV" "$BATCH_VERDICT" "0" "$CHAIN_START" "0" "$asked" "" "0" "${CHAIN_CODES[@]}" <<'PY'
import json, sys, time
mf, orig_c, orig_b, cur_b, base_r, verdict, rnd, st, fail, ask, rf, sug = sys.argv[1:13]
codes = sys.argv[13:]
rec = {
    "orig_code": orig_c, "orig_b": orig_b, "cur_b": cur_b, "base_rev": base_r,
    "verdict": verdict, "rounds": int(rnd), "start": int(st), "end": int(time.time()),
    "failed": fail == "1", "asked": ask == "1", "rev_file": rf, "suggest": int(sug or 0),
    "codes": codes, "no_review": True,
}
with open(mf, "a", encoding="utf-8") as f:
    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
PY
      continue
    fi
    BATCH_VERDICT=error
    STOPPED_AT=$ORIG_B
    if (( ${net_exhausted:-0} )); then
      STOP_REASON="$net_reason"
    elif [[ -n ${quota_hhmm:-} ]]; then
      STOP_REASON="触发限流，约 $quota_hhmm 恢复"
    else
      STOP_REASON="运行出错（exit=$rc）"
    fi
    STOP_REMAIN=("${REMAIN_BATCHES[@]}")
    FINAL_EXIT=$rc
    print -r -- "final_verdict=$BATCH_VERDICT" >> "$RUNS/$ORIG_CODE.rec"
    print -r -- "fix_rounds=0" >> "$RUNS/$ORIG_CODE.rec"
    python3 -I - "$MULTI_FILE" "$ORIG_CODE" "$ORIG_B" "$CUR_B" "$BASE_REV" "$BATCH_VERDICT" "0" "$CHAIN_START" "$(( rc != 0 ? 1 : 0 ))" "$asked" "" "0" "${CHAIN_CODES[@]}" <<'PY'
import json, sys, time
mf, orig_c, orig_b, cur_b, base_r, verdict, rnd, st, fail, ask, rf, sug = sys.argv[1:13]
codes = sys.argv[13:]
rec = {
    "orig_code": orig_c, "orig_b": orig_b, "cur_b": cur_b, "base_rev": base_r,
    "verdict": verdict, "rounds": int(rnd), "start": int(st), "end": int(time.time()),
    "failed": fail == "1", "asked": ask == "1", "rev_file": rf, "suggest": int(sug or 0),
    "codes": codes,
}
with open(mf, "a", encoding="utf-8") as f:
    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
PY
    break
  fi

  # 在同一个脱离出去的进程里自动跑审核和返工闭环
  round=0
  FINAL_VERDICT=ask
  LAST_REVIEW_FILE=""
  LAST_REVIEW_REV=""
  LAST_SUGGEST_COUNT=0
  chain_failed=0
  review_retried=0

  while true; do
    print -r -- "review_state=running" >> "$RUNS/$CUR_CODE.rec"
    rev_args=("$CUR_B" --parent-code "$CUR_CODE" --inline)
    [[ -n $BASE_REV ]] && rev_args+=(--base "$BASE_REV")
    [[ -n $LAST_REVIEW_REV ]] && rev_args+=(--prev-review-rev "$LAST_REVIEW_REV")
    [[ -n $LAST_REVIEW_FILE && -f $LAST_REVIEW_FILE ]] && rev_args+=(--prev-review "$LAST_REVIEW_FILE")
    while true; do
      KNOCKED=0
      if (( IS_MULTI )); then
        AGY_STATE="$STATE" zsh "$SKILL/scripts/review.sh" "${rev_args[@]}" >/dev/null 2>&1 || true
      else
        AGY_STATE="$STATE" zsh "$SKILL/scripts/review.sh" "${rev_args[@]}" || true
      fi
      # 审到一半被打断、没出结论的重审一次
      (( KNOCKED )) && ! grep -q '^review_verdict=' "$RUNS/$CUR_CODE.rec" || break
      sleep "$RESUME_WAIT"
    done
    print -r -- "review_state=done" >> "$RUNS/$CUR_CODE.rec"

    if grep -q '^stopped=' "$RUNS/$CUR_CODE.rec" 2>/dev/null; then
      FINAL_EXIT=130
      exit 130
    fi
    # 审核出错、限流、没输出、读不懂的，等一会儿重审一次；还不行才交给老板
    if [[ $(sed -n 's/^review_error=//p' "$RUNS/$CUR_CODE.rec" | tail -1) == 1 ]] && (( ! review_retried )); then
      review_retried=1
      print -r -- "review_retry=1" >> "$RUNS/$CUR_CODE.rec"
      sleep "$REVIEW_WAIT"
      continue
    fi

    rev_code=$(sed -n 's/^review_code=//p' "$RUNS/$CUR_CODE.rec" | tail -1)
    rev_verdict=$(sed -n 's/^review_verdict=//p' "$RUNS/$CUR_CODE.rec" | tail -1)
    LAST_REVIEW_FILE=$(sed -n 's/^review_file=//p' "$RUNS/$CUR_CODE.rec" | tail -1)
    LAST_REVIEW_REV=$(sed -n 's/^review_rev=//p' "$RUNS/$CUR_CODE.rec" | tail -1)
    LAST_SUGGEST_COUNT=$(sed -n 's/^review_suggestions=//p' "$RUNS/$CUR_CODE.rec" | tail -1)
    [[ -n $LAST_SUGGEST_COUNT ]] || LAST_SUGGEST_COUNT=0
    [[ -n $rev_code ]] && CHAIN_CODES+=("$rev_code")
    [[ -n $rev_verdict ]] || rev_verdict=ask
    (( LAST_SUGGEST_COUNT > 0 )) && python3 -I "$SKILL/scripts/rework.py" minor "$STATE" "$ORIG_B" "$LAST_REVIEW_FILE"

    # 首审退回的记进错题本；复审说的多半是同一处，不重复记
    [[ $rev_verdict == rework ]] && (( round == 0 )) && AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/lessons.py" note "$ROOT" "$LAST_REVIEW_FILE"

    if [[ $rev_verdict == pass ]]; then
      FINAL_VERDICT=pass
      REWORK_NOTE=$(python3 -I "$SKILL/scripts/rework.py" passed "$STATE" "$ORIG_B")
      break
    fi
    # 问老板但也写了「必须改」的，先照着改；没有要改的才算有事要老板看
    if [[ $rev_verdict == ask ]] && ! python3 -I "$SKILL/scripts/rework.py" must "$LAST_REVIEW_FILE"; then
      FINAL_VERDICT=ask
      break
    fi
    # 先照审核意见改；还没好就收口，没改好的由下一批开头补。全程不等人
    REWORK_STEP=$(python3 -I "$SKILL/scripts/rework.py" next "$STATE" "$FIX_ROUNDS" "$FIX_TOTAL" "$ORIG_B" "$LAST_REVIEW_FILE")
    # 轮数按账本数；再看一眼 round，账本写不进去时也停得下来
    if (( round > FIX_ROUNDS )) || [[ $REWORK_STEP != (fix|replan) ]]; then
      FINAL_VERDICT=rework_limit
      [[ $REWORK_STEP == *$'\n'* ]] && REWORK_NOTE=${REWORK_STEP#*$'\n'}
      print -r -- "review_verdict=rework_limit" >> "$RUNS/$CUR_CODE.rec"
      break
    fi

    round=$((round + 1))
    NEXT_B="${ORIG_B}-fix${round}"
    if [[ -e $STATE/$NEXT_B.json ]]; then
      NEXT_B="${ORIG_B}-fix${round}-$(date +%H%M%S)"
    fi
    NEXT_BRIEF="$STATE/$NEXT_B.md"
    NEXT_CONV=$CUR_CONV
    [[ $NEXT_CONV == "?" ]] && NEXT_CONV=""
    _m="$MODEL $EFFORT"
    pick_model "$ORIG_B" "$REWORK_STEP"
    [[ $_m == "$MODEL $EFFORT" ]] || NEXT_CONV=""  # 升了一档就新开会话，返工说明里材料是全的
    FIX_TITLE=${TITLE:-$ORIG_B}
    PLAN_FILE=()
    if [[ $REWORK_STEP == replan ]]; then
      # 开新会话做，免得被前几轮的思路带着走。出不了方案也照样换，由干活的自己重新查原因
      NEXT_CONV=""
      FIX_TITLE="换个做法，$FIX_TITLE"
      PLAN_NAME=$(python3 -I "$SKILL/scripts/rework.py" plan-brief "$STATE" "$ORIG_B" "$LAST_REVIEW_FILE")
      print -r -- "review_state=running" >> "$RUNS/$CUR_CODE.rec"
      while true; do
        KNOCKED=0
        AGY_STATE="$STATE" zsh "$SKILL/scripts/plan.sh" "$PLAN_NAME" --inline --parent-code "$CUR_CODE" >/dev/null 2>&1 \
          && [[ -s $STATE/$PLAN_NAME.plan.md ]] && PLAN_FILE=("$STATE/$PLAN_NAME.plan.md")
        (( KNOCKED && ! ${#PLAN_FILE} )) || break
        sleep "$RESUME_WAIT"
      done
      print -r -- "review_state=done" >> "$RUNS/$CUR_CODE.rec"
      if grep -q '^stopped=' "$RUNS/$CUR_CODE.rec" 2>/dev/null; then
        FINAL_EXIT=130
        exit 130
      fi
      PLAN_CODE=$(sed -n 's/^plan_code=//p' "$RUNS/$CUR_CODE.rec" | tail -1)
      [[ -n $PLAN_CODE ]] && CHAIN_CODES+=("$PLAN_CODE")
    fi
    python3 -I "$SKILL/scripts/rework.py" brief "$STATE" "$ORIG_B" "$NEXT_B" "$REWORK_STEP" "$LAST_REVIEW_FILE" "${PLAN_FILE[@]}"
    if [[ ! -s $NEXT_BRIEF ]]; then
      FINAL_VERDICT=ask
      break
    fi

    NEXT_CODE=$(new_code a)
    now_fix=$(date +%s)
    FIX_TITLE="返工第 ${round} 轮：$FIX_TITLE"
    # 先清空上一节点 queue= 并建完下一节点登记（pid=$$，复用同一个 out 文件），再写 next=
    (( ${#REMAIN_BATCHES[@]} > 0 )) && print -r -- "queue=" >> "$RUNS/$CUR_CODE.rec"
    for kv in kind=agy "role=$ROLE" "client=$CLIENT" "group=$GROUP" "by=$BY" "via=$VIA" "host=$HOST" \
      "batch=$NEXT_B" "title=$FIX_TITLE" "proj=$PROJ" "root=$ROOT" "state=$STATE" \
      "start=$now_fix" "run=$now_fix" "model=$MODEL" "effort=$EFFORT" "tier=$TIER" "base=$BASE_REV" \
      "from=$CUR_CODE" "fix_of=$ORIG_CODE" "fix_round=$round" "resume=$NEXT_CONV" "conv=$NEXT_CONV" \
      "pid=$$" "out=$OUT_FILE"; do
      print -r -- "$kv" >> "$RUNS/$NEXT_CODE.rec"
    done
    (( ${#REMAIN_BATCHES[@]} > 0 )) && print -r -- "queue=${(j:,:)REMAIN_BATCHES}" >> "$RUNS/$NEXT_CODE.rec"
    print -r -- "next=$NEXT_CODE" >> "$RUNS/$CUR_CODE.rec"

    CUR_CODE=$NEXT_CODE
    MY_CODES+=("$CUR_CODE")
    CUR_B=$NEXT_B
    CHAIN_CODES+=("$CUR_CODE")

    FIX_PROMPT=$(build_batch_prompt "$CUR_B" "$NEXT_BRIEF" "$NEXT_CONV" "")
    EXTRA=()
    [[ -n $NEXT_CONV ]] && EXTRA=(--conversation "$NEXT_CONV")

    rm -f "$PREV"
    PREV="$STATE/.prev-$CUR_B.json"
    write_prev_snapshot "$PREV" "$NEXT_CONV"
    warn=""
    run_agy_once "$CUR_CODE" "$CUR_B" "$FIX_PROMPT" "$PREV" "$NEXT_CONV" "${EXTRA[@]}"
    [[ $conv != "?" && -n $conv ]] && CUR_CONV=$conv
    if (( rc != 0 )); then
      FINAL_VERDICT=ask
      chain_failed=1
      break
    fi
    review_retried=0
  done

  # 返工过还没好：带进下一批开头先补，或者单独排一批清理，不停下来等人。自动返工关着时由老板定，照旧停下
  CARRIED_TO="" LEFT_BEHIND=0
  if [[ $FINAL_VERDICT == rework_limit ]] && (( FIX_ROUNDS > 0 )); then
    SETTLE=$(python3 -I "$SKILL/scripts/rework.py" settle "$STATE" "$ORIG_B" "${REMAIN_BATCHES[1]:-}" "$LAST_REVIEW_FILE")
    case ${SETTLE%%$'\n'*} in
      carry) CARRIED_TO=${REMAIN_BATCHES[1]} ;;
      rest\ *) CARRIED_TO=${${SETTLE%%$'\n'*}#rest }; queue_next "$CARRIED_TO" ;;
      leave) LEFT_BEHIND=1 ;;
    esac
    [[ $SETTLE == *$'\n'* ]] && REWORK_NOTE=${SETTLE#*$'\n'}
    [[ -n $CARRIED_TO ]] && print -r -- "carried_to=$CARRIED_TO" >> "$RUNS/$CUR_CODE.rec"
  fi

  # 有总清单的，这一批有结论了就打勾；连着几批没往前，停下来换办法
  STUCK=0
  if [[ $FINAL_VERDICT == (pass|rework_limit) ]]; then
    GOAL_NOTE=$(python3 -I "$SKILL/scripts/goal.py" note "$STATE" "$ORIG_B")
    [[ $GOAL_NOTE == stuck$'\n'* ]] && STUCK=1 GOAL_NOTE=${GOAL_NOTE#*$'\n'}
    # 清单做到头了：接着收遗留和看得见的小毛病，再把成品从头用一遍。没走完的、等用户点头的先不收
    if [[ -n $GOAL_NOTE && ( $FINAL_VERDICT == pass || $LEFT_BEHIND == 1 ) ]] && (( ! ${#REMAIN_BATCHES[@]} && ! ${#ASKS[@]} )); then
      WRAP=$(python3 -I "$SKILL/scripts/goal.py" wrap "$STATE" "$ORIG_B")
      if [[ -n $WRAP ]]; then
        GOAL_NOTE+=$'\n'${WRAP#*$'\n'}
        [[ ${WRAP%%$'\n'*} == - ]] || { STUCK=0; queue_next "${WRAP%%$'\n'*}"; }
      fi
    fi
  fi

  if (( ! IS_MULTI )); then
    boss_hint

AGY_SCRIPTS="$SKILL/scripts" python3 -I - "$RUNS" "$STATE" "$ROOT" "$BASE_REV" "$ORIG_CODE" "$CUR_B" "$LAST_REVIEW_FILE" "$FINAL_VERDICT" "$round" "$CHAIN_START" "$chain_failed" "$BOSS_HINT" "${CHAIN_CODES[@]}" <<'PY'
import os, re, subprocess, sys, time

runs, state, root, base_rev, orig_code, cur_b, rev_file, verdict, round_s, start_s, failed_s, boss_hint = sys.argv[1:13]
codes = sys.argv[13:]
elapsed = max(0, int(time.time()) - int(start_s))
m, s = divmod(elapsed, 60)
dur = f"{m}m{s}s" if m else f"{s}s"

total_tok = 0
unknown_tok = False
suggest_n = 0
for c in codes:
    p = os.path.join(runs, f"{c}.rec")
    tok_s = ""
    try:
        with open(p, encoding="utf-8") as f:
            for line in f:
                if line.startswith("tokens="):
                    tok_s = line.split("=", 1)[1].strip()
                elif line.startswith("review_suggestions="):
                    sv = line.split("=", 1)[1].strip()
                    if sv.isdigit():
                        suggest_n = int(sv)
    except OSError:
        continue
    if tok_s.isdigit():
        total_tok += int(tok_s)
    else:
        unknown_tok = True
tok_label = f"{total_tok}+（部分未知）" if unknown_tok and total_tok else (str(total_tok) if total_tok else "?")

sys.path.insert(0, os.environ["AGY_SCRIPTS"])
import check  # noqa: E402

changed_count = check.size_label(root, base_rev)

out_path = os.path.join(state, f"{cur_b}.out.md")
out_text = ""
if os.path.exists(out_path):
    try:
        with open(out_path, encoding="utf-8", errors="replace") as f:
            out_text = f.read()
    except OSError:
        out_text = ""

tests_info = "见汇报"
for line in out_text.splitlines():
    st = line.strip()
    if re.search(r"(Ran \d+ tests?|\d+\s+passed|通过.*测试|测试.*通过|OK$)", st):
        tests_info = st[:100]
        break

user_change = "见汇报"
_FIXED_HEADING_RE = re.compile(
    r"^(?:\*\*)?(?:做完了哪几项|做了什么|改动汇总|完成情况|完成清单|提交(?:信息)?|测试结果|验证结果|截图目录[^：:]*|截图里看到的明显问题|没做完或拿不准的地方[^：:]*|风险|汇报)(?:\*\*)?[：:]?\s*$"
)
for line in out_text.splitlines():
    st = line.strip()
    if not st or st.startswith("#") or st.startswith("```"):
        continue
    if st.startswith(("---", "===", "|")):
        continue
    st_no_num = re.sub(r"^(?:[-*+•]|\d+[\.、\)])\s*", "", st).strip()
    if not st_no_num:
        continue
    if _FIXED_HEADING_RE.match(st_no_num):
        continue
    st_clean = re.sub(r"^(?:\*\*)?(?:做完了哪几项|做了什么|改动汇总|完成情况|结论)(?:\*\*)?[：:]\s*", "", st_no_num).strip()
    if not st_clean or _FIXED_HEADING_RE.match(st_clean):
        continue
    user_change = st_clean[:100]
    break

shots = []
img_re = re.compile(r"[^\s`'\"()\[\],;<>]+\.(?:png|jpg|jpeg|webp)", re.IGNORECASE)
for match in img_re.finditer(out_text):
    val = match.group(0)
    if val not in shots:
        shots.append(val)
    if len(shots) >= 3:
        break

boss_items = []
checked = ""  # 审核写的「核对过」：老板看它就知道哪些不用再看
_SECTION_STOP_RE = re.compile(
    r"^(?:#{1,6}\s+|(?:\*\*)?(?:结论|档位|必须改|需要老板看|建议(?:（不返工）|\(不返工\))?|核对过|核验依据|审核依据|证据|检查结果|说明|备注|补充|总结|风险)(?:\*\*)?[：:]|(?:-\s*)?(?:\*\*)?(?:核验依据|审核依据|检查结果|结论|必须改|证据)(?:\*\*)?[：:]\s*$)"
)
if rev_file and os.path.exists(rev_file):
    try:
        with open(rev_file, encoding="utf-8", errors="replace") as f:
            rlines = f.read().splitlines()
    except OSError:
        rlines = []
    checked = next((x.strip() for x in rlines if x.strip().startswith("核对过：")), "")[:200]
    in_boss = False
    for line in rlines:
        st = line.strip()
        if not in_boss:
            if re.match(r"^(?:\*\*)?需要老板看(?:\*\*)?[：:]?", st):
                in_boss = True
                rest = re.sub(r"^(?:\*\*)?需要老板看(?:\*\*)?[：:]?\s*", "", st).strip()
                if rest:
                    if rest.lstrip("-* ").strip() == "无":
                        break
                    boss_items.append(rest[:120])
            continue
        if not st:
            if boss_items:
                break
            continue
        if _SECTION_STOP_RE.match(st) or st.startswith("---"):
            break
        if re.match(r"^[-*•]\s*(?:\*\*)?(?:核验依据|审核依据|结论|必须改|证据)(?:\*\*)?[：:]", st):
            break
        cleaned = re.sub(r"^[-*•]\s*", "", st).strip()
        if not boss_items and cleaned == "无":
            boss_items = []
            break
        boss_items.append(st[:120])

verdict_map = {
    "pass": "通过",
    "rework_limit": "返工已达上限",
    "ask": "问老板",
}
res_label = "返工出错" if failed_s == "1" else verdict_map.get(verdict, "问老板")
sug_suffix = f"；另有 {suggest_n} 条建议" if suggest_n > 0 else ""

lines = [
    "--- 自动审核闭环结论 ---",
    f"结果：{res_label}（返工 {round_s} 轮）{sug_suffix}",
    f"用时与 token：{dur}，合计 token={tok_label}（链：{' -> '.join(codes)}）",
    f"改了几个文件：{changed_count}",
    f"测试：{tests_info}",
    f"用户能看到的变化：{user_change}",
]
if boss_items and not (len(boss_items) == 1 and boss_items[0].lstrip("- ").strip() == "无"):
    lines.append("需要老板看：")
    tail_reserve = 3 + (1 if shots else 0) + (1 if checked else 0) + len(boss_hint.strip().splitlines())
    max_boss = max(1, 20 - len(lines) - tail_reserve)
    for item in boss_items[:max_boss]:
        lines.append(item if item.startswith("-") else f"- {item}")
else:
    lines.append("需要老板看：无")

if checked:
    lines.append(f"审核{checked}")
if shots:
    lines.append("截图：" + ", ".join(shots))
lines.append(f"汇报：{out_path}")
if rev_file:
    lines.append(f"审核：{rev_file}")
if boss_hint.strip():
    lines.extend(x.strip() for x in boss_hint.strip().splitlines() if x.strip())

if len(lines) > 20:
    lines = lines[:17] + lines[-3:]
sys.stdout.write("\n".join(lines[:20]) + "\n")
sys.stdout.flush()
PY

    print -r -- "final_verdict=$FINAL_VERDICT" >> "$RUNS/$ORIG_CODE.rec"
    print -r -- "fix_rounds=$round" >> "$RUNS/$ORIG_CODE.rec"
    if (( chain_failed )); then
      exit $rc
    fi
    exit 0
  fi

  # 多批模式：记录本批摘要，通过或者没改好的已带走，才继续下一批
  (( ${ASKS[(Ie)$ORIG_B]} )) && asked=1  # 首轮留下的问题，返工以后还在
  print -r -- "final_verdict=$FINAL_VERDICT" >> "$RUNS/$ORIG_CODE.rec"
  print -r -- "fix_rounds=$round" >> "$RUNS/$ORIG_CODE.rec"
  python3 -I - "$MULTI_FILE" "$ORIG_CODE" "$ORIG_B" "$CUR_B" "$BASE_REV" "$FINAL_VERDICT" "$round" "$CHAIN_START" "$chain_failed" "$asked" "$LAST_REVIEW_FILE" "$LAST_SUGGEST_COUNT" "$CARRIED_TO" "$LEFT_BEHIND" "${CHAIN_CODES[@]}" <<'PY'
import json, sys, time
mf, orig_c, orig_b, cur_b, base_r, verdict, rnd, st, fail, ask, rf, sug, carried, left = sys.argv[1:15]
codes = sys.argv[15:]
rec = {
    "orig_code": orig_c, "orig_b": orig_b, "cur_b": cur_b, "base_rev": base_r,
    "verdict": verdict, "rounds": int(rnd), "start": int(st), "end": int(time.time()),
    "failed": fail == "1", "asked": ask == "1", "rev_file": rf, "suggest": int(sug or 0),
    "codes": codes, "carried_to": carried, "left": left == "1",
}
with open(mf, "a", encoding="utf-8") as f:
    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
PY

  # 接着跑的：通过、没改好的已经有去处、审核只是有话跟老板说（写了「后面先停」的除外）
  GO_ON=0
  [[ $FINAL_VERDICT == pass || -n $CARRIED_TO ]] && GO_ON=1
  (( LEFT_BEHIND )) && GO_ON=1
  if [[ $FINAL_VERDICT == ask ]] && [[ $(sed -n 's/^review_error=//p' "$RUNS/$CUR_CODE.rec" | tail -1) == 0 ]]; then
    grep -q '后面先停[：:]' "$LAST_REVIEW_FILE" 2>/dev/null || GO_ON=1
  fi
  (( chain_failed )) && GO_ON=0
  if (( GO_ON && ! (STUCK && ${#REMAIN_BATCHES[@]}) )); then
    continue
  fi
  STOPPED_AT=$ORIG_B
  if (( chain_failed )); then
    if (( ${net_exhausted:-0} )); then
      STOP_REASON="$net_reason"
    else
      STOP_REASON="返工出错（exit=$rc）"
    fi
    FINAL_EXIT=$rc
  elif (( GO_ON )); then
    STOP_REASON="总进度没往前"
  elif [[ $FINAL_VERDICT == rework_limit ]]; then
    STOP_REASON="返工已达上限（${round} 轮）"
  else
    STOP_REASON="问老板"
  fi
  STOP_REMAIN=("${REMAIN_BATCHES[@]}")
  break
done

# 输出多批最终结论：前面通过的每批压成最多 4 行，最后一批给完整结论，总共不超过 30 行
boss_hint

NO_REV_FLAG=""
(( NO_REVIEW )) && NO_REV_FLAG=" --no-review"
NEXT_CMD=""
if [[ -n $STOPPED_AT && ${#STOP_REMAIN[@]} -gt 0 ]]; then
  NEXT_CMD="agy-run.sh ${(j: :)STOP_REMAIN} --resume ${STOPPED_AT}${NO_REV_FLAG}"
fi

AGY_SCRIPTS="$SKILL/scripts" python3 -I - "$RUNS" "$STATE" "$ROOT" "$MULTI_FILE" "$STOPPED_AT" "$STOP_REASON" "$NEXT_CMD" "$BOSS_HINT" "${STOP_REMAIN[@]}" <<'PY'
import json, os, re, subprocess, sys

sys.path.insert(0, os.environ["AGY_SCRIPTS"])
import check  # noqa: E402
import rework  # noqa: E402

runs, state, root, mf, stopped_at, stop_reason, next_cmd, boss_hint = sys.argv[1:9]
stop_remain = sys.argv[9:]

items = []
if os.path.exists(mf):
    with open(mf, encoding="utf-8") as f:
        for line in f:
            if line.strip():
                items.append(json.loads(line))

_FIXED_HEADING_RE = re.compile(
    r"^(?:\*\*)?(?:做完了哪几项|做了什么|改动汇总|完成情况|完成清单|提交(?:信息)?|测试结果|验证结果|截图目录[^：:]*|截图里看到的明显问题|没做完或拿不准的地方[^：:]*|风险|汇报)(?:\*\*)?[：:]?\s*$"
)
_SECTION_STOP_RE = re.compile(
    r"^(?:#{1,6}\s+|(?:\*\*)?(?:结论|档位|必须改|需要老板看|建议(?:（不返工）|\(不返工\))?|核对过|核验依据|审核依据|证据|检查结果|说明|备注|补充|总结|风险)(?:\*\*)?[：:]|(?:-\s*)?(?:\*\*)?(?:核验依据|审核依据|检查结果|结论|必须改|证据)(?:\*\*)?[：:]\s*$)"
)
verdict_map = {
    "pass": "通过",
    "rework_limit": "返工已达上限",
    "ask": "问老板",
    "error": "出错",
}

def summarize(it):
    dur_s = max(0, int(it["end"]) - int(it["start"]))
    m, s = divmod(dur_s, 60)
    dur = f"{m}m{s}s" if m else f"{s}s"
    total_tok = 0
    unknown = False
    sug = int(it.get("suggest") or 0)
    for c in it.get("codes") or []:
        tok_s = ""
        try:
            with open(os.path.join(runs, f"{c}.rec"), encoding="utf-8") as f:
                for line in f:
                    if line.startswith("tokens="):
                        tok_s = line.split("=", 1)[1].strip()
                    elif line.startswith("saved=") and line.strip() != "saved=":
                        it["saved"] = "；" + line.split("=", 1)[1].strip()
                    elif line.startswith("review_suggestions="):
                        sv = line.split("=", 1)[1].strip()
                        if sv.isdigit():
                            sug = int(sv)
        except OSError:
            continue
        if tok_s.isdigit():
            total_tok += int(tok_s)
        else:
            unknown = True
    tok_label = f"{total_tok}+" if unknown and total_tok else (str(total_tok) if total_tok else "?")
    changed = check.size_label(root, it.get("base_rev"))
    out_path = os.path.join(state, f"{it['cur_b']}.out.md")
    out_text = open(out_path, encoding="utf-8", errors="replace").read() if os.path.exists(out_path) else ""
    tests_info = "见汇报"
    for line in out_text.splitlines():
        st = line.strip()
        if re.search(r"(Ran \d+ tests?|\d+\s+passed|通过.*测试|测试.*通过|OK$)", st):
            tests_info = st[:80]
            break
    user_change = "见汇报"
    for line in out_text.splitlines():
        st = line.strip()
        if not st or st.startswith(("#", "```", "---", "===", "|")):
            continue
        st_no = re.sub(r"^(?:[-*+•]|\d+[\.、\)])\s*", "", st).strip()
        if not st_no or _FIXED_HEADING_RE.match(st_no):
            continue
        st_cl = re.sub(r"^(?:\*\*)?(?:做完了哪几项|做了什么|改动汇总|完成情况|结论)(?:\*\*)?[：:]\s*", "", st_no).strip()
        if not st_cl or _FIXED_HEADING_RE.match(st_cl):
            continue
        user_change = st_cl[:90]
        break
    shots = []
    for match in re.finditer(r"[^\s`'\"()\[\],;<>]+\.(?:png|jpg|jpeg|webp)", out_text, re.IGNORECASE):
        if match.group(0) not in shots:
            shots.append(match.group(0))
        if len(shots) >= 3:
            break
    boss_items = []
    checked = ""
    rf = it.get("rev_file") or ""
    if rf and os.path.exists(rf):
        rlines = open(rf, encoding="utf-8", errors="replace").read().splitlines()
        checked = next((x.strip() for x in rlines if x.strip().startswith("核对过：")), "")[:200]
        in_boss = False
        for line in rlines:
            st = line.strip()
            if not in_boss:
                if re.match(r"^(?:\*\*)?需要老板看(?:\*\*)?[：:]?", st):
                    in_boss = True
                    rest = re.sub(r"^(?:\*\*)?需要老板看(?:\*\*)?[：:]?\s*", "", st).strip()
                    if rest:
                        if rest.lstrip("-* ").strip() == "无":
                            break
                        boss_items.append(rest[:100])
                continue
            if not st:
                if boss_items:
                    break
                continue
            if _SECTION_STOP_RE.match(st) or st.startswith("---"):
                break
            cleaned = re.sub(r"^[-*•]\s*", "", st).strip()
            if not boss_items and cleaned == "无":
                boss_items = []
                break
            boss_items.append(st[:100])
    res_label = "返工出错" if it.get("failed") and it.get("verdict") != "error" else verdict_map.get(it.get("verdict"), "问老板")
    if it.get("no_review") and it.get("verdict") == "pass":
        res_label = "完成（未审核）"
    if it.get("carried_to"):
        res_label = f"没全过，剩下的带进 {it['carried_to']}"
    elif it.get("left"):
        res_label = "没全过，剩下的记进遗留"
    if it.get("asked"):
        res_label += "，有事等用户点头"
    return {
        "dur": dur, "tok": tok_label, "sug": sug, "changed": changed,
        "tests": tests_info, "change": user_change, "shots": shots,
        "boss": boss_items, "checked": checked, "out": out_path, "rf": rf, "label": res_label,
    }

head_word = f"中途停在 {stopped_at}" if stopped_at else f"全部完成（{len(items)} 批）"
lines = [f"--- 连续派批结论：{head_word} ---"]
# 只派了一批、后面的是脚本自己接着排的：先给派的那一批一句结论，照批次名找结论的脚本才找得到
first = items[0]["orig_b"] if items else ""
if len(items) > 1 and all(x["orig_b"].startswith(first + "-") and rework.derived(state, x["orig_b"]) for x in items[1:]):
    end = items[-1]
    word = "返工已达上限" if end.get("left") else summarize(end)["label"]
    lines.append(f"[{first}] 结果：{word}（剩下的由 {end['orig_b']} 接着做，见下面）")

# 前面通过的每批最多 4 行（各自独立成行，不截断汇报路径）
for it in items[:-1]:
    info = summarize(it)
    sug_s = f"；另有 {info['sug']} 条建议" if info["sug"] > 0 else ""
    sug_s += it.get("saved", "")
    lines.append(f"[{it['orig_b']}] {it['orig_code']} {info['label']}（返工 {it['rounds']} 轮，{info['dur']}，token={info['tok']}）{sug_s}")
    lines.append(f"  变化：{info['change']}")
    lines.append(f"  测试：{info['tests'][:70]}")
    lines.append(f"  汇报：{info['out']}")

# 最后一批给完整结论
if items:
    last = items[-1]
    info = summarize(last)
    sug_s = f"；另有 {info['sug']} 条建议" if info["sug"] > 0 else ""
    sug_s += last.get("saved", "")
    lines.append(f"[{last['orig_b']}] 结果：{info['label']}（返工 {last['rounds']} 轮）{sug_s}")
    lines.append(f"用时与 token：{info['dur']}，合计 token={info['tok']}（链：{' -> '.join(last['codes'])}）")
    lines.append(f"改了几个文件：{info['changed']}")
    lines.append(f"测试：{info['tests']}")
    lines.append(f"用户能看到的变化：{info['change']}")
    if info["boss"]:
        lines.append("需要老板看：")
        for bi_txt in info["boss"][:3]:
            lines.append(bi_txt if bi_txt.startswith("-") else f"- {bi_txt}")
    else:
        lines.append("需要老板看：无")
    if info["checked"]:
        lines.append(f"审核{info['checked']}")
    if info["shots"]:
        lines.append("截图：" + ", ".join(info["shots"]))
    lines.append(f"汇报：{info['out']}")
    if info["rf"]:
        lines.append(f"审核：{info['rf']}")

tail = []
if stopped_at:
    tail.append(f"停在：{stopped_at}（{stop_reason}）")
    if stop_remain:
        tail.append(f"还剩：{', '.join(stop_remain)}")
    if next_cmd:
        tail.append(f"接着跑：{next_cmd}")
if boss_hint.strip():
    tail.extend(x.strip() for x in boss_hint.strip().splitlines() if x.strip())

# 硬性保证总行数 <= 30，优先保留开头标题、停靠/续跑提示和结尾提示
max_total = 30
if len(lines) + len(tail) > max_total:
    keep_head = max(1, max_total - len(tail) - 1)
    lines = lines[:keep_head] + ["...（前批摘要已压缩）"]
final_lines = lines + tail
sys.stdout.write("\n".join(final_lines[:max_total]) + "\n")
sys.stdout.flush()
PY

exit $FINAL_EXIT
}
