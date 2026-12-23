#!/bin/zsh
# 兼容转发：出方案脚本已改名为 plan.sh，支持 agy / codex / claude。
exec zsh "${0:A:h}/plan.sh" "$@"
