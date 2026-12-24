#!/usr/bin/env python3
"""交活前自查：干活的做完、送审之前，脚本先不花 token 查一遍，再让同一个会话把会被打回的地方找出来改掉。
首批被打回一次，要多花一轮返工和一次审核；自查用的是便宜的干活模型，只在值得查的时候做一次。

用法：
  python3 -I selfcheck.py prompt <状态目录> <批次> <编号> <登记目录> <仓库> [<开工前的提交>]
      打印给干活模型的自查说明；不用查就什么都不打印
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
    return list(out.values())


def gaps(report):
    """汇报里自己写了没做到、没跑、没过的几行。"""
    found = []
    for line in report.splitlines():
        s = line.strip(" -*•\t")
        if s and GAP_RE.search(GAP_OK_RE.sub("", s.replace(GAP_TITLE, ""))):
            found.append("汇报里写着：" + _cut(s))
    return found


def unrun(brief, steps):
    """说明里点名、却没见跑过的测试文件。"""
    ran = {n for s in steps for n in s.get("tests") or []}
    miss = [n for n in cmdparse.test_files(brief) if n not in ran]
    if not miss:
        return []
    more = f" 等 {len(miss)} 个" if len(miss) > 6 else ""
    return [f"说明点名、但没见单独跑过的测试：{'、'.join(miss[:6])}{more}（已经在整套里跑过的不用管）"]


def stale(steps):
    """最后一次改代码以后没再跑过测试。"""
    edited, name, tested = 0, "", 0
    for s in steps:
        if s.get("test"):
            tested = max(tested, s.get("t") or 0)
        m = EDIT_RE.search(s.get("d") or "")
        if not m or s.get("x"):
            continue
        path = re.sub(r"\s*\(\+\d+\)$", "", m.group(1)).strip()
        if os.path.splitext(path)[1].lower() in NOT_CODE_EXT or "/.agy/" in path:
            continue
        if (s.get("t") or 0) > edited:
            edited, name = s["t"], os.path.basename(path)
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


def prompt(state, batch, code, runs, root, base=""):
    """要不要自查、查什么。不用查返回空串。"""
    rec = _rec(os.path.join(runs, code + ".rec"))
    if rec.get("over_budget") or rec.get("stopped") or not rec.get("conv"):
        return ""  # 已经超量被叫停、被手动停掉、没有会话可接
    if _read(os.path.join(state, batch + ".ask.md")).strip():
        return ""  # 在等回答，活还没做完
    chk = check.run_check(root, base, "", code, runs)
    if not chk.get("ok"):
        chk = {}
    if chk and not chk.get("changed_files") and not chk.get("uncommitted"):
        return ""  # 没有改动，比如只是调查
    brief_path = os.path.join(state, batch + ".md")
    steps = load_steps(os.path.join(runs, code + ".steps"))
    report = report_of(_load(os.path.join(state, batch + ".json")))
    found = facts(chk) + unrun(_read(brief_path), steps) + stale(steps) + gaps(report)
    if not found and chk.get("review_tier") == "fast":
        return ""  # 小改动又没查出问题，直接送审更省
    return build(brief_path, base, found)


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
        text = prompt(*argv[1:7])
        if text:
            print(text)
        return 0
    if len(argv) == 4 and argv[0] == "merge":
        print(merge(argv[1], argv[2], int(argv[3]) if argv[3].lstrip("-").isdigit() else 1))
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
