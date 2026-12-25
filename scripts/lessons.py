"""错题本：审核退回过的错，每个项目记一本，下一批开工前带上，同样的错不再犯。
审核在每条「必须改」下面写一句「教训」；和本子里是同一类错的照抄原文，脚本就给那一条加一次。
同一个仓库的几个工作目录共用一本，放在 AGY_HOME/lessons/，可以手改。最多 16 条：犯得多的留 8 条，其余留最近的（同一天的，刚记的优先），两周没再犯的删掉。
用法：
  lessons.py show <仓库目录>              打印本子里的几条，没有就不打印
  lessons.py note <仓库目录> <审核文件>   把这次审核写的教训记进去"""
import fcntl
import hashlib
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rework  # noqa: E402

MOST, OFTEN, DAYS, LONG = 16, 8, 14, 80
_NOTE_RE = re.compile(r"^\s+(?:[-*•]\s*)?\**教训\**\s*[：:]\s*(\S.*)$")
_ROW_RE = re.compile(r"^[-*•]\s*(\S.*?)(?:（(\d+) 次，最近 (\d{4}-\d\d-\d\d)）)?\s*$")


def path_of(root):
    p = subprocess.run(["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                       capture_output=True, text=True)
    repo = os.path.realpath(p.stdout.strip() or root)
    name = os.path.basename(os.path.dirname(repo) if os.path.basename(repo) == ".git" else repo)
    home = os.environ.get("AGY_HOME") or os.path.expanduser("~/.local/state/agy")
    return os.path.join(home, "lessons", f"{name}-{hashlib.sha1(repo.encode()).hexdigest()[:6]}.md")


def rows(path):
    """[(教训, 犯过几次, 最近哪天)]；手写的没有次数，当成今天刚犯过一次。"""
    found = (_ROW_RE.match(line) for line in rework._read(path).splitlines())
    return [(m.group(1), int(m.group(2) or 1), m.group(3) or time.strftime("%Y-%m-%d")) for m in found if m]


def _key(text):
    return re.sub(r"\W+", "", text).lower()


def merge(old, new, today):
    book = {_key(t): (t, n, day) for t, n, day in old}
    for text in new:
        key = _key(text)
        if key:
            book[key] = (book[key][0], book[key][1] + 1, today) if key in book else (text, 1, today)
    since = time.strftime("%Y-%m-%d", time.localtime(time.mktime(time.strptime(today, "%Y-%m-%d")) - DAYS * 86400))
    left = [x for x in book.values() if x[2] >= since]
    often = sorted(left, key=lambda x: (x[1], x[2]), reverse=True)[:OFTEN]
    fresh = {_key(text) for text in new}  # 同一天的：这次记的排最前，其余照本子里的先后，不然新的进不来
    recent = sorted((x for x in left if x not in often), key=lambda x: (x[2], _key(x[0]) in fresh), reverse=True)
    return often + recent[:MOST - OFTEN]


def show(root):
    return "\n".join(f"- {text}" for text, _, _ in rows(path_of(root))[:MOST])


def note(root, review):
    found = (_NOTE_RE.match(line) for line in rework.must_fix(review))
    new = {_key(t): t for t in (" ".join(m.group(1).split())[:LONG] for m in found if m) if t.strip("。.") not in ("无", "没有")}
    if not new:
        return
    path = path_of(root)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "w") as lock:  # 几条线会同时写
        fcntl.flock(lock, fcntl.LOCK_EX)
        kept = merge(rows(path), new.values(), time.strftime("%Y-%m-%d"))
        rework._write(path, "\n".join([
            "# 错题本", "", "审核退回过的错，脚本自动记，派活时带给干活的和审核。可以手改：删掉不要的，加上想提醒的。", "",
            *(f"- {t}（{n} 次，最近 {day}）" for t, n, day in kept)]) + "\n")


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 2 and args[0] == "show":
        text = show(args[1])
        if text:
            print(text)
    elif len(args) == 3 and args[0] == "note":
        note(args[1], args[2])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
