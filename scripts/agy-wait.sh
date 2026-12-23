#!/bin/zsh
# 接着等一次 agy 或 codex（以及 next= 串联的审核返工链）：收到「需要确认」、看了现场像在干活时用（放后台跑）。
# 不重发旧输出，没动静的时间从现在算；它跑完、或又长时间没动静时结束，规则和 agy-run.sh 一样。
# 用法：agy-wait.sh <编号>
exec python3 -I "${0:A:h}/watch.py" "$@" --again
