#!/bin/zsh
# /agy 插话（/agy tell）：给某个 agy 留话，任何会话都能用。实现见 tell.py。
exec python3 -I "${0:A:h}/tell.py" "$@"
