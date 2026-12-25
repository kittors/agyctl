# agy skill 的公共函数：状态目录、全机登记（编号、分组）、锁、记账、拦推送。
# 全机登记放在 AGY_HOME（默认 ~/.local/state/agy）：runs/ 每次运行一份登记，locks/ 同目录锁，wt/ 分身的工作目录。
AGY_HOME=${AGY_HOME:-$HOME/.local/state/agy}
RUNS=$AGY_HOME/runs
AGY_SCRIPTS=${${(%):-%x}:A:h}
AGY_GUARD_DIR=$AGY_SCRIPTS/guard
mkdir -p "$RUNS" "$AGY_HOME/locks"

# agy 运行期间拦住 git push：推送地址一律改写到假的远程助手 agy-no-push，它只回一句「推送已被拦截」。
# 只改当前进程的环境变量（agy 和它跑的命令都会继承），不动任何 git 配置；AGY_ALLOW_PUSH=1 时放行。
block_push() {
  [[ ${AGY_ALLOW_PUSH:-0} == 1 ]] && return 0
  local p
  integer n=${GIT_CONFIG_COUNT:-0}
  for p in https:// http:// ssh:// git@ git://; do
    export "GIT_CONFIG_KEY_$n=url.agy-no-push://.pushInsteadOf" "GIT_CONFIG_VALUE_$n=$p"
    (( n++ ))
  done
  export GIT_CONFIG_COUNT=$n PATH=$AGY_GUARD_DIR:$PATH
}

# 启动 agy 前调用：能用 agy 自己存的登录文件就打开它的开关，不和桌面端抢钥匙串（见 own_login.py）。
# 用户自己设过这个开关就不动；是这里打开的，每次重新判断。
use_own_login() {
  [[ -n ${AGY_CLI_FORCE_FILE_TOKEN_STORAGE:-} && -z ${AGY_OWN_LOGIN_SET:-} ]] && return 0
  if [[ $(AGY_HOME=$AGY_HOME AGY_OWN_LOGIN=${AGY_OWN_LOGIN:-} python3 -I "$AGY_SCRIPTS/own_login.py" 2>/dev/null) == on ]]; then
    export AGY_CLI_FORCE_FILE_TOKEN_STORAGE=1 AGY_OWN_LOGIN_SET=1
  else
    unset AGY_CLI_FORCE_FILE_TOKEN_STORAGE AGY_OWN_LOGIN_SET
  fi
  return 0
}

# 从全机设置和默认值补齐未设（或为空）的环境变量；项目 config.zsh 在后面 source，优先级更高。
load_settings() {
  local out line k v
  out=$(python3 -I "$AGY_SCRIPTS/settings.py" env) || { print -r -- "读取设置失败"; return 1; }
  for line in "${(@f)out}"; do
    [[ $line == *=* ]] || continue
    k=${line%%=*}
    v=${line#*=}
    [[ -z ${(P)k:-} ]] && typeset -g "$k=$v"
  done
  return 0
}

# 设置 ROOT 和 STATE。仓库的 notes/ 被 git 忽略时用 notes/agy，否则用自带忽略规则的 .agy。
resolve_state() {
  ROOT=$(git rev-parse --show-toplevel 2>/dev/null) || { print "请在 git 仓库里运行"; exit 2; }
  if [[ -n ${AGY_STATE:-} ]]; then
    STATE=$AGY_STATE
  elif git -C "$ROOT" check-ignore -q notes/agy/probe 2>/dev/null; then
    STATE=$ROOT/notes/agy
  else
    STATE=$ROOT/.agy
  fi
  mkdir -p "$STATE"
  if [[ $STATE == $ROOT/.agy && ! -f $STATE/.gitignore ]]; then print '*' > "$STATE/.gitignore"; fi
  # 先暂存进入前已有的环境变量（含兼容老键），source config.zsh 后按 project > env > global > default 精确合并
  local -a _all_keys=(
    AGY_BOSS AGY_BOSS_MODEL AGY_BOSS_EFFORT
    AGY_PLANNER AGY_PLANNER_MODEL AGY_PLANNER_EFFORT
    AGY_REVIEWER AGY_REVIEWER_MODEL AGY_REVIEWER_EFFORT AGY_REVIEW_FAST_MODEL
    AGY_WORKER AGY_WORKER_MODEL AGY_WORKER_EFFORT AGY_WORKER_MODE AGY_HARD_MODEL AGY_NORMAL_MODEL AGY_EASY_MODEL
    AGY_MODE AGY_HEAVY_MAX AGY_MAX_WORKERS
    AGY_FIX_ROUNDS AGY_BOSS_CONTEXT AGY_WORKER_CONTEXT AGY_WORKER_BUDGET AGY_SELF_CHECK AGY_IDLE AGY_ASK_EFFORT AGY_LANG
    AGY_MODEL AGY_EFFORT CODEX_MODEL CODEX_EFFORT AGY_CLAUDE_MODEL AGY_CLAUDE_EFFORT
  )
  local -A _pre_set=() _proj_set=()
  local _k _line _v
  for _k in "${_all_keys[@]}"; do
    if (( ${(P)+_k} )) && [[ -n ${(P)_k} ]]; then
      _pre_set[$_k]=${(P)_k}
    fi
  done
  # 可选的项目配置：支持新角色键、旧兼容键以及 AGY_ADD_DIRS=(目录…)、AGY_TIMEOUT、AGY_ALLOW_PUSH 等
  if [[ -f $STATE/config.zsh ]]; then
    unset AGY_MODEL AGY_EFFORT CODEX_MODEL CODEX_EFFORT AGY_CLAUDE_MODEL AGY_CLAUDE_EFFORT
    unset AGY_BOSS AGY_BOSS_MODEL AGY_BOSS_EFFORT AGY_PLANNER AGY_PLANNER_MODEL AGY_PLANNER_EFFORT
    unset AGY_REVIEWER AGY_REVIEWER_MODEL AGY_REVIEWER_EFFORT AGY_REVIEW_FAST_MODEL AGY_WORKER AGY_WORKER_MODEL AGY_WORKER_EFFORT
    unset AGY_WORKER_MODE AGY_HARD_MODEL AGY_NORMAL_MODEL AGY_EASY_MODEL
    unset AGY_MAX_WORKERS AGY_FIX_ROUNDS AGY_BOSS_CONTEXT AGY_WORKER_CONTEXT AGY_WORKER_BUDGET AGY_SELF_CHECK AGY_IDLE AGY_ASK_EFFORT
    source "$STATE/config.zsh"
    for _k in "${_all_keys[@]}"; do
      if (( ${(P)+_k} )) && [[ -n ${(P)_k} ]]; then
        _proj_set[$_k]=${(P)_k}
      fi
    done
    # 恢复环境变量（项目设过的值仍优先）；再由 settings.py env 按 project > env > global > default 统一算一遍
    for _k in "${(@k)_pre_set}"; do
      if [[ -z ${_proj_set[$_k]:-} ]]; then
        typeset -g "$_k=${_pre_set[$_k]}"
      fi
    done
  fi
  local _out
  _out=$(python3 -I "$AGY_SCRIPTS/settings.py" env --state "$STATE" --root "$ROOT") || { print -r -- "读取设置失败"; exit 1; }
  for _line in "${(@f)_out}"; do
    [[ $_line == *=* ]] || continue
    _k=${_line%%=*}
    _v=${_line#*=}
    typeset -g "$_k=$_v"
  done
  return 0
}

# 当前会话和分组，规则见 session.py：组就是主会话，侧边聊天、带着对话开出来的子会话都算进去。
# 设置 GROUP（组）、BY（发起的会话）、VIA（side 侧边聊天 / child 子会话 / 空）、HOST（应用里的编号）、
# GLABEL（组的显示编号）、CLIENT（宿主：claude / codex / antigravity / terminal）、VW（并进别的组时的说明，如「，侧边聊天派的」）。
who_am_i() {
  local out
  out=$(python3 -I "$AGY_SCRIPTS/session.py" 2>/dev/null)
  IFS='|' read -r GROUP BY VIA HOST GLABEL CLIENT <<< "$out"
  [[ -n $GROUP ]] || GROUP=${AGY_GROUP:-terminal}
  if [[ -z $CLIENT && $GROUP == terminal ]]; then CLIENT=terminal; fi
  [[ -n $GLABEL ]] || GLABEL=${GROUP[1,8]}
  VW=""
  if [[ -n $BY && $GROUP != $BY ]]; then
    case $VIA in
      side) VW="，侧边聊天派的" ;;
      child) VW="，子会话派的" ;;
    esac
  fi
}

# 新编号：前缀（a 是 agy，c 是 codex）加全机递增的数字；同时建好空的登记文件。
new_code() {
  local lk=$AGY_HOME/seq.lock
  integer n=0 i=0
  while ! mkdir "$lk" 2>/dev/null; do
    [[ -d $AGY_HOME && -d $RUNS ]] || { print -u2 -r -- "登记目录已不存在：$AGY_HOME"; return 1; }
    (( ++i > 100 )) && { rm -rf "$lk"; i=0; }  # 正常只占几毫秒，卡住 5 秒说明是残留
    sleep 0.05
  done
  [[ -d $RUNS ]] || { rmdir "$lk" 2>/dev/null; return 1; }
  [[ -s $AGY_HOME/seq ]] && n=$(<"$AGY_HOME/seq")
  while [[ -e $RUNS/$1$(( ++n )).rec ]]; do :; done
  print $n > "$AGY_HOME/seq"
  : > "$RUNS/$1$n.rec"
  rmdir "$lk"
  print -r -- "$1$n"
}

# 往 $CODE 的登记里追加一行 键=值（同一个键以最后一行为准）。
rec() { print -r -- "$1=${2:-}" >> "$RUNS/$CODE.rec"; }

# 记下 claude 报的缓存读和费用（别的工具没有），摘要里用的那句放进 use_note。
rec_usage() {
  use_note=""
  [[ ${cache_read:-} == <-> ]] && rec cache_read "$cache_read"
  [[ ${cost:-} == <->.<-> ]] || return 0
  rec cost "$cost"
  use_note="（缓存读 ${cache_read}，请求 ${calls} 次，约 \$${cost}）"
}

# 进程的启动时间；时区和语言固定住，前后两次才能比
_born() { TZ=UTC0 LC_ALL=C ps -o lstart= -p "$1" 2>/dev/null; }
own_lock() { _born $$ > "$1/born"; print $$ > "$1/pid"; print -r -- "$2" > "$1/who"; }
# 锁的主人不在了就算失效：进程没了；进程号已经是别的程序（强杀或重启留下的锁，不认出来会一直等）；建了目录却超过 1 分钟没写进程号
lock_stale() {
  local dir=$1 pid born now
  pid=$(cat "$dir/pid" 2>/dev/null)
  if [[ -z $pid ]]; then
    [[ -n $(find "$dir" -maxdepth 0 -mmin +1 2>/dev/null) ]]
    return
  fi
  kill -0 "$pid" 2>/dev/null || return 0
  born=$(cat "$dir/born" 2>/dev/null) now=$(_born "$pid")
  [[ -n $born && -n $now && $born != "$now" ]]
}
# 目录锁：拿不到就排队等，持有的进程不在了就清掉旧锁。$1 锁目录，$2 写给排队的人看的说明。
take_lock() {
  local dir=$1 who=$2
  local parent=${dir:h}
  integer n=0
  while ! mkdir "$dir" 2>/dev/null; do
    [[ -d $parent ]] || { print -u2 -r -- "锁目录父路径已不存在：$parent"; return 1; }
    if lock_stale "$dir"; then rm -rf "$dir"; continue; fi
    (( n++ == 0 )) && print -r -- "排队：$(cat "$dir/who" 2>/dev/null) 还在跑"
    sleep 10
  done
  own_lock "$dir" "$who"
}
drop_lock() { [[ $(cat "$1/pid" 2>/dev/null) == $$ ]] && rm -rf "$1"; return 0; }

# 让命令自己一个进程组和会话（hand_off 用）。
DETACH=(python3 -I -c $'import os, sys\nif os.getpgrp() != os.getpid(): os.setsid()\nos.execvp(sys.argv[1], sys.argv[1:])')

# 把脚本的后一半交给脱离出去的进程跑，自己转去等它（watch.py：转发输出、以它的退出码结束，长时间没动静先请人确认）。
# 外面多包一层子 shell，它马上退出，后一半由系统收养：不挂在派活的会话下面，会话关掉、等它的进程整棵被停都不影响它。
# 用法：hand_off <脚本> <要带过去的变量名…>；脚本开头见到 AGY_INNER 就读回变量、登记自己的进程号（rec pid $$）。
hand_off() {
  local script=$1 vars=$RUNS/$CODE.vars out=$RUNS/$CODE.out
  integer i=0
  shift
  rec out "$out"
  # 存、读两边都固定用 UTF-8：没设区域设置（C）时，zsh 存下的中文读不回原样，agy 拿到的说明会是乱码
  ( export LC_ALL=C.UTF-8; typeset -p "$@" ) > "$vars"
  ( AGY_INNER=$vars "${DETACH[@]}" zsh "$script" < /dev/null > "$out" 2>&1 & )
  until grep -q '^pid=' "$RUNS/$CODE.rec" 2>/dev/null; do
    if (( ++i > 100 )); then
      print -r -- "没能启动（$CODE），看 $out"
      rec end "$(date +%s)"; rec rc 1
      exit 1
    fi
    sleep 0.1
  done
  # AGY_IDLE 已按四级优先级确定，传给 watch.py（它通过 activity.py 读取），不影响已脱离出去的子进程
  [[ -n ${AGY_IDLE:-} ]] && export AGY_IDLE
  exec python3 -I "$AGY_SCRIPTS/watch.py" "$CODE"
}
# 后一半开头读回 hand_off 存下的变量，和存的时候一样固定用 UTF-8。
adopt() { local LC_ALL=C.UTF-8; source "$1"; }

# 有 caffeinate 时后台防闲置睡眠，绑定到运行进程 pid（结束即自动退出）；没有则静默跳过。
keep_awake() {
  local target=${1:-$$}
  command -v caffeinate >/dev/null 2>&1 || return 0
  caffeinate -i -w "$target" < /dev/null >/dev/null 2>&1 &
  return 0
}

# 同一个目录同一时间只跑一个 agy；不同目录（不同项目、不同工作目录）互不等待。
root_lock_dir() { print -r -- "$AGY_HOME/locks/root-$(print -rn -- "$1" | shasum | cut -c1-16)"; }

# 记账：时间、类型、名字、退出码、token、备注
ledger() {
  printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$(date '+%m-%d %H:%M')" "$1" "$2" "$3" "$4" "$5" >> "$STATE/ledger.tsv"
}
