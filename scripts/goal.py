"""总清单：整件事要做的列成一张表，批次做完就打勾，看得到完成多少、还剩什么、是不是在原地打转。
老板写在 <状态目录>/goal.md，第一行标题，下面每行「- [ ] 1. 要做的事」；批次说明里写「对应总清单：1、3」，
做完这批还不能打勾的写「3（部分）」，不在总清单里的写「无」。没有 goal.md 就什么都不管。
goal.md 里还有两节：「## 用户原话」一句一行，写明对应清单哪几条；「## 总验收」写全部做完后怎么从头用一遍。
清单做完后脚本自己接着排：先收遗留和看得见的小毛病（<批次>-final-tidy，只收一轮；多了分成几批，接着是 -final-tidy2、-final-tidy3…），
再把整个成品用一遍（<批次>-final-check）。
几条线并行、最后要合到一起的，每条线写一行「合到：<分支>」：这条线不做总验收，合并后在那边只做一次。
用法：
  goal.py note <状态目录> <批次>   这一批有结论了：该打勾的打勾，记一笔账，打印总进度；
      连着几批没往前时，第一行是 stuck，后面写怎么办；没有总清单就不打印
  goal.py wrap <状态目录> [<批次>]   这一批之后该不该收尾：第一行是要接着跑的批次，没有就是 -，后面是给老板看的话；
      不写批次是老板自己要做总验收
  goal.py said <状态目录> <批次>   这一批要做到的用户原话；说明里已经有的不再打印"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rework  # noqa: E402

STUCK = 3  # 连着几批没往前就停下来换办法
LIST_FREE, LIST_DAYS = 3, 3  # 最近几天派过几批以内，没有总清单也让派
_ITEM_RE = re.compile(r"^(\s*(?:[-*•]\s*)?)(?:\[([ xX])\]\s*)?(\d+)[.、)]\s*(\S.*)$")
_FOR_RE = re.compile(r"(?m)^\W*对应总清单(?:\*\*)?\s*[：:]\s*(.*)$")
_INTO_RE = re.compile(r"^[\s>*-]*合到\**\s*[：:][\s*`]*([^\s<`*][^`*]*)")
SAID, ACCEPT = "用户原话", "总验收"
_SAID_RE = re.compile(rf"^(?:(#{{2,6}}\s*)|\s*[-*•>]?\s*)\**{SAID}[^：:]*(?:[：:]\s*(.*))?$")
_FILE_RE = re.compile(r"([\w@.\-\[\]]+\.[A-Za-z]{1,6})[:：]\d")  # 小毛病里写的「DataGrid.tsx:641」
_QUOTE_RE = re.compile(r"^\s*(?:[-*•]\s*)?([「“\"].+[」”\"])\s*(?:(?:→|->|=>|[：:])\s*(.*))?$")


def _path(state):
    return os.path.join(state, "goal.md")


def _walk(text):
    """逐行走一遍，带上它在哪一节：用户原话、总验收，其余都是空串。"""
    part, level = "", 0
    for line in text.splitlines():
        m = re.match(r"^(#+)\s*(\S.*)$", line)
        if m and (not part or len(m.group(1)) <= level):
            level = len(m.group(1))
            part = next((x for x in (SAID, ACCEPT) if level > 1 and m.group(2).startswith(x)), "")
            yield "", line
        else:
            yield part, line


def _part(text, name):
    return "\n".join(line for part, line in _walk(text) if part == name).strip()


def items(state):
    """总清单的每一条：[(序号, 做完没有, 内容)]。"""
    found = (_ITEM_RE.match(line) for part, line in _walk(rework._read(_path(state))) if not part)
    return [(m.group(3), (m.group(2) or " ") != " ", m.group(4).strip()) for m in found if m]


def into(state):
    """这条线最后要合到哪；没写是空串。"""
    found = (_INTO_RE.match(line) for part, line in _walk(rework._read(_path(state))) if not part)
    return next((m.group(1).strip() for m in found if m), "")


def quotes(state):
    """用户原话：[(原话, 后面写的对应清单哪几条)]。"""
    found = (_QUOTE_RE.match(line) for part, line in _walk(rework._read(_path(state))) if part == SAID)
    return [(m.group(1), (m.group(2) or "").strip()) for m in found if m]


def is_accept(batch):
    return bool(rework._ACCEPT_RE.search(batch))


def _skipped(to):
    return re.match(r"(?:不用做|不需要)\s*[：:，,（(]?\s*\S", to)


def unlisted(state, batches):
    """没有总清单，新派的又是第 4 批以后：返回一句要补什么。只数最近几天的首批，旧活留下的不算；
    返工、续做、切出来的、清理收尾的和分身不算，派的只有这些就不拦。"""
    def first(b):
        text = rework._read(os.path.join(state, b + ".md"))
        return (text.strip() and not rework.derived(state, b, text)
                and not os.path.exists(os.path.join(state, b + ".run.txt")))  # 有 run.txt 的是分身

    new = [b for b in batches if first(b)]
    if not new or items(state) or not os.path.isdir(state):
        return ""
    ran = [f[:-5] for f in os.listdir(state) if f.endswith(".json") and "." not in f[:-5]
           and time.time() - os.path.getmtime(os.path.join(state, f)) < LIST_DAYS * 86400]
    ran = [b for b in ran if b not in new and first(b)]
    total = len(ran) + len(set(new))
    if total <= LIST_FREE:
        return ""
    return (f"{_path(state)} 里没有清单条目：最近派的连这次一共 {total} 批，超过 {LIST_FREE} 批的必须有总清单，"
            "不然看不到总进度，卡住了没人提醒，做完也不会自动收尾。现在补上再派：做完的写成 - [x] 1. …，剩下的一条一行写成 - [ ] 2. …；最后要合到别的分支的，标题下加一行「合到：<分支>」")


def gaps(state):
    """派活前看总清单缺什么：每句原话都要对上清单，还要写好最后怎么总验收。升级前就做到一半的不拦。"""
    every, said = items(state), quotes(state)
    if not every or (not said and any(done for _, done, _ in every)):
        return []
    out, nos = [], {no for no, _, _ in every}
    if not said:
        out.append(f"「{SAID}」一节（一字不改，一句一行，写成 - 「原话」→ 1、2）")
    out += [f"原话这一行没写成 - 「原话」→ 1、2：{line.strip()[:40]}" for line in _part(rework._read(_path(state)), SAID).splitlines()
            if re.match(r"\s*[-*•]\s*\S", line) and not _QUOTE_RE.match(line)]
    for text, to in said:
        hit, short = re.findall(r"\d+", to), text if len(text) <= 26 else text[:24] + "…」"
        if _skipped(to):
            continue
        if not hit:
            out.append(f"原话{short}没写对应清单哪几条（确实不用做的写「不用做：<原因>」）")
        elif set(hit) - nos:
            out.append(f"原话{short}写的第 {'、'.join(n for n in hit if n not in nos)} 条清单里没有")
    if not _part(rework._read(_path(state)), ACCEPT) and not into(state):
        out.append(f"「{ACCEPT}」一节（全部做完后怎么像用户一样从头用一遍）")
    return out


def said(state, batch):
    """这一批要做到的用户原话；说明里已经写了的返回空串。"""
    if rework.batch_of(state, batch) != batch or _said_in(rework._read(os.path.join(state, batch + ".md"))):
        return ""
    want = targets(rework._read(os.path.join(state, _root_of(state, batch) + ".md"))) or {}
    mine = [f"- {q}" for q, to in quotes(state) if not _skipped(to) and set(re.findall(r"\d+", to)) & set(want)]
    return "\n".join(mine) if quotes(state) else told(state, batch)


def _said_in(brief):
    """说明里写的用户原话：单独一节，或者一行「用户原话：……」；没有就是空串。"""
    lines = brief.splitlines()
    for i, line in enumerate(lines):
        m = _SAID_RE.match(line)
        if not m:
            continue
        out = [(m.group(2) or "").strip(" *")]
        for x in lines[i + 1:] if m.group(1) or not out[0] else ():
            if x.startswith("#") or (not m.group(1) and not x.strip()):
                break
            out.append(x)
        if "".join(out).strip():
            return "\n".join(out).strip()
    return ""


def told(state, batch):
    """派这一批的说明、或者编排拆批前的那份说明里，写的用户原话。"""
    root = _root_of(state, batch)
    names = dict.fromkeys((batch, root, re.sub(r"-\d+$", "", root)))
    return next((x for x in (_said_in(rework._read(os.path.join(state, n + ".md"))) for n in names) if x), "")


def open_items(state):
    return [no for no, done, _ in items(state) if not done]


def sealed(state):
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
    rest = ""
    while rest != batch:
        batch = rework.batch_of(state, rest or batch)
        rest = rework._CUT_RE.sub("", batch)
    return batch


def _finished(state, root, ended, left=None):
    """原来那一批和它切出来的、清理的都跑完了，没有遗留，也没有在等用户点头的。"""
    left, files = rework.left_names(state) if left is None else left, os.listdir(state)
    if any(f.endswith(".ask.md") and _root_of(state, f[:-7]) == root for f in files):
        return False
    names = [f[:-3] for f in files if f.endswith(".md") and "." not in f[:-3]]
    family = [n for n in names if _root_of(state, n) == root and rework.batch_of(state, n) == n]
    family = [n for n in family if n in ended or "-final-" not in n]  # 排好还没跑的收尾批不算没做完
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
    for part, line in _walk(rework._read(_path(state))):
        m = None if part else _ITEM_RE.match(line)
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


def _covered(state, ended, left=None):
    """跑完的这些批做完了清单哪几条：(序号, 是哪几批)。"""
    hit, roots = set(), set()
    for root in dict.fromkeys(_root_of(state, n) for n in ended):
        want = targets(rework._read(os.path.join(state, root + ".md"))) or {}
        if want and _finished(state, root, ended, left):
            hit |= {n for n, whole in want.items() if whole}
            roots.add(root)
    return hit, roots


def note(state, batch):
    if not items(state):
        return ""
    batch, was_done = rework.batch_of(state, batch), sealed(state)
    hit, roots = _covered(state, {n for n, _, _ in _rows(state)} | {batch})
    moved = _root_of(state, batch) in roots
    added = _tick(state, hit)
    line, every = show(state, added), items(state)
    score = f"{sum(1 for _, done, _ in every if done)}/{len(every)}"
    rework.log(state, "goal", batch, score, "+" if moved or added else "-", _title(state))
    if sealed(state):
        return line if was_done else line + "。清单到这里封口，不再往里加"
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


def _name(state, root):
    """总验收的名字：写好了还没跑的接着用，跑过的换个新的。返回 (名字, 是不是已经写好)。"""
    name, n = f"{root}-final-check", 1
    while os.path.exists(os.path.join(state, name + ".json")):
        n += 1
        name = f"{root}-final-check{n}"
    return name, os.path.exists(os.path.join(state, name + ".md"))


def _notes(state):
    """leftover.md 里的每一段；老板手写的备忘也一起收。"""
    return re.findall(r"(?ms)^## [^（\n]+（.*?(?=^## |\Z)", rework._read(rework._left_path(state)))


def _flaws(state):
    """攒下的看得见的小毛病，不带开头那段说明；没有就是空串。"""
    text = rework._read(os.path.join(state, "minor.md")).replace(rework._MINOR_HEAD, "").strip()
    return text if _count(text) else ""


def _count(text):
    return len(re.findall(r"(?m)^[-*•] ", text))


def _todo(state, name, left, flaws):
    """收尾要改的写成说明里的两节，遗留记下带进了哪一批。"""
    out = []
    if left:
        out += ["### 没改好的", "返工过还没好，说明原来的改法不对：先重新查清原因，换一种改法，写出能重现问题的测试再改。", "",
                *("##" + re.sub(r"(?m)^带进：.*\n?", "", x).rstrip() + "\n" for x in left)]
        for x in left:
            rework._into(state, x[3:x.index("（")], name)
    if flaws:
        out += ["### 看得见的小毛病", "已经不成立的跳过，汇报里写明。", "", re.sub(r"(?m)^### ", "#### ", flaws), ""]
    return "\n".join(out)


def _pending(state, name):
    """遗留和看得见的小毛病，挪进这一批的说明里；没有就是空串。"""
    flaws = _flaws(state)
    todo = _todo(state, name, _notes(state), flaws)
    if flaws:
        os.remove(os.path.join(state, "minor.md"))
    return todo


def _split(left, flaws):
    """要收的太多时分成几批，每批最多 TIDY_MAX 条，条数尽量平均：[(这批的遗留, 这批的小毛病)]。
    遗留一段不拆开；小毛病同一个文件的放一批，其余按原来的先后，挨着的多半是同一页面。"""
    files, most = {}, rework.TIDY_MAX
    for part in re.split(r"(?m)^(?=### )", flaws):
        head, _, body = part.partition("\n") if part.startswith("### ") else ("", "", part)
        for one in re.split(r"(?m)^(?=[-*•] )", body):
            if one.strip():
                m = _FILE_RE.search(one)
                files.setdefault(m.group(1) if m else head, []).append((head, one.strip("\n")))
    units = [(_count(x) or 1, [x], []) for x in left]
    units += [(len(x[i:i + most]), [], x[i:i + most]) for x in files.values() for i in range(0, len(x), most)]
    total = sum(size for size, _, _ in units)
    n = -(-total // most)
    while True:
        want, lots, full = -(-total // n), [([], {})], 0
        for size, notes, small in units:
            if full and (full >= want or full + size > most):
                lots.append(([], {}))
                full = 0
            full += size
            lots[-1][0].extend(notes)
            for head, one in small:
                lots[-1][1].setdefault(head, []).append(one)
        if len(lots) <= n:
            break
        n += 1  # 装不进 n 批：按多一批重新平均，不留只有几条的小尾巴
    return [(notes, "\n\n".join("\n".join([head] * bool(head) + ones) for head, ones in small.items())) for notes, small in lots]


def _tidy(state, root):
    """写好这一轮收尾的说明，返回批次名；太多就分成几批，一次写好，免得后来的又混进来。没什么要收的返回空列表。"""
    left, flaws = _notes(state), _flaws(state)
    if not left and not flaws:
        return []
    lots = [(left, flaws)] if sum(map(_count, [*left, flaws])) <= rework.TIDY_MAX else _split(left, flaws)
    names, n = [], 0
    while len(names) < len(lots):
        n += 1
        name = f"{root}-final-tidy{n if n > 1 else ''}"
        if not any(os.path.exists(os.path.join(state, name + ext)) for ext in (".md", ".json")):
            names.append(name)
    for i, (name, lot) in enumerate(zip(names, lots), 1):
        rework._write(os.path.join(state, name + ".md"), "\n".join([
            f"# 交付前收尾：{_title(state)}" + (f"（{i}/{len(lots)}）" if len(lots) > 1 else ""), "",
            "## 本批任务：下面这些交付前改完", "",
            "只改列出来的，不加新功能。对照表里每处一行，写证据；动了界面的改完截图。确实做不到的写清卡在哪、试过什么。",
            *([f"要改的多，分成 {len(lots)} 批，这是第 {i} 批；没列在这里的归别的批，不要动。"] if len(lots) > 1 else []), "",
            _todo(state, name, *lot)]))
    if flaws:
        os.remove(os.path.join(state, "minor.md"))
    return names


def _waiting(state, ended):
    """这份总清单写好了还没跑的收尾批，按序号排。ended 是有结论的批次。"""
    roots, found = {_root_of(state, n) for n in ended}, []
    for f in os.listdir(state):
        m = re.fullmatch(r"((.+)-final-tidy(\d*))\.md", f)
        if m and m.group(2) in roots and m.group(1) not in ended and not os.path.exists(os.path.join(state, m.group(1) + ".json")):
            found.append((int(m.group(3) or 1), m.group(1)))
    return [name for _, name in sorted(found)]


def _accept(state, name, todo):
    text = rework._read(_path(state))
    every, walk = quotes(state), re.sub(r"(?m)^#+\s*(.*)$", r"**\1**", _part(text, ACCEPT))
    want = [(q, f"（清单 {to}）") for q, to in every if not _skipped(to)] or [(f"「{t}」", "") for _, _, t in items(state)]
    still = open_items(state)
    rework._write(os.path.join(state, name + ".md"), "\n".join([
        f"# 总验收：{_title(state)}", "",
        "## 本批任务：像用户一样，把做好的东西从头用一遍", "",
        "各批单独都过了，现在看拼起来是不是用户要的。当自己是第一次用的用户，在最后一版代码上重新构建、重新起服务，从入口开始走，不拿前面批次的证据充数。", "",
        "- 每句原话、每条用例都要有这次自己操作出来的证据：截图、日志、数字。",
        "- 顺手看拼起来才有的问题：入口找不找得到，前后说法和样子一不一致，一处改了别处跟没跟着变，空的、出错的、窄屏的时候怎么样。",
        "- 发现不对的，用户看得见、用得到的小毛病也算，就地改好：先查清原因，补测试，单独提交；改完把受影响的步骤重走一遍，证据换成最后一版代码的。只改没做到原话的地方，不加新功能。",
        "- 要真机、真实账号、付费服务才能试的，不要写成做过：汇报里每条单独一行写「没测：<哪一步>，<为什么>，<用户怎么自己试>」。",
        "- 最后跑一次项目的全量门禁。", "",
        *([f"清单第 {'、'.join(still)} 条还没打勾，先看差在哪，能做完的做完。", ""] if still else []),
        *(["## 先改好这几处", "", todo] if todo else []),
        f"## {SAID}逐句对照", "",
        "- 用例：",
        *(f"  - 0.{n} {q}{to} → 用起来就是这样" for n, (q, to) in enumerate(want, 1)),
        "", "## 真实环境验收", "",
        walk or "- 起什么：照项目文档把最后一版起起来\n- 走哪几步：清单每一条都像用户一样走一遍",
    ]) + "\n")


def _closing(state, batch, to=""):
    """总验收做完了，给老板的话：能不能交付，还有什么要照实告诉用户。to 是这条线要合到哪，写了就还没总验收。"""
    runs = [f for f in os.listdir(state) if f.endswith(".out.md") and rework.batch_of(state, f[:-7]) == batch]
    text = "\n".join(rework._read(os.path.join(state, f)) for f in sorted(runs))
    skip = list(dict.fromkeys(m.strip() for m in re.findall(r"(?m)^[\s\-*•]*没测\**[：:]\**\s*(\S.*)$", text)))
    left, still, small = rework.left_names(state), open_items(state), rework._read(os.path.join(state, "minor.md"))
    n = _count(small)
    notes = len(re.findall(r"(?m)^## ", rework._read(rework._left_path(state)))) - len(left)
    bad = ([f"清单第 {'、'.join(still)} 条没做完"] if still else []) + (
        [f"{'、'.join(left)} 还有没改好的，见 {rework._left_path(state)}"] if left else []) + (
        [f"老板自己记的 {notes} 段还没处理，见 {rework._left_path(state)}"] if notes else []) + (
        [f"还有 {n} 条小毛病，见 {os.path.join(state, 'minor.md')}"] if n else [])
    late = len(re.findall(r"(?m)^[-*•] (?!\W*看不见)", rework._read(os.path.join(state, "next.md"))))
    done = f"这条线做完了，还没总验收，等合到 {to} 后统一做" if to else "总验收过了，可以交付"
    head = ("做到头了，还差：" + "；".join(bad) if bad else done) + (
        f"。收尾时又看到 {late} 条看得见的小毛病，没改，留到下一版（{os.path.join(state, 'next.md')}）" if late else "")
    if to:
        return (head + (f"。总验收等合到 {to} 后统一做" if bad else "")
                + "：把这条线的用户原话、总验收用例" + ("、还差的" if bad else "") + "抄进那边的 goal.md，别丢"
                + (f"。没测 {len(skip)} 条，也抄过去：" + "；".join(x[:60] for x in skip[:3]) + ("…" if len(skip) > 3 else "") if skip else ""))
    return (head + "。告诉用户时逐句对照原话：做到了没有、在哪看；" + ("还差的、" if bad else "") + "没测的照实写"
            + (f"。没测 {len(skip)} 条：" + "；".join(x[:60] for x in skip[:3]) + ("…" if len(skip) > 3 else "") if skip else ""))


def wrap(state, batch=""):
    """清单做完以后接着排什么：(批次, 给老板看的话)。每份清单自动收尾一次，做完又加了条目的再来一次。"""
    if not items(state):
        return "", ""
    rows, asked = _rows(state), not batch
    batch = rework.batch_of(state, batch or (rows[-1][0] if rows else "goal"))
    if not asked:
        ended = {n for n, _, _ in rows} | {batch}
        # 只差遗留没补好的也算做到头了：收尾批接着补
        if set(open_items(state)) - _covered(state, ended, left=())[0]:
            return "", ""
        if is_accept(batch):
            rework.log(state, "goal", batch, "accept", "+", _title(state))
            return "", _closing(state, batch)
        last = len(rows) if rework.TIDY_RE.search(batch) else max([i for i, r in enumerate(rows) if r[2] == "+" and r[1] != "accept"] or [-1])
        if any(r[1] == "accept" for r in rows[last + 1:]):
            return "", ""
    root = _root_of(state, batch)
    to = "" if asked else into(state)  # 老板自己要总验收的照做
    # 一份清单只收尾一轮：先把写好的几批跑完；收过以后又派了批，剩下的写进总验收开头，不再另排
    names = {n for n, _, _ in rows} | {batch}
    todo = _waiting(state, names) or ([] if any(rework.TIDY_RE.search(n) for n in names) else _tidy(state, root))
    if todo:
        more = f"，后面还有 {len(todo) - 1} 批" if len(todo) > 1 else ""
        return todo[0], f"清单做完了，接着收遗留和看得见的小毛病（{todo[0]}{more}）" + (f"，总验收等合到 {to} 后统一做" if to else "，再做总验收")
    if to:
        rework.log(state, "goal", batch, "accept", "+", _title(state))
        return "", _closing(state, batch, to)
    if not asked and len({n for n, _, _ in rows if not rework.TIDY_RE.search(n)}) == 1:
        # 整件事就一批：送审时已经对照原话真的用过，不再多跑一轮
        rework.log(state, "goal", batch, "accept", "+", _title(state))
        return "", _closing(state, root)
    name, ready = _name(state, root)
    if not ready:
        _accept(state, name, _pending(state, name))
    return name, f"接着做总验收（{name}）：像用户一样把成品从头用一遍，逐句对照原话"


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) == 3 and args[0] == "note":
        msg = note(args[1], args[2])
    elif len(args) == 3 and args[0] == "said":
        msg = said(args[1], args[2])
    elif len(args) in (2, 3) and args[0] == "wrap":
        name, text = wrap(*args[1:])
        msg = f"{name or '-'}\n{text}" if name or text else ""
    else:
        print(__doc__, file=sys.stderr)
        return 2
    if msg:
        print(msg)
    return 0


if __name__ == "__main__":
    sys.exit(main())
