#!/usr/bin/env python3
"""交活前自查：干活的做完、送审之前，脚本先不花 token 查一遍，再让同一个会话把会被打回的地方找出来改掉。
首批被打回一次，要多花一轮返工和一次审核；自查用的是便宜的干活模型，只在值得查的时候做一次。
汇报里有哪条要求没写证据、真实环境没走，不管自查开没开都要先补上才送审。
用例由老板或编排写在批次说明里，这里只拿它和步骤记录去对，不信干活的自己说达标。

用法：
  python3 -I selfcheck.py prompt <状态目录> <批次> <编号> <登记目录> <仓库> [<开工前的提交> [full|evidence]]
      打印给干活模型的自查说明；不用查就什么都不打印。evidence 只看缺不缺证据（自查关着时用）
  python3 -I selfcheck.py brief <状态目录> <批次…>
      派活前检查说明写没写用例和真实环境验收，缺了每批打印一行
  python3 -I selfcheck.py merge <自查前的结果.json> <结果.json> <退出码>
      自查没跑成就退回自查前的结果；打印这次自查用了多少 token
"""
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check  # noqa: E402
import cmdparse  # noqa: E402
import goal  # noqa: E402
import rework  # noqa: E402

MAX_FOUND = 12
# 汇报里自己承认没做到的说法
GAP_RE = re.compile(
    r"没达到|未达到|没有达到|没跑|未跑|没有跑|没重跑|未重跑|没有重跑|没测|未测|没有测|没做完|未完成|没通过|未通过|没过"
    r"|待后续|留到|\bnot (?:met|run|done|tested|verified)\b|\bfail(?:s|ed|ing)?\b|\bskipped\b",
    re.I,
)
# 汇报固定格式第 6 项的小标题，每份汇报都有，不是真的没做完
GAP_TITLE = "没做完或拿不准的地方"
# 说的是「没有失败」「0 failed」「fail 0」，不算
_NONE = r"(?:fail(?:s|ed|ures?)?|skip(?:s|ped)?)"
GAP_OK_RE = re.compile(rf"\b(?:0|no) {_NONE}\b|\b{_NONE}\s*[:=]?\s*0\b|没有(?:失败|跳过)", re.I)
# 对照表里这些不算证据
NO_PROOF_RE = re.compile(r"^(?:[-—–/\s]*|无|没有|暂无|待补|待测|未测|没测|略|todo|n/?a)$", re.I)
LIVE = "真实环境"
LIVE_RE = re.compile(rf"^(?:\d+[.、)]\s*)?{LIVE}(?:验收)?\s*[：:]\s*(.*)$")
# 「无头浏览器打开……」「不需要登录就能……」是真走了，不算
LIVE_SKIP_RE = re.compile(r"^(?:(?:不适用|不需要|无|没有|跳过|n/?a)(?=$|[，。；：、,.;:\s（(])|没走|没跑|未跑|未走|没做|未做|-*$)", re.I)
CASE_HEAD_RE = re.compile(r"^(\s*)(?:[-*•]\s*|(#+)\s*(?:[^\s：:]{0,12}(?=用例))?)?(?:\*\*)?用例(?:\*\*)?\s*(?:([\d.]*\d)\s*)?(?:[（(][^）)]*[）)]\s*)?(?:\*\*)?(?:[：:]\s*(.*))?$")
CASE_NO_RE = re.compile(r"^(\d+(?:\.\d+)+)(?!\d)[.、)：:]?\s*")
IMG_RE = re.compile(r"[^\s`'\"()（）\[\]，、；;,<>|：]+\.(?:png|jpe?g|webp)\b", re.I)
# 改这些不影响测试结果，不用重跑
NOT_CODE_EXT = {".md", ".txt", ".log", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg", ".json", ".jsonl", ".csv"}
EDIT_RE = re.compile(r"(?:^|_)(?:edit_file|write_file|apply_edits|replace_file_content|write_to_file)\s+(.+)$")


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _load(path):
    try:
        d = json.loads(_read(path) or "{}")
    except ValueError:
        return {}
    return d if isinstance(d, dict) else {}


def _write(path, d):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(json.dumps(d, ensure_ascii=False))
    os.replace(tmp, path)


def _rec(path):
    d = {}
    for line in _read(path).splitlines():
        k, sep, v = line.partition("=")
        if sep:
            d[k] = v
    return d


def _cut(s, n=160):
    s = " ".join(s.split())
    return s if len(s) <= n else s[: n - 1] + "…"


def report_of(d):
    """结果里的汇报正文，和 agy-run.sh 写 out.md 时取的是同一段。"""
    last = (d.get("last_response") or "").strip()
    return last if len(last) >= 80 else (d.get("response") or "")


def load_steps(path):
    """步骤文件里同一步会记几行（开始、补说明、结束），合成一条。"""
    out = {}
    for line in _read(path).splitlines():
        try:
            j = json.loads(line)
        except ValueError:
            continue
        if isinstance(j, dict) and "i" in j:
            out.setdefault(str(j["i"]), {}).update(j)
    for s in out.values():
        if s.get("c") == 75 or (s.get("o") or "").startswith("这条命令没有执行"):
            s.pop("test", None)  # agy-heavy 先送插话，没有跑
            s.pop("tests", None)
    return list(out.values())


def gaps(report):
    """汇报里自己写了没做到、没跑、没过的几行。"""
    found = []
    for line in report.splitlines():
        s = line.strip(" -*•\t")
        if s and GAP_RE.search(GAP_OK_RE.sub("", s.replace(GAP_TITLE, ""))):
            found.append("汇报里写着：" + _cut(s))
    return found


def _plain(s):
    return re.sub(r"[*`]", "", s).strip(" -•\t")


def proof_rows(report):
    """汇报里「要求 | 证据 | 结果」对照表的每一行：[(要求, 证据)]；没有这张表返回 None。"""
    rows, cols = None, None
    for line in report.splitlines():
        s = line.strip()
        if not s.startswith("|"):
            cols = None
            continue
        cells = [_plain(x) for x in re.split(r"(?<!\\)\|", s.strip("|"))]
        if cols is None:
            names = ["要求" in c or "标准" in c for c in cells], ["证据" in c for c in cells]
            cols = tuple(n.index(True) for n in names) if all(any(n) for n in names) else ()
            if cols and rows is None:
                rows = []
        elif cols and not re.fullmatch(r"[\s|:\-]*", s):
            rows.append(tuple(cells[c] if c < len(cells) else "" for c in cols))
    return rows


def needs_live(brief):
    """说明里有「真实环境验收」一节，而且没写不需要。"""
    m = re.search(rf"(?ms)^#+[^\n]*{LIVE}验收[^\n]*\n(.*?)(?=^#|\Z)", brief)
    return bool(m) and bool(m.group(1).strip()) and not LIVE_SKIP_RE.match(_plain(m.group(1).strip()))


def cases(brief):
    """说明里的用例：[(编号, 内容)]，没编号的编号是空串。

    认「- 用例：做什么 → 看到什么」「- 用例 1.1：…」，也认「用例：」或「### 用例」下面逐条列的。
    """
    out, head = [], None  # head：正在收的那一节 (缩进, 是不是标题)
    for line in brief.splitlines():
        m = CASE_HEAD_RE.match(line)
        if m:
            indent, title, no, text = len(m.group(1)), bool(m.group(2)), m.group(3) or "", _plain(m.group(4) or "")
            head = (indent, title)
            if text:
                n = CASE_NO_RE.match(text)
                out.append((no or (n.group(1) if n else ""), text[n.end():] if n and not no else text))
            continue
        if head is None or not line.strip():
            continue
        item = re.match(r"^(\s*)(?:[-*•]|\d+[.、)](?=\s)|\d+(?:\.\d+)+)\s*", line)
        if line.startswith("#") or (not head[1] and len(line) - len(line.lstrip()) <= head[0]):
            head = None  # 到了下一节，或者回到同级的下一项
        elif item:
            text = _plain(re.sub(r"^\s*[-*•]\s*", "", line))
            n = CASE_NO_RE.match(text)
            out.append((n.group(1) if n else "", text[n.end():] if n else text))
    return out


def _before_upgrade(path):
    """升级前就写好的说明：那时没有这条要求。一批批排着的，不能因为升级停在半路。"""
    try:
        st = os.stat(path)
        # 排着的时候开头可能被补过内容，能看到新建时间就用新建时间
        return getattr(st, "st_birthtime", st.st_mtime) < os.stat(__file__).st_mtime
    except OSError:
        return False


def brief_gaps(state, batch):
    """派活前看说明缺什么。返工、续做、切出来的、清理和统一改小毛病的批，要求在别处，不查。"""
    path = os.path.join(state, batch + ".md")
    text = _read(path)
    if not text.strip() or rework.derived(state, batch, text) or _before_upgrade(path):
        return []
    miss = []
    if not cases(text):
        miss.append("用例")
    if not re.search(rf"(?m)^#+[^\n]*{LIVE}验收", text) and not re.search(rf"(?m)^\W*{LIVE}(?:验收)?\s*[：:]", text):
        miss.append(f"「{LIVE}验收」一节")
    if goal.open_items(state) and goal.targets(text) is None:
        miss.append("「对应总清单：<序号>」（不在总清单里的写「无」）")
    if not goal.items(state) and not goal.told(state, batch):
        miss.append("「用户原话」一节（一字不改；要分几批做的写进 goal.md）")
    return miss


def _made_of(proof, steps, root, dirs):
    """证据里写的测试和截图是不是真有：测试要在最后一次改代码之后跑过，截图文件要在。"""
    out, edited = [], _last_edit(steps)[0]
    after = [s for s in steps if s.get("test") and (s.get("t") or 0) >= edited]
    ran = {n for s in after for n in s.get("tests") or []}
    # 整套一起跑的记录里没有文件名，跑过整套就不挑单个的；分身跑的记在分身那里
    if steps and not any("agy-fork" in (s.get("d") or "") for s in steps) and not any(not s.get("tests") for s in after):
        out += [f"测试 {n} 在最后一次改代码之后没见跑过" for n in cmdparse.test_files(proof) if n not in ran]
    for p in dict.fromkeys(IMG_RE.findall(proof)):
        spots = [p] if os.path.isabs(p) else [os.path.join(d, p) for d in dirs]
        # 只写了文件名、又不知道在哪个目录的，说不准，不冤枉它
        if (os.path.dirname(p) or len(dirs) > 1) and root and not any(os.path.exists(x) for x in spots):
            out.append(f"截图 {p} 不存在")
    return out


def _dirs(root, text):
    """仓库根目录，加上汇报和说明里写到的目录。"""
    out = [root] if root else []
    for x in re.findall(r"[\w@.~+-]*/[\w@.~+/-]*", text):
        d = os.path.join(root, os.path.expanduser(x))
        d = d if os.path.isdir(d) else os.path.dirname(d)
        if os.path.isdir(d) and d not in out:
            out.append(d)
    return out[:40]


def unproved(brief, report, steps=(), root="", moved=()):
    """汇报里缺的证据：每条用例对应什么、测试和截图是不是真有、真实环境走没走。moved 是切到后面几批的用例。"""
    rows, out = proof_rows(report), []
    if not rows:
        out.append("没有对照表：本批每条用例一行，写「要求 | 证据 | 结果」")
    else:
        gone, dirs = {n for n, _ in moved if n}, _dirs(root, report + "\n" + brief)
        todo = [(n, t) for n, t in cases(brief) if n not in gone and not LIVE_SKIP_RE.match(t)]
        for n, text in todo:
            if n and not any(re.search(rf"(?<![\d.]){re.escape(n)}(?!\.?\d)", want) for want, _ in rows):
                out.append(f"对照表里没有用例 {n}：{_cut(text, 80)}")
        plain = len([1 for n, _ in todo if not n]) - len([1 for n, _ in moved if not n])
        if len(rows) < plain:
            out.append(f"说明里有 {plain} 条用例，对照表只有 {len(rows)} 行：一条用例一行，不要合并")
        for want, proof in rows:
            if NO_PROOF_RE.match(proof):
                out.append(f"这条没写证据：{_cut(want, 90)}")
            else:
                out += [f"「{_cut(want, 40)}」的证据对不上：{x}" for x in _made_of(proof, steps, root, dirs)]
    live = next((m.group(1).strip() for m in map(LIVE_RE.match, map(_plain, report.splitlines())) if m), None)
    if live is None or not live:
        out.append(f"没写「{LIVE}：」这一行：起了什么、怎么操作、看到什么、证据在哪；不适用就写「不适用：<原因>」")
    elif needs_live(brief) and LIVE_SKIP_RE.match(live):
        out.append(f"说明要求做{LIVE}验收，汇报写的是「{_cut(live, 60)}」：照说明里的步骤真走一遍")
    return out


def unrun(brief, steps):
    """说明里点名、却没见跑过的测试文件。"""
    ran = {n for s in steps for n in s.get("tests") or []}
    miss = [n for n in cmdparse.test_files(brief) if n not in ran]
    if not miss:
        return []
    more = f" 等 {len(miss)} 个" if len(miss) > 6 else ""
    return [f"说明点名、但没见单独跑过的测试：{'、'.join(miss[:6])}{more}（已经在整套里跑过的不用管）"]


def _last_edit(steps):
    """最后一次改代码的 (时间, 文件名)；没改过是 (0, "")。"""
    edited, name = 0, ""
    for s in steps:
        m = EDIT_RE.search(s.get("d") or "")
        if not m or s.get("x"):
            continue
        path = re.sub(r"\s*\(\+\d+\)$", "", m.group(1)).strip()
        if os.path.splitext(path)[1].lower() in NOT_CODE_EXT or "/.agy/" in path:
            continue
        if (s.get("t") or 0) > edited:
            edited, name = s["t"], os.path.basename(path)
    return edited, name


def stale(steps):
    """最后一次改代码以后没再跑过测试。"""
    edited, name = _last_edit(steps)
    tested = max([s.get("t") or 0 for s in steps if s.get("test")] or [0])
    if not edited or not tested or tested >= edited:
        return []
    at = time.strftime("%H:%M", time.localtime(edited))
    return [f"最后一次改代码（{at}，{_cut(name, 60)}）以后没见再跑测试"]


def facts(chk):
    """静态检查里审核一定会问的几项。"""
    out = []

    def add(items, text):
        if items:
            head = "、".join(_cut(str(x), 90) for x in items[:3])
            out.append(f"{text}：{head}" + (f" 等 {len(items)} 处" if len(items) > 3 else ""))

    add([f"{x.get('commit')} {x.get('line')}" for x in chk.get("ai_signatures") or []], "提交信息里有 AI 署名")
    add(chk.get("ci_gate_files"), "动了 CI 或门禁文件")
    add([f"{x.get('file')} {x.get('line', '')}" if isinstance(x, dict) else x for x in chk.get("deleted_assertions") or []],
        "删掉了测试断言")
    add([f"{x.get('file')} {x.get('line', '')}" if isinstance(x, dict) else x for x in chk.get("added_skips") or []],
        "新加了跳过测试")
    add(chk.get("uncommitted"), "还有没提交的文件")
    return out


def build(brief_path, base, found):
    diff = f"`git diff {base[:10]}..HEAD`" if base else "本批的 git diff"
    lines = [
        "交活前自查，做完这一步就送审。先别当作者，换到审核的位置，把会被打回的地方找出来改掉，再交汇报。",
        "",
        "首批被打回，原因基本是下面四类。逐类查，打开代码核对，不要凭印象：",
        f"1. 验收标准：重读本批说明（{brief_path}），一条条对。每条都要有最后一版代码上的证据；没跑、没过、没量的，现在补上。",
        "2. 操作场景：这批改过的每个交互，按代码走一遍。连着做两次、来回切换两个对象、返回再进来，前一个的状态、草稿、历史记录会不会串或丢；"
        "做到一半数据刷新、断网、失败后重试会怎样；内容很多、很长、为空，最窄和最宽时能不能滚动、会不会盖住；"
        "只用键盘、只用手指行不行；没权限的人看到什么；把已有内容清空再保存行不行。",
        f"3. 原来有的：看 {diff} 里删掉和改名的东西（元素、类名、文案、接口、配置），逐个搜还有谁在用，测试脚本也算，一起改好。"
        "原来能做的事一件不能少，旧写法不留两份。",
        "4. 测试：新断言放在改之前的代码上要会失败；不放宽、不跳过、不改口径。"
        "有没过的，找出真正原因改掉，再跑到通过：同一个用例失败两次就不是机器忙，多半是把首次加载、动画、排队的时间算进了断言的等待时间；"
        "没有开工前也失败的证据，就当成是自己改坏的。",
    ]
    if found:
        lines += ["", "脚本已经查到这些，先处理："]
        lines += ["- " + x for x in found[:MAX_FOUND]]
        if len(found) > MAX_FOUND:
            lines.append(f"- 另有 {len(found) - MAX_FOUND} 条同类的，一起看")
    lines += [
        "",
        "限制：只改本批范围里的。以看代码为主，只重跑改到的那几个测试；已经通过的整套不再跑，没通过的改好后再跑一遍。没动界面就不重拍图。"
        "不提问，拿不准的写进汇报第 6 项。改完提交。",
        "最后按规定格式重写完整汇报：它会替换上一份，前面做过的也要写全。自查的过程不用写，只写结果。没什么要改，也要写完整汇报。",
    ]
    return "\n".join(lines)


def build_proof(brief_path, lack):
    """只补证据的说明。比整套自查短得多：汇报写全了就用不着它。"""
    lines = [
        "交活前补证据，补齐就送审。独立审核只认证据，下面这些现在交上去会被打回：",
        "",
        *("- " + x for x in lack[:MAX_FOUND]),
        *([f"- 另有 {len(lack) - MAX_FOUND} 条同类的，一起补"] if len(lack) > MAX_FOUND else []),
        "",
        f"对着本批说明（{brief_path}）一条条补：没测过的先写测试再跑，没走过的现在真走一遍；发现问题就改好再交，改了代码要提交。"
        "已经有证据的不重做。不要把没做的写成做了：确实做不到的，结果写「没达到」，写清卡在哪、试过什么。",
        "最后按规定格式重写完整汇报：它会替换上一份，前面做过的也要写全。",
    ]
    return "\n".join(lines)


def missing(state, batch, code, runs, root):
    """这一批现在还缺哪些证据。送审前拿它让干活的补，补过还缺的写进审核材料。"""
    brief = _read(os.path.join(state, batch + ".md"))
    moved = [c for n in rework.cuts(state, batch, fresh=False) for c in cases(_read(os.path.join(state, n + ".md")))]
    return unproved(brief, report_of(_load(os.path.join(state, batch + ".json"))),
                    load_steps(os.path.join(runs, code + ".steps")), root, moved)


def prompt(state, batch, code, runs, root, base="", mode="full"):
    """要不要自查、查什么。不用查返回空串。"""
    rec = _rec(os.path.join(runs, code + ".rec"))
    if rec.get("over_budget") or rec.get("stopped") or not rec.get("conv"):
        return ""  # 已经超量被叫停、被手动停掉、没有会话可接
    chk = check.run_check(root, base, "", code, runs)
    if not chk.get("ok"):
        chk = {}
    if chk and not chk.get("changed_files") and not chk.get("uncommitted"):
        if not goal.is_accept(batch):
            return ""  # 没有改动，比如只是调查
        mode = "evidence"  # 总验收一处都不用改也要有证据
    brief_path = os.path.join(state, batch + ".md")
    steps = load_steps(os.path.join(runs, code + ".steps"))
    brief, report = _read(brief_path), report_of(_load(os.path.join(state, batch + ".json")))
    lack = missing(state, batch, code, runs, root)
    found = [] if mode == "evidence" else facts(chk) + unrun(brief, steps) + stale(steps) + gaps(report)
    if mode == "evidence" or (not found and chk.get("review_tier") == "fast"):
        return build_proof(brief_path, lack) if lack else ""  # 小改动没查出问题，证据也全，直接送审更省
    return build(brief_path, base, lack + found)


def _total(d):
    v = (d.get("usage") or {}).get("total_tokens")
    return int(v) if isinstance(v, (int, float)) else 0


def merge(first_path, path, rc):
    """自查没跑成（限流、断网、出错）不能连累已经做完的活：退回自查前的结果，照样送审。"""
    first, now = _load(first_path), _load(path)
    used = max(0, _total(now) - _total(first))
    text = report_of(now).strip()
    if rc != 0 or not text:
        if _total(now) > _total(first):
            first["usage"] = now["usage"]  # 花掉的还是要记账
        _write(path, first)
        return used
    before = report_of(first).strip()
    if before and len(text) < len(before) * 0.5:
        now["last_response"] = f"{text}\n\n---\n\n自查前的汇报（和上面不一致的，以上面为准）：\n\n{before}"
        _write(path, now)
    return used


def main(argv):
    if len(argv) >= 6 and argv[0] == "prompt":
        text = prompt(*argv[1:8])
        if text:
            print(text)
        return 0
    if len(argv) >= 3 and argv[0] == "brief":
        for b in argv[2:]:
            miss = brief_gaps(argv[1], b)
            if miss:
                print(f"{os.path.join(argv[1], b + '.md')} 缺：{'、'.join(miss)}")
        path = os.path.join(argv[1], "goal.md")
        need = goal.unlisted(argv[1], argv[2:])
        if need:
            print(need)
        miss = [] if _before_upgrade(path) else goal.gaps(argv[1])
        if miss:
            print(f"{path} 缺：\n" + "\n".join("- " + x for x in miss))
        return 0
    if len(argv) == 4 and argv[0] == "merge":
        print(merge(argv[1], argv[2], int(argv[3]) if argv[3].lstrip("-").isdigit() else 1))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
