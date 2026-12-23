#!/bin/zsh
# 停掉一次 agy 或 codex（确认卡死后才用），连同它的分身；停完按提示续接同一个会话，已经做的不白费。
# 只停掉等它的 Claude 后台任务不会停 agy，要停它用这个。
# 用法：agy-stop.sh <编号>
exec python3 -I "${0:A:h}/stop.py" "$@"
