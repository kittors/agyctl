"""这一批用哪个模型、哪个推理强度干活。
智能协同（worker-mode=smart）时看说明开头写的「难度」：难、普通、简单，由写说明的老板或编排定；没写按普通。
说明开头写了「干活模型：neon xhigh」的，不管哪种模式都用它写的。别的模式全用设置里那一个。
返工、切出来的、清理的批跟着原来那一批；返工时简单的升一档，换做法和返工没好的清理用难的那一档；分身没写就跟负责人一样。
智能协同时 Gemini 额度紧，新开工的非界面批改用 SAVER：真实任务里它做逻辑活和 neon 差不多。界面批和返工不换。
用法：
  tier.py pick <状态目录> <批次> [--root 仓库] [--step fix|replan] [--parent 登记文件]   打印四行：模型、强度、哪一档、为省额度换了模型的原因
  tier.py check <状态目录> <批次…>   说明里点名的模型用不了就打印出来"""
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gate  # noqa: E402
import rework  # noqa: E402
import settings  # noqa: E402

WORDS = {"hard": ("难", "困难", "复杂", "高", "hard"), "normal": ("普通", "一般", "中等", "中", "normal"),
         "easy": ("简单", "容易", "低", "easy")}
_TIER = {word: tier for tier, words in WORDS.items() for word in words}
_LINE = re.compile(r"^[\s>*-]*(难度|difficulty|干活模型|worker model)[\s*]*[：:][\s*]*(\S.*)$", re.I)


SAVER = "gemini-helium-xhigh"
QUOTA_FRESH = 600  # 查一次额度要几秒，十分钟内用上次的
WEEK = 7 * 86400


def _quota():
    """Gemini 额度：{"gemini-weekly": (剩的比例, 重置时刻), "gemini-5h": …}。查不到是空的，当作不紧。"""
    path = os.path.join(settings.home_dir(), "usage.json")
    try:
        with open(path, encoding="utf-8") as f:
            old = json.load(f)
        if 0 <= time.time() - old["t"] < QUOTA_FRESH:
            return old["left"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    left = {}
    try:
        r = subprocess.run(["agy", "usage", "--json"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
        for group in json.loads(r.stdout)["command"]["data"]["groups"]:
            for b in group["buckets"]:
                if not b.get("disabled"):
                    left[b["id"]] = (float(b["remaining_fraction"]), gate._parse_iso_utc(b.get("reset_time")) or 0)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        left = {}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        gate._atomic_write_json(path, {"t": int(time.time()), "left": left})
    except OSError:
        pass
    return left


def tight(left, now=None):
    """额度紧就说明为什么，不紧是空串。本周的要同时满足：剩不到一半，而且剩的比例比剩的时间还少。"""
    now = time.time() if now is None else now
    part, reset = left.get("gemini-5h") or (1, 0)
    if part < 0.2 and reset > now:
        return f"5 小时额度剩 {part:.0%}"
    part, reset = left.get("gemini-weekly") or (1, 0)
    if part < 0.5 and part < (reset - now) / WEEK:
        return f"本周额度剩 {part:.0%}，离重置还有 {(reset - now) / 86400:.1f} 天"
    return ""


def _has_screens(path):
    """说明里要截图的就是界面批。"""
    m = re.search(r"^##\s*(?:截图|screenshots?)[^\n]*\n([^#]*)", rework._read(path), re.I | re.M)
    return bool(m) and not re.match(r"[\s>*-]*(不需要|无|none\b)", m.group(1), re.I)


def asked(path):
    """说明开头（第一个二级标题之前）写的 (哪一档, 点名的模型)；没写是空串。正文里提到的「难度」不算。"""
    tier = model = ""
    for line in rework._read(path).splitlines():
        if line.startswith("## "):
            break
        m = _LINE.match(line)
        if not m:
            continue
        value = m.group(2).strip().strip("*`「」")
        if m.group(1).lower() in ("难度", "difficulty"):
            word = re.match(r"[一-鿿]+|[a-z]+", value.lower())  # 模板里没填的 <难｜普通｜简单> 对不上，等于没写
            tier = tier or _TIER.get(word.group(0) if word else "", "")
        elif not value.startswith("<"):
            model = model or re.split(r"[（(。；;]", value)[0].strip()
    return tier, model


def _family(state, batch):
    """这一批和它的来处：x-cut2-fix1 → x-cut2-fix1、x-cut2、x。"""
    names = [batch]
    while True:
        m = re.fullmatch(r"(.+?)-(?:fix\d+(?:-\d+)?|cut\d+|rest|cont)", names[-1])
        if not m or not os.path.exists(os.path.join(state, m.group(1) + ".md")):
            return names
        names.append(m.group(1))


def pick(state, batch, info, step="", parent=""):
    """返回 (模型, 强度, 档, 为省额度换了模型的原因)。档是 hard、normal、easy，点名的是 named，不分档的模式是空串。"""
    tier, family = "", _family(state, batch)
    for name in family:
        t, model = asked(os.path.join(state, name + ".md"))
        if model:
            return (*settings.full_model(model), "named", "")
        tier = tier or t
    if parent and not tier:
        rec = dict(line.partition("=")[::2] for line in rework._read(parent).splitlines())
        if rec.get("model"):
            return rec["model"], rec.get("effort", ""), rec.get("tier", ""), ""
    if info["mode"] != "smart":
        return info["model"], info["effort"], "", ""
    tier = tier or "normal"
    if step == "replan" or re.search(r"-rest(-|$)", batch):
        tier = "hard"
    elif step == "fix" and tier == "easy":
        tier = "normal"
    model, effort = info["tiers"][tier]
    fresh = not step and not re.search(r"-(rest|fix\d+)(-|$)", batch)
    if fresh and "neon" in model and os.environ.get("AGY_QUOTA_CHECK") != "off" \
            and not any(_has_screens(os.path.join(state, name + ".md")) for name in family):
        why = tight(_quota())
        if why:
            model, effort = settings.full_model(SAVER)
            return model, effort, tier, f"{why}，这批改用 {model}"
    return model, effort, tier, ""


def check(state, batches):
    names = {}
    for batch in batches:
        model = asked(os.path.join(state, batch + ".md"))[1]
        if model:
            names[batch] = settings.full_model(model)[0]
    known = settings.probe_agy_models()[0] if names else None
    return [f"{batch}.md 点名的模型用不了：{name}（能用的：{'、'.join(known)}）" for batch, name in names.items()
            if known and name not in known]


def main(argv=None):
    rest, args, opts = list(sys.argv[1:] if argv is None else argv), [], {}
    while rest:
        word = rest.pop(0)
        if word.startswith("--"):
            opts[word[2:]] = rest.pop(0) if rest else ""
        else:
            args.append(word)
    if len(args) == 3 and args[0] == "pick":
        project, _ = settings.load_project_config(args[1], root=opts.get("root", ""))
        info = settings.resolve_role("worker", project_values=project)
        print("\n".join(pick(args[1], args[2], info, opts.get("step", ""), opts.get("parent", ""))))
    elif len(args) >= 3 and args[0] == "check":
        bad = check(args[1], args[2:])
        if bad:
            print("\n".join(bad))
    else:
        print(__doc__, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
