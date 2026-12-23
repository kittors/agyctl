#!/bin/zsh
# 重活全机排队（agy 里叫 agy-heavy）：经 gate.py 按本机余量排队放行，能并行就并行，内存紧时先等；
# --solo 表示独占全机（在跑为 0 才放，它跑的时候不放别的）。gate.py 出任何意外自动退回旧单槽锁。
# 退出码就是命令自己的退出码。用法：heavy.sh [--solo] <命令> [参数…]
# 内存怎么算紧（旧锁兜底用）：压力严重（4）一直等；压力警告（2）时看 3 秒内的实时换页，明显在换页才等，最多等 10 分钟。
# 整个脚本包在一对大括号里：zsh 先读完再执行，运行中改这个文件不会影响正在跑的那次。
{
set -u
SKILL=${0:A:h:h}
source "$SKILL/scripts/lib.zsh"
USAGE="用法：agy-heavy [--solo] <命令> [参数…]  按本机余量排队放行，能并行就并行；--solo 表示独占全机。退出码是命令自己的。"
[[ ${1:-} == (-h|--help) ]] && { print -r -- "$USAGE"; exit 0; }  # 只看用法不排队
integer use_solo=0
if [[ ${1:-} == --solo ]]; then
  use_solo=1
  shift
fi
(( $# )) || { print -r -- "$USAGE"; exit 2; }

paged() { vm_stat | awk '/^(Pageouts|Swapouts):/ {gsub(/\./, "", $2); s += $2} END {print s + 0}'; }
# 返回 0 表示内存紧；$1 是已经等了几轮（每轮 30 秒）
mem_tight() {
  [[ $(uname) == Darwin ]] || return 1
  local lv a b
  lv=$(sysctl -n kern.memorystatus_vm_pressure_level 2>/dev/null) || return 1
  (( lv >= 4 )) && return 0
  (( lv >= 2 && $1 < 20 )) || return 1
  a=$(paged); sleep 3; b=$(paged)
  (( b - a > 600 ))
}

# 记进这一批的登记：在等重活队列（heavy）还是在等内存（mem），空的表示不等了。
# 等 agy 的脚本和 /agy status 靠它分清「在等别的任务」和「没动静」，前者不会被当成卡住。
note_wait() { [[ -n ${AGY_CODE:-} && -f $RUNS/$AGY_CODE.rec ]] && print -r -- "wait=$1" >> "$RUNS/$AGY_CODE.rec"; return 0; }

# 已经在别的 heavy 里面（命令里又套了 heavy）就直接跑
time_file=""
if [[ ${AGY_HEAVY_HELD:-} != 1 ]]; then
  HL=$AGY_HOME/heavy.lock
  GATE=$SKILL/scripts/gate.py
  ROOT_DIR=${AGY_ROOT:-$PWD}
  gate_pid=""
  trap '[[ -n $gate_pid ]] && kill -TERM "$gate_pid" 2>/dev/null; [[ -n $time_file ]] && rm -f "$time_file"; AGY_HOME=$AGY_HOME python3 -I "$GATE" leave $$ >/dev/null 2>&1; drop_lock "$HL"' EXIT
  trap '[[ -n $gate_pid ]] && { kill -TERM "$gate_pid" 2>/dev/null; wait "$gate_pid" 2>/dev/null; }; exit 130' INT TERM
  who=${AGY_CODE:-$(python3 -I "$SKILL/scripts/session.py" --label 2>/dev/null || print -r -- "${${AGY_GROUP:-terminal}[1,8]}")}
  note_wait "mem:$$"
  gate_args=(enter $$)
  (( use_solo )) && gate_args+=(--solo)
  gate_args+=(--root "$ROOT_DIR" -- "$@")
  AGY_HOME=$AGY_HOME python3 -I "$GATE" "${gate_args[@]}" &
  gate_pid=$!
  wait "$gate_pid"
  grc=$?
  gate_pid=""
  if (( grc >= 128 )); then
    exit $grc
  elif (( grc != 0 )); then
    note_wait "heavy:$$"
    take_lock "$HL" "$who：${${(j: :)@}[1,80]}（$(date '+%H:%M') 开始）"
    integer waited=0
    while mem_tight $waited; do
      (( waited++ == 0 )) && { print "内存紧，先等一等"; note_wait "mem:$$"; }
      sleep 30
    done
  fi
  note_wait ""
  export AGY_HEAVY_HELD=1
  integer use_time=0
  if [[ -x /usr/bin/time ]] && whence -p time >/dev/null 2>&1 && /usr/bin/time -l -o /dev/null true >/dev/null 2>&1; then
    time_file=$(mktemp "${TMPDIR:-/tmp}/agy-heavy-time.XXXXXX" 2>/dev/null || true)
    [[ -n $time_file ]] && use_time=1
  fi
  if (( use_time )); then
    if [[ -t 0 ]]; then
      /usr/bin/time -l -o "$time_file" "$@" </dev/null
    else
      /usr/bin/time -l -o "$time_file" "$@"
    fi
    rc=$?
    if (( rc != 127 && rc < 128 )) && [[ -s $time_file ]]; then
      AGY_HOME=$AGY_HOME python3 -I "$GATE" record --root "$ROOT_DIR" --time "$time_file" -- "$@" >/dev/null 2>&1 || true
    fi
    exit $rc
  fi
fi
if [[ -t 0 ]]; then
  "$@" </dev/null
else
  "$@"
fi
rc=$?
exit $rc
}
