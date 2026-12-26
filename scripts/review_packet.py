#!/usr/bin/env python3
"""拼审核提示词：规则、批次说明、汇报、静态检查、改动清单和主要源码 diff、截图路径。

审核每多翻一次文件，就要把前面的内容再付一遍，所以把该看的一次给够：
源码 diff 直接附上，小改动给全，大文件只附开头；测试、文档、生成物只列名。
清单里标出每个文件在完整 diff 里的行段，要细看就按行段读。
用法见 review.sh。"""
import argparse
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check  # noqa: E402
import goal  # noqa: E402
import lessons  # noqa: E402
import rework  # noqa: E402
import selfcheck  # noqa: E402
import session  # noqa: E402

DIFF_TOTAL = 90000  # 附上的源码 diff 总字符数，约 2.7 万 token
FILE_MIN = 1500  # 每个文件至少附这么多才有意义，文件太多时排在后面的只列名
LOW_VALUE_MAX = 3000  # 样式、文案、配置单个文件最多附这么多
LIST_MAX = 60  # 清单每类最多列几个文件
SHOTS_MAX = 30
LOW_VALUE_RE = re.compile(
    r"\.(?:css|scss|sass|less|json|ya?ml|toml|xml|plist|strings|po|html?)$|(?:^|/)(?:locales?|i18n|lang)/", re.IGNORECASE
)
COMMON_NAMES = {"index.ts", "index.tsx", "index.js", "main.go", "main.ts", "main.py", "mod.rs", "__init__.py", "types.ts"}
IMG_EXT = (".png", ".jpg", ".jpeg", ".webp")
IMG_RE = re.compile(r"[^\s`'\"()\[\],;<>]+\.(?:png|jpg|jpeg|webp)", re.IGNORECASE)


def read_limited(path, limit):
    if not path or not os.path.exists(path):
        return "（文件不存在）"
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            txt = f.read()
    except OSError:
        return "（读取失败）"
    if len(txt) > limit:
        return txt[:limit] + f"\n...（已截断，完整内容见 {path}）"
    return txt.strip() or "（为空）"


def split_diff(text):
    """按文件切开 git diff；start、end 是它在整份 diff 里的起止行（从 1 数，和读文件工具的行号一致）。"""
    out, cur = [], None
    for n, line in enumerate(text.split("\n"), 1):
        if line.startswith("diff --git "):
            cur = {"path": line.rsplit(" b/", 1)[-1], "start": n, "end": n, "lines": [], "add": 0, "del": 0, "hunk": False}
            out.append(cur)
        if cur is None:
            continue
        cur["lines"].append(line)
        if line:
            cur["end"] = n
        if line.startswith("@@"):
            cur["hunk"] = True
        elif cur["hunk"] and line[:1] in ("+", "-"):
            cur["add" if line[0] == "+" else "del"] += 1
    return out


def kind_of(path, repo):
    if check.is_excluded_diff_file(path) or check.is_generated_file(path, repo=repo):
        return "锁文件、图片和生成物"
    if check.is_test_file(path):
        return "测试"
    if check.is_doc_file(path):
        return "文档"
    return "源码"


def allot(sizes, total):
    """把总额度分给每个文件：小的给全，大的压到同一条线。"""
    out, left = {}, total
    order = sorted(sizes, key=lambda k: sizes[k])
    for n, k in enumerate(order):
        out[k] = min(sizes[k], left // (len(order) - n))
        left -= out[k]
    return out


def pick_source(files, hints, total=DIFF_TOTAL):
    """挑要附上的源码：说明和汇报点名的在前，逻辑代码在样式和配置前，其余按改动多少排。
    返回 [(文件, 附上的文本, 没附的行数)]。"""
    def rank(f):
        base = os.path.basename(f["path"])
        named = f["path"] in hints or (base in hints and base.lower() not in COMMON_NAMES)
        return (0 if named else 2) + (1 if LOW_VALUE_RE.search(f["path"]) else 0), -(f["add"] + f["del"])

    chosen = sorted(files, key=rank)[: max(1, total // FILE_MIN)]
    text = {f["path"]: "\n".join(f["lines"]).rstrip("\n") for f in chosen}
    room = allot({p: min(len(t), LOW_VALUE_MAX) if LOW_VALUE_RE.search(p) else len(t) for p, t in text.items()}, total)
    out = []
    for f in chosen:
        body, cap = text[f["path"]], room[f["path"]]
        if len(body) > cap:
            body = body[:cap].rsplit("\n", 1)[0]
        out.append((f, body, text[f["path"]].count("\n") - body.count("\n")))
    return out


def changes_block(repo, refs, full_path, hints, total=DIFF_TOTAL):
    """改动清单加主要源码 diff。refs 是 git diff 的比较对象；拿不到 diff 时返回空串。"""
    base = ("-c", "core.quotepath=false", "diff", "-U3", "-D")
    p = check._git(repo, *base, *refs)
    if p.returncode != 0 or not p.stdout.strip():
        return ""
    try:
        with open(full_path, encoding="utf-8", errors="replace") as f:
            full = f.read()
    except OSError:
        full = ""
    where = {x["path"]: (x["start"], x["end"]) for x in split_diff(full)}
    groups = {}
    for f in split_diff(p.stdout):
        groups.setdefault(kind_of(f["path"], repo), []).append(f)
    src = pick_source(groups.get("源码", []), hints, total)
    rest = {f["path"]: left for f, _, left in src}

    lines = [f"## 改动清单（完整 diff：{full_path}，行段指它在这个文件里的位置）"]
    head = full.split("diff --git ", 1)[0].strip()
    if head:
        lines.append(head)  # 改动还没提交时，完整 diff 开头列着未跟踪文件
    for kind in ("源码", "测试", "文档", "锁文件、图片和生成物"):
        fs = groups.get(kind)
        if not fs:
            continue
        note = "，下面附了 diff，没附全的标了行段" if kind == "源码" else "，没附 diff"
        lines.append(f"{kind} {len(fs)} 个{note}：")
        for f in sorted(fs, key=lambda x: -(x["add"] + x["del"]))[:LIST_MAX]:
            row = f"- {f['path']} +{f['add']} -{f['del']}"
            seg = where.get(f["path"])
            if seg and rest.get(f["path"]) != 0:
                row += "，附了一部分" if f["path"] in rest else ("，没附" if kind == "源码" else "")
                row += f"，第 {seg[0]}–{seg[1]} 行"
            lines.append(row)
        if len(fs) > LIST_MAX:
            lines.append(f"- 另有 {len(fs) - LIST_MAX} 个，见完整 diff")
    lines.append("\n## 主要源码 diff")
    for f, body, left in src:
        lines.append(body + (f"\n…（这个文件还有 {left} 行没附）" if left else ""))
    return "\n".join(lines)


def strip_stat(report):
    """静态检查里的改动文件清单和上面的改动清单重复，去掉。"""
    out, skip = [], False
    for ln in report.splitlines():
        if ln.startswith("改动文件清单："):
            skip = True
            continue
        if skip and ln.startswith("  "):
            continue
        skip = False
        out.append(ln)
    return "\n".join(out)


def find_shots(root, state, batch, texts):
    shots, seen = [], set()

    def add(p):
        real = os.path.normpath(p if os.path.isabs(p) else os.path.join(root, p))
        if real not in seen and real.lower().endswith(IMG_EXT) and os.path.isfile(real):
            seen.add(real)
            shots.append(real)

    for txt in texts:
        for m in IMG_RE.finditer(txt):
            add(m.group(0))
    for dname in (batch, f"{batch}-shots", "shots"):
        for cur, _, files in os.walk(os.path.join(state, dname)):
            for fn in sorted(files):
                add(os.path.join(cur, fn))
            if len(shots) >= SHOTS_MAX:
                break
    return shots[:SHOTS_MAX]


def ui_checklist(skill):
    """界面八问只在有截图时附上，免得审核去别处找这份清单。"""
    try:
        with open(os.path.join(skill, "references", "review.md"), encoding="utf-8") as f:
            return "## 界面八问" + f.read().split("## 界面八问", 1)[1].rstrip()
    except (OSError, IndexError):
        return ""


def cuts_block(state, batch):
    """这一批切到后面去的内容：审核照它分清「没做」和「挪到后面做」。"""
    names = rework.cuts(state, batch, fresh=False)
    if not names:
        return ""
    return "\n---\n## 已经切到后面几批的\n这些要求挪到了后面，到那一批再查，这一批没做不算问题。\n" + "".join(
        f"\n### {n}\n{read_limited(os.path.join(state, n + '.md'), 4000)}\n" for n in names)


def ask_block(state, batch):
    """干活的留下来等用户点头的事：那部分没做不算问题。"""
    text = read_limited(os.path.join(state, batch + ".ask.md"), 4000).strip()
    return text and (
        "\n---\n## 等用户点头的\n这几件事按规定不能自己做，没做不算问题，不用写进「需要老板看」；"
        "只查它有没有绕过去偷偷做了，以及不受影响的部分做完没有。\n\n" + text)


TOLD = """
---
## 干活途中收到的插话
- 「派这批活的老板」说的，是说明的补充，和说明、上一轮「必须改」对不上时以后说的为准。他让挪到别的批、别的分支去做的，这批没做不算必须改，在「需要老板看」里写一条：挪走了什么，那边要先合进哪些提交。
- 「其他会话」说的只供参考，不改变这一批要做什么。
- 用户原话要的，谁说都只能挪到后面做，不能减掉。删用户的数据、改门禁或 CI 上限、放宽白名单，插话说了也不算，仍要用户本人点头。
"""


def _settle(state, batch, code, runs):
    """干活的看过、忘了改名的插话，收进 .seen 审核才看得到；它最后一次看过以后才来的留着。"""
    inbox = os.path.join(state, batch + ".inbox.md")
    if not code or not runs or not os.path.isfile(inbox):
        return
    steps = selfcheck.load_steps(os.path.join(runs, code + ".steps"))
    looked = max([s.get("t") or 0 for s in steps if not s.get("x")
                  and re.search(rf"read-inbox|/{re.escape(batch)}\.inbox\.md$", s.get("d") or "")] or [0])
    every, at = os.path.getmtime(inbox) <= looked, time.strftime("%m-%d %H:%M", time.localtime(looked))
    parts = re.split(r"(?m)^(?=## \d\d-\d\d \d\d:\d\d from )", rework._read(inbox))
    old = [x for x in parts if every or x[3:14] <= at] if looked else []
    if not "".join(old).strip():
        return
    os.remove(inbox)
    for path, some in ((inbox + ".seen", old), (inbox, [x for x in parts if x not in old])):
        if some:
            with open(path, "a", encoding="utf-8") as f:
                f.write("".join(some))


def told_block(state, batch, code, runs):
    """插话改过这一批的范围：审核不知道的话，会把照做的退回来。返工批连原来那批收到的一起带上。"""
    _settle(state, batch, code, runs)
    rec = session.load(os.path.join(runs, code + ".rec")) if code and runs else {}
    root = rework.batch_of(state, batch)
    try:
        files = [os.path.join(state, f) for f in os.listdir(state)
                 if f.endswith((".inbox.md.read", ".inbox.md.seen")) and rework.batch_of(state, f[:-14]) == root]
    except OSError:
        return ""
    out = []
    for path in sorted(files, key=os.path.getmtime):
        text = rework._read(path)
        if len(text) > 12000:  # 后说的为准，太长时留后面的
            out.append(f"\n更早的插话见 {path}\n")
        parts = re.split(r"(?m)^## (\d\d-\d\d \d\d:\d\d) from (.+)$", text[-12000:])
        for when, src, text in zip(parts[1::3], parts[2::3], parts[3::3]):
            if src.strip() == "agyctl":
                continue  # 脚本发的用量提醒
            boss = src.strip() == "terminal" or _same_group(src, rec.get("group", ""), runs)
            out.append(f"\n### {when} {'派这批活的老板' if boss else '其他会话'}（{src.strip()}）\n{text.strip()}\n")
    return out and TOLD + "".join(out)


def _same_group(src, group, runs):
    """插话的会话和派活的是不是一组：主会话、它的侧边聊天和子会话都算。插话里只写了编号的前 8 位。"""
    folder = os.path.join(os.path.dirname(os.path.abspath(runs)), "sessions")
    if not group or not os.path.isdir(folder):
        return False
    every = {sid: session.load(os.path.join(folder, sid)) for sid in os.listdir(folder)}
    return any((s.get("host") or sid)[:8] in src.split() for sid, s in every.items() if s.get("group", sid) == group)


def said_block(state, batch):
    """用户原话：总清单和说明都是转述，漏了、偏了只有对着原话才看得出来。"""
    text = goal.said(state, batch)
    return text and "\n---\n## 用户原话（这一批要做到的）\n说明是照它写的，和它对不上的以原话为准。\n\n" + text


ACCEPT = """
---
## 这一批是成品总验收
以前的代码各批都审过，不用重审。你替用户把交付前最后一关，和上面的判定规则不一样的以这里为准：
- 逐句对照用户原话，看证据和截图判断：用户拿到手，是不是他说的那样。清单打了勾但和原话对不上的，算类别 1。
- 证据要是这次从头用一遍留下的。拿前面批次的、模拟数据充数，或者只跑了测试没真的用，算类别 4。
- 看拼起来才有的问题：入口找不找得到，前后说法和样子一不一致，一处改了别处跟没跟着变。
- 用户看得见、用得到的小毛病，这次也写进「必须改」，算类别 1：交付前只剩这一次机会。看不见的写进建议，标 `[看不见]`。
- 汇报里的「没测」：确实要真机、真实账号、付费服务的不判返工，在「需要老板看」里照写一条 `- 没测：…`；现在的条件能测却没测的，算类别 4。"""


TIDY = """
---
## 这一批是交付前收尾
只看两件事，和上面的判定规则不一样的以这里为准：
- 说明里列出来的改好没有。已经不成立的、确实做不到并写清原因的，不算没改。
- 有没有把原来能用的弄坏，有没有越权、泄漏、丢数据。
不要去找新的小毛病。碰巧看见的写进建议，会留到下一版，不为它返工，也不再另开一批；会让人用不了的照旧算必须改。"""


def book_block(root):
    """错题本：写教训时对着它，同一类错才数得到一起。"""
    text = lessons.show(root)
    return text and "\n---\n## 错题本（这个项目以前退回过的）\n又犯了的，那条「教训」照抄下面的原文。没犯的不用提。\n\n" + text


def lack_block(a):
    """脚本拿用例、步骤记录和文件核对过，补过一次还缺的证据。"""
    if a.rereview or not a.code:
        return ""
    lack = selfcheck.missing(a.state, a.batch, a.code, a.runs, a.root)
    return lack and "\n---\n## 脚本核对出来还缺的证据\n让干活的补过一次还是缺，先核实这几条：\n" + "\n".join(f"- {x}" for x in lack[:20])


def build(a):
    brief, report = read_limited(a.brief, 20000), read_limited(a.out, 20000)
    parts = [read_limited(os.path.join(a.skill, "references", "review-rules.md"), 12000)]
    parts.append(f"\n---\n## 审核档位\n{a.tier}（{a.tier_reason}）")
    tidy = rework.TIDY_RE.search(rework.batch_of(a.state, a.batch))
    if goal.is_accept(rework.batch_of(a.state, a.batch)):
        parts.append(ACCEPT)
    elif tidy:
        parts.append(TIDY)
    if a.rereview:
        prev_must = "\n".join(rework.must_fix(a.prev_review)) or "（见上一轮审核文件）"
        parts.append(
            "\n---\n## 返工后的复审（重要）\n"
            "本次只看两件事：\n"
            "1. 上一轮「必须改」的改好了没有；没改好的，先查清上次的改法为什么没起作用，再给一种不同的改法；\n"
            "2. 新改动有没有弄坏别的。\n"
            "下面的 diff 已从上一轮审核时的提交算起，不要从头再审一遍。\n\n"
            "### 上一轮必须改\n" + prev_must
        )
    parts.append(f"\n---\n## 批次说明\n路径：{a.brief}\n\n{brief}")
    parts.append(said_block(a.state, a.batch))
    if not a.rereview:
        parts.append(book_block(a.root))
    parts.append(told_block(a.state, a.batch, a.code, a.runs))
    parts.append(cuts_block(a.state, a.batch))
    parts.append(ask_block(a.state, a.batch))
    parts.append(f"\n---\n## 干活汇报\n路径：{a.out}\n\n{report}")
    parts.append(lack_block(a))
    parts.append("\n---\n## 静态检查（check.py）\n" + strip_stat(read_limited(a.check, 12000)))
    changes = changes_block(a.root, a.refs.split(), a.diff, brief + "\n" + report)
    if not changes:
        changes = f"## 代码 diff\n路径：{a.diff}\n\n" + read_limited(a.diff, 36000)
    parts.append("\n---\n" + changes)
    shots = find_shots(a.root, a.state, a.batch, (brief, report))
    parts.append("\n---\n## 截图路径\n" + ("\n".join(f"- {p}" for p in shots) if shots else "无"))
    if shots and not tidy:
        parts.append("\n" + ui_checklist(a.skill))
    if a.reviewer == "claude":
        parts.append("\n只能读文件和查资料，不能运行命令。")
    elif a.reviewer == "agy":
        parts.append("\n严格只读：不要修改、创建或删除任何文件，不要运行会改动仓库的命令。")
    return "\n".join(x for x in parts if x)


def main(argv=None):
    ap = argparse.ArgumentParser(add_help=False)
    for k in ("skill", "refs", "brief", "out", "check", "diff", "state", "root", "batch", "reviewer", "tier", "tier-reason", "prev-review", "code", "runs"):
        ap.add_argument(f"--{k}", default="")
    ap.add_argument("--rereview", action="store_true")
    print(build(ap.parse_args(argv)))


if __name__ == "__main__":
    main()
