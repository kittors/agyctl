#!/bin/sh
# 跑全部测试：几个测试文件同时跑（用例大多在等子进程），出错的文件才打印完整输出。
# 用法：sh tests/run.sh [同时跑几个，默认 4]
cd "$(dirname "$0")/.." || exit 1
LOGS=$(mktemp -d) || exit 1
export LOGS
trap 'rm -rf "$LOGS"' EXIT
for f in tests/test_*.py; do basename "$f" .py; done | xargs -n 1 -P "${1:-4}" sh -c '
  start=$(date +%s); log=$LOGS/$0.log
  if python3 -W ignore -m unittest "tests.$0" > "$log" 2>&1; then result=ok; else result=FAILED; fi
  echo "$result $0: $(grep "^Ran " "$log" | cut -d" " -f1-3), $(( $(date +%s) - start ))s"
  [ $result = ok ] || { cat "$log"; exit 1; }'
