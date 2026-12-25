"""老板信息采集、标题提取、上下文提醒、优先级、待办读取与老板会话入口。

只提取非敏感元信息（工具、应用名、版本、模型、推理强度与上下文用量数字），
绝不读取或保存对话正文，也绝不接触账号、邮箱、密钥或凭据文件。

CLI 用法：
  python3 -I boss_info.py record <rec_path>
  python3 -I boss_info.py context-hint <limit>
  python3 -I boss_info.py calls-hint <code>
  python3 -I boss_info.py title <brief_path>
  python3 -I boss_info.py prio <code> high|normal
  python3 -I boss_info.py last [--json]
"""
import datetime
import glob
import json
import os
import re
import sys
import tempfile
import time

_SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import i18n  # noqa: E402
import session  # noqa: E402
import settings  # noqa: E402

TAIL_BYTES = 65536
CALLS_TAIL_BYTES = 32 * 1024 * 1024  # 数老板调用次数时最多往回读这么多
CALLS_PER_BATCH = 6
CALLS_WINDOW = 10
LAST_BOSS_FIELDS = ("boss_tool", "boss_app", "boss_ver", "boss_model", "boss_effort")
LAST_BOSS_ALL_FIELDS = LAST_BOSS_FIELDS + ("t",)
PRIO_VALUES = ("high", "normal")
TODO_STATES = ("done", "doing", "todo")
CODE_RE = re.compile(r"[ac]\d+")
HEADING_RE = re.compile(r"^\s*(#+)\s+(.+?)\s*$")
BRIEF_PREFIX_RE = re.compile(r"^本批任务(?:\s*[（(][^）)]*[）)])?\s*[：:]\s*")
BATCH_PREFIX_RE = re.compile(r"^[a-z][a-z0-9]*-\d+(?:-[a-z0-9]+)*\s*[：:]\s*")
GENERIC_WORDS = (
    "验收标准", "验收", "本批任务", "要做的", "要改的",
    "背景", "结论", "目标", "说明", "概述", "现状", "范围",
    "别做", "不做", "怎么搭", "怎么做", "必须改",
)
GENERIC_HEADING_RE = re.compile(
    r"^(?:" + "|".join(GENERIC_WORDS) + r")(?:\s*[（(][^）)]*[）)])?\s*[：:]?\s*$"
)
MANUAL_REWORK_RE = re.compile(r"^返工第\s*\d+\s*轮(?:\s*[（(][^）)]*[）)])?\s*[：:]?\s*$")
AUTO_REWORK_RE = re.compile(r"^(返工第\s*\d+\s*轮)\s*[：:]\s*(.*)$")
FIX_SUFFIX_RE = re.compile(r"-fix\d+$")
FENCE_RE = re.compile(r"^\s*(?:```|~~~)")
NUMBERED_ITEM_RE = re.compile(r"^(\d+)[.、]\s+(.+?)\s*$")
LIST_ITEM_RE = re.compile(r"^(\s*)(\d+)[.、]\s+(.+?)\s*$")
BOLD_LEAD_RE = re.compile(
    r"^\*\*([^*]+?)\*\*(?:\s*$|\s*[：:。；;，,（(—]|\s+-\s+)"
    r"|^\*\*([^*]+?[。！？；;：:])\*\*"
    r"|^\*\*([^*]+?[，,])\*\*(?:\s+|$)"
)
MD_LINK_RE = re.compile(r"\[([^\]]+)\]\([^)]+\)")
MD_BOLD_RE = re.compile(r"\*\*([^*]+?)\*\*|__([^_]+?)__")
MD_CODE_RE = re.compile(r"`([^`]+)`")
SENTENCE_SPLIT_RE = re.compile(r"[。！？；;：]|:\s+|\.\s+")
SENTENCE_END_RE = re.compile(r"[。！？；;]|\.\s+")
SKIP_LIST_SECTIONS = frozenset(("验收", "验收标准"))
TASK_LIST_SECTIONS = frozenset(("要做的", "要改的", "本批任务", "目标", "返工"))
TASK_NAME_MAX_LEN = 28
CLAUDE_VER_RE = re.compile(r"claude-code[_/-](\d+(?:[-.]\d+)+)(?:[_/\s]|$)", re.IGNORECASE)
GENERIC_VER_RE = re.compile(r"(?:^|[_/\s-])(\d+[.-]\d+[.-]\d+)(?:[_/\s-]|$)")
MODEL_FIELD_RE = re.compile(r'"model"\s*:\s*"([^"\r\n\\]+)"')


def _clean_val(val):
    if val is None:
        return ""
    s = str(val).replace("\r", " ").replace("\n", " ").replace("\x00", "").strip()
    return s


def _empty_boss():
    return {k: "" for k in LAST_BOSS_FIELDS}


def _parse_version_from_agent(raw, prefix=None):
    text = _clean_val(raw)
    if not text:
        return ""
    if prefix == "claude":
        m = CLAUDE_VER_RE.search(text)
        if m:
            return m.group(1).replace("-", ".")
    if prefix and not text.lower().startswith(prefix):
        return ""
    m = GENERIC_VER_RE.search(text)
    if m:
        return m.group(1).replace("-", ".")
    return ""


def _projects_base(env=None, projects_dir=None):
    if projects_dir:
        return str(projects_dir)
    cur = os.environ if env is None else env
    if env is not None and cur.get("HOME"):
        return os.path.join(cur["HOME"], ".claude", "projects")
    return os.path.expanduser("~/.claude/projects")


def _find_claude_transcripts(sid, env=None, projects_dir=None):
    if not sid or not session.SID_RE.fullmatch(sid):
        return []
    base = _projects_base(env=env, projects_dir=projects_dir)
    paths = glob.glob(os.path.join(base, "*", sid + ".jsonl"))
    try:
        paths.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    except OSError:
        pass
    return paths


def _read_tail_chunk(path, max_bytes=TAIL_BYTES):
    """只读文件末尾 max_bytes 字节，返回 (原始文本, 是否从中间截断, 完整行列表)。"""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            start = max(0, size - max_bytes)
            f.seek(start)
            data = f.read(max_bytes)
    except OSError:
        return "", False, []
    text = data.decode("utf-8", errors="replace")
    lines = text.splitlines()
    if start > 0 and lines:
        return text, True, lines[1:]
    return text, False, lines


def _extract_model_from_obj(obj):
    if not isinstance(obj, dict):
        return ""
    candidates = [obj.get("model")]
    msg = obj.get("message")
    if isinstance(msg, dict):
        candidates.append(msg.get("model"))
    for c in candidates:
        if isinstance(c, str):
            val = _clean_val(c)
            if val and val != "<synthetic>":
                return val
    return ""


def _read_claude_model(sid, env=None, projects_dir=None):
    """只从 Claude 会话记录末尾 64KB 提取最近一条真实 model 字段，不读不存对话正文。"""
    for path in _find_claude_transcripts(sid, env=env, projects_dir=projects_dir):
        raw_text, truncated, lines = _read_tail_chunk(path, TAIL_BYTES)
        fallback = ""
        for line in reversed(lines):
            s = line.strip()
            if not s or '"model"' not in s:
                continue
            try:
                obj = json.loads(s)
            except ValueError:
                if not fallback:
                    for m in reversed(MODEL_FIELD_RE.findall(s)):
                        val = _clean_val(m)
                        if val and val != "<synthetic>":
                            fallback = val
                            break
                continue
            model = _extract_model_from_obj(obj)
            if model:
                return model
        if fallback:
            return fallback
        if truncated and '"model"' in raw_text:
            for m in reversed(MODEL_FIELD_RE.findall(raw_text)):
                val = _clean_val(m)
                if val and val != "<synthetic>":
                    return val
    return ""


def _usage_input_total(usage):
    if not isinstance(usage, dict):
        return None
    keys = ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")
    found = False
    total = 0
    for k in keys:
        v = usage.get(k)
        if isinstance(v, bool):
            continue
        if isinstance(v, (int, float)) and v >= 0:
            total += int(v)
            found = True
    return total if found else None


def _extract_usage_tokens(obj):
    if not isinstance(obj, dict):
        return None
    msg = obj.get("message")
    if isinstance(msg, dict):
        n = _usage_input_total(msg.get("usage"))
        if n is not None:
            return n
    return _usage_input_total(obj.get("usage"))


def _codex_sessions_base(env=None):
    cur = os.environ if env is None else env
    if cur.get("CODEX_HOME"):
        return os.path.join(cur["CODEX_HOME"], "sessions")
    if env is not None and cur.get("HOME"):
        return os.path.join(cur["HOME"], ".codex", "sessions")
    return os.path.expanduser("~/.codex/sessions")


def _find_codex_rollouts(tid, env=None):
    if not tid or not session.SID_RE.fullmatch(tid):
        return []
    base = _codex_sessions_base(env=env)
    patterns = (
        os.path.join(base, "*", "*", "*", f"rollout-*{tid}*.jsonl"),
        os.path.join(base, f"rollout-*{tid}*.jsonl"),
    )
    paths = []
    for pat in patterns:
        for p in glob.glob(pat):
            if p not in paths:
                paths.append(p)
    try:
        paths.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    except OSError:
        pass
    return paths


def _extract_codex_token_count(obj):
    if not isinstance(obj, dict):
        return None
    payload = obj.get("payload")
    candidates = []
    if isinstance(payload, dict) and payload.get("type") == "token_count":
        candidates.append(payload.get("info"))
    if obj.get("type") == "token_count":
        candidates.append(obj.get("info"))
    for info in candidates:
        if not isinstance(info, dict):
            continue
        last_u = info.get("last_token_usage")
        if isinstance(last_u, dict):
            tot = last_u.get("total_tokens")
            if isinstance(tot, (int, float)) and not isinstance(tot, bool) and tot >= 0:
                return int(tot)
    return None


def read_boss_context_tokens(env=None, home=None, projects_dir=None):
    """只读老板会话记录末尾 64KB 最近一条用量数字（支持 Claude Code 和 Codex）；取不到返回 None。"""
    _ = home  # 保留参数签名与其他接口统一
    cur = os.environ if env is None else env
    sid = _clean_val(cur.get("CLAUDE_CODE_SESSION_ID"))
    if sid:
        for path in _find_claude_transcripts(sid, env=cur, projects_dir=projects_dir):
            _, _, lines = _read_tail_chunk(path, TAIL_BYTES)
            for line in reversed(lines):
                s = line.strip()
                if not s or '"usage"' not in s:
                    continue
                try:
                    obj = json.loads(s)
                except ValueError:
                    continue
                n = _extract_usage_tokens(obj)
                if n is not None:
                    return n
        return None
    tid = _clean_val(cur.get("CODEX_THREAD_ID"))
    if tid:
        for path in _find_codex_rollouts(tid, env=cur):
            _, _, lines = _read_tail_chunk(path, TAIL_BYTES)
            for line in reversed(lines):
                s = line.strip()
                if not s or '"token_count"' not in s:
                    continue
                try:
                    obj = json.loads(s)
                except ValueError:
                    continue
                n = _extract_codex_token_count(obj)
                if n is not None:
                    return n
        return None
    return None


def _format_wan(tokens):
    val = tokens / 10000.0
    txt = f"{val:.1f}".rstrip("0").rstrip(".")
    return f"{txt}万"


def _format_k(tokens):
    val = tokens / 1000.0
    if val >= 100:
        return f"{round(val)}k"
    txt = f"{val:.1f}".rstrip("0").rstrip(".")
    return f"{txt}k"


def context_hint(limit, env=None, home=None, projects_dir=None, lang=None):
    """超过阈值时返回一行上下文提醒；limit <= 0 或未超阈值或取不到用量返回空串。"""
    try:
        cap = int(limit)
    except (TypeError, ValueError):
        return ""
    if cap <= 0:
        return ""
    n = read_boss_context_tokens(env=env, home=home, projects_dir=projects_dir)
    if n is None or n <= cap:
        return ""
    if i18n.resolve_lang(lang, env=env, home=home) == "zh":
        return f"老板上下文已约 {_format_wan(n)} token：后面只看短结论，查代码、看日志交给 ask.sh；不用换会话"
    return (f"Boss context is about {_format_k(n)} tokens: from now on read only the short conclusions "
            "and let ask.sh look things up; no need to switch sessions")


def count_boss_calls(sid, since, until, env=None, projects_dir=None):
    """老板会话在这段时间里调了几次模型（同一次回复会记成几行，按消息编号合起来数）；没有会话记录返回 None。"""
    paths = _find_claude_transcripts(sid, env=env, projects_dir=projects_dir)
    if not paths:
        return None
    _, _, lines = _read_tail_chunk(paths[0], CALLS_TAIL_BYTES)
    seen = set()
    for line in lines:
        if '"type":"assistant"' not in line or '"usage"' not in line:
            continue
        try:
            obj = json.loads(line)
            at = datetime.datetime.fromisoformat(str(obj.get("timestamp")).replace("Z", "+00:00")).timestamp()
        except ValueError:
            continue
        if since < at <= until and not obj.get("isSidechain"):
            seen.add((obj.get("message") or {}).get("id"))
    return len(seen)


def boss_calls(code, home=None, env=None, projects_dir=None):
    """这个老板会话最近十来批，平均每批调几次模型：(调用次数, 批数)。

    同一个会话常常同时派几条线，按单条线算会互相冲掉，所以合起来看。返工批不算批数。
    派第一批之前要聊需求、看代码，不算；不到 3 批看不出什么，返回 None。
    """
    runs_dir = os.path.join(home or session.HOME, "runs")
    sid = session.load(os.path.join(runs_dir, code + ".rec")).get("by", "")
    starts = []
    for path in glob.glob(os.path.join(runs_dir, "a*.rec")) if sid else []:
        r = session.load(path)
        if r.get("by") == sid and r.get("role") == "lead" and not r.get("fix_of") and str(r.get("start", "")).isdigit():
            starts.append(int(r["start"]))
    starts = sorted(starts)[-CALLS_WINDOW:]
    if len(starts) < 3:
        return None
    n = count_boss_calls(sid, starts[0], time.time(), env=env, projects_dir=projects_dir)
    return None if n is None else (n, len(starts))


def calls_hint(code, home=None, env=None, projects_dir=None, lang=None):
    """老板平均每批调用太多次就提醒一行，没超或数不出来返回空串。"""
    n, count = boss_calls(code, home=home, env=env, projects_dir=projects_dir) or (0, 1)
    if n <= CALLS_PER_BATCH * count:
        return ""
    per = f"{n / count:.1f}".rstrip("0").rstrip(".")
    if i18n.resolve_lang(lang, env=env, home=home) == "zh":
        return (f"老板会话最近 {count} 批平均每批调用 {per} 次（目标 {CALLS_PER_BATCH} 次以内）："
                "把能写的几批说明一次写好、一条命令派出去，查代码交给 ask.sh")
    return (f"The boss session averaged {per} calls per batch over the last {count} batches (target: {CALLS_PER_BATCH}): "
            "write several briefs at once, send them in one command, and let ask.sh look things up")


def _strip_title_prefix(raw, batch=""):
    text = " ".join(str(raw or "").split())
    if not text:
        return ""
    b = _clean_val(batch)
    batch_exact_re = re.compile(rf"^{re.escape(b)}\s*[：:]\s*") if b else None
    for _ in range(3):
        prev = text
        text = BRIEF_PREFIX_RE.sub("", text, count=1).strip()
        if batch_exact_re:
            text = batch_exact_re.sub("", text, count=1).strip()
        text = BATCH_PREFIX_RE.sub("", text, count=1).strip()
        if text == prev:
            break
    return text


def _normalize_generic_section(text):
    if GENERIC_HEADING_RE.match(text):
        for word in GENERIC_WORDS:
            if text.startswith(word):
                return word
    if MANUAL_REWORK_RE.match(text):
        return "返工"
    return ""


def is_generic_title(title, batch=""):
    """判断标题是否为通用词、手写返工，或原标题为空/通用词的自动返工。"""
    s = _strip_title_prefix(title, batch=batch)
    if not s:
        return True
    m_auto = AUTO_REWORK_RE.match(s)
    if m_auto:
        orig_batch = FIX_SUFFIX_RE.sub("", _clean_val(batch))
        inner = _strip_title_prefix(m_auto.group(2), batch=orig_batch)
        return not inner or bool(_normalize_generic_section(inner))
    return bool(_normalize_generic_section(s))


def _strip_md_inline(text):
    text = MD_LINK_RE.sub(r"\1", text)
    text = MD_BOLD_RE.sub(lambda m: m.group(1) if m.group(1) is not None else m.group(2), text)
    return MD_CODE_RE.sub(r"\1", text)


def _clean_task_name(raw, batch=""):
    text = " ".join(str(raw or "").split())
    if not text:
        return ""
    m_bold = BOLD_LEAD_RE.match(text)
    if m_bold:
        lead = next(g for g in m_bold.groups() if g is not None)
        candidate = _strip_md_inline(lead).strip()
    else:
        candidate = _strip_md_inline(text).strip()
    candidate = " ".join(_strip_title_prefix(candidate, batch=batch).split())
    if len(candidate) > TASK_NAME_MAX_LEN:
        m_sep = SENTENCE_SPLIT_RE.search(candidate)
        if m_sep and m_sep.start() >= 4:
            candidate = candidate[: m_sep.start()].strip()
        else:
            m_end = SENTENCE_END_RE.search(candidate)
            if m_end and m_end.start() >= 4:
                candidate = candidate[: m_end.start()].strip()
    return candidate.rstrip("。！？；;：:，,")


def title_from_brief(path, batch=""):
    """从批次说明提取展示名：优先非通用标题，否则取第一条任务（多项加「等 N 项」）。无内容返回空串。"""
    if not path:
        return ""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return ""

    eff_batch = _clean_val(batch)
    if not eff_batch:
        stem = os.path.basename(str(path))
        if stem.lower().endswith(".md"):
            eff_batch = stem[:-3]

    in_fence = False
    headings = []
    list_items = []
    cur_section = ""

    for idx, line in enumerate(lines):
        if FENCE_RE.match(line):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        mh = HEADING_RE.match(line)
        if mh:
            level = len(mh.group(1))
            raw_h = mh.group(2).strip()
            headings.append((idx, level, raw_h))
            stripped = _strip_title_prefix(raw_h, batch=eff_batch)
            cur_section = _normalize_generic_section(stripped) if stripped else ""
            continue
        ml = LIST_ITEM_RE.match(line)
        if ml:
            indent = len(ml.group(1).expandtabs(4))
            list_items.append((idx, indent, int(ml.group(2)), ml.group(3).strip(), cur_section))

    for pos, (_, level, raw_h) in enumerate(headings):
        stripped = _strip_title_prefix(raw_h, batch=eff_batch)
        if not stripped or _normalize_generic_section(stripped):
            continue
        mn = NUMBERED_ITEM_RE.match(stripped)
        if mn:
            first = _clean_task_name(mn.group(2), batch=eff_batch)
            if not first:
                continue
            count = 1
            for _, next_level, next_raw in headings[pos + 1 :]:
                if next_level < level:
                    break
                if next_level > level:
                    continue
                next_stripped = _strip_title_prefix(next_raw, batch=eff_batch)
                if NUMBERED_ITEM_RE.match(next_stripped):
                    count += 1
                else:
                    break
            return f"{first} 等 {count} 项" if count > 1 else first
        return " ".join(stripped.split())

    def _pick_from_lists(items):
        if not items:
            return ""
        first_idx, first_indent, _, first_raw, _ = items[0]
        next_h_idx = next((hi for hi, _, _ in headings if hi > first_idx), len(lines))
        first_name = _clean_task_name(first_raw, batch=eff_batch)
        if not first_name:
            return ""
        count = 1
        for it_idx, it_indent, _, _, _ in items[1:]:
            if it_idx >= next_h_idx:
                break
            if it_indent == first_indent:
                count += 1
        return f"{first_name} 等 {count} 项" if count > 1 else first_name

    task_lists = [it for it in list_items if it[4] in TASK_LIST_SECTIONS]
    if task_lists:
        res = _pick_from_lists(task_lists)
        if res:
            return res
    other_lists = [it for it in list_items if it[4] not in SKIP_LIST_SECTIONS]
    if other_lists:
        res = _pick_from_lists(other_lists)
        if res:
            return res
    return ""


def resolve_title(run, brief_path=None):
    """返回去掉前缀后的任务展示名；为空、通用词或返工原标题空/通用时现读说明文件，读不到返回空串。"""
    if not isinstance(run, dict):
        return ""
    if run.get("kind") == "ask":
        return _clean_val(run.get("title"))
    batch = _clean_val(run.get("batch"))
    state_dir = _clean_val(run.get("state"))
    raw_title = _clean_val(run.get("title"))
    cleaned = _strip_title_prefix(raw_title, batch=batch)
    if cleaned:
        m_auto = AUTO_REWORK_RE.match(cleaned)
        if m_auto:
            prefix = " ".join(m_auto.group(1).split())
            orig_batch = FIX_SUFFIX_RE.sub("", batch)
            orig_clean = _strip_title_prefix(m_auto.group(2), batch=orig_batch)
            if orig_clean and not _normalize_generic_section(orig_clean):
                return f"{prefix}：{orig_clean}"
            if state_dir and orig_batch:
                orig_brief = os.path.join(state_dir, orig_batch + ".md")
            elif brief_path and orig_batch and orig_batch != batch:
                orig_brief = os.path.join(os.path.dirname(str(brief_path)), orig_batch + ".md")
            else:
                orig_brief = ""
            orig_title = title_from_brief(orig_brief, batch=orig_batch)
            return f"{prefix}：{orig_title}" if orig_title else ""
        if not _normalize_generic_section(cleaned):
            return cleaned
    if brief_path is None:
        brief_path = os.path.join(state_dir, batch + ".md") if (state_dir and batch) else ""
    return title_from_brief(brief_path, batch=batch)


def collect_boss(env=None, home=None, projects_dir=None):
    """采集当前老板会话的元信息，不执行慢命令、不读对话正文、不碰账号/邮箱/密钥。"""
    _ = home
    cur = os.environ if env is None else env
    info = _empty_boss()

    claude_sid = _clean_val(cur.get("CLAUDE_CODE_SESSION_ID"))
    if claude_sid:
        info["boss_tool"] = "claude"
        info["boss_app"] = "Claude Code"
        info["boss_ver"] = _parse_version_from_agent(cur.get("AI_AGENT"), prefix="claude")
        info["boss_effort"] = _clean_val(cur.get("CLAUDE_EFFORT")) or _clean_val(cur.get("CLAUDE_CODE_EFFORT_LEVEL"))
        info["boss_model"] = _read_claude_model(claude_sid, env=cur, projects_dir=projects_dir)
        return info

    codex_tid = _clean_val(cur.get("CODEX_THREAD_ID"))
    if codex_tid:
        info["boss_tool"] = "codex"
        info["boss_app"] = "Codex"
        info["boss_ver"] = (
            _clean_val(cur.get("CODEX_VERSION"))
            or _clean_val(cur.get("CODEX_CLI_VERSION"))
            or _parse_version_from_agent(cur.get("AI_AGENT"), prefix="codex")
        )
        info["boss_model"] = _clean_val(cur.get("CODEX_MODEL"))
        info["boss_effort"] = _clean_val(cur.get("CODEX_EFFORT")) or _clean_val(cur.get("CODEX_REASONING_EFFORT"))
        return info

    agy_cid = _clean_val(cur.get("ANTIGRAVITY_CONVERSATION_ID"))
    if agy_cid:
        info["boss_tool"] = "antigravity"
        info["boss_app"] = "Antigravity"
        info["boss_ver"] = (
            _clean_val(cur.get("ANTIGRAVITY_LS_VERSION"))
            or _clean_val(cur.get("ANTIGRAVITY_VERSION"))
            or _parse_version_from_agent(cur.get("AI_AGENT"), prefix="antigravity")
        )
        info["boss_model"] = _clean_val(cur.get("ANTIGRAVITY_MODEL"))
        info["boss_effort"] = _clean_val(cur.get("ANTIGRAVITY_EFFORT")) or _clean_val(cur.get("ANTIGRAVITY_REASONING_EFFORT"))
        return info

    info["boss_tool"] = "terminal"
    return info


def last_boss_path(home=None):
    return os.path.join(settings.home_dir(home), "boss.last")


def save_last_boss(info, home=None):
    """原子写入 $AGY_HOME/boss.last（纯 键=值 文本，仅保留白名单元信息字段）。"""
    path = last_boss_path(home)
    parent = os.path.dirname(path)
    os.makedirs(parent, exist_ok=True)
    src = info if isinstance(info, dict) else {}
    vals = {k: _clean_val(src.get(k)) for k in LAST_BOSS_FIELDS}
    raw_t = _clean_val(src.get("t"))
    vals["t"] = raw_t if raw_t.isdigit() else str(int(time.time()))
    content = "".join(f"{k}={vals[k]}\n" for k in LAST_BOSS_ALL_FIELDS)
    fd, tmp = tempfile.mkstemp(prefix=".boss.last.", dir=parent)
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
    return path


def load_last_boss(home=None):
    """读取 $AGY_HOME/boss.last，不存在时返回空字典；仅保留白名单字段。"""
    path = last_boss_path(home)
    out = {}
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return out
    allowed = set(LAST_BOSS_ALL_FIELDS)
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        k, sep, v = line.partition("=")
        if not sep:
            continue
        key = k.strip()
        if key in allowed:
            out[key] = _clean_val(v)
    return out


def _append_lines(path, lines):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    need_nl = False
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            if f.tell() > 0:
                f.seek(-1, os.SEEK_END)
                need_nl = f.read(1) != b"\n"
    except OSError:
        need_nl = False
    with open(path, "a", encoding="utf-8") as f:
        if need_nl:
            f.write("\n")
        for ln in lines:
            f.write(ln + "\n")


def record_boss(rec_path, env=None, home=None, projects_dir=None):
    """采集老板信息并追加到登记文件 rec_path；非 terminal 时更新 boss.last。"""
    info = collect_boss(env=env, home=home, projects_dir=projects_dir)
    _append_lines(rec_path, [f"{k}={info[k]}" for k in LAST_BOSS_FIELDS])
    if info["boss_tool"] != "terminal":
        save_last_boss(info, home=home)
    return info


def set_prio(code, prio, home=None):
    """设置任务优先级（high|normal），并同步更新所有 parent=code 的分身登记。"""
    c = _clean_val(code).lower()
    if not CODE_RE.fullmatch(c):
        return {"ok": False, "error": f"Invalid run id: {code}", "exit_code": 2}
    p = _clean_val(prio).lower()
    if p not in PRIO_VALUES:
        return {"ok": False, "error": f"Invalid priority: {prio} (expected high|normal)", "exit_code": 2}
    runs_dir = os.path.join(settings.home_dir(home), "runs")
    target = os.path.join(runs_dir, c + ".rec")
    if not os.path.isfile(target):
        return {"ok": False, "error": f"Run not found: {c}", "exit_code": 1}
    _append_lines(target, [f"prio={p}"])
    children = []
    for rec_file in sorted(glob.glob(os.path.join(runs_dir, "*.rec"))):
        child_code = os.path.basename(rec_file)[:-4]
        if child_code == c:
            continue
        data = session.load(rec_file)
        if _clean_val(data.get("parent")).lower() == c:
            _append_lines(rec_file, [f"prio={p}"])
            children.append(child_code)
    return {"ok": True, "code": c, "prio": p, "children": children}


def _normalize_todo_state(raw_state):
    s = _clean_val(raw_state).lower()
    if s in ("done", "completed", "skipped", "failed", "complete", "finished"):
        return "done"
    if s in ("in_progress", "doing", "active", "running"):
        return "doing"
    return "todo"


def read_todo(code, home=None):
    """读取 runs/<code>.todo，返回 {"t": int, "items": [{"text": ..., "state": "done|doing|todo"}]} 或 None。"""
    c = _clean_val(code).lower()
    if not CODE_RE.fullmatch(c):
        return None
    path = os.path.join(settings.home_dir(home), "runs", c + ".todo")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        return None
    items = []
    for raw in data["items"]:
        if not isinstance(raw, dict):
            continue
        text = _clean_val(raw.get("text") or raw.get("title"))
        if not text:
            continue
        state = str(raw.get("state") or "todo").strip().lower()
        if state not in TODO_STATES:
            state = _normalize_todo_state(state)
        items.append({"text": text, "state": state})
    ts = data.get("t")
    return {"t": int(ts) if isinstance(ts, (int, float)) and not isinstance(ts, bool) else 0, "items": items}


def open_boss_cmd(cwd=None, env=None, home=None, lang=None):
    """按 settings.get_value('boss') 返回打开老板工具的命令或 auto 提示。"""
    _ = cwd
    cur_lang = i18n.resolve_lang(lang, env=env, home=home)
    tool = _clean_val(settings.get_value("boss", env=env, home=home)).lower()
    if tool == "auto":
        msg = "在哪个会话里派活，哪个就是老板" if cur_lang == "zh" else "Whichever session dispatches tasks is the boss."
        return {"ok": True, "tool": "auto", "cmd": [], "message": msg}
    if tool in ("claude", "codex", "agy"):
        msg = f"正在打开 {tool}" if cur_lang == "zh" else f"Opening {tool}"
        return {"ok": True, "tool": tool, "cmd": [tool], "message": msg}
    err = f"不支持的老板设置：{tool}" if cur_lang == "zh" else f"Unsupported boss setting: {tool}"
    return {"ok": False, "tool": tool, "cmd": [], "error": err}


def _usage():
    return (
        "Usage:\n"
        "  boss_info.py record <rec_path>\n"
        "  boss_info.py context-hint <limit>\n"
        "  boss_info.py calls-hint <code>\n"
        "  boss_info.py title <brief_path>\n"
        "  boss_info.py prio <code> high|normal\n"
        "  boss_info.py last [--json]"
    )


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print(_usage(), file=sys.stderr)
        return 2
    sub = args[0]
    if sub == "record" and len(args) == 2:
        record_boss(args[1])
        return 0
    if sub == "context-hint" and len(args) == 2:
        hint = context_hint(args[1])
        if hint:
            print(hint)
        return 0
    if sub == "calls-hint" and len(args) == 2:
        hint = calls_hint(args[1])
        if hint:
            print(hint)
        return 0
    if sub == "title" and len(args) == 2:
        print(title_from_brief(args[1]))
        return 0
    if sub == "prio" and len(args) == 3:
        res = set_prio(args[1], args[2])
        if not res["ok"]:
            print(res["error"], file=sys.stderr)
            return int(res.get("exit_code", 1))
        tail = f" (+{len(res['children'])}: {', '.join(res['children'])})" if res["children"] else ""
        print(f"{res['code']} prio={res['prio']}{tail}")
        return 0
    if sub == "last" and len(args) in (1, 2):
        as_json = len(args) == 2 and args[1] == "--json"
        if len(args) == 2 and not as_json:
            print(_usage(), file=sys.stderr)
            return 2
        data = load_last_boss()
        if as_json:
            print(json.dumps(data, ensure_ascii=False))
        else:
            for k in LAST_BOSS_ALL_FIELDS:
                if k in data:
                    print(f"{k}={data[k]}")
        return 0
    print(_usage(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
