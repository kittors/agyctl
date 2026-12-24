"""步骤详情页和进程页：一步的命令、输出、改动、文件内容排好版上色；在跑的步骤列出真正在跑的进程。

内容来自 stepstore.py 记录的 runs/<编号>.detail；老版本跑的步骤没有记录，就把留下的摘要如实写出来。"""
import json
import os
import re
import time

import highlight
import i18n
import procs
import stepstore
import tui as T

FILE_LINES = 3000
_CUT_RE = re.compile(r"^\[\[cut (\d+)\]\]$")
TODO_MARKS = {"done": ("✓", "done"), "doing": ("●", "accent"), "todo": ("◌", "dim")}


def _t(key, lang, **kw):
    return i18n.t(key, lang, **kw)


# ---------- 排版 ----------

def hard_wrap(spans, width):
    """按宽度硬折行，空格和缩进原样保留（代码不能像正文那样按词折）。"""
    width = max(4, width)
    rows, cur, used = [], [], 0
    for text, st in spans:
        buf = []
        for ch in T.sanitize_line(text, tab_spaces=4):
            w = T.char_width(ch)
            if used + w > width:
                if buf:
                    cur.append(("".join(buf), st))
                    buf = []
                rows.append(cur)
                cur, used = [], 0
            buf.append(ch)
            used += w
        if buf:
            cur.append(("".join(buf), st))
    rows.append(cur)
    return rows


class _Page:
    """往下排一行行的小工具：小标题、带缩进的内容、带行号的内容。"""

    def __init__(self, width, lang):
        self.w, self.lang, self.rows = width, lang, []

    def gap(self):
        if self.rows and self.rows[-1]:
            self.rows.append([])

    def head(self, text, extra=()):
        self.gap()
        self.rows.append([(text, "bold_dim")] + ([("  ", "dim"), *extra] if extra else []))

    def block(self, lines, indent=2):
        for spans in lines:
            cut = _CUT_RE.match("".join(t for t, _ in spans)) if spans else None
            if cut:
                spans = [(_t("step.cut", self.lang, n=cut.group(1)), "dim")]
            for part in hard_wrap(spans, self.w - indent):
                self.rows.append([(" " * indent, "normal"), *part] if part else [])

    def numbered(self, rows, num_w):
        """rows: [(行号, 标记, spans)]；标记 @ 是段落分隔，+/- 是增删。"""
        for num, mark, spans in rows:
            if mark == "@":
                self.rows.append([(f"{'···':>{num_w}}   ", "line"), *spans])
                continue
            st = {"+": "done", "-": "failed"}.get(mark, "dim")
            lead = [(f"{num:>{num_w}} ", "dim"), (mark + " " if mark else " ", st)]
            pad = " " * (num_w + 1 + (2 if mark else 1))
            for i, part in enumerate(hard_wrap(spans, self.w - len(pad))):
                self.rows.append((lead if i == 0 else [(pad, "normal")]) + part)


def _home(path):
    home = os.path.expanduser("~")
    s = str(path or "")
    return "~" + s[len(home):] if s == home or s.startswith(home + "/") else s


def _rel(path, root):
    s = str(path or "")
    base = str(root or "").rstrip("/")
    return s[len(base) + 1:] if base and s.startswith(base + "/") else _home(s)


def _count(text):
    s = highlight.strip_ansi(text).strip("\n")
    return s.count("\n") + 1 if s else 0


def _read_now(path):
    try:
        if os.path.getsize(path) > stepstore.FILE_CAP:
            return None
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def build(ov, width, lang, now):
    """步骤详情正文 → 一行行 spans。"""
    step, det, root = ov.get("step") or {}, ov.get("detail"), ov.get("root") or ""
    info = i18n.parse_step_row(step, now=now, lang=lang)
    page = _Page(width, lang)
    params = (det or {}).get("p") or {}
    params = params if isinstance(params, dict) else {}
    tail = stepstore.tool_tail((det or {}).get("n"))
    kind = info["kind"]

    meta = []
    beg = int(step.get("t") or 0) or int(step.get("e") or 0)
    if beg:
        meta.append((_t("step.meta.start", lang), info["ts"], "normal"))
    if info.get("dur_text"):
        meta.append((_t("step.meta.live" if info["is_live"] else "step.meta.dur", lang), info["dur_text"], "accent" if info["is_live"] else "normal"))
    code = (det or {}).get("c", step.get("c"))
    if code is not None:
        meta.append((_t("step.meta.exit", lang), str(code), "done" if str(code) == "0" else "failed"))
    cwd = params.get("Cwd") or params.get("cwd") or root
    if cwd:
        meta.append((_t("step.meta.cwd", lang), _home(cwd), "normal"))
    row = []
    for label, val, st in meta:
        row += [("    " if row else "", "dim"), (label + " ", "dim"), (val, st)]
    if T._spans_width(row) > width:
        for label, val, st in meta:
            page.rows.append([(label + " ", "dim"), (val, st)])
    elif row:
        page.rows.append(row)

    if det is None:
        _build_old(page, step, kind, info, lang)
    else:
        _build_new(page, ov, det, params, tail, kind, lang)
    if info["is_live"]:
        _build_procs(page, ov.get("procs"), lang)
    return page.rows


def _build_old(page, step, kind, info, lang):
    desc = str(step.get("d") or "")
    if desc:
        page.head(_t("step.sec.cmd" if kind == "run" else "step.sec.what", lang))
        page.block(highlight.command_lines(desc[2:]) if desc.startswith("$ ") else [[(desc, "normal")]])
    out = str(step.get("o") or "")
    if out:
        page.head(_t("step.sec.err" if step.get("x") else "step.sec.last", lang))
        page.block([[(out, "failed")]] if step.get("x") else highlight.output_lines(out))
    if not info["is_live"]:
        page.gap()
        page.block([[(_t("step.old", lang), "dim")]], indent=0)


def _build_new(page, ov, det, params, tail, kind, lang):
    out, err, root = det.get("o") or "", det.get("x") or "", ov.get("root") or ""
    cmd = params.get("CommandLine") or params.get("Command")
    shown = {"CommandLine", "Command", "Cwd", "cwd"}
    patterns = ()

    if isinstance(cmd, str) and cmd.strip():
        page.head(_t("step.sec.cmd", lang))
        page.block(highlight.command_lines(cmd))
    elif tail == "run_checks" and isinstance(params.get("commands"), list):
        page.head(_t("step.sec.cmds", lang, n=len(params["commands"])))
        for c in params["commands"]:
            text = c.get("command") if isinstance(c, dict) else c
            page.block(highlight.command_lines(str(text or "")))
    elif tail == "update_steps":
        page.head(_t("step.sec.todo", lang))
        for it in params.get("steps") or params.get("items") or params.get("todos") or []:
            if isinstance(it, dict):
                state = _todo_state(it.get("status") or it.get("state"))
                mark, st = TODO_MARKS[state]
                text = str(it.get("title") or it.get("text") or it.get("content") or "")
                page.block([[(mark + " ", st), (text, {"done": "dim", "doing": "white"}.get(state, "normal"))]])
        return
    elif isinstance(params.get("queries"), list) or params.get("Query") or params.get("Pattern") or params.get("query") or params.get("pattern"):
        qs = [q for q in params.get("queries") or [] if isinstance(q, dict)] or [params]
        patterns = [q.get("pattern") or q.get("query") or q.get("Pattern") or q.get("Query") or "" for q in qs]
        page.head(_t("step.sec.query", lang))
        for q, pat in zip(qs, patterns):
            where = q.get("path") or q.get("SearchPath") or q.get("glob") or ""
            page.block([[(str(pat), "warn")] + ([("   " + _rel(where, root), "dim")] if where else [])])

    if kind == "edit" or det.get("f") or tail in stepstore.EDIT_TOOLS:
        _build_edits(page, det, params, root, lang)
        if not err:
            return
    elif not err and tail in ("read_file", "view_file", "read") and stepstore.paths_of(params):
        _build_file(page, stepstore.paths_of(params)[0], params, root, lang)
        return
    elif not (cmd or patterns or tail in ("run_checks", "read_slices", "quick_outline", "slices", "outline")):
        rest = {k: v for k, v in params.items() if k not in shown}
        if rest:
            page.head(_t("step.sec.params", lang))
            page.block(highlight.code_lines(json.dumps(rest, ensure_ascii=False, indent=2), "json"))

    if err:
        page.head(_t("step.sec.err", lang))
        page.block([[(x, "failed")] if x else [] for x in highlight.strip_ansi(err).strip("\n").split("\n")])
    if out.strip():
        n = _count(out)
        fast = str(det.get("n") or "").lower().startswith("mcp_") or patterns
        page.head(_t("step.sec.found" if patterns else "step.sec.out", lang), [(_t("step.lines", lang, n=n), "dim")])
        page.block(highlight.tool_lines(out, patterns) if fast else highlight.output_lines(out))
    elif det.get("big"):
        page.head(_t("step.sec.out", lang))
        page.block([[(_t("step.too_big", lang), "dim")]])
    elif ("c" in det or "o" in det) and not err:
        page.head(_t("step.sec.out", lang))
        page.block([[(_t("step.no_out", lang), "dim")]])


def _todo_state(v):
    s = str(v or "").lower()
    if s in ("done", "completed", "complete"):
        return "done"
    return "doing" if s in ("doing", "in_progress", "active", "running") else "todo"


def _build_edits(page, det, params, root, lang):
    files = det.get("f") or []
    if not files:
        page.head(_t("step.sec.file", lang))
        page.block([[(_rel(p, root), "cyan")] for p in stepstore.paths_of(params)] or [[(_t("step.no_diff", lang), "dim")]])
        if "x" not in det and ("o" in det or "f" in det or stepstore.paths_of(params)):
            page.block([[(_t("step.no_diff", lang), "dim")]])
        return
    for f in files:
        add, cut = highlight.diff_stat(f.get("diff"))
        extra = [(_rel(f.get("path"), root), "cyan"), ("   ", "dim"), (f"+{add}", "done"), (" ", "dim"), (f"−{cut}", "failed")]
        if f.get("new"):
            extra.append(("   " + _t("step.new_file", lang), "dim"))
        page.head(_t("step.sec.diff", lang), extra)
        rows = highlight.diff_rows(f.get("diff"), f.get("path"))
        nums = [r[0] for r in rows if isinstance(r[0], int)]
        if rows and rows[0][1] == "@":
            rows = rows[1:] if not rows[0][2] else rows
        page.numbered(rows, max(3, len(str(max(nums or [0])))))


def _build_file(page, raw, params, root, lang):
    path = os.path.expanduser(raw)
    path = path if os.path.isabs(path) else os.path.join(root, path)
    text = _read_now(path)
    page.head(_t("step.sec.file", lang), [(_rel(path, root), "cyan")])
    if text is None:
        page.block([[(_t("step.file_gone", lang), "dim")]])
        return
    lines = highlight.code_lines(text.rstrip("\n"), highlight.lang_for_path(path))
    lo, hi = 1, len(lines)
    for a, b in (("StartLine", "EndLine"), ("start_line", "end_line")):
        if str(params.get(a) or "").isdigit():
            lo = max(1, int(params[a]))
        if str(params.get(b) or "").isdigit():
            hi = min(len(lines), max(lo, int(params[b])))
    part = lines[lo - 1:hi][:FILE_LINES]
    page.block([[(_t("step.file_now", lang, n=len(lines)) + (_t("step.file_range", lang, a=lo, b=lo + len(part) - 1) if len(part) < len(lines) else ""), "dim")]])
    page.numbered([(lo + i, "", spans) for i, spans in enumerate(part)], max(3, len(str(lo + len(part)))))


def proc_cols(width, rows):
    """进程表各列宽度；端口列只有在有端口时才留。"""
    port_w = max([T.display_width(ports_text(r)) for r in rows] + [0])
    port_w = min(26, port_w)
    return {"pid": 6, "cpu": 6, "mem": 7, "dur": 9, "port": port_w, "cmd": max(10, width - 6 - 6 - 7 - 9 - 8 - (port_w + 2 if port_w else 0))}


def ports_text(r):
    return " ".join(":" + a.rsplit(":", 1)[-1] for a in r.get("ports") or [])


def proc_header(cols, lang):
    out = [(f"{'PID':>{cols['pid']}}  ", "dim"), (f"{'CPU':>{cols['cpu']}}  ", "dim"), (T.pad_width(_t("procs.col.mem", lang), cols["mem"], "right") + "  ", "dim"), (T.pad_width(_t("procs.col.dur", lang), cols["dur"], "right") + "  ", "dim")]
    if cols["port"]:
        out.append((T.pad_width(_t("procs.col.port", lang), cols["port"]) + "  ", "dim"))
    return out + [(_t("procs.col.cmd", lang), "dim")]


def proc_row(r, cols, lang):
    cpu = r.get("cpu") or 0
    st = "warn" if cpu >= 80 else ("normal" if cpu >= 1 else "dim")
    out = [
        (f"{r['pid']:>{cols['pid']}}  ", "dim"),
        (f"{cpu:.0f}%".rjust(cols["cpu"]) + "  ", st),
        (procs.mem_text(r.get("rss") or 0).rjust(cols["mem"]) + "  ", "warn" if (r.get("rss") or 0) >= 2 << 30 else "normal"),
        (T.pad_width(short_dur(r.get("sec") or 0), cols["dur"], "right") + "  ", "dim"),
    ]
    if cols["port"]:
        out.append((T.pad_width(ports_text(r), cols["port"]) + "  ", "accent"))
    depth = min(4, r.get("depth") or 0)
    head, sep, rest = procs.tidy(r.get("cmd"), r.get("cwd") or "").partition(" ")
    cmd = [("  " * (depth - 1) + "└ " if depth else "", "line"), (head, "violet"), (sep + rest, "normal")]
    return out + T._truncate_spans(cmd, cols["cmd"])


def short_dur(sec):
    m, s = divmod(int(sec), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _build_procs(page, rows, lang):
    page.head(_t("procs.title", lang), [(_t("procs.count", lang, n=len(rows)), "dim")] if rows else ())
    if rows is None:
        page.block([[(_t("procs.loading", lang), "dim")]])
        return
    if not rows:
        page.block([[(_t("procs.none", lang), "dim")]])
        return
    cols = proc_cols(page.w - 2, rows)
    page.rows.append([("  ", "dim"), *proc_header(cols, lang)])
    for r in rows:
        page.rows.append([("  ", "dim"), *proc_row(r, cols, lang)])


# ---------- 步骤详情 ----------

def lines(ov, width, lang, now):
    """正文只在内容、宽度或语言变了时重排；在跑的步骤每秒的用时单独算进键里。"""
    step = ov.get("step") or {}
    live = "e" not in step and "s" not in step
    key = (step.get("i"), step.get("e"), width, lang, ov.get("rev"), int(now) if live else 0)
    if ov.get("_key") != key:
        ov["_key"], ov["_rows"] = key, build(ov, width, lang, now)
    return ov["_rows"]


def render_step(state, ov, screen, h, ox, cw, lang):
    now = state.get("now", time.time())
    info = i18n.parse_step_row(ov.get("step") or {}, now=now, lang=lang)
    pos = _t("step.pos", lang, a=ov.get("pos", 0) + 1, b=max(1, len(ov.get("keys") or [])))
    right = []
    if info.get("result"):
        right += [(info["result"], info["result_style"]), (" · ", "dim")]
    right.append((pos, "dim"))
    rw = T._spans_width(right)
    title = [(ov["code"] + " ", "white"), (info["action"] + " ", info["action_style"]), (info["target"], "normal")]
    screen.put(0, ox, "‹", "accent")
    T._put_spans(screen, 0, ox + 2, max(6, cw - rw - 5), title)
    if rw + 10 <= cw:
        T._put_spans(screen, 0, ox + cw - rw, rw, right)
    screen.put(1, ox, "─" * cw, "line")
    rows = lines(ov, cw, lang, now)
    bh = T._text_view_height(h)
    scroll = max(0, min(max(0, len(rows) - bh), ov.get("scroll", 0)))
    for i, spans in enumerate(rows[scroll:scroll + bh]):
        if spans:
            T._put_spans(screen, 2 + i, ox, cw, spans)
    return scroll, len(rows), bh


def step_key(state, ov, key, actions):
    _, cw = T._content_frame(state["width"])
    bh = T._text_view_height(state["height"])
    total = len(lines(ov, cw, state["lang"], state.get("now", time.time())))
    if key in ("ESC", "q"):
        T._pop_overlay(state)
    elif key in ("LEFT", "RIGHT", "h", "l"):
        keys = ov.get("keys") or []
        i = ov.get("pos", 0) + (-1 if key in ("LEFT", "h") else 1)
        if 0 <= i < len(keys):
            actions.append({"type": "open_step", "code": ov["code"], "i": keys[i], "replace": True})
        else:
            T._set_msg(state, _t("step.first" if i < 0 else "step.last", state["lang"]), "normal")
    elif not T._scroll_keys(ov, key, bh, total) and key == "?":
        state["detail_stack"].append(dict(ov))
        state["overlay"] = {"type": "help", "scroll": 0}


# ---------- 进程页 ----------

def _proc_index(ov):
    rows = ov.get("procs") or []
    for i, r in enumerate(rows):
        if r["pid"] == ov.get("sel"):
            return i
    return 0


def _procs_split(h, n):
    """上面列表、下面选中那个的详情，各占多少行。"""
    body = T._text_view_height(h)
    panel = min(9, max(0, body - 5))
    if panel < 5:
        return body - 1, 0
    return max(1, min(n, body - 1 - panel)), panel


def render_procs(state, ov, screen, h, ox, cw, lang):
    rows = ov.get("procs")
    n = len(rows or [])
    screen.put(0, ox, "‹", "accent")
    T._put_spans(screen, 0, ox + 2, cw - 4, [(ov["code"] + " ", "white"), (_t("procs.title", lang), "normal")])
    if rows:
        total = [(_t("procs.count", lang, n=n), "dim"), (" · ", "dim"), (f"CPU {sum(r['cpu'] for r in rows):.0f}%", "dim"), (" · ", "dim"), (procs.mem_text(sum(r["rss"] for r in rows)), "dim")]
        T._put_spans(screen, 0, ox + cw // 2, cw - cw // 2, total, "right")
    screen.put(1, ox, "─" * cw, "line")
    if not rows:
        T._put_cell(screen, 2, ox, cw, _t("procs.loading" if rows is None else "procs.none", lang), "dim")
        return 0, 0, 1
    cols = proc_cols(cw - 2, rows)
    T._put_spans(screen, 2, ox + 2, cw - 2, proc_header(cols, lang))
    list_h, panel = _procs_split(h, n)
    cur = _proc_index(ov)
    scroll = max(0, min(ov.get("scroll", 0), n - list_h))
    scroll = min(cur, max(scroll, cur - list_h + 1))
    for i, r in enumerate(rows[scroll:scroll + list_h]):
        if scroll + i == cur:
            screen.put(3 + i, ox, "›", "accent")
        T._put_spans(screen, 3 + i, ox + 2, cw - 2, proc_row(r, cols, lang))
    if panel:
        r, y = rows[cur], 3 + list_h
        end = h - 2
        screen.put(y, ox, "─" * cw, "line")
        meta = [(_t("procs.pid", lang), str(r["pid"]), "normal"), (_t("step.meta.cwd", lang), _home(r.get("cwd")) or "—", "normal")]
        if r.get("ports"):
            meta.append((_t("procs.listen", lang), "  ".join(r["ports"]), "accent"))
        spans = []
        for label, val, st in meta:
            spans += [("    " if spans else "", "dim"), (label + " ", "dim"), (val, st)]
        T._put_spans(screen, y + 1, ox, cw, spans)
        body = []
        for ln in highlight.command_lines(_home_all(r["cmd"])):
            body += hard_wrap(ln, cw)
        for i, spans in enumerate(body[: max(0, end - y - 3)]):
            T._put_spans(screen, y + 3 + i, ox, cw, spans)
    return scroll, n, list_h


def _home_all(cmd):
    return str(cmd).replace(os.path.expanduser("~") + "/", "~/")


def procs_key(state, ov, key, actions):
    rows = ov.get("procs") or []
    cur = _proc_index(ov)
    list_h, _ = _procs_split(state["height"], len(rows))
    move = {"UP": -1, "k": -1, "DOWN": 1, "j": 1, "LEFT": -list_h, "PGUP": -list_h, "RIGHT": list_h, "PGDN": list_h, "HOME": -len(rows), "g": -len(rows), "END": len(rows), "G": len(rows)}
    if key in ("ESC", "q"):
        T._pop_overlay(state)
    elif key in move and rows:
        i = max(0, min(len(rows) - 1, cur + move[key]))
        ov["sel"] = rows[i]["pid"]
        scroll = ov.get("scroll", 0)
        ov["scroll"] = max(0, min(i, max(scroll, i - list_h + 1)))
    elif key == "r":
        actions.append({"type": "load_procs", "code": ov["code"]})
    elif key == "?":
        state["detail_stack"].append(dict(ov))
        state["overlay"] = {"type": "help", "scroll": 0}
