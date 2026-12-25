"""这一批用哪个模型、哪个推理强度干活。
智能协同（worker-mode=smart）时看说明开头写的「难度」：难、普通、简单，由写说明的老板或编排定；没写按普通。
说明开头写了「干活模型：neon xhigh」的，不管哪种模式都用它写的。别的模式全用设置里那一个。
返工、切出来的、清理的批跟着原来那一批；返工时简单的升一档，换做法和返工没好的清理用最强的一档；分身没写就跟负责人一样。
用法：
  tier.py pick <状态目录> <批次> [--root 仓库] [--step fix|replan] [--parent 登记文件]   打印三行：模型、强度、哪一档
  tier.py check <状态目录> <批次…>   说明里点名的模型用不了就打印出来"""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rework  # noqa: E402
import settings  # noqa: E402

WORDS = {"hard": ("难", "困难", "复杂", "高", "hard"), "normal": ("普通", "一般", "中等", "中", "normal"),
         "easy": ("简单", "容易", "低", "easy")}
_TIER = {word: tier for tier, words in WORDS.items() for word in words}
_LINE = re.compile(r"^[\s>*-]*(难度|difficulty|干活模型|worker model)[\s*]*[：:][\s*]*(\S.*)$", re.I)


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
    """返回 (模型, 强度, 档)。档是 hard、normal、easy，点名的是 named，不分档的模式是空串。"""
    tier = ""
    for name in _family(state, batch):
        t, model = asked(os.path.join(state, name + ".md"))
        if model:
            return (*settings.full_model(model), "named")
        tier = tier or t
    if parent and not tier:
        rec = dict(line.partition("=")[::2] for line in rework._read(parent).splitlines())
        if rec.get("model"):
            return rec["model"], rec.get("effort", ""), rec.get("tier", "")
    if info["mode"] != "smart":
        return info["model"], info["effort"], ""
    tier = tier or "normal"
    if step == "replan" or re.search(r"-rest(-|$)", batch):
        tier = "hard"
    elif step == "fix" and tier == "easy":
        tier = "normal"
    return (*info["tiers"][tier], tier)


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
