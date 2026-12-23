#!/bin/zsh
# /agy status：按 Claude Code 会话分组看 agy、codex 在干啥。参数见 status.py 开头。
exec python3 -I "${0:A:h}/status.py" "$@"
