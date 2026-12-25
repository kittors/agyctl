"""全机设置：所有设置项的唯一定义处，负责读写、校验、角色解析和兼容映射。

普通项优先级（高到低）：项目 <状态目录>/config.zsh > 环境变量 > 全机设置（$AGY_HOME/settings）> 默认值。
整机项（machine=True，如 lang、mode、heavy）只认：环境变量 > 全机设置 > 默认值，不认项目 config.zsh。
兼容老键：同一层级内优先取新键，未设时回退到对应的旧键：
  worker-model/effort ← AGY_MODEL/AGY_EFFORT
  planner-model/effort ← AGY_CLAUDE_MODEL/AGY_CLAUDE_EFFORT（planner=claude 时）或 CODEX_MODEL/CODEX_EFFORT（planner=codex 时）
文件一行一个「变量=值」，纯文本解析，不当脚本执行；写入采用同目录临时文件原子替换。
直接运行：
  python3 -I settings.py env                 输出所有设置项当前生效值（给 lib.zsh 读取）
  python3 -I settings.py get <键>            输出单个生效值（支持友好名或变量名）
  python3 -I settings.py role <角色> [--json] 输出某个角色的工具、模型、强度及 auto 解析结果
"""
import json
import math
import os
import re
import subprocess
import sys
import tempfile

HEAVY_RANGE = (1, 32)
WORKERS_RANGE = (1, 32)
FIX_ROUNDS_RANGE = (0, 3)
WORKER_CONTEXT_MAX = 500000
SOLO_WAIT_RANGE = (0, 600)
MEM_FLOOR_RANGE = (10, 90)
CPU_FLOOR_RANGE = (0, 90)

BOSS_VALUES = ("auto", "claude", "codex", "agy")
PLANNER_VALUES = ("boss", "agy", "codex", "claude")
REVIEWER_VALUES = ("boss", "agy", "codex", "claude")
WORKER_VALUES = ("agy",)
ROLES = ("boss", "planner", "reviewer", "worker")

LANG_VALUES = ("auto", "en", "zh")
MODE_VALUES = ("gentle", "balanced", "extreme")
SWITCH_VALUES = ("on", "off")
# 干活怎么分：smart 每批按难度选模型和等级；helium、neon 全用这一个；single 全用 worker-model 指定的
WORKER_MODES = ("smart", "helium", "neon", "single")
FAMILIES = {  # 简称 → (模型, 不写等级时用哪个)
    "neon": ("gemini-4-neon", "high"),
    "helium": ("gemini-helium", "xhigh"),
    "carbon": ("gemini-4-carbon", "high"),
    "hydrogen": ("gemini-4-hydrogen", "high"),
}
TIERS = {"hard": "gemini-4-neon-xhigh", "normal": "gemini-4-neon-high", "easy": "gemini-helium-high"}
CLAUDE_EFFORT_VALUES = ("low", "medium", "high", "xhigh", "max")
AGY_EFFORT_SUFFIXES = ("xhigh", "high", "medium", "low", "max", "none")

# 各角色在 agy 工具下 model=auto 的默认实际模型（不写死在调用处，统一在这里解析）
AGY_AUTO_MODELS = {
    "boss": "",
    "planner": "gemini-4-carbon-high",
    "reviewer": "gemini-4-carbon-high",
    "worker": "gemini-helium-xhigh",
}

ROLE_TOOL_VALUES = {
    "boss": BOSS_VALUES,
    "planner": PLANNER_VALUES,
    "reviewer": REVIEWER_VALUES,
    "worker": WORKER_VALUES,
}

# 唯一定义处：22 个现行设置项（含 gate-3 的 solo-wait / mem-floor / cpu-floor）
SPECS = (
    # 老板
    {
        "alias": "boss",
        "key": "AGY_BOSS",
        "default": "auto",
        "check": "boss",
        "role": "boss",
        "field": "tool",
        "desc": "boss tool (auto|claude|codex|agy)",
    },
    {
        "alias": "boss-model",
        "key": "AGY_BOSS_MODEL",
        "default": "auto",
        "check": "role_model",
        "role": "boss",
        "field": "model",
        "desc": "boss model (auto or model name)",
    },
    {
        "alias": "boss-effort",
        "key": "AGY_BOSS_EFFORT",
        "default": "auto",
        "check": "role_effort",
        "role": "boss",
        "field": "effort",
        "desc": "boss reasoning effort (auto or effort)",
    },
    # 编排
    {
        "alias": "planner",
        "key": "AGY_PLANNER",
        "default": "agy",
        "check": "planner",
        "role": "planner",
        "field": "tool",
        "desc": "planner tool (boss|agy|codex|claude)",
    },
    {
        "alias": "planner-model",
        "key": "AGY_PLANNER_MODEL",
        "default": "auto",
        "check": "role_model",
        "role": "planner",
        "field": "model",
        "desc": "planner model (auto or model name)",
    },
    {
        "alias": "planner-effort",
        "key": "AGY_PLANNER_EFFORT",
        "default": "auto",
        "check": "role_effort",
        "role": "planner",
        "field": "effort",
        "desc": "planner reasoning effort (auto or effort)",
    },
    # 审核
    {
        "alias": "reviewer",
        "key": "AGY_REVIEWER",
        "default": "agy",
        "check": "reviewer",
        "role": "reviewer",
        "field": "tool",
        "desc": "reviewer tool (boss|agy|codex|claude)",
    },
    {
        "alias": "reviewer-model",
        "key": "AGY_REVIEWER_MODEL",
        "default": "auto",
        "check": "role_model",
        "role": "reviewer",
        "field": "model",
        "desc": "reviewer model (auto or model name)",
    },
    {
        "alias": "reviewer-effort",
        "key": "AGY_REVIEWER_EFFORT",
        "default": "auto",
        "check": "role_effort",
        "role": "reviewer",
        "field": "effort",
        "desc": "reviewer reasoning effort (auto or effort)",
    },
    {
        "alias": "review-fast-model",
        "key": "AGY_REVIEW_FAST_MODEL",
        "default": "auto",
        "check": "review_fast_model",
        "desc": "fast review model (auto or model name)",
    },
    # 干活
    {
        "alias": "worker",
        "key": "AGY_WORKER",
        "default": "agy",
        "check": "worker",
        "role": "worker",
        "field": "tool",
        "desc": "worker tool (agy)",
    },
    {
        "alias": "worker-model",
        "key": "AGY_WORKER_MODEL",
        "default": "auto",
        "check": "role_model",
        "role": "worker",
        "field": "model",
        "desc": "worker model (auto or model name)",
    },
    {
        "alias": "worker-effort",
        "key": "AGY_WORKER_EFFORT",
        "default": "auto",
        "check": "role_effort",
        "role": "worker",
        "field": "effort",
        "desc": "worker reasoning effort (auto or effort)",
    },
    {
        "alias": "worker-mode",
        "key": "AGY_WORKER_MODE",
        "default": "smart",
        "check": "worker_mode",
        "desc": "how batches get a model (smart|helium|neon|single)",
    },
    {
        "alias": "hard-model",
        "key": "AGY_HARD_MODEL",
        "default": "auto",
        "check": "tier_model",
        "desc": "model for hard batches in smart mode",
    },
    {
        "alias": "normal-model",
        "key": "AGY_NORMAL_MODEL",
        "default": "auto",
        "check": "tier_model",
        "desc": "model for normal batches in smart mode",
    },
    {
        "alias": "easy-model",
        "key": "AGY_EASY_MODEL",
        "default": "auto",
        "check": "tier_model",
        "desc": "model for easy batches in smart mode",
    },
    # 并发
    {
        "alias": "mode",
        "key": "AGY_MODE",
        "default": "balanced",
        "check": "mode",
        "machine": True,
        "desc": "concurrency mode (gentle|balanced|extreme, global)",
    },
    {
        "alias": "heavy",
        "key": "AGY_HEAVY_MAX",
        "default": "auto",
        "check": "cap",
        "machine": True,
        "desc": f"max concurrent heavy jobs (auto or {HEAVY_RANGE[0]}-{HEAVY_RANGE[1]}, global)",
    },
    {
        "alias": "workers",
        "key": "AGY_MAX_WORKERS",
        "default": "auto",
        "check": "workers",
        "desc": f"max concurrent forks per lead (auto or {WORKERS_RANGE[0]}-{WORKERS_RANGE[1]})",
    },
    {
        "alias": "solo-wait",
        "key": "AGY_SOLO_WAIT",
        "default": "auto",
        "check": "solo_wait",
        "machine": True,
        "desc": f"max seconds solo waits/blocks (auto or {SOLO_WAIT_RANGE[0]}-{SOLO_WAIT_RANGE[1]}, global)",
    },
    {
        "alias": "mem-floor",
        "key": "AGY_MEM_FLOOR",
        "default": "auto",
        "check": "mem_floor",
        "machine": True,
        "desc": f"min free memory headroom % (auto or {MEM_FLOOR_RANGE[0]}-{MEM_FLOOR_RANGE[1]}, global)",
    },
    {
        "alias": "cpu-floor",
        "key": "AGY_CPU_FLOOR",
        "default": "auto",
        "check": "cpu_floor",
        "machine": True,
        "desc": f"min CPU idle % past floor count (auto or {CPU_FLOOR_RANGE[0]}-{CPU_FLOOR_RANGE[1]}, global)",
    },
    # 流程
    {
        "alias": "fix-rounds",
        "key": "AGY_FIX_ROUNDS",
        "default": "1",
        "check": "fix_rounds",
        "desc": f"max auto fix rounds on review fail ({FIX_ROUNDS_RANGE[0]}-{FIX_ROUNDS_RANGE[1]})",
    },
    {
        "alias": "boss-context",
        "key": "AGY_BOSS_CONTEXT",
        "default": "150000",
        "check": "boss_context",
        "desc": "boss context token hint threshold (0 disables)",
    },
    {
        "alias": "worker-context",
        "key": "AGY_WORKER_CONTEXT",
        "default": "200000",
        "check": "worker_context",
        "desc": f"worker auto-compact token limit (0 = unlimited, max {WORKER_CONTEXT_MAX})",
    },
    {
        "alias": "worker-budget",
        "key": "AGY_WORKER_BUDGET",
        "default": "3000000",
        "check": "worker_budget",
        "desc": "tokens a batch may use before it is told to wrap up (0 = unlimited)",
    },
    {
        "alias": "self-check",
        "key": "AGY_SELF_CHECK",
        "default": "on",
        "check": "switch",
        "desc": "worker checks its own work before review (on|off)",
    },
    {
        "alias": "idle",
        "key": "AGY_IDLE",
        "default": "30",
        "check": "idle",
        "desc": "idle minutes before confirm (> 0, decimal ok)",
    },
    {
        "alias": "ask-effort",
        "key": "AGY_ASK_EFFORT",
        "default": "auto",
        "check": "ask_effort",
        "desc": "ask query reasoning effort (auto=high or effort)",
    },
    # 界面
    {
        "alias": "lang",
        "key": "AGY_LANG",
        "default": "auto",
        "check": "lang",
        "machine": True,
        "desc": "display language (auto|en|zh, global)",
    },
)

# 兼容旧键：读写、校验、命令行 set/unset/get 全部继续有效，但不在新配置清单里重复展示
LEGACY_SPECS = (
    {
        "alias": "agy-model",
        "key": "AGY_MODEL",
        "default": "auto",
        "check": "agy_model",
        "legacy": True,
        "legacy_role": "worker",
        "legacy_field": "model",
        "legacy_tool": "agy",
        "desc": "agy model (alias for worker-model)",
    },
    {
        "alias": "agy-effort",
        "key": "AGY_EFFORT",
        "default": "auto",
        "check": "agy_effort",
        "legacy": True,
        "legacy_role": "worker",
        "legacy_field": "effort",
        "legacy_tool": "agy",
        "desc": "agy reasoning effort (alias for worker-effort)",
    },
    {
        "alias": "codex-model",
        "key": "CODEX_MODEL",
        "default": "auto",
        "check": "nonempty",
        "legacy": True,
        "legacy_role": "planner",
        "legacy_field": "model",
        "legacy_tool": "codex",
        "desc": "codex planner model (legacy alias)",
    },
    {
        "alias": "codex-effort",
        "key": "CODEX_EFFORT",
        "default": "auto",
        "check": "codex_effort",
        "legacy": True,
        "legacy_role": "planner",
        "legacy_field": "effort",
        "legacy_tool": "codex",
        "desc": "codex planner effort (legacy alias)",
    },
    {
        "alias": "claude-model",
        "key": "AGY_CLAUDE_MODEL",
        "default": "auto",
        "check": "nonempty",
        "legacy": True,
        "legacy_role": "planner",
        "legacy_field": "model",
        "legacy_tool": "claude",
        "desc": "claude planner model (legacy alias)",
    },
    {
        "alias": "claude-effort",
        "key": "AGY_CLAUDE_EFFORT",
        "default": "auto",
        "check": "claude_effort",
        "legacy": True,
        "legacy_role": "planner",
        "legacy_field": "effort",
        "legacy_tool": "claude",
        "desc": "claude planner effort (legacy alias)",
    },
)

ALL_SPECS = SPECS + LEGACY_SPECS
SPEC_BY_KEY = {s["key"]: s for s in ALL_SPECS}
SPEC_BY_ALIAS = {s["alias"]: s for s in ALL_SPECS}
KEYS = tuple(s["key"] for s in SPECS)
ALL_KEYS = tuple(s["key"] for s in ALL_SPECS)
PROJECT_KEYS = tuple(s["key"] for s in ALL_SPECS if not s.get("machine"))

_WORKER_LEGACY_MAP = {
    "AGY_WORKER_MODEL": "AGY_MODEL",
    "AGY_WORKER_EFFORT": "AGY_EFFORT",
}
_PLANNER_LEGACY_MAP = {
    ("AGY_PLANNER_MODEL", "claude"): "AGY_CLAUDE_MODEL",
    ("AGY_PLANNER_EFFORT", "claude"): "AGY_CLAUDE_EFFORT",
    ("AGY_PLANNER_MODEL", "codex"): "CODEX_MODEL",
    ("AGY_PLANNER_EFFORT", "codex"): "CODEX_EFFORT",
}


def home_dir(home=None):
    """全机登记目录：优先用参数，否则实时读 AGY_HOME，默认 ~/.local/state/agy。"""
    if home is not None:
        return str(home)
    return os.environ.get("AGY_HOME") or os.path.expanduser("~/.local/state/agy")


def settings_path(home=None):
    return os.path.join(home_dir(home), "settings")


def resolve_spec(name):
    """把友好名或变量名解析成设置定义；不认识返回 None。"""
    if not isinstance(name, str):
        return None
    raw = name.strip()
    return SPEC_BY_ALIAS.get(raw.lower()) or SPEC_BY_KEY.get(raw.upper()) or SPEC_BY_KEY.get(raw)


def infer_agy_effort(model):
    """从 agy 模型名后缀推断推理强度（如 gemini-4-carbon-high → high）。"""
    m = (model or "").strip().lower()
    for suf in AGY_EFFORT_SUFFIXES:
        if m.endswith("-" + suf):
            return suf
    return ""


def strip_agy_effort_suffix(model):
    """剥掉 agy 模型名末尾的推理强度后缀（如 gemini-helium-xhigh → gemini-helium）。"""
    m = (model or "").strip()
    low = m.lower()
    for suf in AGY_EFFORT_SUFFIXES:
        tag = "-" + suf
        if low.endswith(tag):
            return m[: -len(tag)]
    return m


def full_model(text):
    """「neon」「neon high」「gemini-4-neon xhigh」「gemini-4-neon-xhigh」都写成 (模型全名, 等级)；空的返回两个空串。"""
    words = re.split(r"[\s,，/]+", (text or "").strip().lower())
    name = strip_agy_effort_suffix(words[0])
    effort = words[1] if len(words) > 1 and words[1] in AGY_EFFORT_SUFFIXES else infer_agy_effort(words[0])
    name, usual = FAMILIES.get(name) or (name, dict(FAMILIES.values()).get(name, ""))
    effort = effort or usual
    return (f"{name}-{effort}" if name and effort else name), effort


def _worker_by_mode(by_key, info):
    """按 worker-mode 定干活的模型。smart 时 model 是「普通」那一档，三档都在 tiers 里，每批由 tier.py 挑。"""
    item = by_key["AGY_WORKER_MODE"]
    mode = (item["value"] or "smart").strip().lower()
    named = {x for x in ("model", "effort") if info[f"{x}_raw"].strip().lower() != "auto"}
    if mode not in WORKER_MODES or (item["source"] == "default" and "model" in named):
        mode = "single"  # 没选过模式、但指定过干活模型的，照指定的来
    info["mode"], info["tiers"] = mode, {}
    for tier, usual in TIERS.items():
        raw = (by_key[f"AGY_{tier.upper()}_MODEL"]["value"] or "auto").strip()
        info["tiers"][tier] = full_model(usual if raw.lower() == "auto" else raw)
    if mode == "single":
        return
    if mode == "smart":
        if "effort" in named and by_key["AGY_NORMAL_MODEL"]["value"] in ("", "auto"):
            info["tiers"]["normal"] = full_model(f"{info['tiers']['normal'][0]} {info['effort_raw']}")
        info["model"], info["effort"] = info["tiers"]["normal"]
    else:
        info["model"], info["effort"] = full_model(f"{mode} {info['effort_raw'] if 'effort' in named else ''}")
    info["model_auto_display"], info["effort_auto_display"] = info["model"], info["effort"]


def _cheap_worker(info):
    """查代码、快审这类轻活用哪个：智能协同时用「简单」那一档，别的模式就是干活的模型。"""
    if info.get("mode") != "smart":
        return info
    model, effort = info["tiers"]["easy"]
    return dict(info, model=model, effort=effort)


def _compute_review_fast(raw_val, reviewer_info, worker_info):
    """计算快审模型与强度：agy 下 auto=干活模型同系列 high；其他工具=审核的模型和强度。"""
    worker_info = _cheap_worker(worker_info)
    tool = (reviewer_info.get("tool") or "").strip().lower()
    val = (raw_val or "").strip()
    is_auto = (not val) or val.lower() == "auto"
    if tool == "agy":
        base = strip_agy_effort_suffix(worker_info.get("model") or AGY_AUTO_MODELS["worker"])
        auto_model = f"{base}-high" if base else "gemini-helium-high"
        if is_auto:
            return auto_model, "high", auto_model, "high"
        eff = infer_agy_effort(val) or "high"
        return val, eff, auto_model, "high"
    auto_model = reviewer_info.get("model") or ""
    auto_eff = reviewer_info.get("effort") or ""
    model = auto_model if is_auto else val
    return model, auto_eff, auto_model, auto_eff


def effective_role_model(role, tool, raw_model):
    """把 model=auto 解析成实际传给命令行的模型名（空串表示不传模型参数）。"""
    val = (raw_model or "").strip()
    if val and val.lower() != "auto":
        return val
    t = (tool or "").strip().lower()
    if t == "agy":
        return AGY_AUTO_MODELS.get(role, "")
    return ""


def effective_role_effort(role, tool, raw_model, raw_effort):
    """把 effort=auto 解析成实际传给命令行的推理强度（空串表示不传强度参数）。"""
    val = (raw_effort or "").strip()
    if val and val.lower() != "auto":
        return val
    t = (tool or "").strip().lower()
    if t == "agy":
        eff_model = effective_role_model(role, t, raw_model)
        return infer_agy_effort(eff_model)
    if t == "claude":
        return "xhigh"
    return ""


def load_file(home=None):
    """读取全机设置文件，只认已定义的键（含兼容老键），文件内容不当脚本执行。"""
    path = settings_path(home)
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        k, sep, v = line.partition("=")
        if not sep:
            continue
        key = k.strip()
        if key in SPEC_BY_KEY and "\x00" not in v:
            out[key] = v
    return out


def save_file(values, home=None):
    """原子写入全机设置文件（仅保留已知的新旧键；全部清空时删文件）。"""
    path = settings_path(home)
    clean = {}
    for k in ALL_KEYS:
        v = values.get(k)
        if v is None:
            continue
        s = str(v)
        if not s or "\n" in s or "\r" in s or "\x00" in s:
            raise ValueError(f"Setting value is empty or contains invalid characters: {k}")
        clean[k] = s
    if not clean:
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
        return
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    content = "".join(f"{k}={clean[k]}\n" for k in ALL_KEYS if k in clean)
    fd, tmp = tempfile.mkstemp(prefix=".settings.", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _run_probe(cmd, timeout=10, env=None):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        return None, f"{cmd[0]} not found"
    except subprocess.TimeoutExpired:
        return None, f"{' '.join(cmd)} timed out"
    except OSError as e:
        return None, f"failed to run {cmd[0]}: {e}"
    if r.returncode != 0:
        return None, f"{' '.join(cmd)} exited with {r.returncode}"
    return (r.stdout or "") + ("\n" + r.stderr if r.stderr else ""), ""


def probe_agy_models(env=None):
    """查 agy 可选模型列表，返回 (选项列表或 None, 失败原因)。"""
    out, err = _run_probe(["agy", "models"], timeout=10, env=env)
    if out is None:
        return None, err
    models = []
    for line in out.splitlines():
        if "\t" not in line:
            continue
        mid = line.split("\t", 1)[0].strip()
        if mid and mid not in models and not mid.startswith("Fetching"):
            models.append(mid)
    if not models:
        return None, "no models parsed from agy models"
    return models, ""


def probe_agy_efforts(env=None):
    """从 agy --help 解析 --effort 的可选值。"""
    out, err = _run_probe(["agy", "--help"], timeout=5, env=env)
    if out is None:
        return None, err
    for line in out.splitlines():
        if "--effort" not in line:
            continue
        m = re.search(r"\(([^()]*\|[^()]*)\)", line)
        if m:
            opts = [x.strip() for x in m.group(1).split("|") if x.strip()]
            if opts:
                return opts, ""
    return None, "no --effort options parsed from agy --help"


def probe_codex_models(env=None):
    """从 codex debug models 解析可选模型列表。"""
    out, err = _run_probe(["codex", "debug", "models"], timeout=10, env=env)
    if out is None:
        return None, err
    try:
        data = json.loads(out.strip())
    except ValueError:
        return None, "failed to parse codex debug models output"
    models = data if isinstance(data, list) else (data.get("models") if isinstance(data, dict) else None)
    if not isinstance(models, list):
        return None, "unexpected codex debug models format"
    names = []
    for m in models:
        if not isinstance(m, dict):
            continue
        slug = m.get("slug") or m.get("id") or m.get("model") or m.get("name")
        if isinstance(slug, str) and slug.strip() and slug.strip() not in names:
            names.append(slug.strip())
    if not names:
        return None, "no models parsed from codex debug models"
    return names, ""


def probe_codex_efforts(env=None):
    """从 codex debug models 解析 model_reasoning_effort 的可选值。"""
    out, err = _run_probe(["codex", "debug", "models"], timeout=10, env=env)
    if out is None:
        return None, err
    try:
        data = json.loads(out.strip())
    except ValueError:
        return None, "failed to parse codex debug models output"
    models = data if isinstance(data, list) else (data.get("models") if isinstance(data, dict) else None)
    if not isinstance(models, list):
        return None, "unexpected codex debug models format"
    efforts = []
    for m in models:
        if not isinstance(m, dict):
            continue
        for item in m.get("supported_reasoning_levels") or []:
            val = item.get("effort") if isinstance(item, dict) else (item if isinstance(item, str) else "")
            if isinstance(val, str) and val.strip() and val.strip() not in efforts:
                efforts.append(val.strip())
    if not efforts:
        return None, "no reasoning efforts parsed from codex debug models"
    return efforts, ""


def probe_claude_models(env=None):
    """Claude CLI 通常无统一 models 子命令；尝试探测，失败返回 (None, reason) 由 UI 提供自动与手动输入。"""
    return None, "claude model list is not probed"


def probe_models_for_tool(tool, env=None):
    """按工具名探测可选模型列表（不含 auto）。"""
    t = (tool or "").strip().lower()
    if t == "agy":
        return probe_agy_models(env=env)
    if t == "codex":
        return probe_codex_models(env=env)
    if t == "claude":
        return probe_claude_models(env=env)
    return None, f"no model list for tool {t or 'unknown'}"


def probe_efforts_for_tool(tool, env=None):
    """按工具名探测可选推理强度列表（不含 auto）。"""
    t = (tool or "").strip().lower()
    if t == "agy":
        return probe_agy_efforts(env=env)
    if t == "codex":
        return probe_codex_efforts(env=env)
    if t == "claude":
        return list(CLAUDE_EFFORT_VALUES), ""
    return None, f"no effort list for tool {t or 'unknown'}"


def _err_enum(spec, val, allowed):
    return {
        "ok": False,
        "spec": spec,
        "value": val,
        "error": f"Invalid {spec['alias']}: {val!r} (expected {'|'.join(allowed)})",
        "error_key": "cli.err.invalid_enum",
        "error_args": {"alias": spec["alias"], "val": val, "expected": "|".join(allowed)},
        "options": list(allowed),
        "warning": "",
    }


def _validate_with_probe(spec, val, check_name, label, label_key, env=None, probes=None):
    probe_map = {
        "agy_model": probe_agy_models,
        "agy_effort": probe_agy_efforts,
        "codex_effort": probe_codex_efforts,
    }
    default_fn = probe_map[check_name]
    fn = (probes or {}).get(check_name) or default_fn
    if fn is default_fn:
        opts, reason = fn(env=env)
    else:
        opts, reason = fn()
    if opts is None:
        return {
            "ok": True,
            "spec": spec,
            "value": val,
            "error": "",
            "options": [],
            "warning": f"Could not verify {label} ({reason}); accepted as-is",
            "warning_key": "cli.err.unverified",
            "warning_args": {"label_key": label_key, "reason": reason},
        }
    if val not in opts:
        return {
            "ok": False,
            "spec": spec,
            "value": val,
            "error": f"Unsupported {spec['alias']}: {val!r}",
            "error_key": "cli.err.unsupported",
            "error_args": {"alias": spec["alias"], "val": val},
            "options": list(opts),
            "warning": "",
        }
    return {"ok": True, "spec": spec, "value": val, "error": "", "options": list(opts), "warning": ""}


def _resolve_raw_tool(role, env=None, home=None, project_values=None):
    key = f"AGY_{role.upper()}"
    spec = SPEC_BY_KEY[key]
    if project_values and project_values.get(key):
        return project_values[key].strip().lower(), "project"
    cur_env = os.environ if env is None else env
    if cur_env.get(key):
        return cur_env[key].strip().lower(), "env"
    file_vals = load_file(home)
    if file_vals.get(key):
        return file_vals[key].strip().lower(), "global"
    return spec["default"], "default"


def validate(name, value, env=None, probes=None, home=None, role_tool=None):
    """校验设置值，返回字典：ok、spec、value、error、options、warning。"""
    spec = resolve_spec(name)
    if spec is None:
        return {
            "ok": False,
            "spec": None,
            "value": "",
            "error": f"Unknown setting: {name}",
            "error_key": "cli.err.unknown_setting",
            "error_args": {"name": name},
            "options": [f"{s['alias']} ({s['key']})" for s in SPECS],
            "warning": "",
        }
    val = str(value).strip() if value is not None else ""
    if not val:
        return {
            "ok": False,
            "spec": spec,
            "value": val,
            "error": f"{spec['alias']} cannot be empty",
            "error_key": "cli.err.empty_setting",
            "error_args": {"alias": spec["alias"]},
            "options": [],
            "warning": "",
        }
    if "\n" in val or "\r" in val or "\x00" in val:
        return {
            "ok": False,
            "spec": spec,
            "value": val,
            "error": f"{spec['alias']} cannot contain newlines or null bytes",
            "error_key": "cli.err.bad_chars",
            "error_args": {"alias": spec["alias"]},
            "options": [],
            "warning": "",
        }
    check = spec["check"]
    low = val.lower()
    if check == "nonempty":
        if low == "auto":
            return {"ok": True, "spec": spec, "value": "auto", "error": "", "options": [], "warning": ""}
        return {"ok": True, "spec": spec, "value": val, "error": "", "options": [], "warning": ""}
    if check == "lang":
        return {"ok": True, "spec": spec, "value": low, "error": "", "options": list(LANG_VALUES), "warning": ""} if low in LANG_VALUES else _err_enum(spec, val, LANG_VALUES)
    if check == "boss":
        return {"ok": True, "spec": spec, "value": low, "error": "", "options": list(BOSS_VALUES), "warning": ""} if low in BOSS_VALUES else _err_enum(spec, val, BOSS_VALUES)
    if check == "planner":
        return {"ok": True, "spec": spec, "value": low, "error": "", "options": list(PLANNER_VALUES), "warning": ""} if low in PLANNER_VALUES else _err_enum(spec, val, PLANNER_VALUES)
    if check == "reviewer":
        return {"ok": True, "spec": spec, "value": low, "error": "", "options": list(REVIEWER_VALUES), "warning": ""} if low in REVIEWER_VALUES else _err_enum(spec, val, REVIEWER_VALUES)
    if check == "worker":
        return {"ok": True, "spec": spec, "value": low, "error": "", "options": list(WORKER_VALUES), "warning": ""} if low in WORKER_VALUES else _err_enum(spec, val, WORKER_VALUES)
    if check == "claude_effort":
        if low == "auto":
            return {"ok": True, "spec": spec, "value": "auto", "error": "", "options": ["auto", *CLAUDE_EFFORT_VALUES], "warning": ""}
        return {"ok": True, "spec": spec, "value": low, "error": "", "options": list(CLAUDE_EFFORT_VALUES), "warning": ""} if low in CLAUDE_EFFORT_VALUES else _err_enum(spec, val, CLAUDE_EFFORT_VALUES)
    if check == "switch":
        return {"ok": True, "spec": spec, "value": low, "error": "", "options": list(SWITCH_VALUES), "warning": ""} if low in SWITCH_VALUES else _err_enum(spec, val, SWITCH_VALUES)
    if check == "worker_mode":
        return {"ok": True, "spec": spec, "value": low, "error": "", "options": list(WORKER_MODES), "warning": ""} if low in WORKER_MODES else _err_enum(spec, val, WORKER_MODES)
    if check == "tier_model":
        if low == "auto":
            return {"ok": True, "spec": spec, "value": "auto", "error": "", "options": [], "warning": ""}
        return _validate_with_probe(spec, full_model(val)[0], "agy_model", "available models", "cli.err.probe_agy_models", env=env, probes=probes)
    if check == "mode":
        return {"ok": True, "spec": spec, "value": low, "error": "", "options": list(MODE_VALUES), "warning": ""} if low in MODE_VALUES else _err_enum(spec, val, MODE_VALUES)
    if check == "cap":
        lo, hi = HEAVY_RANGE
        if low == "auto":
            return {"ok": True, "spec": spec, "value": "auto", "error": "", "options": [], "warning": ""}
        if not re.fullmatch(r"[0-9]+", val) or not (lo <= int(val) <= hi):
            return {
                "ok": False,
                "spec": spec,
                "value": val,
                "error": f"{spec['alias']} must be auto or an integer in {lo}-{hi}",
                "error_key": "cli.err.range_cap",
                "error_args": {"alias": spec["alias"]},
                "options": ["auto", *(str(i) for i in range(lo, hi + 1))],
                "warning": "",
            }
        return {"ok": True, "spec": spec, "value": str(int(val)), "error": "", "options": [], "warning": ""}
    if check == "workers":
        lo, hi = WORKERS_RANGE
        if low == "auto":
            return {"ok": True, "spec": spec, "value": "auto", "error": "", "options": [], "warning": ""}
        if not re.fullmatch(r"[0-9]+", val) or not (lo <= int(val) <= hi):
            return {
                "ok": False,
                "spec": spec,
                "value": val,
                "error": f"{spec['alias']} must be auto or an integer in {lo}-{hi}",
                "error_key": "cli.err.range_workers",
                "error_args": {"alias": spec["alias"]},
                "options": ["auto", *(str(i) for i in range(lo, hi + 1))],
                "warning": "",
            }
        return {"ok": True, "spec": spec, "value": str(int(val)), "error": "", "options": [], "warning": ""}
    if check in ("solo_wait", "mem_floor", "cpu_floor"):
        range_map = {
            "solo_wait": (SOLO_WAIT_RANGE, "cli.err.range_solo_wait"),
            "mem_floor": (MEM_FLOOR_RANGE, "cli.err.range_mem_floor"),
            "cpu_floor": (CPU_FLOOR_RANGE, "cli.err.range_cpu_floor"),
        }
        (lo, hi), err_key = range_map[check]
        if low == "auto":
            return {"ok": True, "spec": spec, "value": "auto", "error": "", "options": ["auto"], "warning": ""}
        if not re.fullmatch(r"[0-9]+", val) or not (lo <= int(val) <= hi):
            return {
                "ok": False,
                "spec": spec,
                "value": val,
                "error": f"{spec['alias']} must be auto or an integer in {lo}-{hi}",
                "error_key": err_key,
                "error_args": {"alias": spec["alias"]},
                "options": ["auto"],
                "warning": "",
            }
        return {"ok": True, "spec": spec, "value": str(int(val)), "error": "", "options": ["auto"], "warning": ""}
    if check == "fix_rounds":
        lo, hi = FIX_ROUNDS_RANGE
        if not re.fullmatch(r"[0-9]+", val) or not (lo <= int(val) <= hi):
            return {
                "ok": False,
                "spec": spec,
                "value": val,
                "error": f"{spec['alias']} must be an integer in {lo}-{hi}",
                "error_key": "cli.err.invalid_enum",
                "error_args": {"alias": spec["alias"], "val": val, "expected": f"{lo}-{hi}"},
                "options": [str(i) for i in range(lo, hi + 1)],
                "warning": "",
            }
        return {"ok": True, "spec": spec, "value": str(int(val)), "error": "", "options": [str(i) for i in range(lo, hi + 1)], "warning": ""}
    if check == "boss_context":
        if not re.fullmatch(r"[0-9]+", val):
            return {
                "ok": False,
                "spec": spec,
                "value": val,
                "error": f"{spec['alias']} must be an integer >= 0 (0 disables)",
                "error_key": "cli.err.invalid_enum",
                "error_args": {"alias": spec["alias"], "val": val, "expected": ">= 0"},
                "options": ["0", "100000", "150000", "200000"],
                "warning": "",
            }
        return {"ok": True, "spec": spec, "value": str(int(val)), "error": "", "options": [], "warning": ""}
    if check == "worker_context":
        if not re.fullmatch(r"[0-9]+", val) or int(val) > WORKER_CONTEXT_MAX:
            return {
                "ok": False,
                "spec": spec,
                "value": val,
                "error": f"{spec['alias']} must be 0 (unlimited) or an integer in 1-{WORKER_CONTEXT_MAX}",
                "error_key": "cli.err.invalid_enum",
                "error_args": {"alias": spec["alias"], "val": val, "expected": f"0 or 1-{WORKER_CONTEXT_MAX}"},
                "options": ["0", "150000", "200000", "300000", str(WORKER_CONTEXT_MAX)],
                "warning": "",
            }
        return {"ok": True, "spec": spec, "value": str(int(val)), "error": "", "options": ["0", "150000", "200000", "300000", str(WORKER_CONTEXT_MAX)], "warning": ""}
    if check == "worker_budget":
        opts = ["0", "1500000", "3000000", "5000000"]
        if not re.fullmatch(r"[0-9]+", val):
            return {
                "ok": False,
                "spec": spec,
                "value": val,
                "error": f"{spec['alias']} must be an integer >= 0 (0 = unlimited)",
                "error_key": "cli.err.invalid_enum",
                "error_args": {"alias": spec["alias"], "val": val, "expected": ">= 0"},
                "options": opts,
                "warning": "",
            }
        return {"ok": True, "spec": spec, "value": str(int(val)), "error": "", "options": opts, "warning": ""}
    if check == "idle":
        try:
            num = float(val)
        except ValueError:
            num = -1.0
        if not math.isfinite(num) or num <= 0:
            return {
                "ok": False,
                "spec": spec,
                "value": val,
                "error": f"{spec['alias']} must be minutes > 0 (decimal allowed)",
                "error_key": "cli.err.range_idle",
                "error_args": {"alias": spec["alias"]},
                "options": [],
                "warning": "",
            }
        return {"ok": True, "spec": spec, "value": val, "error": "", "options": [], "warning": ""}
    if check == "review_fast_model":
        if low == "auto":
            return {"ok": True, "spec": spec, "value": "auto", "error": "", "options": ["auto"], "warning": ""}
        tool = (role_tool or _resolve_raw_tool("reviewer", env=env, home=home)[0]).strip().lower()
        if tool == "agy":
            return _validate_with_probe(spec, val, "agy_model", "available models", "cli.err.probe_agy_models", env=env, probes=probes)
        return {"ok": True, "spec": spec, "value": val, "error": "", "options": [], "warning": ""}
    if check == "ask_effort":
        if low == "auto":
            return {"ok": True, "spec": spec, "value": "auto", "error": "", "options": ["auto"], "warning": ""}
        return _validate_with_probe(spec, val, "agy_effort", "reasoning efforts", "cli.err.probe_agy_efforts", env=env, probes=probes)
    if check in ("role_model", "role_effort"):
        if low == "auto":
            return {"ok": True, "spec": spec, "value": "auto", "error": "", "options": ["auto"], "warning": ""}
        role = spec["role"]
        tool = (role_tool or _resolve_raw_tool(role, env=env, home=home)[0]).strip().lower()
        if tool in ("boss", "auto"):
            return {
                "ok": False,
                "spec": spec,
                "value": val,
                "error": f"{spec['alias']} follows the active session when {role}={tool}; only auto is allowed",
                "error_key": "cli.err.follows_session",
                "error_args": {"alias": spec["alias"], "role": role, "tool": tool},
                "options": ["auto"],
                "warning": "",
            }
        if check == "role_model":
            if tool == "agy":
                return _validate_with_probe(spec, val, "agy_model", "available models", "cli.err.probe_agy_models", env=env, probes=probes)
            return {"ok": True, "spec": spec, "value": val, "error": "", "options": [], "warning": ""}
        # role_effort
        if tool == "agy":
            return _validate_with_probe(spec, val, "agy_effort", "reasoning efforts", "cli.err.probe_agy_efforts", env=env, probes=probes)
        if tool == "claude":
            return {"ok": True, "spec": spec, "value": low, "error": "", "options": ["auto", *CLAUDE_EFFORT_VALUES], "warning": ""} if low in CLAUDE_EFFORT_VALUES else _err_enum(spec, val, CLAUDE_EFFORT_VALUES)
        if tool == "codex":
            return _validate_with_probe(spec, val, "codex_effort", "codex reasoning efforts", "cli.err.probe_codex_efforts", env=env, probes=probes)
        return {"ok": True, "spec": spec, "value": val, "error": "", "options": [], "warning": ""}
    # 旧键：agy_model / agy_effort / codex_effort（兼容直接传旧名；接受 auto）
    if low == "auto":
        return {"ok": True, "spec": spec, "value": "auto", "error": "", "options": ["auto"], "warning": ""}
    probe_meta = {
        "agy_model": ("available models", "cli.err.probe_agy_models"),
        "agy_effort": ("reasoning efforts", "cli.err.probe_agy_efforts"),
        "codex_effort": ("codex reasoning efforts", "cli.err.probe_codex_efforts"),
    }
    label, label_key = probe_meta[check]
    return _validate_with_probe(spec, val, check, label, label_key, env=env, probes=probes)


def find_project_state(cwd=None, env=None):
    """找当前目录所属仓库的 (root, state)；不在 git 仓库里返回 ("", "")。"""
    cur_env = os.environ if env is None else env
    run_cwd = cwd or os.getcwd()
    try:
        r = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            cwd=run_cwd, capture_output=True, text=True, timeout=10,
        )
    except Exception:
        return "", ""
    root = (r.stdout or "").strip() if r.returncode == 0 else ""
    if not root:
        return "", ""
    forced = cur_env.get("AGY_STATE", "")
    if forced:
        return root, forced
    try:
        ignored = subprocess.run(
            ["git", "-C", root, "check-ignore", "-q", "notes/agy/probe"],
            capture_output=True, timeout=10,
        ).returncode == 0
    except Exception:
        ignored = False
    return root, os.path.join(root, "notes/agy" if ignored else ".agy")


def load_project_config(state, root=""):
    """在干净环境里用 zsh 读取 <state>/config.zsh 中的项目级设置项（含兼容老键，跳过整机设置）。"""
    if not state:
        return {}, ""
    cfg = os.path.join(state, "config.zsh")
    if not os.path.isfile(cfg):
        return {}, ""
    script = (
        'source "$1" >/dev/null 2>&1 || exit 1\n'
        'for k in "$@[2,-1]"; do\n'
        '  if (( ${(P)+k} )); then printf "%s=%s\\0" "$k" "${(P)k}"; fi\n'
        'done\n'
    )
    clean_env = {
        "HOME": os.environ.get("HOME", os.path.expanduser("~")),
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "ROOT": root,
        "STATE": state,
    }
    try:
        r = subprocess.run(
            ["zsh", "-f", "-c", script, "agy-settings", cfg, *PROJECT_KEYS],
            capture_output=True, text=True, timeout=10, env=clean_env,
        )
    except Exception as e:
        return {}, f"failed to read {cfg}: {e}"
    if r.returncode != 0:
        return {}, f"failed to read {cfg} (exit {r.returncode})"
    out = {}
    for entry in r.stdout.split("\0"):
        if not entry or "=" not in entry:
            continue
        k, _, v = entry.partition("=")
        if k in SPEC_BY_KEY and not SPEC_BY_KEY[k].get("machine") and v:
            out[k] = v
    return out, ""


def _legacy_key_for(key, planner_tool):
    if key in _WORKER_LEGACY_MAP:
        return _WORKER_LEGACY_MAP[key]
    return _PLANNER_LEGACY_MAP.get((key, planner_tool))


def _resolve_key_layers(key, proj, cur_env, file_vals, planner_tool):
    """按 project > env > global > default 解析单个新键；每层先看新键再看对应兼容老键。"""
    spec = SPEC_BY_KEY[key]
    is_machine = bool(spec.get("machine"))
    leg = _legacy_key_for(key, planner_tool)
    layers = (("env", cur_env), ("global", file_vals)) if is_machine else (("project", proj), ("env", cur_env), ("global", file_vals))
    for src_name, mapping in layers:
        if mapping and mapping.get(key):
            return mapping[key], src_name, ""
        if leg and mapping and mapping.get(leg):
            return mapping[leg], src_name, leg
    return spec["default"], "default", ""


def _resolve_legacy_key_layers(key, proj, cur_env, file_vals):
    """独立解析某个旧键在四级优先级中的值（当 planner 不是对应工具时使用）。"""
    spec = SPEC_BY_KEY[key]
    for src_name, mapping in (("project", proj), ("env", cur_env), ("global", file_vals)):
        if mapping and mapping.get(key):
            return mapping[key], src_name
    return spec["default"], "default"


def _compute_roles(by_key):
    roles = {}
    for role in ROLES:
        tk = f"AGY_{role.upper()}"
        mk = f"AGY_{role.upper()}_MODEL"
        ek = f"AGY_{role.upper()}_EFFORT"
        tool = (by_key[tk]["value"] or SPEC_BY_KEY[tk]["default"]).strip().lower()
        m_raw = by_key[mk]["value"] or "auto"
        e_raw = by_key[ek]["value"] or "auto"
        m_eff = effective_role_model(role, tool, m_raw)
        e_eff = effective_role_effort(role, tool, m_raw, e_raw)
        roles[role] = {
            "role": role,
            "tool": tool,
            "tool_source": by_key[tk]["source"],
            "model_raw": m_raw,
            "model_source": by_key[mk]["source"],
            "model_legacy_key": by_key[mk].get("legacy_key", ""),
            "effort_raw": e_raw,
            "effort_source": by_key[ek]["source"],
            "effort_legacy_key": by_key[ek].get("legacy_key", ""),
            "model": m_eff,
            "effort": e_eff,
            "model_auto_display": effective_role_model(role, tool, "auto"),
            "effort_auto_display": effective_role_effort(role, tool, m_raw, "auto"),
        }
    _worker_by_mode(by_key, roles["worker"])
    return roles


def _build_resolved_map(env=None, home=None, project_values=None):
    cur_env = os.environ if env is None else env
    proj = project_values or {}
    file_vals = load_file(home)
    planner_tool, _, _ = _resolve_key_layers("AGY_PLANNER", proj, cur_env, file_vals, "")
    planner_tool = (planner_tool or "agy").strip().lower()
    by_key = {}
    for spec in SPECS:
        k = spec["key"]
        val, src, leg = _resolve_key_layers(k, proj, cur_env, file_vals, planner_tool)
        item = {
            "alias": spec["alias"],
            "key": k,
            "value": val,
            "source": src,
            "default": spec["default"],
            "machine": bool(spec.get("machine")),
            "desc": spec["desc"],
        }
        if spec.get("role"):
            item["role"] = spec["role"]
            item["field"] = spec["field"]
        if leg:
            item["legacy_key"] = leg
        by_key[k] = item
    roles = _compute_roles(by_key)
    if "AGY_REVIEW_FAST_MODEL" in by_key:
        rf_item = by_key["AGY_REVIEW_FAST_MODEL"]
        rf_model, rf_eff, rf_auto_m, rf_auto_e = _compute_review_fast(rf_item["value"], roles["reviewer"], roles["worker"])
        rf_item["tool"] = roles["reviewer"]["tool"]
        rf_item["effective"] = rf_model
        rf_item["effort"] = rf_eff
        rf_item["auto_display"] = rf_auto_m or (f"effort: {rf_auto_e}" if rf_auto_e else "")
    for tier, usual in TIERS.items():
        item = by_key[f"AGY_{tier.upper()}_MODEL"]
        item["effective"], item["auto_display"] = roles["worker"]["tiers"][tier][0], usual
    by_key["AGY_WORKER_MODE"]["value"] = roles["worker"]["mode"]  # 没选过模式但指定过干活模型的，如实显示「自选一个」
    for spec in SPECS:
        role = spec.get("role")
        if not role:
            continue
        rinfo = roles[role]
        item = by_key[spec["key"]]
        item["tool"] = rinfo["tool"]
        if spec["field"] == "model":
            item["effective"] = rinfo["model"]
            item["auto_display"] = rinfo["model_auto_display"]
        elif spec["field"] == "effort":
            item["effective"] = rinfo["effort"]
            item["auto_display"] = rinfo["effort_auto_display"]
    return by_key, roles, proj, cur_env, file_vals


def get_value(name, env=None, home=None, project_values=None):
    """按优先级取单个设置项的值（含兼容老键映射；整机设置跳过项目值）。"""
    spec = resolve_spec(name)
    if spec is None:
        raise KeyError(f"Unknown setting: {name}")
    by_key, roles, proj, cur_env, file_vals = _build_resolved_map(env=env, home=home, project_values=project_values)
    key = spec["key"]
    if key in by_key:
        return by_key[key]["value"]
    # 兼容老键：agy-model/effort 等于 worker；claude/codex-* 在 planner 正好是该工具时等于 planner
    leg_role = spec.get("legacy_role")
    leg_field = spec.get("legacy_field")
    leg_tool = spec.get("legacy_tool")
    if leg_role == "worker":
        return roles["worker"][f"{leg_field}_raw"]
    if leg_role == "planner" and roles["planner"]["tool"] == leg_tool:
        return roles["planner"][f"{leg_field}_raw"]
    val, _ = _resolve_legacy_key_layers(key, proj, cur_env, file_vals)
    return val


def resolve_review_fast(env=None, home=None, project_values=None, cwd=None):
    """返回快审档位解析后的工具、模型、强度及来源。"""
    if project_values is None and cwd is not None:
        _, state = find_project_state(cwd=cwd, env=env)
        project_values, _ = load_project_config(state) if state else ({}, "")
    by_key, roles, _, _, _ = _build_resolved_map(env=env, home=home, project_values=project_values)
    rf_item = by_key["AGY_REVIEW_FAST_MODEL"]
    model, effort, auto_m, auto_e = _compute_review_fast(rf_item["value"], roles["reviewer"], roles["worker"])
    return {
        "role": "reviewer-fast",
        "tool": roles["reviewer"]["tool"],
        "tool_source": roles["reviewer"]["tool_source"],
        "model_raw": rf_item["value"],
        "model_source": rf_item["source"],
        "model": model,
        "effort": effort,
        "model_auto_display": auto_m,
        "effort_auto_display": auto_e,
    }


def resolve_role(role, env=None, home=None, project_values=None, cwd=None):
    """返回指定角色的工具、原始配置、auto 解析后的实际命令行值及来源。"""
    r = (role or "").strip().lower()
    if r not in ROLES:
        raise KeyError(f"Unknown role: {role}")
    if project_values is None and cwd is not None:
        _, state = find_project_state(cwd=cwd, env=env)
        project_values, _ = load_project_config(state) if state else ({}, "")
    _, roles, _, _, _ = _build_resolved_map(env=env, home=home, project_values=project_values)
    return roles[r]


def resolve_all(env=None, home=None, cwd=None, require_repo=False):
    """返回 22 个现行设置项的生效值与来源，以及 roles 字典；require_repo=True 且不在仓库里时返回错误。"""
    cur_env = os.environ if env is None else env
    root, state = find_project_state(cwd=cwd, env=cur_env)
    if require_repo and not root:
        return {"ok": False, "error": "Run inside a git repository", "items": [], "roles": {}, "root": "", "state": ""}
    proj, warn = load_project_config(state, root=root) if state else ({}, "")
    by_key, roles, _, _, _ = _build_resolved_map(env=cur_env, home=home, project_values=proj)
    items = [by_key[s["key"]] for s in SPECS]
    return {"ok": True, "error": "", "warning": warn, "items": items, "roles": roles, "root": root, "state": state}


def _legacy_keys_for_role_tool(role, tool):
    if role == "worker" and tool == "agy":
        return ("AGY_MODEL", "AGY_EFFORT")
    if role == "planner" and tool == "claude":
        return ("AGY_CLAUDE_MODEL", "AGY_CLAUDE_EFFORT")
    if role == "planner" and tool == "codex":
        return ("CODEX_MODEL", "CODEX_EFFORT")
    return ()


def set_value(name, value, home=None, env=None, probes=None, role_tool=None):
    """校验并写入全机设置；换角色工具时自动把该角色模型和强度重置为 auto。"""
    res = validate(name, value, env=env, probes=probes, home=home, role_tool=role_tool)
    if not res["ok"]:
        return {
            "ok": False,
            "error": res["error"],
            "error_key": res.get("error_key"),
            "error_args": res.get("error_args"),
            "options": res["options"],
            "warning": "",
            "spec": res["spec"],
            "before": None,
            "after": "",
            "reset_keys": [],
        }
    spec = res["spec"]
    key = spec["key"]
    vals = load_file(home)
    before = vals.get(key)
    reset_keys = []

    if spec.get("field") == "tool":
        role = spec["role"]
        old_tool = (vals.get(key) or _resolve_raw_tool(role, env=env, home=home)[0]).strip().lower()
        vals[key] = res["value"]
        if res["value"] != old_tool:
            mk = f"AGY_{role.upper()}_MODEL"
            ek = f"AGY_{role.upper()}_EFFORT"
            for rk in (mk, ek, *_legacy_keys_for_role_tool(role, old_tool), *_legacy_keys_for_role_tool(role, res["value"])):
                if rk in vals:
                    vals.pop(rk)
                    reset_keys.append(rk)
    elif spec.get("legacy"):
        vals[key] = res["value"]
        leg_role = spec.get("legacy_role")
        leg_field = spec.get("legacy_field")
        leg_tool = spec.get("legacy_tool")
        if leg_role == "worker":
            nk = f"AGY_WORKER_{leg_field.upper()}"
            if nk in vals:
                vals.pop(nk)
        elif leg_role == "planner":
            cur_planner, _ = _resolve_raw_tool("planner", env=env, home=home)
            if cur_planner == leg_tool:
                nk = f"AGY_PLANNER_{leg_field.upper()}"
                if nk in vals:
                    vals.pop(nk)
    elif spec.get("role") in ("worker", "planner") and spec.get("field") in ("model", "effort"):
        vals[key] = res["value"]
        role = spec["role"]
        cur_tool, _ = _resolve_raw_tool(role, env=env, home=home)
        leg = _legacy_key_for(key, cur_tool)
        if leg and leg in vals:
            vals.pop(leg)
        if key == "AGY_WORKER_MODEL" and res["value"].lower() != "auto" and vals.get("AGY_WORKER_MODE"):
            vals["AGY_WORKER_MODE"] = "single"  # 指定了干活模型就是要全用它，不然这项不起作用
    else:
        vals[key] = res["value"]

    save_file(vals, home=home)
    return {
        "ok": True,
        "error": "",
        "options": res["options"],
        "warning": res["warning"],
        "warning_key": res.get("warning_key"),
        "warning_args": res.get("warning_args"),
        "spec": spec,
        "before": before,
        "after": res["value"],
        "reset_keys": reset_keys,
    }


def unset_value(name, home=None, env=None):
    """从全机设置移除某一项（含对应的兼容老键/新键联动清理）。"""
    spec = resolve_spec(name)
    if spec is None:
        return {
            "ok": False,
            "error": f"Unknown setting: {name}",
            "error_key": "cli.err.unknown_setting",
            "error_args": {"name": name},
            "options": [f"{s['alias']} ({s['key']})" for s in SPECS],
            "spec": None,
            "before": None,
            "removed": False,
        }
    key = spec["key"]
    vals = load_file(home)
    targets = [key]
    if spec.get("legacy"):
        leg_role = spec.get("legacy_role")
        leg_field = spec.get("legacy_field")
        leg_tool = spec.get("legacy_tool")
        if leg_role == "worker":
            targets.append(f"AGY_WORKER_{leg_field.upper()}")
        elif leg_role == "planner":
            cur_planner, _ = _resolve_raw_tool("planner", env=env, home=home)
            if cur_planner == leg_tool:
                targets.append(f"AGY_PLANNER_{leg_field.upper()}")
    elif spec.get("role") in ("worker", "planner") and spec.get("field") in ("model", "effort"):
        role = spec["role"]
        cur_tool, _ = _resolve_raw_tool(role, env=env, home=home)
        leg = _legacy_key_for(key, cur_tool)
        if leg:
            targets.append(leg)

    before = vals.get(key)
    removed = False
    for tk in targets:
        if tk in vals:
            if before is None:
                before = vals[tk]
            vals.pop(tk)
            removed = True
    if not removed:
        return {"ok": True, "error": "", "options": [], "spec": spec, "before": None, "removed": False}
    save_file(vals, home=home)
    return {"ok": True, "error": "", "options": [], "spec": spec, "before": before, "removed": True}


def _env_lines(env=None, home=None, project_values=None):
    by_key, roles, proj, cur_env, file_vals = _build_resolved_map(env=env, home=home, project_values=project_values)
    lines = [f"{s['key']}={by_key[s['key']]['value']}" for s in SPECS]
    # 兼容老键导出解析后的实际命令行值（auto 已解析），供老脚本或自定义 config.zsh 直接使用
    cheap = _cheap_worker(roles["worker"])  # 只有查代码的 ask.sh 还在用这两个；派活的模型由 tier.py 定
    lines.append(f"AGY_MODEL={cheap['model']}")
    lines.append(f"AGY_EFFORT={cheap['effort']}")
    for s in LEGACY_SPECS:
        k = s["key"]
        if k in ("AGY_MODEL", "AGY_EFFORT"):
            continue
        if roles["planner"]["tool"] == s["legacy_tool"]:
            val = roles["planner"][s["legacy_field"]]
        else:
            raw, _ = _resolve_legacy_key_layers(k, proj, cur_env, file_vals)
            if s["legacy_field"] == "model":
                val = effective_role_model("planner", s["legacy_tool"], raw)
            else:
                val = effective_role_effort("planner", s["legacy_tool"], "auto", raw)
        lines.append(f"{k}={val}")
    return lines


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "env"
    if cmd == "env":
        proj = None
        state = ""
        root = ""
        i = 2
        while i < len(argv):
            if argv[i] == "--state" and i + 1 < len(argv):
                state = argv[i + 1]
                i += 2
            elif argv[i] == "--root" and i + 1 < len(argv):
                root = argv[i + 1]
                i += 2
            else:
                break
        if state:
            proj, _ = load_project_config(state, root=root)
        sys.stdout.write("\n".join(_env_lines(project_values=proj)) + "\n")
        return 0
    if cmd == "get" and len(argv) >= 3:
        spec = resolve_spec(argv[2])
        if spec is None:
            print(f"Unknown setting: {argv[2]}", file=sys.stderr)
            return 2
        print(get_value(spec["key"]))
        return 0
    if cmd == "role" and len(argv) >= 3:
        role = argv[2]
        as_json = "--json" in argv[3:]
        state = ""
        root = ""
        i = 3
        while i < len(argv):
            if argv[i] == "--state" and i + 1 < len(argv):
                state = argv[i + 1]
                i += 2
            elif argv[i] == "--root" and i + 1 < len(argv):
                root = argv[i + 1]
                i += 2
            else:
                i += 1
        proj = None
        if state:
            proj, _ = load_project_config(state, root=root)
        try:
            info = resolve_review_fast(project_values=proj) if role.strip().lower() == "reviewer-fast" else resolve_role(role, project_values=proj)
        except KeyError as e:
            print(str(e), file=sys.stderr)
            return 2
        if as_json:
            print(json.dumps(info, ensure_ascii=False))
        else:
            for k in ("role", "tool", "model", "effort", "model_raw", "effort_raw", "model_auto_display", "effort_auto_display"):
                print(f"{k}={info[k]}")
        return 0
    print("Usage: settings.py [env | get <key> | role <boss|planner|reviewer|worker> [--json]]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
