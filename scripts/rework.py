"""一批活的返工账：返工了几轮、下一轮怎么改、返工说明怎么写、没修好的带去哪、切出去的批和小毛病记在哪。
返工批在原批次名后面加 -fix1、-fix2…；轮数按原来那一批合起来数，换个返工批名不清零。
一批太大时，干活的把放不下的切成 <批次>-cut2、-cut3…，自动排在这一批后面。
轮数从状态目录的 ledger.tsv 数，断网中断的不算。全程自动，不等用户。
用法：
  rework.py next <状态目录> <先返工几轮> <上限> <批次> <审核文件>
      审核没过，下一轮怎么改。第一行是 fix（照审核意见改）、replan（重新出方案换个做法）或 stop（收口）；
      stop 时没修好的记进 leftover.md，后面几行写老板怎么收口
  rework.py plan-brief <状态目录> <批次> <审核文件>   写换方案的需求，打印它的名字（给 plan.sh）
  rework.py brief <状态目录> <批次> <返工批> <fix|replan> <审核文件> [方案]   写返工说明，没出成方案就不传
  rework.py passed <状态目录> <批次>   这一批过了：从 leftover.md 划掉它和它补好的，还有别的遗留就打印一行提醒
  rework.py settle <状态目录> <批次> <下一批，没有就传空串> <审核文件>
      返工到头还没好，不等人，自己安排去处。第一行是 carry（写进下一批开头先补）、rest <批次>（单独排一批清理）、
      leave（清理过还没好，不严重，留在 leftover.md 接着往下跑）或 stop（交给老板收口），第二行是给老板看的一句话
  rework.py blocked <提问文件>   要等用户点头才能做的后面几批，每行一个
  rework.py must <审核文件>   审核写没写「必须改」：写了退出码是 0，没写是 1
  rework.py minor <状态目录> <批次> <审核文件>   审核提的小毛病攒进 minor.md，最后统一改
  rework.py cuts <状态目录> <批次>   这一批切出去、还没跑的批次，每行一个
  rework.py from <状态目录> <批次>   这一批接着哪次运行往下做，打印它的编号；是另一件事就不打印
  rework.py check <状态目录> <上限> <批次…>   派活前检查，有输出就代表到上限了
  rework.py more <状态目录> <上限> <批次…>    用户专门要求接着改同一批（--more-fix）：重新数，照常派
  rework.py stop <状态目录> <上限> <批次>     旧版 agy-run.sh 的自动返工前检查：已在跑的链条用到跑完为止"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

_TAIL_RE = re.compile(r"-(fix|cont|again|retry|redo|resume)\d*(-\d{6})?$")
_MUST_RE = re.compile(r"^(?:\*\*)?必须改(?:\*\*)?[：:]?\s*$")
_AFTER_MUST_RE = re.compile(r"^(?:\*\*)?(?:需要老板看|建议(?:（不返工）|\(不返工\))?(?:\*\*)?[：:]?\s*$)")
_SUGGEST_RE = re.compile(r"^(?:\*\*)?建议(?:（不返工）|\(不返工\))?(?:\*\*)?[：:]?\s*$")
_AFTER_SUGGEST_RE = re.compile(r"^(?:#|---|(?:\*\*)?[^\s\-*•].{0,12}[：:])")
_CUT_RE = re.compile(r"-(?:cut\d+|rest|final-tidy\d*|final-check\d*)$")
_LAST_RE = re.compile(r"-(rest|final-tidy|final-check)\d*$")  # 这几种还没好就不再另排清理批
_ACCEPT_RE = re.compile(r"-final-check\d*$")
TIDY_RE = re.compile(r"-final-tidy\d*$")
_UNSEEN_RE = re.compile(r"^\W*看不见")
# 审核在「必须改」每条开头写的类别：2 越权泄漏，3 丢数据，1 里写了「改坏」的是原来能用的功能被改坏
_SEVERE_RE = re.compile(r"^\W*(?:类别\s*)?[23](?!\d)|^[^\]】]*(?:改坏|越权|泄漏|丢数据)")
CARRY_MAX = 3  # 最多带这么多处进下一批，多了下一批又做不完
TIDY_MAX = 30  # 一批收尾最多改这么多条，再多容易边改边弄坏别的
LEFT_MAX = 3  # 遗留攒到这么多批就先清，不再往下跑
STILL = "遗留没补好："  # 审核用这个开头写：上一批带过来的，这一批还是没补好
_LEFT_HEAD = ("# 遗留\n\n自动返工没修好的几批。计划里的批都做完后，合成一批重新出方案做一次；"
              "还剩的写进最后给用户的汇报。\n")
_MINOR_HEAD = ("# 统一改小毛病\n\n## 本批任务：审核提过的小毛病，一次改完\n\n"
               "都不影响使用，所以攒到最后一起改。已经不成立的跳过，汇报里写明；改完截图或测试对照一遍。\n")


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
    log(state, "rework", batch, mark, "-", text)


def log(state, *cols):
    """往账本里记一行，前面自动加时间。"""
    row = (time.strftime("%m-%d %H:%M"), *cols)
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


def suggestions(review):
    """审核文件里「建议（不返工）」一节，每条一行；没有就是空列表。"""
    out, inside = [], False
    for line in _read(review).splitlines():
        if _SUGGEST_RE.match(line):
            inside = True
        elif inside and _AFTER_SUGGEST_RE.match(line):
            break
        elif inside and line.strip():
            out.append(line.rstrip())
    return [] if [x.strip() for x in out] == ["- 无"] else out


def derived(state, batch, text=""):
    """返工、续做、切出来的、清理和统一改小毛病的批：说明由脚本或干活的写，要求在原来那一批里。"""
    return bool(batch_of(state, batch) != batch or _CUT_RE.search(batch)
                or text.startswith(_MINOR_HEAD.split("\n", 1)[0]))


def minor(state, batch, review):
    """小毛病攒进 minor.md：它本身就是一份批次说明，最后改个名就能派。说过的不重复记。
    审核标了 [看不见] 的不影响用户，记进 next.md 留到下一版；没标的当成看得见。
    收尾批审出来的新毛病都进 next.md：再攒起来又要排一批收尾，收不完。"""
    seen, unseen, now = [], [], None
    for line in suggestions(review):
        if now is None or not line[0].isspace():
            now = unseen if _UNSEEN_RE.match(line) else seen
        now.append(line)
    if TIDY_RE.search(batch_of(state, batch)):
        seen, unseen = [], suggestions(review)
    for name, found in (("minor.md", seen), ("next.md", unseen)):
        path = os.path.join(state, name)
        text = _read(path) or _MINOR_HEAD
        new = [x for x in found if x not in text]
        if not new:
            continue
        head = f"### {batch_of(state, batch)}"
        text = text.rstrip("\n") + "\n"
        # 同一批的首审和复审挨着写在一个标题下
        if re.findall(r"(?m)^### .+$", text)[-1:] != [head]:
            text += f"\n{head}\n"
        _write(path, text + "\n".join(new) + "\n")
    return ""


def cuts(state, batch, fresh=True):
    """这一批切出去的批次，按序号排；fresh 只要还没跑过的。切出来的不再往下切，免得没完没了。"""
    batch, found = batch_of(state, batch), []
    if _CUT_RE.search(batch) or not os.path.isdir(state):
        return []
    for name in os.listdir(state):
        m = re.fullmatch(rf"({re.escape(batch)}-cut(\d+))\.md", name)
        if m and os.path.getsize(os.path.join(state, name)) and not (
                fresh and os.path.exists(os.path.join(state, m.group(1) + ".json"))):
            found.append((int(m.group(2)), m.group(1)))
    return [name for _, name in sorted(found)]


def source(state, batch):
    """这一批接着哪次运行往下做：返工、续做、清理、切出来的，都跟同一批活里最近跑过的那次，优先级照它的。
    另一件事是空串；收尾和总验收管的是整份清单，也不算。"""
    def work(name):
        while True:
            rest = re.sub(r"-(?:cut\d+|rest)$", "", batch_of(state, name))
            if rest == name:
                return name
            name = rest

    root = work(batch)
    if root == batch:
        return ""
    for line in reversed(_read(os.path.join(state, "ledger.tsv")).splitlines()):
        cols = line.split("\t")
        if len(cols) > 5 and cols[1] == "agy" and cols[2].startswith(root) and work(cols[2]) == root:
            return cols[5].split(" ")[0]
    return ""


def _left_path(state):
    return os.path.join(state, "leftover.md")


def left_names(state, text=None):
    """leftover.md 里还没补好的批次。只认 _left_put 写的标题，老板手写的备忘不算批次。"""
    return re.findall(r"(?m)^## ([^（\s]+)（\d\d-\d\d \d\d:\d\d，", _read(_left_path(state)) if text is None else text)


def _left_put(text, batch, how, lines, review):
    return (text.rstrip("\n") + f"\n\n## {batch}（{time.strftime('%m-%d %H:%M')}，{how}）\n"
            + "\n".join(lines) + f"\n审核：{review}\n")


def _left_settle(state, text, batch):
    """这一批有结论了：划掉它自己的，还有上一批带给它补的；审核说还没补好的留下，不再往后带。"""
    def one(m):
        into = re.search(r"(?m)^带进：(.+)$", m.group(0))
        if m.group(1) != batch and into and into.group(1).strip() == batch:
            carried.append(m.group(1))
            return ""
        return "" if m.group(1) == batch else m.group(0)

    carried = []
    text = re.sub(r"(?ms)^## ([^（\n]+)（.*?(?=^## |\Z)", one, text)
    review = os.path.join(state, batch + ".review.md")  # 带来的写在首批说明里，首审查过一遍
    still = [x.strip() for x in _read(review).splitlines() if STILL in x]
    if carried and still:
        text = _left_put(text, carried[0], f"带进 {batch} 补过一次还没好", still, review)
    return text


def _leave(state, batch, used, review):
    """没修好的记进 leftover.md，每条只留第一行；同一批再记就换成新的。"""
    lines = must_fix(review) or ["- 见审核文件"]
    heads = [x for x in lines if not x[0].isspace()] or lines
    text = _left_settle(state, _read(_left_path(state)) or _LEFT_HEAD, batch)
    _write(_left_path(state), _left_put(text, batch, f"返工 {used} 轮", heads, review))


def severe(must):
    """「必须改」里有没有不能带着往下走的：越权泄漏、丢数据、原来能用的功能被改坏。"""
    heads = [re.sub(r"^\s*(?:[-*•]\s|\d+[.、)])?[\s*]*", "", x) for x in must if not x[0].isspace()]
    return any(x[:1] in "[【类" and _SEVERE_RE.search(x) for x in heads if x)


def _into(state, batch, nxt):
    """在遗留里记下这一批的带去哪了，那一批过了就一起划掉。"""
    def mark(m):
        return re.sub(r"(?m)^带进：.*\n?", "", m.group(0)).rstrip("\n") + f"\n带进：{nxt}\n\n"

    left = _read(_left_path(state))
    if left:
        left = re.sub(rf"(?ms)^## {re.escape(batch)}（.*?(?=^## |\Z)", mark, left, count=1)
        _write(_left_path(state), left.rstrip("\n") + "\n")


def _carry(state, batch, nxt, review, must):
    """没改好的写进下一批说明的开头先补。每处只带一次。"""
    path = os.path.join(state, nxt + ".md")
    text, head = _read(path), f"## 先补上一批没改好的（{batch}），单独提交"
    if head not in text:
        title, _, rest = text.lstrip("\n").partition("\n")
        _write(path, "\n".join([
            title,
            "",
            head,
            "",
            "这几处返工过还没好。先想清楚上次为什么没起作用，换一种改法；先写出能重现问题的测试，再改到通过。"
            "只改这几处，补完再做本批的任务。还是补不好就别耗着：写清卡在哪、试过什么，接着做后面的。",
            f"审核结论：{review}",
            "",
            *must,
            "",
            rest.lstrip("\n"),
        ]))


def _rest(state, batch, review, must):
    """单独排一批，只清理这一批没改好的，返回它的名字。"""
    name = f"{batch}-rest"
    n = sum(1 for x in must if not x[0].isspace())
    _write(os.path.join(state, name + ".md"), "\n".join([
        f"# 清理 {batch} 没改好的 {n} 处",
        "",
        "## 本批任务：只修下面几处，每处单独提交",
        "",
        "返工过还没好，说明原来的改法不对。先重新查清原因，换一种改法；先写出能重现问题的测试，再改到通过。",
        "原来能用的功能被改坏了，一时修不好就先退回改之前能用的样子。只改这几处，确实做不到的写清卡在哪、试过什么。",
        "",
        f"- 原批次说明：{os.path.join(state, batch + '.md')}",
        f"- 审核结论：{review}",
        "",
        "### 必须改",
        *must,
        "",
        "按原固定格式汇报，对照表里上面每处一行。",
    ]) + "\n")
    return name


def settle(state, batch, nxt, review):
    """返工到头还没好的，去哪接着补。少而不严重的带进下一批，多的、严重的、没有下一批的单独清理一批。"""
    batch, must = batch_of(state, batch), must_fix(review)
    if not must:
        return "stop"
    n = sum(1 for x in must if not x[0].isspace())
    last = _LAST_RE.search(batch)
    if last:  # 清理、收尾、总验收过一次还没好，不再清理第二次
        if severe(must) or (last.group(1) == "rest" and len(left_names(state)) >= LEFT_MAX):
            return "stop"
        return f"leave\n{batch} 清理过还有 {n} 处没好，不影响使用，记在 {_left_path(state)}，接着往下跑"
    if nxt and n <= CARRY_MAX and not severe(must) and _read(os.path.join(state, nxt + ".md")).strip():
        _carry(state, batch, nxt, review, must)
        _into(state, batch, nxt)
        return f"carry\n{batch} 返工后还有 {n} 处没过，已写进 {nxt} 的开头先补"
    name = f"{batch}-rest"
    if os.path.exists(os.path.join(state, name + ".json")):
        return "stop"  # 已经清理过
    _rest(state, batch, review, must)
    _into(state, batch, name)
    return f"rest {name}\n{batch} 返工后还有 {n} 处没过，单独排了 {name} 先清理"


def _close_text(state, batch, used, total):
    """返工到头了，老板怎么收口。"""
    n = 1
    while os.path.exists(os.path.join(state, f"{batch}-fix{n}.md")):
        n += 1
    again = (f"审核写的原因里还有没试过的可靠改法，就写 {batch}-fix{n}.md 再派一次；没有就别再返工这一批。"
             if used < total else "别再返工这一批。")
    return (f"{batch} 返工 {used} 轮还没过，没修好的记在 {_left_path(state)}（没有就补上）。不用问用户，自己收口：{again}"
            "用户用得到的功能被改坏了，先派一批退回改之前能用的样子；还有后面的批，就把审核的「必须改」写在下一批说明开头先补，接着派。"
            "计划里的批都做完后，把遗留合成一批，重新出方案做一次；还剩的写进最后给用户的汇报。")


def next_step(state, per, total, batch, review):
    """先照审核意见返工 per 轮；还没好就收口，由下一批开头补。上限比 per 大时，中间再换一次方案。"""
    used, replanned = history(state, batch)
    if _ACCEPT_RE.search(batch_of(state, batch)):  # 总验收最多两轮：用一遍，改一次再验
        per, total = min(per, 1), 1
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
    import goal  # goal 也要用这里的函数，放在里面免得互相等
    path = _left_path(state)
    text = _read(path)
    left = _left_settle(state, text, batch_of(state, batch))
    names = left_names(state, left)
    if left != text:
        if left.strip() == _LEFT_HEAD.strip():
            os.remove(path)
        else:
            _write(path, left.rstrip("\n") + "\n")
    if goal.items(state):
        return ""  # 有总清单的由脚本收尾，不用老板另派
    notes = []
    if names:
        notes.append(f"还有 {len(names)} 批没修好（{'、'.join(names)}），见 {path}：计划里的批都做完后合成一批，重新出方案做一次")
    small = os.path.join(state, "minor.md")
    n = len(re.findall(r"(?m)^[-*•] ", _read(small)))
    if n:
        how = ("把它改名成 <名>-final-tidy.md 派一批统一改" if n <= TIDY_MAX else
               f"按页面切成 <名>-final-tidy.md、<名>-final-tidy2.md…，同一个文件的放一批，每批最多 {TIDY_MAX} 条，一次连着派")
        notes.append(f"攒了 {n} 条小毛病，见 {small}：交付前要改完，计划里的批都做完后{how}，只改一次")
    return "\n".join(notes)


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
    elif cmd == "blocked" and len(rest) == 1:
        found = re.findall(r"(?m)^\W*挡住[：:]\s*(.*)$", _read(rest[0]))
        msg = "\n".join(re.findall(r"[\w.-]+", " ".join(found)))
    elif cmd == "must" and len(rest) == 1:
        return 0 if must_fix(rest[0]) else 1
    elif cmd == "settle" and len(rest) == 4:
        msg = settle(*rest)
    elif cmd == "minor" and len(rest) == 3:
        msg = minor(*rest)
    elif cmd == "cuts" and len(rest) == 2:
        msg = "\n".join(cuts(*rest))
    elif cmd == "from" and len(rest) == 2:
        msg = source(*rest)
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
