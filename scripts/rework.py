"""一批活的返工账：返工了几轮、下一轮怎么改、返工说明怎么写、没修好的记在哪。
返工批在原批次名后面加 -fix1、-fix2…；轮数按原来那一批合起来数，换个返工批名不清零。
轮数从状态目录的 ledger.tsv 数，断网中断的不算。全程自动，不等用户。
用法：
  rework.py next <状态目录> <先返工几轮> <上限> <批次> <审核文件>
      审核没过，下一轮怎么改。第一行是 fix（照审核意见改）、replan（重新出方案换个做法）或 stop（收口）；
      stop 时没修好的记进 leftover.md，后面几行写老板怎么收口
  rework.py plan-brief <状态目录> <批次> <审核文件>   写换方案的需求，打印它的名字（给 plan.sh）
  rework.py brief <状态目录> <批次> <返工批> <fix|replan> <审核文件> [方案]   写返工说明，没出成方案就不传
  rework.py passed <状态目录> <批次>   这一批过了：从 leftover.md 划掉它，还有别的遗留就打印一行提醒
  rework.py check <状态目录> <上限> <批次…>   派活前检查，有输出就代表到上限了
  rework.py more <状态目录> <上限> <批次…>    用户专门要求接着改同一批（--more-fix）：重新数，照常派
  rework.py stop <状态目录> <上限> <批次>     旧版 agy-run.sh 的自动返工前检查：已在跑的链条用到跑完为止"""
import os
import re
import sys
import time

_TAIL_RE = re.compile(r"-(fix|cont|again|retry|redo|resume)\d*(-\d{6})?$")
_MUST_RE = re.compile(r"^(?:\*\*)?必须改(?:\*\*)?[：:]?\s*$")
_AFTER_MUST_RE = re.compile(r"^(?:\*\*)?(?:需要老板看|建议(?:（不返工）|\(不返工\))?(?:\*\*)?[：:]?\s*$)")
_LEFT_HEAD = ("# 遗留\n\n自动返工没修好的几批。计划里的批都做完后，合成一批重新出方案做一次；"
              "还剩的写进最后给用户的汇报。\n")


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _write(path, text):
    tmp = f"{path}.tmp.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _peel(state, batch):
    """去掉批次名末尾的一层返工或续做后缀，返回 (剩下的名字, 后缀种类)；剩下的名字没有批次说明就不算后缀。"""
    m = _TAIL_RE.search(batch)
    if m and os.path.exists(os.path.join(state, batch[:m.start()] + ".md")):
        return batch[:m.start()], m.group(1)
    return batch, ""


def batch_of(state, batch):
    """返工批、续做批原来是哪一批：smooth-1-fix3-fix1 是 smooth-1。"""
    kind = "?"
    while kind:
        batch, kind = _peel(state, batch)
    return batch


def round_of(state, batch):
    """这一批算哪一轮返工：断网后续做的并到原来那轮；不是返工批返回空串。"""
    while True:
        rest, kind = _peel(state, batch)
        if kind in ("fix", ""):
            return batch if kind else ""
        batch = rest


def _rows(state):
    """账本每行的 (类型, 名字, 退出码)。"""
    for line in _read(os.path.join(state, "ledger.tsv")).splitlines():
        yield tuple((line.split("\t")[1:4] + ["", "", ""])[:3])


def _note(state, batch, mark, text):
    row = (time.strftime("%m-%d %H:%M"), "rework", batch, mark, "-", text)
    with open(os.path.join(state, "ledger.tsv"), "a", encoding="utf-8") as f:
        f.write("\t".join(row) + "\n")


def history(state, batch):
    """这一批 (返工跑成了几轮, 换过方案没有)；用户专门要求接着改的，从那时重新算。"""
    batch, done, replanned = batch_of(state, batch), set(), False
    for kind, name, rc in _rows(state):
        if kind == "rework" and name == batch and rc in ("more", "replan"):
            replanned = rc == "replan"
            if not replanned:
                done.clear()
        elif kind == "agy" and rc == "0":
            rnd = round_of(state, name)
            if rnd and batch_of(state, rnd) == batch:
                done.add(rnd)
    return len(done), replanned


def must_fix(review):
    """审核文件里「必须改」一节的原文，每条下面缩进的原因、改法也带上；没有就是空列表。"""
    lines, inside = [], False
    for line in _read(review).splitlines():
        if _MUST_RE.match(line):
            inside = True
        elif inside and _AFTER_MUST_RE.match(line):
            break
        elif inside and line.strip():
            lines.append(line.rstrip())
    return [] if [x.strip() for x in lines] == ["- 无"] else lines


def _left_path(state):
    return os.path.join(state, "leftover.md")


def _left_without(text, batch):
    return re.sub(rf"(?ms)^## {re.escape(batch)}（.*?(?=^## |\Z)", "", text)


def _leave(state, batch, used, review):
    """没修好的记进 leftover.md，每条只留第一行；同一批再记就换成新的。"""
    lines = must_fix(review) or ["- 见审核文件"]
    heads = [x for x in lines if not x[0].isspace()] or lines
    text = _left_without(_read(_left_path(state)) or _LEFT_HEAD, batch).rstrip("\n")
    _write(_left_path(state), f"{text}\n\n## {batch}（{time.strftime('%m-%d %H:%M')}，返工 {used} 轮）\n"
           + "\n".join(heads) + f"\n审核：{review}\n")


def _close_text(state, batch, used, total):
    """返工到头了，老板怎么收口。"""
    n = 1
    while os.path.exists(os.path.join(state, f"{batch}-fix{n}.md")):
        n += 1
    again = (f"审核写的原因里还有没试过的可靠改法，就写 {batch}-fix{n}.md 再派一次；没有就别再返工这一批。"
             if used < total else "别再返工这一批。")
    return (f"{batch} 返工 {used} 轮还没过，没修好的记在 {_left_path(state)}（没有就补上）。不用问用户，自己收口：{again}"
            "用户用得到的功能被改坏了，先派一批退回改之前能用的样子；然后接着派后面的批。"
            "计划里的批都做完后，把遗留合成一批，重新出方案做一次；还剩的写进最后给用户的汇报。")


def next_step(state, per, total, batch, review):
    """先照审核意见返工 per 轮；还没好说明改法不对，换一次方案；再不行就收口。"""
    used, replanned = history(state, batch)
    if used < total:
        if per <= 0:
            return "stop"  # 用户关了自动返工，怎么改由老板定
        if used < per:
            return "fix"
        if not replanned:
            return "replan"
    batch = batch_of(state, batch)
    _leave(state, batch, used, review)
    return "stop\n" + _close_text(state, batch, used, total)


def _past(state, batch):
    """原来那一批和各轮返工批留下的材料，按跑的先后每批一行。"""
    names = dict.fromkeys(n for kind, n, _ in _rows(state) if kind == "agy" and batch_of(state, n) == batch)
    out = []
    for name in names:
        files = [f"{label} {p}" for label, p in ((label, os.path.join(state, name + ext)) for label, ext in (
            ("说明", ".md"), ("汇报", ".out.md"), ("审核", ".review.md"), ("改动", ".review.diff"))) if os.path.exists(p)]
        out.append(f"- {name}：" + "，".join(files))
    return out


def plan_brief(state, batch, review):
    batch = batch_of(state, batch)
    used, _ = history(state, batch)
    name, n = f"{batch}-replan", 1
    while os.path.exists(os.path.join(state, name + ".md")):
        n += 1
        name = f"{batch}-replan{n}"
    _write(os.path.join(state, name + ".md"), "\n".join([
        f"# 重新查原因、换个做法：{batch}",
        "",
        f"这一批照审核意见返工了 {used} 轮，独立审核还是没过，说明原来的改法不对。不要在它上面继续补：重新查清原因，给一种不同的做法。",
        "",
        "## 材料",
        "目标和验收标准以第一行那批的说明为准；代码就是当前工作目录里的样子。",
        *_past(state, batch),
        "",
        "## 最近一轮还没过的",
        *(must_fix(review) or [f"见 {review}"]),
        "",
        "## 方案要答清楚",
        "1. 为什么改了几轮还没好：每一轮改了什么、为什么没起作用，真正的原因在哪（指到 文件:行号）。审核说错了就直说。",
        "2. 新的做法：和前几轮有什么不同，改哪些文件、怎么改，前几轮留下的哪些改动要撤掉。",
        "3. 怎么证明改好了：跑哪条命令、量哪个数、看哪张截图，到什么程度算过。",
        "4. 哪条验收标准现在的条件做不到，或者它的量法本身不可靠：写明依据和能做到的程度，不要硬凑。",
    ]) + "\n")
    return name


def brief(state, batch, new_batch, how, review, plan=""):
    batch = batch_of(state, batch)
    used, _ = history(state, batch)
    must = must_fix(review) or ["- 请查看审核结论文件里的具体问题。"]
    finish = [
        "- 改完照每条的「验证」自己跑一遍，没达到就接着改，不要交半成品。确实做不到的，写清卡在哪、试过什么。",
        "- 跑相关测试，在当前分支本地提交（不加 AI 署名，不推送）。",
    ]
    if how == "replan":
        _note(state, batch, "replan", f"返工 {used} 轮没好，换方案：{new_batch}")
        body = [
            f"## 本批任务：返工第 {used + 1} 轮，换个做法（{batch}）",
            "",
            f"这一批返工了 {used} 轮还没过，原来的改法不管用。这一轮不沿用前几轮的思路。",
            "",
            *([f"- 编排重新查过原因，先读方案，照它做：{plan}",
               "- 方案和代码对不上的地方以代码为准，汇报里写明差在哪。方案写明现在做不到的标准，做到它说的程度就行，照实写。"]
              if plan else ["- 先重新查清原因：前几轮改了什么、为什么没起作用，再定一种不同的做法。"]),
            "- 前几轮留下的、新做法用不着的改动先撤掉。",
            *finish,
            "",
            "### 材料",
            "目标和验收标准以第一行那批的说明为准。",
            *_past(state, batch),
            "",
            "### 还没过的",
        ]
    else:
        body = [
            f"## 本批任务：返工第 {used + 1} 轮（{batch}）",
            "",
            "独立审核没通过，问题在下面「必须改」里，每条带着原因、改法和怎么算改好。",
            "",
            *(["- 上一轮照审核意见改过还是没好：先想清楚上一轮为什么没起作用，换一种改法，不要在原来的改法上继续补。"] if used else []),
            "- 先读代码核对原因。审核写得不对、或写了「没查清」的，自己查清再改，汇报里写明真正的原因；要求本身不成立的，用证据说明，不要硬改。",
            "- 从根上改，同一个原因影响到的地方一起改；无关的不要动。",
            *finish,
            "",
            f"- 原批次说明：{os.path.join(state, batch + '.md')}",
            f"- 审核结论：{review}",
            f"- 精简 diff：{re.sub(r'[.]md$', '.diff', review)}",
            "",
            "### 必须改",
        ]
    _write(os.path.join(state, new_batch + ".md"), "\n".join(
        body + must + ["", "按原固定格式汇报；上面每条都写清真正的原因、改了什么、验证结果。"]) + "\n")
    return ""


def passed(state, batch):
    path = _left_path(state)
    text = _read(path)
    left = _left_without(text, batch_of(state, batch))
    names = [x.strip() for x in re.findall(r"(?m)^## ([^（(\n]+)", left)]
    if left != text:
        if left.strip() == _LEFT_HEAD.strip():
            os.remove(path)
        else:
            _write(path, left.rstrip("\n") + "\n")
    return f"还有 {len(names)} 批没修好（{'、'.join(names)}），见 {path}：计划里的批都做完后合成一批，重新出方案做一次" if names else ""


def _full(state, total, batches):
    """要派的返工批里，哪些已经到上限：[(原来那一批, 轮数)]。新批不看。"""
    fixing = dict.fromkeys(batch_of(state, b) for b in batches if round_of(state, b))
    return [(b, n) for b, n in ((b, history(state, b)[0]) for b in fixing) if n >= total]


def check(state, total, batches):
    return "\n".join(_close_text(state, b, n, total) for b, n in _full(state, total, batches))


def more(state, total, batches):
    for batch, used in _full(state, total, batches):
        _note(state, batch, "more", f"已返工 {used} 轮，用户要求接着改")
    return ""


def stop(state, total, batch):
    used, _ = history(state, batch)
    return _close_text(state, batch_of(state, batch), used, total) if used >= total else ""


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    cmd, rest = (args or [""])[0], args[1:]
    if cmd == "next" and len(rest) == 5 and rest[1].isdigit() and rest[2].isdigit():
        msg = next_step(rest[0], int(rest[1]), int(rest[2]), rest[3], rest[4])
    elif cmd == "plan-brief" and len(rest) == 3:
        msg = plan_brief(*rest)
    elif cmd == "brief" and len(rest) in (5, 6) and rest[3] in ("fix", "replan"):
        msg = brief(*rest)
    elif cmd == "passed" and len(rest) == 2:
        msg = passed(*rest)
    elif cmd in ("check", "more") and len(rest) >= 3 and rest[1].isdigit():
        msg = {"check": check, "more": more}[cmd](rest[0], int(rest[1]), rest[2:])
    elif cmd == "stop" and len(rest) == 3 and rest[1].isdigit():
        msg = stop(rest[0], int(rest[1]), rest[2])
    else:
        print(__doc__, file=sys.stderr)
        return 2
    if msg:
        print(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
