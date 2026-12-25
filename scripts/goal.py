"""总清单：整件事要做的列成一张表，批次做完就打勾，看得到完成多少、还剩什么、是不是在原地打转。
老板写在 <状态目录>/goal.md，第一行标题，下面每行「- [ ] 1. 要做的事」；批次说明里写「对应总清单：1、3」，
做完这批还不能打勾的写「3（部分）」，不在总清单里的写「无」。没有 goal.md 就什么都不管。
用法：
  goal.py note <状态目录> <批次>   这一批有结论了：该打勾的打勾，记一笔账，打印总进度；
      连着几批没往前时，第一行是 stuck，后面写怎么办；没有总清单就不打印"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rework  # noqa: E402

STUCK = 3  # 连着几批没往前就停下来换办法
_ITEM_RE = re.compile(r"^(\s*(?:[-*•]\s*)?)(?:\[([ xX])\]\s*)?(\d+)[.、)]\s*(\S.*)$")
_FOR_RE = re.compile(r"(?m)^\W*对应总清单(?:\*\*)?\s*[：:]\s*(.*)$")
_PART_RE = re.compile(r"^(?:cut\d+|rest)$")


def _path(state):
    return os.path.join(state, "goal.md")


def items(state):
    """总清单的每一条：[(序号, 做完没有, 内容)]。"""
    found = (_ITEM_RE.match(line) for line in rework._read(_path(state)).splitlines())
    return [(m.group(3), (m.group(2) or " ") != " ", m.group(4).strip()) for m in found if m]


def open_items(state):
    return [no for no, done, _ in items(state) if not done]


def sealed(state):
    """总清单全做完了：之后冒出来的小毛病留到下一版，不再加批。"""
    return bool(items(state)) and not open_items(state)


def targets(brief):
    """这一批对应总清单的哪几条：{序号: 做完这批能不能打勾}；没写这一行返回 None，写「无」是空的。"""
    m = _FOR_RE.search(brief)
    if not m:
        return None
    return {n: not part for n, part in re.findall(r"(\d+)\s*([（(]部分[）)])?", m.group(1))}


def _title(state):
    m = re.search(r"(?m)^#+\s*(\S.*)$", rework._read(_path(state)))
    return m.group(1).strip().replace("\t", " ") if m else "总清单"


def _root_of(state, batch):
    """切出来的、单独清理的，都算原来那一批的。"""
    batch = rework.batch_of(state, batch)
    while "-" in batch and _PART_RE.match(batch.rsplit("-", 1)[1]):
        batch = rework.batch_of(state, batch.rsplit("-", 1)[0])
    return batch


def _finished(state, root, ended):
    """原来那一批和它切出来的、清理的都跑完了，没有遗留，也没有在等用户点头的。"""
    left, files = rework.left_names(state), os.listdir(state)
    if any(f.endswith(".ask.md") and _root_of(state, f[:-7]) == root for f in files):
        return False
    names = [f[:-3] for f in files if f.endswith(".md") and "." not in f[:-3]]
    family = [n for n in names if _root_of(state, n) == root and rework.batch_of(state, n) == n]
    return bool(family) and all(n in ended and n not in left for n in family)


def _rows(state):
    """这份总清单记过的账：[(批次, 进度或 stuck, + 或 -)]；换了总清单，以前的不算。"""
    title, out = _title(state), []
    for line in rework._read(os.path.join(state, "ledger.tsv")).splitlines():
        cols = line.split("\t")
        if len(cols) >= 6 and cols[1] == "goal" and cols[5] == title:
            out.append((cols[2], cols[3], cols[4]))
    return out


def _tick(state, nos):
    """给做完的几条打勾，返回新打勾的条数。"""
    new, out = 0, []
    text = rework._read(_path(state))
    for line in text.splitlines():
        m = _ITEM_RE.match(line)
        if m and m.group(3) in nos and (m.group(2) or " ") == " ":
            new += 1
            line = f"{m.group(1) or '- '}[x] {m.group(3)}. {m.group(4)}"
        out.append(line)
    if new:
        rework._write(_path(state), "\n".join(out) + "\n")
    return new


def show(state, added=None):
    every = items(state)
    if not every:
        return ""
    todo = [(no, text) for no, done, text in every if not done]
    head = f"总进度 {len(every) - len(todo)}/{len(every)}" + ("" if added is None else f"（这批加 {added} 条）")
    if not todo:
        return head + "，全部做完"
    rest = "；".join(f"{no} {text[:24]}" for no, text in todo[:3])
    return f"{head}，还剩 {len(todo)} 条：{rest}" + ("…" if len(todo) > 3 else "")


def note(state, batch):
    if not items(state):
        return ""
    batch, was_done = rework.batch_of(state, batch), sealed(state)
    rows = _rows(state)
    ended = {n for n, _, _ in rows} | {batch}
    hit, moved = set(), False
    for root in dict.fromkeys(_root_of(state, n) for n in ended):
        want = targets(rework._read(os.path.join(state, root + ".md"))) or {}
        if want and _finished(state, root, ended):
            hit |= {n for n, whole in want.items() if whole}
            moved = moved or root == _root_of(state, batch)
    added = _tick(state, hit)
    line, every = show(state, added), items(state)
    score = f"{sum(1 for _, done, _ in every if done)}/{len(every)}"
    rework.log(state, "goal", batch, score, "+" if moved or added else "-", _title(state))
    if sealed(state):
        return line if was_done else (
            line + f"。到这里封口：把遗留和 {os.path.join(state, 'minor.md')} 各派一批收掉就交付，"
            "之后新发现的小毛病记进 next.md 留到下一版，不再加批")
    # 从上次提醒往后数，按原来那一批合起来算
    rows, recent = _rows(state), {}
    last = max([i for i, r in enumerate(rows) if r[1] == "stuck"] or [-1])
    for name, _, sign in rows[last + 1:]:
        root = _root_of(state, name)
        recent[root] = recent.pop(root, False) or sign == "+"
    tail = list(recent.values())[-STUCK:]
    if len(tail) < STUCK or any(tail):
        return line
    rework.log(state, "goal", batch, "stuck", "-", _title(state))
    return (f"stuck\n{line}\n连着 {STUCK} 批总进度没往前，别照原样往下派，也不用问用户：先看这几批卡在同一个原因没有，"
            "用 plan.sh 重新出方案换个做法，或者把剩下的拆成更小、能单独做完的一条")


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 3 and args[0] == "note":
        msg = note(args[1], args[2])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    if msg:
        print(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
