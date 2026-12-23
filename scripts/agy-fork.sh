#!/bin/zsh
# 负责人 agy 把大活拆给分身并行（agy 里叫 agy-fork）。每个分身有自己的工作目录和分支，互不干扰；
# 分身是新开的 agy 会话，登记在同一组里，/agy status 能看到。
# 用法（只能在 agy 运行中由负责人调用）：
#   agy-fork start <名> [<名>…]   按 <状态目录>/<本批>-<名>.md 开分身，从当前提交开始（同时最多按 AGY_MAX_WORKERS 与档位计算）
#   agy-fork wait                 等本批的分身都结束，列出每个的结果、分支和汇报
#   agy-fork clean                收掉已合并的分身（删工作目录和分支）；没合并的、有未提交改动的留着
# 整个脚本包在一对大括号里：zsh 先读完再执行，运行中改这个文件不会影响正在跑的那次。
{
set -u
SKILL=${0:A:h:h}
source "$SKILL/scripts/lib.zsh"
if [[ -z ${AGY_CODE:-} || -z ${AGY_STATE_DIR:-} || -z ${AGY_BATCH:-} || -z ${AGY_ROOT:-} ]]; then
  print "agy-fork 只能在 agy 运行中由负责人调用"; exit 2
fi
[[ ${AGY_ROLE:-} == worker ]] && { print "分身不能再拆；把这一块自己做完"; exit 2; }
LEAD=$AGY_CODE STATE=$AGY_STATE_DIR B=$AGY_BATCH ROOT=$AGY_ROOT
load_settings || exit 1
[[ -f $STATE/config.zsh ]] && source "$STATE/config.zsh"
fork_out=$(AGY_HOME=$AGY_HOME python3 -I "$SKILL/scripts/gate.py" forks "${AGY_MAX_WORKERS:-auto}" 2>/dev/null)
frc=$?
MAX="" MAX_WHY=""
if (( frc == 0 )); then
  read -r MAX MAX_WHY <<< "$fork_out"
fi
if [[ -z $MAX || $MAX == *[^0-9]* ]]; then
  if [[ -n ${AGY_MAX_WORKERS:-} && $AGY_MAX_WORKERS != *[^0-9]* ]]; then
    MAX=$AGY_MAX_WORKERS
  else
    MAX=3
  fi
  MAX_WHY=""
fi

val() { sed -n "s/^$2=//p" "$1" | tail -1; }  # 登记文件里某个键的最新值
workers() { grep -lx "parent=$LEAD" "$RUNS"/*.rec 2>/dev/null; }
running() {  # 分身还在跑：没写结束，进程还在；刚开还没登记进程的，1 分钟内也算
  local pid=$(val "$1" pid)
  [[ -n $(val "$1" end) ]] && return 1
  [[ -z $pid ]] && { [[ -n $(find "$1" -mmin -1) ]]; return; }
  kill -0 "$pid" 2>/dev/null
}
took() { integer d=$(( $2 - $1 )); if (( d < 60 )); then print "$d 秒"; else print "$(( d / 60 )) 分钟"; fi; }

case ${1:-} in
start)
  shift
  (( $# )) || { print "用法：agy-fork start <名> [<名>…]"; exit 2; }
  integer busy=0
  for f in ${(f)"$(workers)"}; do running "$f" && (( busy++ )); done
  if (( busy + $# > MAX )); then
    msg="同时最多 $MAX 个分身（现在有 $busy 个在跑"
    [[ -n $MAX_WHY ]] && msg+="，$MAX_WHY"
    msg+="）"
    print -r -- "$msg"
    exit 2
  fi
  if [[ -n $(git -C "$ROOT" status --porcelain --untracked-files=no) ]]; then
    print "当前目录有未提交的改动。先提交（只提交本任务的），分身从当前提交开始"; exit 2
  fi
  for n in "$@"; do
    [[ $n == [a-z0-9]* && $n != *[^a-z0-9-]* ]] || { print -r -- "名字只用小写字母、数字和横杠：$n"; exit 2; }
    [[ -s $STATE/$B-$n.md ]] || { print -r -- "缺少分身说明：$STATE/$B-$n.md"; exit 2; }
    [[ -e $STATE/$B-$n.json ]] && { print -r -- "名字 $n 这一批已经用过，换一个"; exit 2; }
    git -C "$ROOT" show-ref -q --verify "refs/heads/agy/$B-$n" && { print -r -- "分支 agy/$B-$n 已经存在，换个名字"; exit 2; }
  done
  base=$(git -C "$ROOT" rev-parse --short HEAD)
  mkdir -p "$AGY_HOME/wt"
  for n in "$@"; do
    wt=$AGY_HOME/wt/$LEAD-$n br=agy/$B-$n
    git -C "$ROOT" worktree add -q -b "$br" "$wt" HEAD || { print -r -- "开工作目录失败：$n"; exit 1; }
    code=$(new_code a)
    print -r -- "name=$n"$'\n'"branch=$br"$'\n'"wt=$wt"$'\n'"parent=$LEAD" >> "$RUNS/$code.rec"
    # 用新的进程会话启动：负责人的命令被收掉时，分身照样跑完
    ( cd "$wt" && unset AGY_CODE && AGY_NEW_CODE=$code AGY_ROLE=worker AGY_PARENT=$LEAD AGY_STATE=$STATE \
        python3 -I -c $'import os, sys\nif os.getpgrp() != os.getpid(): os.setsid()\nos.execvp(sys.argv[1], sys.argv[1:])' \
        zsh "$SKILL/scripts/agy-run.sh" "$B-$n" < /dev/null > "$STATE/$B-$n.run.txt" 2>&1 & )
    print -r -- "$n：分身 $code，分支 $br，工作目录 $wt"
  done
  print -r -- "都从 $base 开始。你可以自己做其中一块，做完运行 agy-fork wait 等它们。"
  ;;
wait)
  fs=(${(f)"$(workers)"})
  (( ${#fs} )) || { print "这一批没有分身"; exit 0; }
  while :; do
    integer busy=0
    for f in $fs; do running "$f" && (( busy++ )); done
    (( busy == 0 )) && break
    sleep 15
  done
  for f in $fs; do
    n=$(val "$f" name) br=$(val "$f" branch) wt=$(val "$f" wt) rc=$(val "$f" rc)
    s=$(val "$f" run) e=$(val "$f" end)
    line="$n（${f:t:r}）：exit=${rc:-没启动}"
    [[ -n $s && -n $e ]] && line+="，用时 $(took $s $e)"
    line+="，token $(val "$f" tokens)"
    if git -C "$ROOT" show-ref -q --verify "refs/heads/$br"; then
      line+="，分支 $br 比当前多 $(git -C "$ROOT" rev-list --count "HEAD..$br") 个提交"
    fi
    if [[ -d $wt ]]; then
      d=$(git -C "$wt" status --porcelain | grep -c .)
      (( d > 0 )) && line+="，工作目录还有 $d 个未提交改动（$wt）"
    fi
    print -r -- "$line"
    [[ -s $STATE/$B-$n.out.md ]] && print -r -- "  汇报：$STATE/$B-$n.out.md"
    [[ -s $STATE/$B-$n.ask.md ]] && print -r -- "  它有问题：$STATE/$B-$n.ask.md"
    [[ -z $rc ]] && print -r -- "  没启动成功，看 $STATE/$B-$n.run.txt"
  done
  print "下一步：看汇报和 git log / git diff，没问题就逐个 git merge --no-ff <分支>，解决冲突；合并完运行 agy-fork clean。"
  ;;
clean)
  for f in ${(f)"$(workers)"}; do
    n=$(val "$f" name) br=$(val "$f" branch) wt=$(val "$f" wt)
    running "$f" && { print -r -- "$n：还在跑，先不收"; continue; }
    if git -C "$ROOT" show-ref -q --verify "refs/heads/$br" && ! git -C "$ROOT" merge-base --is-ancestor "$br" HEAD; then
      print -r -- "$n：分支 $br 还没合并，留着"; continue
    fi
    if [[ -d $wt ]] && ! git -C "$ROOT" worktree remove "$wt" 2>/dev/null; then
      print -r -- "$n：工作目录有未提交改动，留着：$wt"; continue
    fi
    git -C "$ROOT" branch -q -d "$br" 2>/dev/null
    print -r -- "$n：已收掉"
  done
  git -C "$ROOT" worktree prune
  ;;
*) print "用法：agy-fork start <名>… | wait | clean"; exit 2 ;;
esac
exit 0
}
