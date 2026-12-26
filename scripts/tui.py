"""agyctl 全屏 TUI（标准库 curses）：清爽排版、中英文切换、整屏导航与后台刷新。

状态流：state + event -> (new_state, actions)，纯函数不依赖 curses，便于直接单元测试。
绘制流：render(state, screen)，支持 curses 屏幕和带样式网格 StyledGrid（别名 TextGrid）。
动作执行一律复用 status.py、tell.py、stop.py、watch.py、settings.py 与 i18n.py。
"""
import curses
import os
import queue
import re
import select
import sys
import termios
import threading
import time
import tty
import unicodedata

import about
import activity
import boss_info
import gate
import i18n
import metrics
import palette
import procs
import session
import settings
import stats
import status
import stepstore
import stop
import tell
import tui_about
import tui_stats
import tui_step
import watch

MIN_WIDTH = 50
MIN_HEIGHT = 10
MAX_CONTENT_W = 110
REFRESH_INTERVAL = 2.0
RECENT_DAYS_SEC = 7 * 86400
STATS_INTERVAL = 10.0
PROCS_INTERVAL = 4.0
TABS = ("runs", "stats", "settings", "about")

BARS_BASE = 0xF5000
BARS_LEVELS = 14
BARS_END = BARS_BASE + BARS_LEVELS
BARS_LABEL_W = 5
BARS_VAL_W = 11
BARS_START_COL = BARS_LABEL_W + BARS_VAL_W

SETTINGS_ROLES = ("boss", "planner", "reviewer", "worker")
SETTINGS_ROLE_COLS = ("tool", "model", "effort")
SETTINGS_GROUPS = (
    ("set.group.concurrency", ("mode", "heavy", "workers", "solo-wait", "mem-floor", "cpu-floor")),
    ("set.group.workmode", ("worker-mode", "hard-model", "normal-model", "easy-model")),
    ("set.group.flow", ("self-check", "fix-rounds", "boss-context", "idle", "review-fast-model", "worker-context", "worker-budget", "ask-effort")),
    ("set.group.ui", ("lang",)),
)

_ANSI_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-Z\\-_])")
_SAFE_SYMBOLS = set("●◌✓■✗✘✔✕✖!└›‹—…·↑↓←→─━│┌┐┘┤├┬┴┼•▁▂▃▄▅▆▇█★❯")
_NO_LINE_START = set("，。、；：！？）》】」』”’、,.!?;:)]}%…—")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
_MD_BOLD_RE = re.compile(r"\*\*(.+?)\*\*|__(.+?)__")
_MD_CODE_RE = re.compile(r"`([^`]+)`")
_MD_LIST_RE = re.compile(r"^(\s*)([-*]|\d+\.)\s+(.*)$")
_MD_SEP_CELL_RE = re.compile(r"^:?-{2,}:?$")


def _display_doc_path(path, root=""):
    p = str(path or "")
    r = str(root or "").rstrip("/")
    if r and (p == r or p.startswith(r + "/")):
        rel = p[len(r) + 1 :]
        if rel:
            return rel
    return i18n.shorten_home(p)


def _tr(key, lang=None, **kwargs):
    return i18n.t(key, i18n.resolve_lang(lang), **kwargs)


def _resolve_state_lang(state=None, settings_data=None):
    if state and state.get("lang") in ("en", "zh"):
        return state["lang"]
    sd = settings_data if settings_data is not None else ((state or {}).get("settings_data") or {})
    for item in sd.get("items") or []:
        if item.get("key") == "AGY_LANG":
            val = (item.get("value") or "").strip().lower()
            if val in ("en", "zh"):
                return val
            if val == "auto":
                return i18n.detect_system_lang()
    return i18n.resolve_lang(None)


def _fmt_tokens(val, lang):
    return i18n.tokens_fmt(val, lang)


def _is_emoji_char(ch):
    cp = ord(ch)
    if BARS_BASE <= cp <= BARS_END:
        return False
    if ch in _SAFE_SYMBOLS:
        return False
    if cp >= 0x1F000:
        return True
    if 0x231A <= cp <= 0x23FA:
        return True
    if 0x2600 <= cp <= 0x27BF:
        return True
    if 0x2B00 <= cp <= 0x2BFF:
        return True
    if cp in (0x203C, 0x2049, 0x2122, 0x2139, 0x00A9, 0x00AE):
        return True
    return False


def char_width(ch):
    """单个安全可见字符的终端显示列宽（中文/全角 2，零宽 0，其余 1）。"""
    if not ch:
        return 0
    cp = ord(ch)
    if cp < 32 or (0x7F <= cp <= 0x9F):
        return 0
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf"):
        return 0
    if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def display_width(text):
    """清洗后的字符串终端显示列宽。"""
    return sum(char_width(ch) for ch in sanitize_line(text))


def sanitize_line(text, tab_spaces=1):
    """去掉 ANSI 转义、控制字符、组合字符、格式字符与彩色 emoji，压平换行和制表符。"""
    raw = str(text if text is not None else "")
    if "\x1b" in raw:
        raw = _ANSI_RE.sub("", raw)
    out = []
    for ch in raw:
        if ch in ("\n", "\r"):
            out.append(" ")
            continue
        if ch == "\t":
            out.append(" " * tab_spaces)
            continue
        cp = ord(ch)
        if cp < 32 or (0x7F <= cp <= 0x9F):
            continue
        if 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF:
            continue
        cat = unicodedata.category(ch)
        if cat in ("Mn", "Me", "Cf"):
            continue
        if _is_emoji_char(ch):
            continue
        out.append(ch)
    return "".join(out)


def _clean_title(text):
    s = " ".join(sanitize_line(text, tab_spaces=1).split())
    return s


def truncate_width(text, max_w):
    """按显示列宽截断，超长末尾放 '…'，不切断半个中文字符。"""
    if max_w <= 0:
        return ""
    s = sanitize_line(text)
    if sum(char_width(ch) for ch in s) <= max_w:
        return s
    if max_w == 1:
        return "…"
    limit = max_w - 1
    out = []
    w = 0
    for ch in s:
        cw = char_width(ch)
        if cw == 0:
            continue
        if w + cw > limit:
            break
        out.append(ch)
        w += cw
    return "".join(out).rstrip() + "…"


def pad_width(text, width, align="left"):
    """截断并补空格到精确的显示列宽。"""
    if width <= 0:
        return ""
    s = truncate_width(text, width)
    gap = max(0, width - sum(char_width(ch) for ch in s))
    if align == "right":
        return (" " * gap) + s
    if align == "center":
        left = gap // 2
        return (" " * left) + s + (" " * (gap - left))
    return s + (" " * gap)


def _tokenize_for_wrap(s):
    """分词：英文词尽量保持整体，中文/标点按单字切，空白独立成段。"""
    tokens = []
    i = 0
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == " ":
            j = i
            while j < n and s[j] == " ":
                j += 1
            tokens.append(("space", s[i:j]))
            i = j
        elif ord(ch) < 128 and (ch.isalnum() or ch in "_./:-'"):
            j = i
            while j < n and ord(s[j]) < 128 and (s[j].isalnum() or s[j] in "_./:-'"):
                j += 1
            tokens.append(("word", s[i:j]))
            i = j
        else:
            tokens.append(("char", ch))
            i += 1
    return tokens


def _tok_w(tok_text):
    return sum(char_width(c) for c in tok_text)


def wrap_text(text, max_w, max_lines=None):
    """按显示宽度换行：不切半个中文字、中文标点不放行首、英文尽量不断词。"""
    if max_w <= 0:
        return []
    s = sanitize_line(text, tab_spaces=2).strip()
    if not s:
        return []
    tokens = _tokenize_for_wrap(s)
    lines = []
    cur = []
    cur_w = 0

    def _emit():
        nonlocal cur, cur_w
        while cur and cur[-1][0] == "space":
            cur.pop()
        line = "".join(t for _, t in cur)
        lines.append(line)
        cur = []
        cur_w = 0

    def _hard_split(word):
        nonlocal cur, cur_w
        for ch in word:
            cw = char_width(ch)
            if cw == 0:
                continue
            if cur_w + cw > max_w and cur:
                _emit()
                if max_lines is not None and len(lines) >= max_lines:
                    return False
            cur.append(("char", ch))
            cur_w += cw
        return True

    i = 0
    while i < len(tokens):
        if max_lines is not None and len(lines) >= max_lines:
            break
        kind, ttext = tokens[i]
        tw = _tok_w(ttext)
        if kind == "space":
            if not cur:
                i += 1
                continue
            if cur_w + tw <= max_w:
                cur.append((kind, ttext))
                cur_w += tw
            else:
                _emit()
            i += 1
            continue
        if cur_w + tw <= max_w:
            cur.append((kind, ttext))
            cur_w += tw
            i += 1
            continue
        # 需要换行：若是避头标点且当前行有前面内容，带走上一字/词一起折下去
        if cur and ttext and ttext[0] in _NO_LINE_START:
            while cur and cur[-1][0] == "space":
                cur_w -= _tok_w(cur.pop()[1])
            if len(cur) >= 2:
                carried = cur.pop()
                carried_w = _tok_w(carried[1])
                if carried_w + tw <= max_w:
                    _emit()
                    if max_lines is not None and len(lines) >= max_lines:
                        return lines
                    cur.append(carried)
                    cur.append((kind, ttext))
                    cur_w = carried_w + tw
                    i += 1
                    continue
                cur.append(carried)
            elif len(cur) == 1 and cur[0][0] == "word" and len(cur[0][1]) > 1:
                pass
        if cur:
            _emit()
            if max_lines is not None and len(lines) >= max_lines:
                return lines
            if tw <= max_w:
                cur.append((kind, ttext))
                cur_w = tw
                i += 1
                continue
        # 单个超长词或标点，按显示宽度硬切
        if not _hard_split(ttext):
            return lines
        i += 1

    if cur and (max_lines is None or len(lines) < max_lines):
        _emit()
    return lines


def _clean_md_inline(text):
    s = _MD_LINK_RE.sub(r"\1", text)
    s = _MD_BOLD_RE.sub(lambda m: m.group(1) or m.group(2) or "", s)
    s = _MD_CODE_RE.sub(r"\1", s)
    return sanitize_line(s, tab_spaces=2)


def _format_md_table(table_lines, max_w):
    rows = []
    for raw in table_lines:
        stripped = raw.strip()
        if stripped.startswith("|"):
            stripped = stripped[1:]
        if stripped.endswith("|"):
            stripped = stripped[:-1]
        cells = [_clean_md_inline(c).strip() for c in stripped.split("|")]
        if cells and all(_MD_SEP_CELL_RE.match(c.replace(" ", "")) for c in cells if c):
            continue
        rows.append(cells)
    if not rows:
        return []
    ncols = max(len(r) for r in rows)
    for r in rows:
        while len(r) < ncols:
            r.append("")
    gap = 2
    min_col = 4
    nat = [max(min_col, *(sum(char_width(ch) for ch in r[c]) for r in rows)) for c in range(ncols)]
    total_gap = gap * max(0, ncols - 1)
    avail = max(ncols, max_w - total_gap)
    if sum(nat) > avail:
        # 公平按比例收缩，保证总宽不超过 max_w
        widths = [max(1, int(nat[c] * avail / sum(nat))) for c in range(ncols)]
        while sum(widths) > avail:
            idx = max(range(ncols), key=lambda c: widths[c])
            if widths[idx] <= 1:
                break
            widths[idx] -= 1
    else:
        widths = nat
    out = []
    for ri, r in enumerate(rows):
        parts = []
        for c in range(ncols):
            parts.append(pad_width(r[c], widths[c], "left"))
        line = (" " * gap).join(parts).rstrip()
        out.append((truncate_width(line, max_w), "bold" if ri == 0 else "normal"))
        if ri == 0 and len(rows) > 1:
            sep_w = min(max_w, sum(widths) + total_gap)
            out.append(("─" * sep_w, "dim"))
    return out


_MD_INLINE_RE = re.compile(r"(\[[^\]]+\]\([^)]+\)|\*\*[^*]+\*\*|__[^_]+__|`[^`]+`)")
_MD_HR_RE = re.compile(r"^(?:-{3,}|\*{3,}|_{3,})$")


def parse_md_inline_spans(text, base_style="normal"):
    """把行内 markdown 解析为多段 (text, style)：粗体 bold、代码 cyan（去反引号）、链接文字 accent。"""
    s = sanitize_line(text, tab_spaces=2)
    if not s:
        return []
    out = []
    pos = 0
    for m in _MD_INLINE_RE.finditer(s):
        if m.start() > pos:
            out.append((s[pos : m.start()], base_style))
        tok = m.group(0)
        if tok.startswith("["):
            lm = _MD_LINK_RE.match(tok)
            if lm:
                out.append((lm.group(1), "accent"))
            else:
                out.append((tok, base_style))
        elif tok.startswith("**") or tok.startswith("__"):
            inner = tok[2:-2]
            if inner:
                st = base_style if base_style == "accent_bold" else "bold"
                out.extend(parse_md_inline_spans(inner, st))
        elif tok.startswith("`"):
            inner = tok[1:-1]
            if inner:
                out.append((inner, "cyan"))
        pos = m.end()
    if pos < len(s):
        out.append((s[pos:], base_style))
    return out


def _merge_char_styles(char_items):
    out = []
    for ch, st in char_items:
        if out and out[-1][1] == st:
            out[-1] = (out[-1][0] + ch, st)
        else:
            out.append((ch, st))
    return out


def wrap_spans(spans, max_w):
    """按显示宽度折行多段 (text, style)：保持英文词完整、标点不放行首、不丢字、样式不串行。"""
    max_w = max(1, int(max_w))
    flat = []
    for text, st in spans or []:
        s = sanitize_line(text, tab_spaces=2)
        for ch in s:
            if char_width(ch) > 0:
                flat.append((ch, st or "normal"))
    if not flat:
        return [[]]
    lines = []
    cur = []
    cur_w = 0
    i = 0
    n = len(flat)

    def _emit():
        while cur and cur[-1][0] == " ":
            cur.pop()
        lines.append(_merge_char_styles(cur))

    while i < n:
        ch, st = flat[i]
        if ord(ch) < 128 and (ch.isalnum() or ch in ("_", "-", ".", "/", ":")):
            j = i
            word_w = 0
            while j < n and ord(flat[j][0]) < 128 and (flat[j][0].isalnum() or flat[j][0] in ("_", "-", ".", "/", ":")):
                word_w += char_width(flat[j][0])
                j += 1
            if cur and cur_w + word_w > max_w and word_w <= max_w:
                _emit()
                cur = []
                cur_w = 0
            for k in range(i, j):
                kc, ks = flat[k]
                kw = char_width(kc)
                if cur and cur_w + kw > max_w:
                    _emit()
                    cur = []
                    cur_w = 0
                cur.append((kc, ks))
                cur_w += kw
            i = j
            continue
        cw = char_width(ch)
        if not cur and ch == " ":
            i += 1
            continue
        if cur and cur_w + cw > max_w:
            if ch in _NO_LINE_START and len(cur) > 1:
                carry = cur.pop()
                _emit()
                cur = [carry, (ch, st)]
                cur_w = char_width(carry[0]) + cw
            else:
                _emit()
                cur = [] if ch == " " else [(ch, st)]
                cur_w = 0 if ch == " " else cw
            i += 1
            continue
        cur.append((ch, st))
        cur_w += cw
        i += 1
    if cur:
        _emit()
    return lines or [[]]


def _pad_spans_left(spans, width):
    clipped = _truncate_spans(spans, width)
    w = _spans_width(clipped)
    if w < width:
        clipped = list(clipped) + [(" " * (width - w), "normal")]
    return clipped


def _format_md_table_spans(table_lines, max_w):
    rows = []
    for raw in table_lines:
        stripped = raw.strip()
        if stripped.startswith("|"):
            stripped = stripped[1:]
        if stripped.endswith("|"):
            stripped = stripped[:-1]
        raw_cells = [c.strip() for c in stripped.split("|")]
        if raw_cells and all(_MD_SEP_CELL_RE.match(c.replace(" ", "")) for c in raw_cells if c):
            continue
        rows.append(raw_cells)
    if not rows:
        return []
    ncols = max(len(r) for r in rows)
    for r in rows:
        while len(r) < ncols:
            r.append("")
    parsed_rows = [
        [parse_md_inline_spans(c, "bold" if ri == 0 else "normal") for c in r]
        for ri, r in enumerate(rows)
    ]
    gap = 3  # " │ "
    min_col = 3
    nat = [max(min_col, *(_spans_width(parsed_rows[ri][c]) for ri in range(len(parsed_rows)))) for c in range(ncols)]
    total_gap = gap * max(0, ncols - 1)
    avail = max(ncols, max_w - total_gap)
    if sum(nat) > avail:
        widths = [max(1, int(nat[c] * avail / sum(nat))) for c in range(ncols)]
        while sum(widths) > avail:
            idx = max(range(ncols), key=lambda c: widths[c])
            if widths[idx] <= 1:
                break
            widths[idx] -= 1
    else:
        widths = nat
    out = []
    for ri, prow in enumerate(parsed_rows):
        line_spans = []
        for c in range(ncols):
            if c > 0:
                line_spans.append((" │ ", "line"))
            line_spans.extend(_pad_spans_left(prow[c], widths[c]))
        out.append(_truncate_spans(line_spans, max_w))
        if ri == 0 and len(parsed_rows) > 1:
            sep_parts = []
            for c in range(ncols):
                if c > 0:
                    sep_parts.append("─┼─")
                sep_parts.append("─" * widths[c])
            out.append(_truncate_spans([("".join(sep_parts), "line")], max_w))
    return out


def format_markdown_spans(text, max_w):
    """多段样式 markdown 排版：标题蓝粗、粗体、行内代码青、链接蓝、列表符蓝、引用/代码块 line 色竖线、表格线 line 色、--- 整行 line 色线。"""
    max_w = max(8, int(max_w))
    raw_lines = str(text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out = []
    in_code = False
    i = 0

    def _blank_once():
        if out and out[-1]:
            out.append([])

    while i < len(raw_lines):
        raw = raw_lines[i]
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            if in_code:
                _blank_once()
            i += 1
            continue
        if in_code:
            code_line = sanitize_line(raw, tab_spaces=2)
            body_w = max(4, max_w - 2)
            if not code_line:
                out.append([("│", "line")])
            else:
                chunks = wrap_text(code_line, body_w) or [truncate_width(code_line, body_w)]
                for ch in chunks:
                    out.append([("│ ", "line"), (ch, "cyan")])
            i += 1
            continue
        if not stripped:
            _blank_once()
            i += 1
            continue
        if _MD_HR_RE.match(stripped.replace(" ", "")):
            out.append([("─" * max_w, "line")])
            i += 1
            continue
        if "|" in stripped and (stripped.startswith("|") or (i + 1 < len(raw_lines) and "---" in raw_lines[i + 1] and "|" in raw_lines[i + 1])):
            tblock = []
            while i < len(raw_lines) and raw_lines[i].strip() and "|" in raw_lines[i]:
                tblock.append(raw_lines[i])
                i += 1
            _blank_once()
            out.extend(_format_md_table_spans(tblock, max_w))
            _blank_once()
            continue
        hm = re.match(r"^(#{1,6})\s+(.+)$", stripped)
        if hm:
            _blank_once()
            hspans = parse_md_inline_spans(hm.group(2).strip(), "accent_bold")
            for wl in wrap_spans(hspans, max_w):
                out.append(wl)
            i += 1
            continue
        lm = _MD_LIST_RE.match(raw)
        if lm:
            indent_raw, marker, body_raw = lm.groups()
            lead_w = min(6, len(indent_raw.replace("\t", "  ")))
            sym = "• " if marker in ("-", "*") else f"{marker} "
            pw = lead_w + display_width(sym)
            bspans = parse_md_inline_spans(body_raw.strip(), "normal")
            wrapped = wrap_spans(bspans, max(6, max_w - pw))
            first_spans = ([(" " * lead_w, "normal")] if lead_w else []) + [(sym, "accent")] + wrapped[0]
            out.append(first_spans)
            cont_pad = [(" " * pw, "normal")]
            for extra in wrapped[1:]:
                out.append(cont_pad + extra)
            i += 1
            continue
        if stripped.startswith("> "):
            qspans = parse_md_inline_spans(stripped[2:].strip(), "dim")
            for wl in wrap_spans(qspans, max(6, max_w - 2)):
                out.append([("│ ", "line")] + wl)
            i += 1
            continue
        pspans = parse_md_inline_spans(stripped, "normal")
        for wl in wrap_spans(pspans, max_w):
            out.append(wl)
        i += 1

    while out and not out[-1]:
        out.pop()
    return out


def format_markdown(text, max_w):
    """兼容旧接口：返回 [(plain_text, style), ...]。"""
    span_lines = format_markdown_spans(text, max_w)
    out = []
    for sp in span_lines:
        if not sp:
            out.append(("", "normal"))
        else:
            out.append(("".join(t for t, _ in sp), sp[0][1]))
    return out


class StyledGrid:
    """带样式网格屏幕（测试、排版检查与 HTML/PNG 截图共用），严格维护全角字符占位。"""

    def __init__(self, height, width):
        self.height = max(1, int(height))
        self.width = max(1, int(width))
        self.cells = [[(" ", "normal") for _ in range(self.width)] for _ in range(self.height)]
        self.cursor = None

    def size(self):
        return self.height, self.width

    def clear(self):
        self.cells = [[(" ", "normal") for _ in range(self.width)] for _ in range(self.height)]
        self.cursor = None

    def _clear_overlap(self, row, col):
        if col < 0 or col >= self.width:
            return
        if row[col][0] == "" and col > 0:
            row[col - 1] = (" ", row[col - 1][1])
            row[col] = (" ", row[col][1])
        elif col + 1 < self.width and row[col + 1][0] == "":
            row[col] = (" ", row[col][1])
            row[col + 1] = (" ", row[col + 1][1])

    def put(self, y, x, text, style="normal"):
        if y < 0 or y >= self.height or x < 0 or x >= self.width:
            return
        row = self.cells[y]
        col = x
        for ch in sanitize_line(text, tab_spaces=1):
            cw = char_width(ch)
            if cw == 0:
                continue
            if col + cw > self.width:
                break
            self._clear_overlap(row, col)
            if cw == 2:
                self._clear_overlap(row, col + 1)
            row[col] = (ch, style)
            if cw == 2:
                row[col + 1] = ("", style)
            col += cw

    def set_cursor(self, y, x, visible=True):
        self.cursor = (y, x, visible)

    def refresh(self):
        pass

    def cell(self, y, x):
        return self.cells[y][x]

    def row_text(self, y):
        return "".join(ch for ch, _ in self.cells[y])

    def lines(self):
        return [self.row_text(y) for y in range(self.height)]

    def text(self):
        return "\n".join(self.lines())

    def row_width(self, y):
        return sum(char_width(ch) for ch, _ in self.cells[y] if ch)

    def styled_rows(self):
        return self.cells


TextGrid = StyledGrid


def _put_spans(screen, y, x, max_w, spans, align="left"):
    """在同一行按 (text, style) 绘制多段文字；超宽时从末尾截断加 '…'，不切开双宽字符。"""
    max_w = max(0, int(max_w))
    if max_w == 0 or not spans:
        return
    clean = []
    total_w = 0
    for text, style in spans:
        s = sanitize_line(text, tab_spaces=1)
        if not s:
            continue
        w = sum(char_width(ch) for ch in s)
        clean.append((s, style or "normal", w))
        total_w += w
    if not clean:
        return
    if total_w <= max_w:
        if align == "right":
            cur_x = x + max(0, max_w - total_w)
        elif align == "center":
            cur_x = x + max(0, (max_w - total_w) // 2)
        else:
            cur_x = x
        for s, style, w in clean:
            screen.put(y, cur_x, s, style)
            cur_x += w
        return
    if max_w == 1:
        screen.put(y, x, "…", clean[0][1])
        return
    limit = max_w - 1
    cur_x = x
    used = 0
    for s, style, _ in clean:
        acc = []
        acc_w = 0
        overflow = False
        for ch in s:
            cw = char_width(ch)
            if used + acc_w + cw > limit:
                overflow = True
                break
            acc.append(ch)
            acc_w += cw
        if acc:
            screen.put(y, cur_x, "".join(acc), style)
            cur_x += acc_w
            used += acc_w
        if overflow:
            screen.put(y, cur_x, "…", style)
            return
def _put_cell(screen, y, x, width, text, style="normal", align="left"):
    """在指定横坐标和列宽内单独绘制一格（绝不拼接整行影响其他列）。"""
    if width <= 0:
        return
    s = truncate_width(text, width)
    sw = sum(char_width(ch) for ch in s)
    if align == "right":
        start_x = x + max(0, width - sw)
    elif align == "center":
        start_x = x + max(0, (width - sw) // 2)
    else:
        start_x = x
    screen.put(y, start_x, s, style)


def _use_color(env=None):
    cur = os.environ if env is None else env
    if cur.get("NO_COLOR"):
        return False
    term = (cur.get("TERM") or "").lower()
    if term == "dumb":
        return False
    return True


def _is_light_terminal(env=None):
    cur = os.environ if env is None else env
    fgbg = cur.get("COLORFGBG") or ""
    if ";" in fgbg:
        bg_part = fgbg.rsplit(";", 1)[-1].strip()
        if bg_part.isdigit():
            bg = int(bg_part)
            return bg in (7, 15) or bg >= 195
    return False


class CursesScreen:
    """curses 屏幕适配：固定语义色（蓝/绿/黄/红/灰/青/紫/线），零色块，兼容浅色/深色/8 色/NO_COLOR/dumb。"""

    def __init__(self, stdscr, env=None):
        self.stdscr = stdscr
        self.has_color = False
        self.attrs = {}
        self.changed_colors = []
        self._init_attrs(env)

    def _init_attrs(self, env=None):
        want_color = _use_color(env)
        light = _is_light_terminal(env)
        if want_color:
            try:
                if curses.has_colors():
                    curses.start_color()
                    curses.use_default_colors()
                    if getattr(curses, "COLORS", 8) >= 256:
                        tbl = palette.colors_256("light" if light else "dark")
                        p_map = [
                            (1, "accent"),
                            (2, "done"),
                            (3, "warn"),
                            (4, "failed"),
                            (5, "dim"),
                            (6, "cyan"),
                            (7, "violet"),
                            (8, "line"),
                            (9, "normal"),
                            (10, "white"),
                            (11, "bar_conc"),
                            (12, "bar_req"),
                        ]
                        for pid, key in p_map:
                            c = tbl[key]
                            curses.init_pair(pid, -1 if c is None else c, -1)
                        try:
                            can_change = bool(curses.can_change_color())
                        except curses.error:
                            can_change = False
                        if can_change:
                            theme_name = "light" if light else "dark"
                            for cidx, cr, cg, cb in palette.custom_colors_for_theme(theme_name):
                                try:
                                    curses.init_color(cidx, cr, cg, cb)
                                    self.changed_colors.append(cidx)
                                except curses.error:
                                    pass
                        normal_attr = curses.color_pair(9) if tbl["normal"] is not None else curses.A_NORMAL
                        white_attr = curses.color_pair(10) if tbl["white"] is not None else curses.A_NORMAL
                        dim_attr = curses.color_pair(5)
                        line_attr = curses.color_pair(8)
                        bar_conc_attr = curses.color_pair(11)
                        bar_req_attr = curses.color_pair(12)
                    else:
                        curses.init_pair(1, curses.COLOR_BLUE if light else curses.COLOR_CYAN, -1)
                        curses.init_pair(2, curses.COLOR_GREEN, -1)
                        curses.init_pair(3, curses.COLOR_YELLOW, -1)
                        curses.init_pair(4, curses.COLOR_RED, -1)
                        curses.init_pair(6, curses.COLOR_CYAN, -1)
                        curses.init_pair(7, curses.COLOR_MAGENTA, -1)
                        normal_attr = curses.A_NORMAL
                        white_attr = curses.A_NORMAL
                        dim_attr = curses.A_DIM
                        line_attr = curses.A_DIM
                        bar_conc_attr = curses.color_pair(1)
                        bar_req_attr = curses.color_pair(6)
                    self.has_color = True
            except curses.error:
                self.has_color = False
        if self.has_color:
            self.attrs = {
                "normal": normal_attr,
                "white": white_attr,
                "dim": dim_attr,
                "bold": white_attr | curses.A_BOLD,
                "bold_dim": dim_attr | curses.A_BOLD,
                "accent": curses.color_pair(1),
                "accent_bold": curses.color_pair(1) | curses.A_BOLD,
                "done": curses.color_pair(2),
                "warn": curses.color_pair(3),
                "failed": curses.color_pair(4),
                "failed_bold": curses.color_pair(4) | curses.A_BOLD,
                "cyan": curses.color_pair(6),
                "cyan_bold": curses.color_pair(6) | curses.A_BOLD,
                "violet": curses.color_pair(7),
                "line": line_attr,
                "bar_conc": bar_conc_attr,
                "bar_req": bar_req_attr,
                "btn_active": curses.color_pair(1) | curses.A_BOLD | curses.A_UNDERLINE,
                "btn_danger": curses.color_pair(4) | curses.A_BOLD | curses.A_UNDERLINE,
            }
        else:
            self.attrs = {
                "normal": curses.A_NORMAL,
                "white": curses.A_NORMAL,
                "dim": curses.A_DIM,
                "bold": curses.A_BOLD,
                "bold_dim": curses.A_DIM | curses.A_BOLD,
                "accent": curses.A_BOLD,
                "accent_bold": curses.A_BOLD,
                "done": curses.A_BOLD,
                "warn": curses.A_BOLD,
                "failed": curses.A_BOLD,
                "failed_bold": curses.A_BOLD,
                "cyan": curses.A_BOLD,
                "cyan_bold": curses.A_BOLD,
                "violet": curses.A_BOLD,
                "line": curses.A_DIM,
                "bar_conc": curses.A_BOLD,
                "bar_req": curses.A_BOLD,
                "btn_active": curses.A_BOLD | curses.A_UNDERLINE,
                "btn_danger": curses.A_BOLD | curses.A_UNDERLINE,
            }

    def size(self):
        h, w = self.stdscr.getmaxyx()
        return max(1, h), max(1, w)

    def clear(self):
        self.stdscr.erase()

    def put(self, y, x, text, style="normal"):
        h, w = self.size()
        if y < 0 or y >= h or x < 0 or x >= w:
            return
        max_w = w - x
        # 预留最右下角一格，避免部分 curses 实现写完自动滚屏抛错
        if y == h - 1 and x + max_w >= w:
            max_w = max(0, max_w - 1)
        if max_w <= 0:
            return
        s = truncate_width(text, max_w)
        if not s:
            return
        attr = self.attrs.get(style, curses.A_NORMAL)
        try:
            self.stdscr.addstr(y, x, s, attr)
        except curses.error:
            pass

    def set_cursor(self, y, x, visible=True):
        try:
            curses.curs_set(1 if visible else 0)
        except curses.error:
            pass
        if visible:
            h, w = self.size()
            if 0 <= y < h and 0 <= x < w:
                try:
                    self.stdscr.move(y, x)
                except curses.error:
                    pass

    def refresh(self):
        self.stdscr.refresh()


def _content_frame(w):
    """左右各留 2 列空白，内容最宽 110 列（超宽窗口居中显示）。"""
    if w >= MAX_CONTENT_W + 4:
        cw = MAX_CONTENT_W
        ox = max(2, (w - cw) // 2)
        return ox, cw
    if w >= MIN_WIDTH:
        return 2, w - 4
    return 0, max(1, w)


def _num(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _is_waiting_run(r):
    if r.get("st") == "queued":
        return True
    if r.get("st") == "running" and activity.waiting_for(r):
        return True
    return False


def _run_icon(r, all_rs=None):
    """返回单宽图标与语义色（在等黄色 ◌，绿色仅用于做完的 ✓）。"""
    st = r.get("st")
    if status.is_reviewing(r, all_rs):
        return "●", "accent"
    if r.get("ask") == "1":
        return "!", "warn"
    if st == "queued" or (st == "running" and activity.waiting_for(r)):
        return "◌", "warn"
    if st in ("running", "new"):
        return "●", "accent"
    if r.get("stopped"):
        return "■", "dim"
    if st in ("gone", "failed"):
        return "✗", "failed"
    if r.get("rc", "0") not in ("0", "?", ""):
        return "✗", "failed"
    return "✓", "done"


def _run_short_state_spans(r, all_rs, now, lang, recent_steps=None):
    """任务页状态/正在干什么：(body_spans, suffix_span, tail_span, fallback_style)。
    命令用 violet，改文件用 cyan，「· 23 秒」用 dim，等待用 warn。
    """
    st = r.get("st")
    if status.is_reviewing(r, all_rs):
        return [(_tr("st.reviewing", lang), "accent")], ("", "dim"), ("", "dim"), "accent"
    if r.get("ask") == "1":
        return [(_tr("st.ask", lang), "warn")], ("", "dim"), ("", "dim"), "warn"
    if st == "new":
        return [(_tr("st.starting", lang), "accent")], ("", "dim"), ("", "dim"), "accent"
    if st in ("running", "queued"):
        wait = activity.waiting_for(r)
        if wait:
            return [(_clean_title(i18n.translate_waiting(wait, lang)), "warn")], ("", "dim"), ("", "dim"), "warn"
        if r.get("kind") == "ask":
            return [(_tr("st.asking", lang), "accent")], ("", "dim"), ("", "dim"), "accent"
        if r.get("kind") == "codex":
            return [(_tr("doing.planning", lang), "dim")], ("", "dim"), ("", "dim"), "dim"
        if st == "queued":
            txt = i18n.t("doing.queued_dir", lang) if lang == "zh" else "queued: another agy running in same directory"
            return [(txt, "warn")], ("", "dim"), ("", "dim"), "warn"
        ss = recent_steps if recent_steps is not None else status.steps(r.get("code", ""))
        if not ss:
            txt = i18n.t("doing.starting", lang) if lang == "zh" else "starting up, reading rules and brief"
            return [(txt, "dim")], ("", "dim"), ("", "dim"), "dim"
        last = ss[-1]
        if "e" not in last:
            t_val = _num(last.get("t"))
            sec_txt = i18n.dur_hms(now - t_val, lang) if t_val > 0 else ""
            bspans, _ = i18n.doing_display_spans(last.get("d", "?"), lang)
            sfx = (f" · {sec_txt}" if lang == "zh" else f" ({sec_txt})") if sec_txt else ""
            return bspans, (sfx, "dim"), ("", "dim"), "dim"
        e_val = _num(last.get("e"))
        sec_txt = i18n.dur_hms(now - e_val, lang) if e_val > 0 else ""
        if lang == "zh":
            return [(i18n.t("doing.thinking", "zh"), "dim")], (f" · {sec_txt}" if sec_txt else "", "dim"), ("", "dim"), "dim"
        if sec_txt:
            return [("thinking", "dim")], (f" {sec_txt}", "dim"), (_clean_title(f" (last: {last.get('d', '?')})"), "dim"), "dim"
        return [(_clean_title(f"thinking (last: {last.get('d', '?')})"), "dim")], ("", "dim"), ("", "dim"), "dim"
    if r.get("stopped"):
        return [(_tr("st.stopped", lang), "dim")], ("", "dim"), ("", "dim"), "dim"
    if st == "gone":
        return [(_tr("st.gone", lang), "failed")], ("", "dim"), ("", "dim"), "failed"
    if st == "failed":
        return [(_tr("st.fail_start", lang), "failed")], ("", "dim"), ("", "dim"), "failed"
    rc = str(r.get("rc", "0"))
    if rc not in ("0", "?", ""):
        return [(_tr("st.failed", lang), "failed")], ("", "dim"), ("", "dim"), "failed"
    return [], ("", "dim"), ("", "dim"), "normal"


def _spans_width(spans):
    return sum(display_width(t) for t, _ in spans if t)


def _truncate_spans(spans, max_w):
    """按显示宽度从末尾截断多段 spans，加 '…'，不切开双宽字符。"""
    max_w = max(0, int(max_w))
    if max_w == 0:
        return []
    if _spans_width(spans) <= max_w:
        return [(sanitize_line(t, tab_spaces=1), st) for t, st in spans if t]
    if max_w == 1:
        return [("…", spans[0][1] if spans else "normal")]
    limit = max_w - 1
    out = []
    used = 0
    for text, st in spans:
        s = sanitize_line(text, tab_spaces=1)
        acc = []
        acc_w = 0
        for ch in s:
            cw = char_width(ch)
            if used + acc_w + cw > limit:
                if acc:
                    out.append(("".join(acc), st))
                out.append(("…", st))
                return out
            acc.append(ch)
            acc_w += cw
        if acc:
            out.append(("".join(acc), st))
            used += acc_w
    return out


def _fit_doing_spans(body_spans, suffix_span, tail_span, max_w):
    """在 max_w 内排布高亮动作 spans + 秒数；优先保留完整秒数，连秒数都放不下才只写动作。"""
    max_w = max(0, int(max_w))
    if max_w == 0 or not body_spans:
        return []
    sfx_txt, sfx_st = suffix_span
    tl_txt, tl_st = tail_span
    if not sfx_txt:
        return _truncate_spans(list(body_spans) + ([tail_span] if tl_txt else []), max_w)
    full = list(body_spans) + [suffix_span] + ([tail_span] if tl_txt else [])
    if _spans_width(full) <= max_w:
        return full
    if tl_txt:
        head = list(body_spans) + [suffix_span]
        hw = _spans_width(head)
        if hw <= max_w:
            rem = max_w - hw
            if rem >= 4:
                return head + _truncate_spans([tail_span], rem)
            return head
        return _truncate_spans(body_spans, max_w)
    sw = display_width(sfx_txt)
    if sw < max_w:
        head = _truncate_spans(body_spans, max_w - sw)
        if head and "".join(t for t, _ in head) != "…":
            return head + [suffix_span]
    return _truncate_spans(body_spans, max_w)


def _run_short_state_parts(r, all_rs, now, lang):
    """返回 ((body, suffix, tail), style)，供窄列截断时保留秒数。"""
    st = r.get("st")
    if status.is_reviewing(r, all_rs):
        return (_tr("st.reviewing", lang), "", ""), "accent"
    if r.get("ask") == "1":
        return (_tr("st.ask", lang), "", ""), "warn"
    if st == "new":
        return (_tr("st.starting", lang), "", ""), "accent"
    if st in ("running", "queued"):
        wait = activity.waiting_for(r)
        if r.get("kind") == "ask" and not wait:
            return (_tr("st.asking", lang), "", ""), "accent"
        if r.get("kind") == "codex" and not wait:
            parts = (_tr("doing.planning", lang), "", "")
        else:
            raw_b, raw_sfx, raw_tl = status.doing_parts(r, now=now, lang=lang)
            parts = (_clean_title(raw_b), raw_sfx, _clean_title(raw_tl) if raw_tl else "")
        style = "warn" if st == "queued" or wait else "dim"
        return parts, style
    if r.get("stopped"):
        return (_tr("st.stopped", lang), "", ""), "dim"
    if st == "gone":
        return (_tr("st.gone", lang), "", ""), "failed"
    if st == "failed":
        return (_tr("st.fail_start", lang), "", ""), "failed"
    rc = str(r.get("rc", "0"))
    if rc not in ("0", "?", ""):
        return (_tr("st.failed", lang), "", ""), "failed"
    return ("", "", ""), "normal"


def _run_short_state(r, all_rs, now, lang):
    """任务页状态/正在干什么列文字：做完的不写状态文字，其余写短词或正在做什么。"""
    parts, style = _run_short_state_parts(r, all_rs, now, lang)
    return "".join(parts), style


def _run_title(r, lang, fork_count=0, is_worker=False):
    if is_worker:
        base = _clean_title(r.get("name") or r.get("batch") or "?")
    elif r.get("kind") == "ask":
        base = _clean_title(r.get("title") or r.get("batch") or "?")
    else:
        base = _clean_title(r.get("batch") or r.get("name") or "?")
        if r.get("kind") == "codex":
            who = "Claude" if r.get("planner") == "claude" else "codex"
            base = f"{base} · {who}"
    if fork_count == 1:
        base = f"{base} {_tr('tui.more_forks_one', lang)}"
    elif fork_count > 1:
        base = f"{base} {_tr('tui.more_forks', lang, n=fork_count)}"
    return base or "—"


def _run_dur_text(r, now, lang):
    st = r.get("st")
    if st in ("running", "queued", "new"):
        since = _num(r.get("run")) or _num(r.get("start"))
        if not since:
            return "—"
        return i18n.dur_hms(max(0, int(now - since)), lang)
    end_t = _num(r.get("end"))
    start_t = _num(r.get("run")) or _num(r.get("start"))
    if end_t and start_t:
        return i18n.dur_hms(max(0, end_t - start_t), lang)
    return "—"


def _run_tok_text(r, lang):
    st = r.get("st")
    if st in ("running", "queued", "new"):
        return "—"
    return _fmt_tokens(r.get("tokens"), lang)


def _run_end_text(r, now, lang):
    st = r.get("st")
    if st in ("running", "queued", "new"):
        return ""
    end_t = _num(r.get("end")) or _num(r.get("last"))
    if not end_t:
        return "—"
    return i18n.rel_time(end_t, now, lang)


def _matches_filter(r, needle):
    if not needle:
        return True
    q = needle.strip().lower()
    if not q:
        return True
    fields = (
        r.get("code", ""),
        r.get("batch", ""),
        r.get("title", ""),
        r.get("proj", ""),
        r.get("group", ""),
        r.get("name", ""),
        r.get("kind", ""),
        r.get("planner", ""),
    )
    return any(q in str(x).lower() for x in fields)


def build_rows(runs_data, only_live=True, filter_text="", now=None, lang=None):
    """把运行数据扁平展开为：先「正在跑」（分身缩进在负责人下），再「最近完成」（收起分身）。"""
    if not runs_data:
        return []
    cur_lang = i18n.resolve_lang(lang)
    cur_now = runs_data.get("now") if now is None else now
    if cur_now is None:
        cur_now = time.time()
    all_rs = list(runs_data.get("runs") or [])
    if not all_rs:
        return []

    by_code = {r.get("code"): r for r in all_rs if r.get("code")}
    top, kids_map = status.tree(all_rs)
    # 孤儿分身（父记录已不在列表中）并入顶层，避免任务丢失
    for r in all_rs:
        p = r.get("parent")
        if p and p not in by_code and r not in top:
            top.append(r)

    needle = (filter_text or "").strip()
    running_items = []
    recent_items = []

    for r in top:
        code = r.get("code", "")
        raw_kids = kids_map.get(code, [])
        kids = [k for k in raw_kids if k.get("kind") != "review"]
        is_live = status.busy(r, kids_map)
        parent_match = _matches_filter(r, needle)
        matched_kids = [k for k in kids if (not only_live or k.get("st") in status.LIVE) and (parent_match or _matches_filter(k, needle))]

        if is_live:
            if only_live:
                parent_live = (r.get("st") in status.LIVE) or status.is_reviewing(r, all_rs)
                if not parent_live and not matched_kids:
                    continue
            if needle and not parent_match and not matched_kids:
                continue
            shown_kids = matched_kids if (needle or only_live) else kids
            running_items.append((r, shown_kids))
        else:
            if only_live:
                continue
            last_t = _num(r.get("end")) or _num(r.get("last"))
            if last_t and (cur_now - last_t) > RECENT_DAYS_SEC:
                continue
            if needle and not parent_match and not matched_kids:
                continue
            recent_items.append((r, sum(k.get("kind") != "codex" for k in kids)))  # 返工换方案的编排不是分身

    # 正在跑：自己就在跑的排前，再按最近活动时间倒序；编号打破平局
    running_items.sort(key=lambda pair: (
        pair[0].get("st") not in status.LIVE,
        -_num(pair[0].get("last")),
        pair[0].get("code", ""),
    ))
    # 最近完成：按结束时间倒序
    recent_items.sort(key=lambda pair: (
        -(_num(pair[0].get("end")) or _num(pair[0].get("last"))),
        pair[0].get("code", ""),
    ))

    rows = []
    if running_items:
        if not only_live:
            rows.append({"kind": "section", "title": _tr("tui.sec.running", cur_lang), "selectable": False})
        for r, shown_kids in running_items:
            rows.append({
                "kind": "run",
                "code": r["code"],
                "run": r,
                "is_worker": bool(r.get("parent") and r.get("parent") not in by_code),
                "fork_count": 0,
                "section": "running",
                "selectable": True,
            })
            for k in shown_kids:
                rows.append({
                    "kind": "run",
                    "code": k["code"],
                    "run": k,
                    "is_worker": True,
                    "fork_count": 0,
                    "section": "running",
                    "selectable": True,
                })

    if recent_items:
        if rows:
            rows.append({"kind": "spacer", "selectable": False})
        rows.append({"kind": "section", "title": _tr("tui.sec.recent", cur_lang), "selectable": False})
        for r, fk in recent_items:
            rows.append({
                "kind": "run",
                "code": r["code"],
                "run": r,
                "is_worker": False,
                "fork_count": fk,
                "section": "recent",
                "selectable": True,
            })
    return rows


def _selectable_indices(rows):
    return [i for i, row in enumerate(rows) if row.get("selectable")]


def _reconcile_selection(state, old_rows, new_rows):
    sels = _selectable_indices(new_rows)
    if not sels:
        state["selected_code"] = None
        state["scroll"] = 0
        return
    cur_code = state.get("selected_code")
    if cur_code:
        for i in sels:
            if new_rows[i]["code"] == cur_code:
                return
    old_pos = 0
    if cur_code and old_rows:
        for i, row in enumerate(old_rows):
            if row.get("code") == cur_code:
                old_pos = i
                break
    nearest = min(sels, key=lambda idx: (abs(idx - old_pos), idx))
    state["selected_code"] = new_rows[nearest]["code"]


def _selected_row_index(state):
    rows = state.get("rows") or []
    code = state.get("selected_code")
    if code:
        for i, row in enumerate(rows):
            if row.get("selectable") and row.get("code") == code:
                return i
    sels = _selectable_indices(rows)
    return sels[0] if sels else -1


def _selected_row(state):
    idx = _selected_row_index(state)
    if idx < 0:
        return None
    return state["rows"][idx]


def _runs_geometry(h, w=100, n_rows=0, has_sel=False):
    """统一计算任务页各行坐标与视口高度（列表、鼠标点击、滚动、底栏页码与渲染共用）。"""
    _, cw = _content_frame(w)
    if h < 18:
        return {
            "top_sep_y": 1,
            "conc_y": 2,
            "req_y": None,
            "count_y": None,
            "mid_sep_y": 3,
            "list_start": 4,
            "list_h": max(1, (h - 2) - 4),
            "bot_sep_y": None,
            "panel_title_y": None,
            "panel_steps_y": None,
            "panel_steps_h": 0,
            "spark_w": 0,
            "compact_metrics": True,
        }
    spark_w = 60 if w >= 100 else (30 if w >= 64 else 0)
    if spark_w > 0:
        conc_y, req_y, count_y, mid_sep_y, list_start = 2, 3, 4, 5, 6
    else:
        conc_y, req_y, count_y, mid_sep_y, list_start = 2, None, 3, 4, 5
    avail = max(1, (h - 2) - list_start)
    if has_sel:
        # 任务列表优先：「最近动作」保底标题+5 步（共 7 行），分隔线紧跟最后一个任务，剩余高度全给最近动作
        min_panel = 7
        if avail >= min_panel + 1:
            max_list = avail - min_panel
            list_h = max(1, min(max(1, n_rows), max_list))
            panel_total = avail - list_h
            panel_steps_h = panel_total - 2
            bot_sep_y = list_start + list_h
            panel_title_y = bot_sep_y + 1
            panel_steps_y = panel_title_y + 1
            return {
                "top_sep_y": 1,
                "conc_y": conc_y,
                "req_y": req_y,
                "count_y": count_y,
                "mid_sep_y": mid_sep_y,
                "list_start": list_start,
                "list_h": max(1, list_h),
                "bot_sep_y": bot_sep_y,
                "panel_title_y": panel_title_y,
                "panel_steps_y": panel_steps_y,
                "panel_steps_h": panel_steps_h,
                "spark_w": spark_w,
                "compact_metrics": False,
            }
    return {
        "top_sep_y": 1,
        "conc_y": conc_y,
        "req_y": req_y,
        "count_y": count_y,
        "mid_sep_y": mid_sep_y,
        "list_start": list_start,
        "list_h": avail,
        "bot_sep_y": None,
        "panel_title_y": None,
        "panel_steps_y": None,
        "panel_steps_h": 0,
        "spark_w": spark_w,
        "compact_metrics": False,
    }


def _runs_list_area(h, w=100, n_rows=0, has_sel=False):
    """任务页列表区：(start_y, viewport_height)。"""
    geo = _runs_geometry(h, w, n_rows=n_rows, has_sel=has_sel)
    return geo["list_start"], geo["list_h"]


def _text_view_height(h):
    """正文视图（汇报/日志/说明/帮助）：顶 0、空 1、底栏 h-1、消息 h-2。"""
    return max(1, h - 4)


def _detail_is_wide(cw):
    return cw >= 100


def _detail_from_text(r, sessions, lang):
    """仅当 via 为 side 或 child 时返回「来自」文案。"""
    via_kind = str(r.get("via") or "").strip().lower()
    if via_kind not in ("side", "child"):
        return ""
    gid = r.get("group", "")
    s = (sessions or {}).get(gid, {})
    main_id = (s.get("host") or gid or "?")[:8]
    key = "tui.detail.from_side" if via_kind == "side" else "tui.detail.from_child"
    return _tr(key, lang, id=main_id)


def _detail_attr_pairs(ov, lang):
    """返回 (左栏属性列表, 右栏属性列表)，每项为 (label, value)。"""
    r = ov.get("run")
    if not r:
        return [], []
    sessions = ov.get("sessions") or {}
    meta = ov.get("meta") or {}
    if "brief_title" in meta:
        task_txt = _clean_title(meta.get("brief_title") or r.get("batch") or "—")
    else:
        task_txt = _clean_title(boss_info.resolve_title(r) or r.get("batch") or "—")
    raw_dir = r.get("root") or r.get("wt") or ""
    dir_txt = _clean_title(i18n.shorten_home(raw_dir) if raw_dir else (r.get("proj") or "—"))
    model_txt = _clean_title(r.get("model") or "—")
    left = [
        (_tr("tui.detail.task", lang), task_txt),
    ]
    q_list = [x.strip() for x in str(r.get("queue") or "").split(",") if x.strip()]
    if q_list:
        left.append((_tr("tui.detail.queued", lang), ", ".join(q_list)))
    left.extend([
        (_tr("tui.detail.dir", lang), dir_txt),
        (_tr("tui.detail.model", lang), model_txt),
    ])
    boss_txt = _clean_title(status.format_boss_summary(r) or "—")
    conv_txt = _clean_title(r.get("by") or "—")
    right = [
        (_tr("tui.detail.boss", lang), boss_txt),
        (_tr("tui.detail.session", lang), conv_txt),
    ]
    from_txt = _detail_from_text(r, sessions, lang)
    if from_txt:
        right.append((_tr("tui.detail.from", lang), _clean_title(from_txt)))
    return left, right


def _detail_attr_lines(ov, cw, lang):
    """窄屏上下排详情属性行；放不下的项整项换到下一行，不截成半个。"""
    left, right = _detail_attr_pairs(ov, lang)
    attrs = [(f"{lbl} ", val) for lbl, val in (left + right)]
    if not attrs:
        return []
    lines = []
    cur = []
    cur_w = 0
    gap = 4
    for albl, aval in attrs:
        item_w = display_width(albl) + display_width(aval)
        if not cur:
            cur.append((albl, aval))
            cur_w = item_w
        elif cur_w + gap + item_w <= cw:
            cur.append((albl, aval))
            cur_w += gap + item_w
        else:
            lines.append(cur)
            cur = [(albl, aval)]
            cur_w = item_w
    if cur:
        lines.append(cur)
    return lines


def _detail_todo_items(ov):
    meta = ov.get("meta") or {}
    todo = meta.get("todo")
    if isinstance(todo, dict) and isinstance(todo.get("items"), list) and todo["items"]:
        return todo["items"]
    return []


def _todo_window(todo_items, avail_rows):
    """把待办项裁剪进 avail_rows（含标题行 1 行）。返回 (shown_items, hidden_count)。"""
    cap = max(0, int(avail_rows) - 1)
    total = len(todo_items)
    if total == 0 or cap <= 0:
        return [], total
    if total <= cap:
        return todo_items, 0
    if cap == 1:
        anchor = next((i for i, it in enumerate(todo_items) if it.get("state") == "doing"), None)
        if anchor is None:
            done_idxs = [i for i, it in enumerate(todo_items) if it.get("state") == "done"]
            anchor = done_idxs[-1] if done_idxs else 0
        return [todo_items[anchor]], total - 1
    win_h = cap - 1
    anchor = next((i for i, it in enumerate(todo_items) if it.get("state") == "doing"), None)
    if anchor is None:
        done_idxs = [i for i, it in enumerate(todo_items) if it.get("state") == "done"]
        anchor = done_idxs[-1] if done_idxs else 0
    start = max(0, min(total - win_h, anchor - win_h // 2))
    return todo_items[start : start + win_h], total - win_h


def _detail_header_height(ov, cw=None, lang=None):
    """详情页头部占行数：顶 0、空 1、摘要 2、属性行 N、（分身所属 1）、空。"""
    eff_cw = max(1, int(cw)) if cw is not None else 100
    eff_lang = i18n.resolve_lang(lang)
    if not ov.get("run"):
        n_attr = 0
    elif _detail_is_wide(eff_cw):
        left, right = _detail_attr_pairs(ov, eff_lang)
        n_attr = max(len(left), len(right))
    else:
        n_attr = len(_detail_attr_lines(ov, eff_cw, eff_lang))
    has_parent = 1 if ov.get("parent_label") else 0
    return 3 + n_attr + has_parent + 1


def _detail_geometry(state, ov):
    """详情页清单、待办与下方「最近动作」高度分配（宽屏左右并排，窄屏上下排）。"""
    h = state["height"]
    _, cw = _content_frame(state["width"])
    top = _detail_header_height(ov, cw, state.get("lang"))
    total_body = max(1, (h - 2) - top)
    n_items = len(ov.get("items") or [])
    todo_items = _detail_todo_items(ov)
    wide = _detail_is_wide(cw)
    if wide:
        todo_need = (len(todo_items) + 1) if todo_items else 0
        max_todo = max(n_items, max(0, total_body - 7)) if total_body >= 10 else max(n_items, total_body)
        todo_h = min(todo_need, max_todo) if todo_need > 0 else 0
        mid_h = max(n_items, todo_h)
        if ov.get("run") and mid_h > 0 and total_body - mid_h >= 5:
            panel_steps_h = (total_body - mid_h) - 2
            bot_sep_y = top + mid_h
            return {
                "top": top,
                "wide": True,
                "list_h": mid_h,
                "todo_y": top if todo_h > 0 else None,
                "todo_h": todo_h,
                "bot_sep_y": bot_sep_y,
                "panel_title_y": bot_sep_y + 1,
                "panel_steps_y": bot_sep_y + 2,
                "panel_steps_h": panel_steps_h,
            }
        return {
            "top": top,
            "wide": True,
            "list_h": total_body,
            "todo_y": top if todo_items else None,
            "todo_h": min(todo_need, total_body) if todo_items else 0,
            "bot_sep_y": None,
            "panel_title_y": None,
            "panel_steps_y": None,
            "panel_steps_h": 0,
        }

    # 窄屏上下排：清单优先，接着待办，剩余 >=5 行放最近动作
    todo_need = (len(todo_items) + 1) if todo_items else 0
    if not todo_items:
        if ov.get("run") and n_items > 0 and total_body - n_items >= 5:
            bot_sep_y = top + n_items
            return {
                "top": top,
                "wide": False,
                "list_h": max(1, n_items),
                "todo_y": None,
                "todo_h": 0,
                "bot_sep_y": bot_sep_y,
                "panel_title_y": bot_sep_y + 1,
                "panel_steps_y": bot_sep_y + 2,
                "panel_steps_h": (total_body - n_items) - 2,
            }
        return {
            "top": top,
            "wide": False,
            "list_h": total_body,
            "todo_y": None,
            "todo_h": 0,
            "bot_sep_y": None,
            "panel_title_y": None,
            "panel_steps_y": None,
            "panel_steps_h": 0,
        }
    list_h = max(1, min(n_items, max(1, total_body - 3))) if n_items > 0 else 0
    after_list = total_body - (list_h + (1 if list_h > 0 else 0))
    todo_h = min(todo_need, max(2, after_list)) if after_list >= 2 else 0
    used_mid = (list_h + (1 if list_h > 0 and todo_h > 0 else 0) + todo_h)
    if ov.get("run") and total_body - used_mid >= 5:
        bot_sep_y = top + used_mid
        return {
            "top": top,
            "wide": False,
            "list_h": max(1, list_h),
            "todo_y": (top + list_h + (1 if list_h > 0 else 0)) if todo_h > 0 else None,
            "todo_h": todo_h,
            "bot_sep_y": bot_sep_y,
            "panel_title_y": bot_sep_y + 1,
            "panel_steps_y": bot_sep_y + 2,
            "panel_steps_h": (total_body - used_mid) - 2,
        }
    return {
        "top": top,
        "wide": False,
        "list_h": max(1, list_h),
        "todo_y": (top + list_h + (1 if list_h > 0 else 0)) if todo_h > 0 else None,
        "todo_h": todo_h,
        "bot_sep_y": None,
        "panel_title_y": None,
        "panel_steps_y": None,
        "panel_steps_h": 0,
    }


def _detail_list_height(state, ov):
    return _detail_geometry(state, ov)["list_h"]


def _ensure_selected_visible(state):
    rows = state.get("rows") or []
    idx = _selected_row_index(state)
    if idx < 0:
        state["scroll"] = 0
        return
    _, vh = _runs_list_area(state["height"], state["width"], len(rows), has_sel=True)
    scroll = state.get("scroll", 0)
    top_need = idx - 1 if (idx > 0 and rows[idx - 1].get("kind") == "section" and idx == 1) else idx
    if top_need < scroll:
        scroll = top_need
    elif idx >= scroll + vh:
        scroll = idx - vh + 1
    max_scroll = max(0, len(rows) - vh)
    state["scroll"] = max(0, min(scroll, max_scroll))


def _ensure_detail_selected_visible(state, ov):
    items = ov.get("items") or []
    sels = _selectable_indices(items)
    if not sels:
        ov["scroll"] = 0
        return
    cur = _detail_selected_index(ov)
    if cur < 0:
        return
    vh = _detail_list_height(state, ov)
    scroll = ov.get("scroll", 0)
    top_need = cur - 1 if (cur > 0 and items[cur - 1].get("kind") == "section" and cur == 1) else cur
    if top_need < scroll:
        scroll = top_need
    elif cur >= scroll + vh:
        scroll = cur - vh + 1
    max_scroll = max(0, len(items) - vh)
    ov["scroll"] = max(0, min(scroll, max_scroll))


def _page_info(scroll, total, vh):
    if total <= 0 or vh <= 0:
        return 1, 1
    total_pages = max(1, (total + vh - 1) // vh)
    cur_page = min(total_pages, (max(0, scroll) // vh) + 1)
    return cur_page, total_pages


def _set_msg(state, text, style="normal", now=None):
    state["message"] = text
    state["message_style"] = style
    if text:
        state["message_at"] = float(state.get("now", time.time()) if now is None else now)
    else:
        state["message_at"] = 0.0


def _copy_state(state):
    out = dict(state)
    if state.get("overlay") is not None:
        out["overlay"] = dict(state["overlay"])
    out["detail_stack"] = [dict(x) for x in (state.get("detail_stack") or ())]
    return out


def has_bars_font(env=None, platform=None):
    """仅本机 macOS（非 SSH）且 ~/Library/Fonts/agyctl-bars.ttf 存在时启用小字体柱图。"""
    cur_plat = sys.platform if platform is None else platform
    if cur_plat != "darwin":
        return False
    cur_env = os.environ if env is None else env
    if cur_env.get("SSH_CONNECTION") or cur_env.get("SSH_TTY"):
        return False
    home = os.path.abspath(cur_env.get("HOME") or os.path.expanduser("~"))
    return os.path.isfile(os.path.join(home, "Library", "Fonts", "agyctl-bars.ttf"))


def new_state(runs_data=None, settings_data=None, now=None, width=80, height=24, lang=None, initial_tab="runs", only_live=True, bars_font=None):
    """构造初始 TUI 状态；initial_tab 是 TABS 里的一个；默认只显示在跑任务。"""
    now = time.time() if now is None else now
    rd = runs_data or {"runs": [], "groups": [], "sessions": {}, "footer": {"heavy": "idle", "pressure": "?"}}
    sd = settings_data or {"ok": True, "items": [], "root": "", "state": ""}
    cur_lang = lang if lang in ("en", "zh") else _resolve_state_lang(settings_data=sd)
    rows = build_rows(rd, only_live=only_live, filter_text="", now=now, lang=cur_lang)
    sels = _selectable_indices(rows)
    tab = initial_tab if initial_tab in TABS else "runs"
    use_bars_font = has_bars_font() if bars_font is None else bool(bars_font)
    return {
        "tab": tab,
        "lang": cur_lang,
        "width": max(1, int(width)),
        "height": max(1, int(height)),
        "now": now,
        "runs_data": rd,
        "rows": rows,
        "selected_code": rows[sels[0]]["code"] if sels else None,
        "scroll": 0,
        "only_live": bool(only_live),
        "filter_text": "",
        "settings_data": sd,
        "settings_idx": 0,
        "settings_col": 0,
        "settings_scroll": 0,
        "stats": None,
        "stats_range": "today",
        "stats_at": 0.0,
        "about": None,
        "about_idx": 0,
        "overlay": None,
        "detail_stack": [],
        "message": "",
        "message_style": "normal",
        "message_at": 0.0,
        "bars_font": use_bars_font,
        "quit": False,
    }


def _move_run_selection(state, delta):
    rows = state.get("rows") or []
    sels = _selectable_indices(rows)
    if not sels:
        return
    cur_idx = _selected_row_index(state)
    pos = sels.index(cur_idx) if cur_idx in sels else 0
    new_pos = max(0, min(len(sels) - 1, pos + delta))
    state["selected_code"] = rows[sels[new_pos]]["code"]
    _ensure_selected_visible(state)


def _turn_run_page(state, direction):
    """整页翻页（←→），到头停住，选中目标页第一条可选行。"""
    rows = state.get("rows") or []
    if not rows:
        return
    _, vh = _runs_list_area(state["height"], state["width"], len(rows), has_sel=bool(_selected_row(state)))
    max_scroll = max(0, len(rows) - vh)
    cur_scroll = state.get("scroll", 0)
    if direction > 0:
        if cur_scroll >= max_scroll:
            return
        new_scroll = min(max_scroll, cur_scroll + vh)
    else:
        if cur_scroll <= 0:
            return
        new_scroll = max(0, cur_scroll - vh)
    state["scroll"] = new_scroll
    # 选中新页里的第一条可选行
    for i in range(new_scroll, min(len(rows), new_scroll + vh)):
        if rows[i].get("selectable"):
            state["selected_code"] = rows[i]["code"]
            return
    _ensure_selected_visible(state)


def _jump_run_selection(state, end=False):
    rows = state.get("rows") or []
    sels = _selectable_indices(rows)
    if not sels:
        return
    state["selected_code"] = rows[sels[-1] if end else sels[0]]["code"]
    _ensure_selected_visible(state)


def _rebuild_rows(state):
    old_rows = state.get("rows") or []
    new_rows = build_rows(
        state.get("runs_data"),
        only_live=state.get("only_live", False),
        filter_text=state.get("filter_text", ""),
        now=state.get("now"),
        lang=state.get("lang"),
    )
    state["rows"] = new_rows
    _reconcile_selection(state, old_rows, new_rows)
    _ensure_selected_visible(state)


def _settings_boss_last(sd):
    if isinstance(sd, dict) and "boss_last" in sd:
        return sd["boss_last"] or {}
    return status.read_boss_last(status.HOME) or {}


def _settings_roles(sd):
    """读取 settings_data 的 roles 字典；若测试只传了 items 则动态补齐。"""
    if isinstance(sd, dict) and isinstance(sd.get("roles"), dict) and sd["roles"]:
        return sd["roles"]
    items = (sd or {}).get("items") or []
    by_alias = {x.get("alias"): x for x in items if isinstance(x, dict)}
    by_key = {}
    for spec in settings.SPECS:
        k = spec["key"]
        it = by_alias.get(spec["alias"])
        if it is None and k == "AGY_WORKER_MODEL":
            it = by_alias.get("agy-model")
        elif it is None and k == "AGY_WORKER_EFFORT":
            it = by_alias.get("agy-effort")
        if it is not None:
            by_key[k] = {"value": str(it.get("value") or spec["default"]), "source": it.get("source") or "default"}
        else:
            by_key[k] = {"value": spec["default"], "source": "default"}
    return settings._compute_roles(by_key)


def _settings_item_by_key(sd, key):
    for it in (sd or {}).get("items") or []:
        if it.get("key") == key:
            return it
    spec = settings.SPEC_BY_KEY.get(key)
    if not spec:
        return None
    return {
        "alias": spec["alias"],
        "key": key,
        "value": spec["default"],
        "source": "default",
        "default": spec["default"],
        "machine": bool(spec.get("machine")),
        "desc": spec["desc"],
    }


def _role_cell_info(role, col_name, sd, lang):
    """计算角色表单个单元格的显示文本、样式、是否可改及对应的设置 item。"""
    roles = _settings_roles(sd)
    rinfo = roles[role]
    tool = rinfo["tool"]
    boss_tool = roles["boss"]["tool"]
    boss_last = _settings_boss_last(sd)
    key = f"AGY_{role.upper()}" if col_name == "tool" else f"AGY_{role.upper()}_{col_name.upper()}"
    item = _settings_item_by_key(sd, key)
    spec = settings.SPEC_BY_KEY[key]
    item_full = dict(item or {})
    item_full.setdefault("alias", spec["alias"])
    item_full.setdefault("key", key)
    item_full.setdefault("default", spec["default"])
    item_full["role"] = role
    item_full["field"] = col_name
    item_full["tool"] = tool

    if col_name == "tool":
        src = rinfo.get("tool_source", "default")
        if tool == "auto":
            txt = _tr("set.tool.auto", lang)
        elif tool == "boss":
            txt = _tr("set.tool.boss", lang)
        else:
            txt = tool
        item_full["value"] = tool
        item_full["source"] = src
        style = "warn" if src in ("project", "env") else ("accent" if src == "global" else "normal")
        return {
            "role": role,
            "col": col_name,
            "key": key,
            "alias": spec["alias"],
            "item": item_full,
            "raw": tool,
            "source": src,
            "editable": True,
            "text": txt,
            "style": style,
            "reason_readonly": "",
            "auto_display": "",
            "tool": tool,
        }

    follows_session = (role == "boss" and tool == "auto")
    follows_boss = (role in ("planner", "reviewer") and tool == "boss")
    if follows_session or follows_boss:
        field_key = "boss_model" if col_name == "model" else "boss_effort"
        if follows_session or boss_tool == "auto":
            txt = str(boss_last.get(field_key) or "").strip() or "—"
        else:
            txt = str(roles["boss"].get(col_name) or "").strip() or "—"
        reason = (
            _tr("set.follows_boss_readonly", lang)
            if follows_session
            else _tr("set.follows_role_readonly", lang, role=_tr("set.role.boss", lang))
        )
        return {
            "role": role,
            "col": col_name,
            "key": key,
            "alias": spec["alias"],
            "item": item_full,
            "raw": "auto",
            "source": rinfo.get(f"{col_name}_source", "default"),
            "editable": False,
            "text": txt,
            "style": "dim",
            "reason_readonly": reason,
            "auto_display": "",
            "tool": tool,
        }

    raw = rinfo.get(f"{col_name}_raw") or "auto"
    src = rinfo.get(f"{col_name}_source", "default")
    auto_disp = rinfo.get(f"{col_name}_auto_display") or ""
    txt = (auto_disp or _tr("tui.set.auto_plain", lang)) if raw.lower() == "auto" else raw
    item_full["value"] = raw
    item_full["source"] = src
    item_full["auto_display"] = auto_disp
    style = "warn" if src in ("project", "env") else ("accent" if src == "global" else "normal")
    return {
        "role": role,
        "col": col_name,
        "key": key,
        "alias": spec["alias"],
        "item": item_full,
        "raw": raw,
        "source": src,
        "editable": True,
        "text": txt,
        "style": style,
        "reason_readonly": "",
        "auto_display": auto_disp,
        "tool": tool,
    }


def _settings_nav_rows(sd):
    """设置页可上下导航的行列表：前 4 行是角色表，后面是并发/流程/界面设置项。"""
    nav = [{"kind": "role", "role": r} for r in SETTINGS_ROLES]
    by_alias = {x.get("alias"): x for x in (sd or {}).get("items") or []}
    seen = set()
    for role in SETTINGS_ROLES:
        seen.update((role, f"{role}-model", f"{role}-effort"))
    for _, aliases in SETTINGS_GROUPS:
        for a in aliases:
            if a in by_alias:
                nav.append({"kind": "item", "item": by_alias[a]})
                seen.add(a)
    for it in (sd or {}).get("items") or []:
        if it.get("alias") not in seen:
            nav.append({"kind": "item", "item": it})
    return nav


def _ensure_settings_col_editable(state, sd=None):
    cur_sd = state.get("settings_data") if sd is None else sd
    nav = _settings_nav_rows(cur_sd)
    if not nav:
        state["settings_idx"] = 0
        state["settings_col"] = 0
        return
    idx = max(0, min(len(nav) - 1, state.get("settings_idx", 0)))
    state["settings_idx"] = idx
    row = nav[idx]
    if row["kind"] != "role":
        state["settings_col"] = 0
        return
    col = max(0, min(len(SETTINGS_ROLE_COLS) - 1, state.get("settings_col", 0)))
    if _role_cell_info(row["role"], SETTINGS_ROLE_COLS[col], cur_sd, state.get("lang") or "zh")["editable"]:
        state["settings_col"] = col
    else:
        state["settings_col"] = 0


def _move_settings_col(state, delta):
    sd = state.get("settings_data") or {}
    nav = _settings_nav_rows(sd)
    if not nav:
        return
    idx = max(0, min(len(nav) - 1, state.get("settings_idx", 0)))
    row = nav[idx]
    if row["kind"] != "role":
        return
    lang = state.get("lang") or _resolve_state_lang(state)
    col = max(0, min(len(SETTINGS_ROLE_COLS) - 1, state.get("settings_col", 0)))
    nxt = col + delta
    while 0 <= nxt < len(SETTINGS_ROLE_COLS):
        if _role_cell_info(row["role"], SETTINGS_ROLE_COLS[nxt], sd, lang)["editable"]:
            state["settings_col"] = nxt
            return
        nxt += delta


def _ordered_settings_items(settings_data):
    by_alias = {x.get("alias"): x for x in (settings_data or {}).get("items") or []}
    rows = []
    seen = set()
    role_aliases = []
    for r in SETTINGS_ROLES:
        role_aliases.extend((r, f"{r}-model", f"{r}-effort"))
    r_items = [by_alias[a] for a in role_aliases if a in by_alias]
    if r_items:
        rows.append(("group", "set.group.roles", r_items))
        seen.update(role_aliases)
    for grp_key, aliases in SETTINGS_GROUPS:
        grp_items = []
        for a in aliases:
            if a in by_alias:
                grp_items.append(by_alias[a])
                seen.add(a)
        if grp_items:
            rows.append(("group", grp_key, grp_items))
    extras = [x for x in (settings_data or {}).get("items") or [] if x.get("alias") not in seen]
    if extras:
        rows.append(("group", "set.group.ui", extras))
    flat = []
    for _, _, grp_items in rows:
        flat.extend(grp_items)
    return rows, flat


def _settings_flat_items(settings_data):
    _, flat = _ordered_settings_items(settings_data)
    return flat


def _find_run(state, code):
    for r in ((state.get("runs_data") or {}).get("runs") or []):
        if r.get("code") == code:
            return r
    return None


def _start_tell_or_reject(state, code=None):
    lang = state.get("lang")
    r = _find_run(state, code) if code else (_selected_row(state) or {}).get("run")
    if not r:
        _set_msg(state, _tr("tui.tell.only_running_agy", lang), "warn")
        return
    tcode = r["code"]
    if r.get("kind") == "codex" or r.get("st") not in ("running", "queued"):
        _set_msg(state, _tr("tui.tell.only_running_agy", lang), "failed")
        return
    state["detail_stack"] = state.get("detail_stack") or []
    if state.get("overlay") is not None:
        state["detail_stack"].append(dict(state["overlay"]))
    state["overlay"] = {"type": "tell", "code": tcode, "input": "", "error": ""}


def _pop_overlay(state):
    stack = list(state.get("detail_stack") or [])
    if stack:
        state["overlay"] = stack.pop()
        state["detail_stack"] = stack
    else:
        state["overlay"] = None
        _rebuild_rows(state)


def _detail_selected_index(ov):
    items = ov.get("items") or []
    key = ov.get("selected_key")
    if key:
        for i, it in enumerate(items):
            if it.get("selectable") and it.get("key") == key:
                return i
    sels = _selectable_indices(items)
    return sels[0] if sels else -1


def _detail_selected_item(ov):
    idx = _detail_selected_index(ov)
    if idx < 0:
        return None
    return ov["items"][idx]


def _move_detail_selection(state, ov, delta):
    items = ov.get("items") or []
    sels = _selectable_indices(items)
    if not sels:
        return
    cur_idx = _detail_selected_index(ov)
    pos = sels.index(cur_idx) if cur_idx in sels else 0
    new_pos = max(0, min(len(sels) - 1, pos + delta))
    ov["selected_key"] = items[sels[new_pos]]["key"]
    _ensure_detail_selected_visible(state, ov)


def _turn_detail_page(state, ov, direction):
    items = ov.get("items") or []
    if not items:
        return
    vh = _detail_list_height(state, ov)
    max_scroll = max(0, len(items) - vh)
    cur_scroll = ov.get("scroll", 0)
    if direction > 0:
        if cur_scroll >= max_scroll:
            return
        new_scroll = min(max_scroll, cur_scroll + vh)
    else:
        if cur_scroll <= 0:
            return
        new_scroll = max(0, cur_scroll - vh)
    ov["scroll"] = new_scroll
    for i in range(new_scroll, min(len(items), new_scroll + vh)):
        if items[i].get("selectable"):
            ov["selected_key"] = items[i]["key"]
            return
    _ensure_detail_selected_visible(state, ov)


def _build_detail_overlay(code, run, all_rs, sessions, now, lang, meta=None, prev_ov=None):
    """构建详情页整屏可选清单状态（无内容子项不列出；保留刷新前选中项和页码）。"""
    meta = meta or {}
    if not run:
        return {
            "type": "detail",
            "code": code,
            "run": None,
            "batch": code,
            "parent_label": "",
            "items": [],
            "selected_key": None,
            "scroll": 0,
            "error": meta.get("error") or _tr("tui.detail.not_found", lang, code=code),
        }
    is_live = run.get("st") in ("running", "queued", "new")
    is_rev = status.is_reviewing(run, all_rs)
    is_codex = run.get("kind") == "codex"
    is_ask = run.get("kind") == "ask"
    by_code = {x.get("code"): x for x in (all_rs or []) if x.get("code")}
    parent_label = ""
    if run.get("parent"):
        pr = by_code.get(run["parent"])
        pbatch = _clean_title(pr.get("batch") or pr.get("name") or "") if pr else ""
        parent_label = _tr("tui.detail.belongs_to", lang, lead=run["parent"], batch=pbatch).strip()

    items = []
    # 查看段：只列有内容的子项
    view_entries = []
    doc_kind = "qa" if is_ask else ("plan" if is_codex else "report")
    if meta.get("doc_text"):
        label = _tr("tui.detail.qa_item" if is_ask else ("tui.detail.plan" if is_codex else "tui.detail.report"), lang)
        preview = meta.get("doc_preview") or ""
        view_entries.append({
            "kind": "item",
            "key": f"view:{doc_kind}",
            "action": "open_doc",
            "doc_kind": doc_kind,
            "label": label,
            "summary": preview,
            "selectable": True,
        })
    if meta.get("review_text") or meta.get("review_path"):
        verdict = meta.get("review_verdict") or run.get("review_verdict") or ""
        if verdict:
            rsum = status.review_verdict_label(verdict, lang)
        else:
            rsum = _display_doc_path(meta.get("review_path", ""), run.get("root", ""))
        view_entries.append({
            "kind": "item",
            "key": "view:review",
            "action": "open_doc",
            "doc_kind": "review",
            "label": _tr("tui.detail.review_item", lang),
            "summary": rsum,
            "selectable": True,
        })
    if meta.get("has_log"):
        if meta.get("steps") is not None:
            summary = i18n.step_summary_text(meta["steps"], lang) if meta["steps"] else ""
        elif meta.get("step_summary"):
            summary = meta["step_summary"]
        else:
            summary = _tr("tui.detail.log_count", lang, n=meta.get("log_line_count", 0)) if meta.get("log_line_count") else ""
        view_entries.append({
            "kind": "item",
            "key": "view:log",
            "action": "open_log",
            "label": _tr("tui.detail.log_item", lang),
            "summary": summary,
            "selectable": True,
        })
    if is_live and not is_codex and not is_ask and run.get("st") == "running":
        view_entries.append({
            "kind": "item",
            "key": "view:procs",
            "action": "open_procs",
            "label": _tr("procs.title", lang),
            "summary": _tr("procs.hint", lang),
            "selectable": True,
        })
    if meta.get("brief_path"):
        view_entries.append({
            "kind": "item",
            "key": "view:brief",
            "action": "open_doc",
            "doc_kind": "brief",
            "label": _tr("tui.detail.brief_item", lang),
            "summary": _display_doc_path(meta["brief_path"], run.get("root", "")),
            "selectable": True,
        })
    if meta.get("ask_path"):
        view_entries.append({
            "kind": "item",
            "key": "view:ask",
            "action": "open_doc",
            "doc_kind": "ask",
            "label": _tr("tui.detail.ask_item", lang),
            "summary": _display_doc_path(meta["ask_path"], run.get("root", "")),
            "style": "warn",
            "selectable": True,
        })
    if meta.get("inbox_path"):
        view_entries.append({
            "kind": "item",
            "key": "view:inbox",
            "action": "open_doc",
            "doc_kind": "inbox",
            "label": _tr("tui.detail.inbox_item", lang),
            "summary": _display_doc_path(meta["inbox_path"], run.get("root", "")),
            "selectable": True,
        })
    if view_entries:
        items.append({"kind": "section", "title": _tr("tui.detail.view_sec", lang), "selectable": False})
        items.extend(view_entries)

    # 分身段（过滤掉审核子记录，审核状态已在状态词和「审核结论」里体现）
    kids = sorted(
        [k for k in (all_rs or []) if k.get("parent") == code and k.get("kind") != "review"],
        key=lambda k: _num(k.get("code", "a0")[1:]),
    )
    if kids:
        if items:
            items.append({"kind": "spacer", "selectable": False})
        items.append({"kind": "section", "title": _tr("tui.detail.forks", lang), "selectable": False})
        for k in kids:
            items.append({
                "kind": "fork",
                "key": f"fork:{k['code']}",
                "action": "open_detail",
                "code": k["code"],
                "run": k,
                "selectable": True,
            })

    # 操作段（在跑/排队/正在审核时显示）
    if is_live or is_rev:
        act_entries = []
        is_high = (run.get("prio") == "high")
        act_entries.append({
            "kind": "item",
            "key": "act:prio",
            "action": "toggle_prio",
            "label": _tr("tui.detail.prio_cancel" if is_high else "tui.detail.prio_up", lang),
            "summary": _tr("tui.detail.prio_cancel_hint" if is_high else "tui.detail.prio_up_hint", lang),
            "selectable": True,
        })
        if not is_codex and not is_ask:
            act_entries.append({
                "kind": "item",
                "key": "act:tell",
                "action": "tell",
                "label": _tr("tui.detail.tell_item", lang),
                "summary": _tr("tui.detail.tell_hint", lang),
                "selectable": True,
            })
        live_kids = sum(1 for k in kids if k.get("st") in status.LIVE)
        stop_hint = (
            _tr("tui.detail.stop_hint_forks", lang, n=live_kids)
            if live_kids
            else _tr("tui.detail.stop_hint", lang)
        )
        act_entries.append({
            "kind": "item",
            "key": "act:stop",
            "action": "stop",
            "label": _tr("tui.detail.stop_item", lang),
            "summary": stop_hint,
            "selectable": True,
        })
        if items:
            items.append({"kind": "spacer", "selectable": False})
        items.append({"kind": "section", "title": _tr("tui.detail.action_sec", lang), "selectable": False})
        items.extend(act_entries)

    # 默认选中：做完的停汇报/方案，在跑的停运行日志；实时刷新保留原选中项
    valid_keys = [x["key"] for x in items if x.get("selectable")]
    sel_key = None
    scroll = 0
    if prev_ov and prev_ov.get("code") == code:
        if prev_ov.get("selected_key") in valid_keys:
            sel_key = prev_ov["selected_key"]
        scroll = prev_ov.get("scroll", 0)
    if not sel_key and valid_keys:
        prefer = "view:log" if is_live else f"view:{doc_kind}"
        sel_key = prefer if prefer in valid_keys else valid_keys[0]

    return {
        "type": "detail",
        "code": code,
        "run": run,
        "batch": _clean_title((run.get("title") if is_ask else None) or run.get("batch") or run.get("name") or code),
        "parent_label": parent_label,
        "items": items,
        "selected_key": sel_key,
        "scroll": max(0, scroll),
        "meta": meta,
        "sessions": sessions or {},
        "error": "",
    }


def _help_lines(lang, max_w):
    lines = [(_tr("tui.help.keys_title", lang), "bold")]
    for raw in _tr("tui.help.keys", lang).splitlines():
        s = raw.strip()
        if not s:
            lines.append(("", "normal"))
            continue
        parts = re.split(r"\s{2,}", s, maxsplit=1)
        if len(parts) == 2:
            left = pad_width("  " + parts[0], 17)
            rest_w = max(10, max_w - 17)
            wrapped = wrap_text(parts[1], rest_w) or [parts[1]]
            lines.append((left + wrapped[0], "normal"))
            for cont in wrapped[1:]:
                lines.append((" " * 17 + cont, "normal"))
        else:
            for wl in wrap_text("  " + s, max(10, max_w)):
                lines.append((wl, "normal"))
    lines.append(("", "normal"))
    lines.append((_tr("tui.help.concepts_title", lang), "bold"))
    for raw in _tr("tui.help.concepts", lang).splitlines():
        s = raw.strip()
        if not s:
            continue
        for wl in wrap_text(s, max(10, max_w - 2)):
            lines.append(("  " + wl, "normal"))
    return lines


def _log_view_data(ov, now, lang):
    """把日志页 overlay 展开成 (step_infos, extra_lines)。兼容只传 lines 的旧数据。"""
    if ov.get("steps") is None:
        return None, list(ov.get("extra_lines") or [])
    raw_steps = list(ov.get("steps") or [])
    infos = [i18n.parse_step_row(s, now=now, lang=lang) for s in raw_steps]
    if (not ov.get("done")) and raw_steps and "e" in raw_steps[-1]:
        infos.append(i18n.thinking_step_row(raw_steps[-1].get("e"), now=now, lang=lang))
    extra = list(ov.get("extra_lines") or [])
    return infos, extra


def _log_total_lines(ov, cw, now=None, lang="zh"):
    if ov.get("steps") is None:
        return len(_doc_lines_for_render(ov, cw))
    infos, extra = _log_view_data(ov, now, lang)
    n = len(infos or [])
    if extra:
        n += (1 if n > 0 else 0) + 1 + len(extra)
    return n


def _scroll_doc(ov, delta, body_h, total):
    max_s = max(0, total - body_h)
    nxt = max(0, min(max_s, ov.get("scroll", 0) + delta))
    ov["scroll"] = nxt
    if ov.get("type") == "log":
        if delta < 0:
            ov["follow_bottom"] = False
            ov["paused"] = True
        elif nxt >= max_s:
            ov["follow_bottom"] = True
            ov["paused"] = False


def _scroll_keys(ov, key, bh, total):
    """正文页通用的滚动键；认得就滚动并返回 True。"""
    move = {"UP": -1, "k": -1, "DOWN": 1, "j": 1, "PGUP": -bh, "PGDN": bh, "SPACE": bh, "HOME": -total, "g": -total, "END": total, "G": total}
    if key not in move:
        return False
    _scroll_doc(ov, move[key], bh, total)
    return True


def _log_sel_index(ov):
    """日志页选中的是第几步；没动过就是最新一步。"""
    steps = ov.get("steps") or []
    sel = ov.get("sel")
    if sel is not None:
        for i, st in enumerate(steps):
            if str(st.get("i")) == sel:
                return i
    return len(steps) - 1


def _log_follow(ov, bh, total):
    ov["sel"], ov["follow_bottom"], ov["paused"] = None, True, False
    ov["scroll"] = max(0, total - bh)


def _log_move(ov, delta, bh, total):
    """上下移动选中的步骤；已经在最后一步还往下，就接着滚后面的输出。往回看时停止跟随最新。"""
    n = len(ov.get("steps") or [])
    if not n:
        _scroll_doc(ov, delta, bh, total)
        return
    cur, scroll = _log_sel_index(ov), ov.get("scroll", 0)
    if cur == n - 1 and (delta > 0 or scroll > cur):
        _scroll_doc(ov, delta, bh, total)
        return
    nxt = max(0, min(n - 1, cur + delta))
    ov["sel"] = str(ov["steps"][nxt].get("i"))
    ov["scroll"] = max(0, min(nxt, max(scroll, nxt - bh + 1)))
    ov["follow_bottom"], ov["paused"] = False, True


def _doc_lines_for_render(ov, body_w):
    if ov.get("is_markdown"):
        cache_key = (body_w, ov.get("raw_text", ""))
        if ov.get("_cache_key") != cache_key:
            ov["_cache_key"] = cache_key
            ov["_cached_lines"] = format_markdown_spans(ov.get("raw_text", ""), body_w)
        return ov.get("_cached_lines") or []
    raw = ov.get("lines") or []
    out = []
    for line in raw:
        s = sanitize_line(line, tab_spaces=2)
        if not s:
            out.append([])
        else:
            for wl in wrap_text(s, body_w) or [truncate_width(s, body_w)]:
                out.append([(wl, "normal")])
    return out


def _setting_label(alias, lang):
    return _tr(f"set.label.{alias}", lang)


def _setting_desc(item, lang):
    alias = item.get("alias", "")
    return _tr(f"set.desc.{alias}", lang)


def _effective_mode_thresholds(footer, settings_data):
    """按 settings_data > footer > 默认档位取当前阈值表，供设置页纯函数渲染 auto 值。"""
    mode_val = ""
    for it in (settings_data or {}).get("items") or []:
        if it.get("alias") == "mode" or it.get("key") == "AGY_MODE":
            mode_val = str(it.get("value") or "").strip().lower()
            break
    if not mode_val and footer:
        mode_val = str(footer.get("mode") or "").strip().lower()
    mode_key = gate.normalize_mode(mode_val) or gate.DEFAULT_MODE
    return gate.MODES[mode_key]


def _format_setting_value(item, footer, lang, settings_data=None):
    alias = item.get("alias", "")
    val = str(item.get("value", ""))
    if alias == "lang":
        return i18n.lang_value_label(val, lang)
    if alias == "mode":
        return i18n.mode_label(val, lang)
    if alias in ("boss", "planner", "reviewer", "worker"):
        if val.lower() == "auto":
            return _tr("set.tool.auto", lang)
        if val.lower() == "boss":
            return _tr("set.tool.boss", lang)
        return val
    if alias == "ask-effort":
        return "high" if val.lower() == "auto" else val
    if alias == "worker-mode":
        return _tr(f"set.opt.wm_{val.lower()}", lang) if val.lower() in settings.WORKER_MODES else val
    if alias.endswith("-model") or alias.endswith("-effort"):
        if val.lower() == "auto":
            auto_disp = str(item.get("auto_display") or "").strip()
            return auto_disp if auto_disp else _tr("tui.set.auto_plain", lang)
        return val
    if alias == "heavy":
        if val.lower() == "auto":
            cap = (footer or {}).get("cap")
            if cap is not None:
                return _tr("set.auto_now", lang, val=cap)
            return _tr("tui.set.auto_plain", lang)
        return val
    if alias == "workers":
        if val.lower() == "auto":
            fcap = (footer or {}).get("fork_cap")
            if fcap is not None:
                return _tr("set.auto_max", lang, val=fcap)
            return _tr("tui.set.auto_plain", lang)
        return val
    if alias == "solo-wait":
        if val.lower() == "auto":
            return _tr("set.seconds", lang, val=int(round(gate.DEFAULT_SOLO_STARVE_SEC)))
        return _tr("set.seconds", lang, val=val)
    if alias == "mem-floor":
        if val.lower() == "auto":
            mode_T = _effective_mode_thresholds(footer, settings_data)
            return f"{int(round(mode_T['r'] * 100))}%"
        return f"{val}%"
    if alias == "cpu-floor":
        if val.lower() == "auto":
            mode_T = _effective_mode_thresholds(footer, settings_data)
            return f"{int(round(mode_T['cpu_idle'] * 100))}%"
        return f"{val}%"
    if alias == "fix-rounds":
        return _tr("set.rounds", lang, val=val)
    if alias == "boss-context":
        if str(val).strip() == "0":
            return _tr("set.ctx_off", lang)
        return _tr("set.ctx_over", lang, val=_fmt_tokens(val, lang))
    if alias == "worker-context":
        if str(val).strip() == "0":
            return _tr("set.opt.worker_ctx_0", lang)
        return _tr("set.ctx_cap", lang, val=_fmt_tokens(val, lang))
    if alias == "worker-budget":
        if str(val).strip() == "0":
            return _tr("set.opt.worker_ctx_0", lang)
        return _tr("set.budget_cap", lang, val=_fmt_tokens(val, lang))
    if alias == "idle":
        return _tr("set.minutes", lang, val=val)
    if alias == "self-check":
        return _tr("set.opt.switch_off" if str(val).strip() == "off" else "set.opt.switch_on", lang)
    return val


def _build_option_entries(item, options, lang):
    """构建设置选项条目（含半句解释、模型/强度/阈值「手动输入」、改过的「恢复默认」）。"""
    alias = item.get("alias", "")
    cur_val = str(item.get("value", ""))
    auto_disp = str(item.get("auto_display") or "").strip()
    if alias == "ask-effort" and not auto_disp:
        auto_disp = "high"
    entries = []
    auto_hint = _tr("set.opt.auto_value", lang, val=auto_disp) if auto_disp else _tr("set.opt.auto_default", lang)
    desc_map = {
        "lang": {
            "auto": _tr("set.opt.lang_auto", lang),
            "zh": _tr("set.opt.lang_zh", lang),
            "en": _tr("set.opt.lang_en", lang),
        },
        "mode": {
            "gentle": _tr("set.opt.gentle", lang),
            "balanced": _tr("set.opt.balanced", lang),
            "extreme": _tr("set.opt.extreme", lang),
        },
        "heavy": {"auto": _tr("set.opt.auto_heavy", lang)},
        "workers": {"auto": _tr("set.opt.auto_workers", lang)},
        "boss": {
            "auto": _tr("set.opt.auto_boss", lang),
            "claude": _tr("set.opt.claude", lang),
            "codex": _tr("set.opt.codex", lang),
            "agy": _tr("set.opt.agy", lang),
        },
        "planner": {
            "boss": _tr("set.opt.boss", lang),
            "agy": _tr("set.opt.agy", lang),
            "codex": _tr("set.opt.codex", lang),
            "claude": _tr("set.opt.claude", lang),
        },
        "reviewer": {
            "boss": _tr("set.opt.boss", lang),
            "agy": _tr("set.opt.agy", lang),
            "codex": _tr("set.opt.codex", lang),
            "claude": _tr("set.opt.claude", lang),
        },
        "worker": {"agy": _tr("set.opt.agy", lang)},
        "worker-mode": {m: _tr(f"set.opt.wm_{m}_hint", lang) for m in settings.WORKER_MODES},
        "fix-rounds": {"0": _tr("set.opt.fix_rounds_0", lang)},
        "boss-context": {"0": _tr("set.opt.boss_ctx_0", lang)},
        "worker-context": {"0": _tr("set.opt.worker_ctx_0", lang)},
        "worker-budget": {"0": _tr("set.opt.worker_ctx_0", lang)},
    }
    label_map = {
        "lang": {
            "auto": _tr("lang.auto_opt", lang),
            "zh": _tr("lang.zh", lang),
            "en": _tr("lang.en", lang),
        },
        "mode": {
            "gentle": _tr("mode.gentle", lang),
            "balanced": _tr("mode.balanced", lang),
            "extreme": _tr("mode.extreme", lang),
        },
        "self-check": {"on": _tr("set.opt.switch_on", lang), "off": _tr("set.opt.switch_off", lang)},
        "worker-mode": {m: _tr(f"set.opt.wm_{m}", lang) for m in settings.WORKER_MODES},
        "heavy": {"auto": _tr("tui.set.auto_plain", lang)},
        "workers": {"auto": _tr("tui.set.auto_plain", lang)},
        "boss": {"auto": _tr("set.tool.auto", lang)},
        "planner": {"boss": _tr("set.tool.boss", lang)},
        "reviewer": {"boss": _tr("set.tool.boss", lang)},
    }
    is_role_me = alias.endswith("-model") or alias.endswith("-effort")
    for opt in options:
        if is_role_me and opt == "auto":
            lbl = _tr("tui.set.auto_plain", lang)
            hint = auto_hint
        elif alias == "fix-rounds":
            lbl = _tr("set.rounds", lang, val=opt)
            hint = desc_map.get(alias, {}).get(opt, "")
        elif alias == "boss-context":
            lbl = _tr("set.ctx_off", lang) if opt == "0" else _tr("set.ctx_over", lang, val=_fmt_tokens(opt, lang))
            hint = desc_map.get(alias, {}).get(opt, "")
        elif alias == "worker-context":
            lbl = _tr("set.opt.worker_ctx_0", lang) if opt == "0" else _tr("set.ctx_cap", lang, val=_fmt_tokens(opt, lang))
            hint = desc_map.get(alias, {}).get(opt, "")
        elif alias == "worker-budget":
            lbl = _tr("set.opt.worker_ctx_0", lang) if opt == "0" else _tr("set.budget_cap", lang, val=_fmt_tokens(opt, lang))
            hint = desc_map.get(alias, {}).get(opt, "")
        else:
            lbl = label_map.get(alias, {}).get(opt, opt)
            hint = desc_map.get(alias, {}).get(opt, "")
        entries.append({"value": opt, "label": lbl, "hint": hint, "kind": "value"})

    is_custom_like = (
        alias in (
            "agy-model", "codex-model", "claude-model", "agy-effort", "codex-effort",
            "boss-context", "worker-context", "worker-budget", "solo-wait", "mem-floor", "cpu-floor",
        )
        or is_role_me
    )
    if is_custom_like:
        entries.append({"value": "__custom__", "label": _tr("set.custom_entry", lang), "hint": "", "kind": "custom"})

    if item.get("source") == "global":
        dflt = str(item.get("default", ""))
        dflt_item = {"alias": alias, "value": dflt, "auto_display": auto_disp}
        dflt_lbl = _format_setting_value(dflt_item, None, lang)
        entries.append({
            "value": "__reset__",
            "label": _tr("set.reset_default", lang, val=dflt_lbl),
            "hint": "",
            "kind": "reset",
        })

    sel_idx = 0
    for i, e in enumerate(entries):
        if e["kind"] == "value" and e["value"] == cur_val:
            sel_idx = i
            break
    return entries, sel_idx


def _handle_overlay_key(state, key, actions):
    ov = state["overlay"]
    otype = ov["type"]
    lang = state["lang"]

    if otype == "help":
        _, cw = _content_frame(state["width"])
        total = len(_help_lines(lang, cw))
        bh = _text_view_height(state["height"])
        if key in ("ESC", "q", "?", "ENTER"):
            _pop_overlay(state)
        elif key in ("UP", "k"):
            _scroll_doc(ov, -1, bh, total)
        elif key in ("DOWN", "j"):
            _scroll_doc(ov, 1, bh, total)
        elif key in ("LEFT", "PGUP"):
            _scroll_doc(ov, -bh, bh, total)
        elif key in ("RIGHT", "PGDN"):
            _scroll_doc(ov, bh, bh, total)
        elif key in ("HOME", "g"):
            ov["scroll"] = 0
        elif key in ("END", "G"):
            _scroll_doc(ov, total, bh, total)
        return

    if otype == "doc":
        _, cw = _content_frame(state["width"])
        total = len(_doc_lines_for_render(ov, cw))
        bh = _text_view_height(state["height"])
        if key in ("ESC", "q"):
            _pop_overlay(state)
        elif key in ("UP", "k"):
            _scroll_doc(ov, -1, bh, total)
        elif key in ("DOWN", "j"):
            _scroll_doc(ov, 1, bh, total)
        elif key in ("LEFT", "PGUP"):
            _scroll_doc(ov, -bh, bh, total)
        elif key in ("RIGHT", "PGDN"):
            _scroll_doc(ov, bh, bh, total)
        elif key in ("HOME", "g"):
            ov["scroll"] = 0
        elif key in ("END", "G"):
            _scroll_doc(ov, total, bh, total)
        elif key == "?":
            state["detail_stack"].append(dict(ov))
            state["overlay"] = {"type": "help", "scroll": 0}
        return

    if otype == "step":
        tui_step.step_key(state, ov, key, actions)
        return

    if otype == "procs":
        tui_step.procs_key(state, ov, key, actions)
        return

    if otype == "log":
        _, cw = _content_frame(state["width"])
        bh = _text_view_height(state["height"])
        total = _log_total_lines(ov, cw, now=state.get("now"), lang=lang)
        if key in ("ESC", "q"):
            _pop_overlay(state)
        elif key == "SPACE":
            ov["paused"] = not ov.get("paused", False)
            if not ov["paused"]:
                _log_follow(ov, bh, total)
                _set_msg(state, _tr("tui.log.follow_resumed", lang), "normal")
            else:
                ov["follow_bottom"] = False
                _set_msg(state, _tr("tui.log.follow_paused", lang), "warn")
        elif key == "ENTER":
            i = _log_sel_index(ov)
            if i >= 0 and ov.get("steps"):
                actions.append({"type": "open_step", "code": ov["code"], "i": str(ov["steps"][i].get("i"))})
        elif key in ("UP", "k"):
            _log_move(ov, -1, bh, total)
        elif key in ("DOWN", "j"):
            _log_move(ov, 1, bh, total)
        elif key in ("LEFT", "PGUP"):
            _log_move(ov, -bh, bh, total)
        elif key in ("RIGHT", "PGDN"):
            _log_move(ov, bh, bh, total)
        elif key in ("HOME", "g"):
            _log_move(ov, -total, bh, total)
            ov["scroll"] = 0
            ov["follow_bottom"], ov["paused"] = False, True
        elif key in ("END", "G"):
            _log_follow(ov, bh, total)
        elif key == "r":
            actions.append({"type": "open_log", "code": ov["code"]})
        elif key == "?":
            state["detail_stack"].append(dict(ov))
            state["overlay"] = {"type": "help", "scroll": 0}
        return

    if otype == "detail":
        if key in ("ESC", "q"):
            _pop_overlay(state)
        elif key in ("UP", "k"):
            _move_detail_selection(state, ov, -1)
        elif key in ("DOWN", "j"):
            _move_detail_selection(state, ov, 1)
        elif key in ("LEFT", "PGUP"):
            _turn_detail_page(state, ov, -1)
        elif key in ("RIGHT", "PGDN"):
            _turn_detail_page(state, ov, 1)
        elif key in ("HOME", "g"):
            sels = _selectable_indices(ov.get("items") or [])
            if sels:
                ov["selected_key"] = ov["items"][sels[0]]["key"]
                _ensure_detail_selected_visible(state, ov)
        elif key in ("END", "G"):
            sels = _selectable_indices(ov.get("items") or [])
            if sels:
                ov["selected_key"] = ov["items"][sels[-1]]["key"]
                _ensure_detail_selected_visible(state, ov)
        elif key == "ENTER":
            it = _detail_selected_item(ov)
            if not it:
                return
            act = it.get("action")
            if act == "open_doc":
                meta = ov.get("meta") or {}
                dk = it.get("doc_kind")
                if dk in ("report", "plan", "qa"):
                    raw_t = meta.get("doc_text") or ""
                    title = _tr("tui.detail.qa_title" if dk == "qa" else ("tui.detail.plan_title" if dk == "plan" else "tui.detail.report_title"), lang, code=ov["code"])
                    state["detail_stack"].append(dict(ov))
                    state["overlay"] = {
                        "type": "doc",
                        "code": ov["code"],
                        "title": title,
                        "raw_text": raw_t or _tr("tui.detail.empty_doc", lang),
                        "is_markdown": True,
                        "scroll": 0,
                    }
                elif dk == "review":
                    raw_t = meta.get("review_text") or ""
                    title = _tr("tui.detail.review_title", lang, code=ov["code"])
                    state["detail_stack"].append(dict(ov))
                    state["overlay"] = {
                        "type": "doc",
                        "code": ov["code"],
                        "title": title,
                        "raw_text": raw_t or _tr("tui.detail.empty_doc", lang),
                        "is_markdown": True,
                        "scroll": 0,
                    }
                elif dk == "brief":
                    actions.append({"type": "open_doc_file", "code": ov["code"], "doc_kind": "brief", "path": meta.get("brief_path", "")})
                elif dk == "ask":
                    actions.append({"type": "open_doc_file", "code": ov["code"], "doc_kind": "ask", "path": meta.get("ask_path", "")})
                elif dk == "inbox":
                    actions.append({"type": "open_doc_file", "code": ov["code"], "doc_kind": "inbox", "path": meta.get("inbox_path", "")})
            elif act == "open_log":
                state["detail_stack"].append(dict(ov))
                actions.append({"type": "open_log", "code": ov["code"]})
            elif act == "open_procs":
                actions.append({"type": "open_procs", "code": ov["code"]})
            elif act == "open_detail":
                state["detail_stack"].append(dict(ov))
                actions.append({"type": "open_detail", "code": it["code"]})
            elif act == "toggle_prio":
                actions.append({"type": "toggle_prio", "code": ov["code"]})
            elif act == "tell":
                _start_tell_or_reject(state, ov["code"])
            elif act == "stop":
                actions.append({"type": "prepare_stop", "code": ov["code"]})
        elif key == "p":
            if ov.get("run") and ov["run"].get("kind") != "review":
                actions.append({"type": "toggle_prio", "code": ov["code"]})
        elif key == "l":
            state["detail_stack"].append(dict(ov))
            actions.append({"type": "open_log", "code": ov["code"]})
        elif key == "t":
            _start_tell_or_reject(state, ov["code"])
        elif key == "s":
            actions.append({"type": "prepare_stop", "code": ov["code"]})
        elif key == "r":
            actions.append({"type": "open_detail", "code": ov["code"], "refresh_in_place": True})
        elif key == "?":
            state["detail_stack"].append(dict(ov))
            state["overlay"] = {"type": "help", "scroll": 0}
        return

    if otype == "tell":
        if key == "ESC":
            _pop_overlay(state)
            _set_msg(state, _tr("tui.tell.canceled", lang), "normal")
        elif key == "ENTER":
            text = ov["input"].strip()
            if not text:
                ov["error"] = _tr("tui.tell.empty", lang)
                _set_msg(state, ov["error"], "failed")
                return
            code = ov["code"]
            _pop_overlay(state)
            actions.append({"type": "send_tell", "code": code, "text": text})
        elif key == "BACKSPACE":
            ov["input"] = ov["input"][:-1]
            ov["error"] = ""
        elif key == "SPACE":
            ov["input"] += " "
            ov["error"] = ""
        elif isinstance(key, str) and len(key) == 1 and ord(key) >= 32 and ord(key) != 127:
            ov["input"] += key
            ov["error"] = ""
        return

    if otype == "filter_input":
        if key == "ESC":
            state["filter_text"] = ""
            state["overlay"] = None
            _rebuild_rows(state)
            _set_msg(state, _tr("tui.filter.cleared", lang), "normal")
        elif key == "ENTER":
            state["overlay"] = None
            _rebuild_rows(state)
            if state["filter_text"]:
                _set_msg(state, _tr("tui.filter.active", lang, q=state["filter_text"]), "normal")
            else:
                _set_msg(state, "", "normal")
        elif key == "BACKSPACE":
            state["filter_text"] = state["filter_text"][:-1]
            ov["input"] = state["filter_text"]
            _rebuild_rows(state)
        elif key == "SPACE":
            state["filter_text"] += " "
            ov["input"] = state["filter_text"]
            _rebuild_rows(state)
        elif isinstance(key, str) and len(key) == 1 and ord(key) >= 32 and ord(key) != 127:
            state["filter_text"] += key
            ov["input"] = state["filter_text"]
            _rebuild_rows(state)
        return

    if otype == "stop_confirm":
        if key in ("LEFT", "h"):
            ov["btn_idx"] = 0
        elif key in ("RIGHT", "l"):
            ov["btn_idx"] = 1
        elif key == "TAB":
            ov["btn_idx"] = 1 - ov.get("btn_idx", 0)
        elif key == "ENTER":
            if ov.get("btn_idx", 0) == 1:
                code = ov["code"]
                _pop_overlay(state)
                actions.append({"type": "do_stop", "code": code})
            else:
                _pop_overlay(state)
                _set_msg(state, _tr("tui.stop.canceled", lang), "normal")
        elif key in ("y", "Y"):
            code = ov["code"]
            _pop_overlay(state)
            actions.append({"type": "do_stop", "code": code})
        elif key in ("ESC", "n", "N", "q"):
            _pop_overlay(state)
            _set_msg(state, _tr("tui.stop.canceled", lang), "normal")
        return

    if otype == "setting_select":
        entries = ov.get("entries") or []
        if key in ("ESC", "q"):
            state["overlay"] = None
            _set_msg(state, _tr("tui.edit.canceled", lang), "normal")
        elif key in ("UP", "k") and entries:
            ov["idx"] = max(0, ov["idx"] - 1)
        elif key in ("DOWN", "j") and entries:
            ov["idx"] = min(len(entries) - 1, ov["idx"] + 1)
        elif key in ("LEFT", "PGUP") and entries:
            ov["idx"] = max(0, ov["idx"] - max(3, state["height"] - 8))
        elif key in ("RIGHT", "PGDN") and entries:
            ov["idx"] = min(len(entries) - 1, ov["idx"] + max(3, state["height"] - 8))
        elif key in ("HOME", "g") and entries:
            ov["idx"] = 0
        elif key in ("END", "G") and entries:
            ov["idx"] = len(entries) - 1
        elif key == "ENTER" and entries:
            chosen = entries[ov["idx"]]
            if chosen["kind"] == "custom":
                state["overlay"] = {
                    "type": "setting_input",
                    "alias": ov["alias"],
                    "key": ov["key"],
                    "role_tool": ov.get("role_tool", ""),
                    "input": str(ov.get("cur_value", "")),
                    "warning": "",
                    "error": "",
                }
            elif chosen["kind"] == "reset":
                actions.append({"type": "reset_setting", "name": ov["key"]})
                state["overlay"] = None
            else:
                actions.append({"type": "save_setting", "name": ov["key"], "value": chosen["value"], "role_tool": ov.get("role_tool", "")})
        return

    if otype == "setting_input":
        if key == "ESC":
            state["overlay"] = None
            _set_msg(state, _tr("tui.edit.canceled", lang), "normal")
        elif key == "ENTER":
            val = ov["input"].strip()
            if not val:
                ov["error"] = _tr("tui.set.err_empty", lang)
                return
            actions.append({"type": "save_setting", "name": ov["key"], "value": val, "role_tool": ov.get("role_tool", "")})
        elif key == "BACKSPACE":
            ov["input"] = ov["input"][:-1]
            ov["error"] = ""
        elif key == "SPACE":
            ov["input"] += " "
            ov["error"] = ""
        elif isinstance(key, str) and len(key) == 1 and ord(key) >= 32 and ord(key) != 127:
            ov["input"] += key
            ov["error"] = ""
        return

    if otype == "setting_reset_confirm":
        if key in ("LEFT", "h"):
            ov["btn_idx"] = 0
        elif key in ("RIGHT", "l"):
            ov["btn_idx"] = 1
        elif key == "ENTER":
            if ov.get("btn_idx", 0) == 1:
                actions.append({"type": "reset_setting", "name": ov["key"]})
            state["overlay"] = None
        elif key in ("y", "Y"):
            actions.append({"type": "reset_setting", "name": ov["key"]})
            state["overlay"] = None
        elif key in ("ESC", "n", "N", "q"):
            state["overlay"] = None
            _set_msg(state, _tr("tui.edit.canceled", lang), "normal")
        return


def handle_event(state, event):
    """纯函数：输入当前状态与事件，返回 (新状态, 动作列表)。"""
    s = _copy_state(state)
    actions = []
    etype = event.get("type")
    lang = s.get("lang") or _resolve_state_lang(s)

    if etype == "resize":
        s["width"] = max(1, int(event.get("width", s["width"])))
        s["height"] = max(1, int(event.get("height", s["height"])))
        _ensure_selected_visible(s)
        ov = s.get("overlay")
        if ov and ov.get("type") == "detail":
            _ensure_detail_selected_visible(s, ov)
        elif ov and ov.get("type") in ("doc", "log", "help"):
            _, cw = _content_frame(s["width"])
            bh = _text_view_height(s["height"])
            if ov["type"] == "help":
                total = len(_help_lines(lang, cw))
            elif ov["type"] == "log":
                total = _log_total_lines(ov, cw, now=s.get("now"), lang=lang)
            else:
                total = len(_doc_lines_for_render(ov, cw))
            _scroll_doc(ov, 0, bh, total)
        return s, actions

    if etype == "clock":
        ev_now = event.get("now")
        if ev_now is not None:
            s["now"] = max(float(s.get("now") or 0.0), float(ev_now))
        if s.get("message") and (s["now"] - float(s.get("message_at") or 0.0)) >= 3.0:
            _set_msg(s, "", "normal")
        return s, actions

    if etype == "tick":
        ev_now = event.get("now")
        if ev_now is not None:
            s["now"] = max(float(s.get("now") or 0.0), float(ev_now))
        if s.get("message") and (s["now"] - float(s.get("message_at") or 0.0)) >= 3.0:
            _set_msg(s, "", "normal")
        actions.append({"type": "refresh"})
        if s["tab"] == "stats":
            _want_stats(s, actions)
        ov = s.get("overlay")
        if ov and ov.get("type") == "log" and not ov.get("paused") and not ov.get("done"):
            actions.append({"type": "poll_log", "code": ov["code"]})
        elif ov and ov.get("type") == "step" and "e" not in ov["step"] and "s" not in ov["step"]:
            actions.append({"type": "open_step", "code": ov["code"], "i": str(ov["step"].get("i")), "refresh": True})
        elif ov and ov.get("type") == "procs" and _procs_due(s, ov):
            actions.append({"type": "load_procs", "code": ov["code"]})
        elif ov and ov.get("type") == "detail" and ov.get("run") and ov["run"].get("st") in ("running", "queued", "new"):
            actions.append({"type": "open_detail", "code": ov["code"], "refresh_in_place": True})
        return s, actions

    if etype == "data":
        if event.get("now") is not None:
            s["now"] = max(float(s.get("now") or 0.0), float(event["now"]))
        if event.get("settings_data") is not None:
            s["settings_data"] = event["settings_data"]
            s["lang"] = _resolve_state_lang(settings_data=s["settings_data"])
            lang = s["lang"]
            _ensure_settings_col_editable(s, s["settings_data"])
        if event.get("runs_data") is not None:
            s["runs_data"] = event["runs_data"]
            ov = s.get("overlay")
            if ov and ov.get("type") == "detail":
                # 开着详情页时就算任务刚好做完，也留住详情页并原地刷新成做完的样子
                new_r = _find_run(s, ov["code"])
                if new_r is not None:
                    was_live = bool(ov.get("run") and ov["run"].get("st") in ("running", "queued", "new"))
                    now_live = new_r.get("st") in ("running", "queued", "new")
                    if was_live and not now_live:
                        actions.append({"type": "open_detail", "code": ov["code"], "refresh_in_place": True})
                    elif not now_live:
                        ov["run"] = new_r
            else:
                _rebuild_rows(s)
        return s, actions

    if etype == "about_data":
        s["about"] = event["about"]
        return s, actions

    if etype == "link_done":
        if event["ok"]:
            _set_msg(s, _tr("about.opened", lang, url=about.short_url(event["url"])), "normal")
        else:
            _set_msg(s, _tr("about.no_browser", lang, url=event["url"]), "warn")
        return s, actions

    if etype == "stats_data":
        s["stats"] = event["stats"]
        return s, actions

    if etype == "detail_data":
        code = event["code"]
        meta = event.get("meta") or {}
        rd = s.get("runs_data") or {}
        all_rs = list(event.get("runs") if event.get("runs") is not None else (rd.get("runs") or []))
        sessions = event.get("sessions") if event.get("sessions") is not None else (rd.get("sessions") or {})
        run = event.get("run")
        if run is None:
            for r in all_rs:
                if r.get("code") == code:
                    run = r
                    break
        cur_ov = s.get("overlay")
        prev_ov = cur_ov if (event.get("refresh_in_place") and cur_ov and cur_ov.get("type") == "detail" and cur_ov.get("code") == code) else None
        ov = _build_detail_overlay(code, run, all_rs, sessions, s["now"], lang, meta=meta, prev_ov=prev_ov)
        s["overlay"] = ov
        _ensure_detail_selected_visible(s, ov)
        return s, actions

    if etype == "doc_data":
        s["detail_stack"].append(dict(s["overlay"])) if s.get("overlay") else None
        s["overlay"] = {
            "type": "doc",
            "code": event.get("code", ""),
            "title": event.get("title", ""),
            "raw_text": event.get("text") or _tr("tui.detail.empty_doc", lang),
            "is_markdown": bool(event.get("is_markdown", False)),
            "lines": (event.get("text") or "").splitlines() if not event.get("is_markdown") else [],
            "scroll": 0,
        }
        return s, actions

    if etype == "step_data":
        cur = s.get("overlay")
        same = bool(cur and cur.get("type") == "step" and cur.get("code") == event["code"])
        if event.get("refresh") and not (same and str((cur.get("step") or {}).get("i")) == str(event["step"].get("i"))):
            return s, actions  # 读回来时已经离开这一步了
        keep = cur if (same and event.get("refresh")) else {}
        ov = {
            "type": "step", "code": event["code"], "step": event["step"], "detail": event.get("detail"),
            "keys": list(event.get("keys") or []), "pos": event.get("pos", 0), "root": event.get("root", ""),
            "scroll": keep.get("scroll", 0), "procs": keep.get("procs"), "rev": (cur.get("rev") or 0) + 1 if same else 0,
        }
        if same and (event.get("refresh") or event.get("replace")):
            if s["detail_stack"] and s["detail_stack"][-1].get("type") == "log" and event.get("replace"):
                parent = s["detail_stack"][-1]
                parent["sel"], parent["follow_bottom"], parent["paused"] = str(event["step"].get("i")), False, True
                bh = _text_view_height(s["height"])
                parent["scroll"] = max(0, min(ov["pos"], max(parent.get("scroll", 0), ov["pos"] - bh + 1)))
        elif cur is not None:
            s["detail_stack"].append(dict(cur))
        s["overlay"] = ov
        ov["procs_at"] = keep.get("procs_at", 0.0)
        if "e" not in event["step"] and "s" not in event["step"] and _procs_due(s, ov):
            actions.append({"type": "load_procs", "code": event["code"]})
        return s, actions

    if etype == "procs_open":
        if s.get("overlay") is not None:
            s["detail_stack"].append(dict(s["overlay"]))
        s["overlay"] = {"type": "procs", "code": event["code"], "procs": None, "sel": None, "scroll": 0}
        actions.append({"type": "load_procs", "code": event["code"]})
        return s, actions

    if etype == "procs_data":
        ov = s.get("overlay")
        if ov and ov.get("type") in ("step", "procs") and ov.get("code") == event["code"]:
            ov["procs"] = list(event.get("procs") or [])
            ov["rev"] = (ov.get("rev") or 0) + 1
        return s, actions

    if etype == "log_data":
        code = event["code"]
        new_lines = list(event.get("lines") or [])
        has_struct = "steps" in event
        _, cw = _content_frame(s["width"])
        bh = _text_view_height(s["height"])
        ov = s.get("overlay")
        if event.get("replace") or not ov or ov.get("type") != "log" or ov.get("code") != code:
            tmp = {
                "type": "log",
                "code": code,
                "log_path": event.get("log_path", ""),
                "log_pos": event.get("log_pos", 0),
                "seen_steps": dict(event.get("seen_steps") or {}),
                "steps": list(event.get("steps") or []) if has_struct else None,
                "extra_lines": list(event.get("extra_lines") or []) if has_struct else [],
                "lines": new_lines,
                "paused": False,
                "done": bool(event.get("done")),
                "scroll": 0,
                "follow_bottom": True,
                "is_markdown": False,
            }
            total = _log_total_lines(tmp, cw, now=s.get("now"), lang=lang)
            tmp["scroll"] = max(0, total - bh)
            if tmp["done"] and tmp["steps"]:
                tmp["scroll"] = min(tmp["scroll"], len(tmp["steps"]) - 1)  # 选中的那步要看得见
            s["overlay"] = tmp
        else:
            if has_struct:
                ov["steps"] = list(event.get("steps") or [])
                if event.get("extra_lines"):
                    ov["extra_lines"] = list(ov.get("extra_lines") or []) + list(event["extra_lines"])
            else:
                ov["lines"] = list(ov.get("lines") or []) + new_lines
            ov["log_pos"] = event.get("log_pos", ov.get("log_pos", 0))
            ov["seen_steps"] = dict(event.get("seen_steps") or ov.get("seen_steps") or {})
            ov["done"] = bool(event.get("done"))
            if ov.get("follow_bottom") and not ov.get("paused"):
                total = _log_total_lines(ov, cw, now=s.get("now"), lang=lang)
                ov["scroll"] = max(0, total - bh)
        return s, actions

    if etype == "stop_info":
        res = event["result"]
        if not res.get("ok"):
            _set_msg(s, res.get("error", _tr("tui.stop.canceled", lang)), "failed")
        else:
            if s.get("overlay") is not None:
                s["detail_stack"].append(dict(s["overlay"]))
            r = res["run"]
            s["overlay"] = {
                "type": "stop_confirm",
                "code": res["code"],
                "title": _clean_title(r.get("batch") or r.get("name") or res["code"]),
                "workers": list(res.get("workers") or []),
                "btn_idx": 0,  # 默认停在「取消」
            }
        return s, actions

    if etype == "stop_done":
        res = event["result"]
        if not res.get("ok"):
            _set_msg(s, res.get("error", ""), "failed")
        else:
            wk_n = len(res.get("workers") or [])
            msg = (
                _tr("tui.stop.done_forks", lang, code=res["code"], n=wk_n)
                if wk_n
                else _tr("tui.stop.done", lang, code=res["code"])
            )
            _set_msg(s, msg, "normal")
            actions.append({"type": "refresh"})
        return s, actions

    if etype == "tell_done":
        res = event["result"]
        if not res.get("ok"):
            _set_msg(s, res.get("error", ""), "failed")
        else:
            queued = "queued" in (res.get("message") or "").lower() or "排队" in (res.get("message") or "")
            _set_msg(s, _tr("tui.tell.sent_queued" if queued else "tui.tell.sent", lang), "normal")
            actions.append({"type": "refresh"})
        return s, actions

    if etype == "setting_options":
        item = event["item"]
        opts = list(event.get("options") or [])
        warning = event.get("warning", "")
        is_role_me = str(item.get("alias", "")).endswith(("-model", "-effort"))
        is_threshold = str(item.get("alias", "")) in ("solo-wait", "mem-floor", "cpu-floor")
        if opts or is_role_me or is_threshold:
            if (is_role_me or is_threshold) and "auto" not in opts:
                opts = ["auto", *opts]
            entries, sel_idx = _build_option_entries(item, opts, lang)
            s["overlay"] = {
                "type": "setting_select",
                "alias": item["alias"],
                "key": item["key"],
                "role_tool": item.get("tool", ""),
                "cur_value": item.get("value", ""),
                "entries": entries,
                "idx": sel_idx,
                "warning": warning,
                "error": "",
            }
        else:
            s["overlay"] = {
                "type": "setting_input",
                "alias": item["alias"],
                "key": item["key"],
                "role_tool": item.get("tool", ""),
                "input": str(item.get("value", "")),
                "warning": warning,
                "error": "",
            }
        return s, actions

    if etype == "setting_saved":
        res = event["result"]
        if not res.get("ok"):
            ov = s.get("overlay")
            msg = i18n.translate_setting_error(res, lang) or res.get("error", "")
            if ov and ov.get("type") in ("setting_input", "setting_select"):
                ov["error"] = msg
            else:
                _set_msg(s, msg, "failed")
        else:
            spec = res["spec"]
            s["overlay"] = None
            new_val = res["after"]
            reset_keys = set(res.get("reset_keys") or [])
            sd = dict(s.get("settings_data") or {})
            sd.pop("roles", None)
            new_items = []
            for it in sd.get("items") or []:
                if it.get("key") == spec["key"]:
                    ni = dict(it)
                    ni["value"] = new_val
                    if ni.get("source") not in ("project", "env"):
                        ni["source"] = "global"
                    new_items.append(ni)
                elif it.get("key") in reset_keys:
                    ni = dict(it)
                    ni["value"] = "auto"
                    ni["source"] = "default"
                    new_items.append(ni)
                else:
                    new_items.append(it)
            sd["items"] = new_items
            s["settings_data"] = sd
            _ensure_settings_col_editable(s, sd)
            if spec["key"] == "AGY_LANG":
                s["lang"] = new_val if new_val in ("en", "zh") else i18n.detect_system_lang()
                lang = s["lang"]
            val_disp = _format_setting_value({"alias": spec["alias"], "value": new_val}, (s.get("runs_data") or {}).get("footer"), lang, settings_data=sd)
            lbl = _setting_label(spec["alias"], lang)
            msg = _tr("set.updated_msg", lang, label=lbl, val=val_disp)
            if reset_keys:
                msg += _tr("set.reset_notice", lang)
            _set_msg(s, msg, "normal")
            actions.append({"type": "refresh"})
        return s, actions

    if etype == "setting_reset_done":
        res = event["result"]
        if not res.get("ok"):
            _set_msg(s, i18n.translate_setting_error(res, lang) or res.get("error", ""), "failed")
        else:
            spec = res["spec"]
            sd = dict(s.get("settings_data") or {})
            sd.pop("roles", None)
            new_items = []
            for it in sd.get("items") or []:
                if it.get("key") == spec["key"]:
                    ni = dict(it)
                    if ni.get("source") == "global":
                        ni["value"] = spec["default"]
                        ni["source"] = "default"
                    new_items.append(ni)
                else:
                    new_items.append(it)
            sd["items"] = new_items
            s["settings_data"] = sd
            _ensure_settings_col_editable(s, sd)
            if spec["key"] == "AGY_LANG":
                s["lang"] = i18n.detect_system_lang()
                lang = s["lang"]
            lbl = _setting_label(spec["alias"], lang)
            dflt_disp = _format_setting_value({"alias": spec["alias"], "value": spec["default"]}, (s.get("runs_data") or {}).get("footer"), lang, settings_data=sd)
            if res.get("removed"):
                _set_msg(s, _tr("set.reset_msg", lang, label=lbl, val=dflt_disp), "normal")
            else:
                _set_msg(s, _tr("set.not_global_msg", lang, label=lbl), "warn")
            actions.append({"type": "refresh"})
        return s, actions

    if etype == "prio_done":
        res = event["result"]
        if not res.get("ok"):
            _set_msg(s, res.get("error") or _tr("tui.detail.prio_not_found", lang, code=event.get("code", "")), "failed")
        else:
            updated = set(res.get("updated") or [res.get("code")])
            new_prio = res.get("prio", "normal")
            rd = dict(s.get("runs_data") or {})
            new_runs = []
            for r in rd.get("runs") or []:
                if r.get("code") in updated:
                    new_runs.append(dict(r, prio=new_prio))
                else:
                    new_runs.append(r)
            rd["runs"] = new_runs
            s["runs_data"] = rd
            ov = s.get("overlay")
            if ov and ov.get("type") == "detail" and ov.get("code") in updated:
                cur_r = dict(ov.get("run") or {}, prio=new_prio)
                s["overlay"] = _build_detail_overlay(
                    ov["code"], cur_r, new_runs, ov.get("sessions") or {}, s["now"], lang,
                    meta=ov.get("meta") or {}, prev_ov=ov,
                )
            _rebuild_rows(s)
            msg_key = "tui.detail.prio_on_msg" if new_prio == "high" else "tui.detail.prio_off_msg"
            _set_msg(s, _tr(msg_key, lang, code=res.get("code", "")), "normal")
        return s, actions

    if etype == "mouse":
        x, y, btn = event.get("x", 0), event.get("y", 0), event.get("button", "click")
        ov = s.get("overlay")
        if ov and ov.get("type") == "step":
            if btn in ("wheel_up", "wheel_down"):
                _, cw = _content_frame(s["width"])
                total = len(tui_step.lines(ov, cw, lang, s.get("now", time.time())))
                _scroll_doc(ov, -3 if btn == "wheel_up" else 3, _text_view_height(s["height"]), total)
            return s, actions
        if ov and ov.get("type") == "procs":
            if btn in ("wheel_up", "wheel_down"):
                tui_step.procs_key(s, ov, "UP" if btn == "wheel_up" else "DOWN", actions)
            elif btn == "click":
                i = ov.get("scroll", 0) + y - 3
                if 0 <= i < len(ov.get("procs") or []) and y < 3 + tui_step._procs_split(s["height"], len(ov["procs"]))[0]:
                    ov["sel"] = ov["procs"][i]["pid"]
            return s, actions
        if ov and ov.get("type") == "log" and ov.get("steps") is not None:
            _, cw = _content_frame(s["width"])
            bh = _text_view_height(s["height"])
            total = _log_total_lines(ov, cw, now=s.get("now"), lang=lang)
            if btn in ("wheel_up", "wheel_down"):
                _log_move(ov, -3 if btn == "wheel_up" else 3, bh, total)
            elif btn == "click" and 2 <= y < 2 + bh:
                i = ov.get("scroll", 0) + y - 2
                if 0 <= i < len(ov["steps"]):
                    key = str(ov["steps"][i].get("i"))
                    if key == ov.get("sel"):  # 再点一下选中的那步就打开
                        actions.append({"type": "open_step", "code": ov["code"], "i": key})
                    ov["sel"], ov["follow_bottom"], ov["paused"] = key, False, True
            return s, actions
        if ov and ov.get("type") in ("doc", "log", "help"):
            _, cw = _content_frame(s["width"])
            bh = _text_view_height(s["height"])
            total = len(_help_lines(lang, cw)) if ov["type"] == "help" else len(_doc_lines_for_render(ov, cw))
            if btn == "wheel_up":
                _scroll_doc(ov, -3, bh, total)
            elif btn == "wheel_down":
                _scroll_doc(ov, 3, bh, total)
            return s, actions
        if ov and ov.get("type") == "detail":
            _, cw = _content_frame(s["width"])
            top = _detail_header_height(ov, cw, lang)
            vh = _detail_list_height(s, ov)
            if btn == "wheel_up":
                _move_detail_selection(s, ov, -1)
            elif btn == "wheel_down":
                _move_detail_selection(s, ov, 1)
            elif btn == "click" and top <= y < top + vh:
                idx = ov.get("scroll", 0) + (y - top)
                items = ov.get("items") or []
                if 0 <= idx < len(items) and items[idx].get("selectable"):
                    ov["selected_key"] = items[idx]["key"]
                    _ensure_detail_selected_visible(s, ov)
            return s, actions
        if ov:
            return s, actions
        ox, _ = _content_frame(s["width"])
        if btn == "click" and y == 0:
            for name, x0, x1, _ in _tab_cells(ox, lang):
                if x0 <= x < x1:
                    _switch_tab(s, name, actions)
            return s, actions
        if s["tab"] == "about":
            i = y - tui_about.LIST_Y
            if btn == "click" and 0 <= i < len(about.LINKS):
                if i == s.get("about_idx"):  # 再点一下选中的那项就打开
                    actions.append({"type": "open_link", "name": about.LINKS[i]})
                s["about_idx"] = i
            return s, actions
        if s["tab"] == "stats":
            if btn == "click" and y == 2:
                for name, x0, x1, _ in tui_stats.range_cells(ox, lang):
                    if x0 <= x < x1:
                        s["stats_range"] = name
            return s, actions
        if s["tab"] == "runs":
            start_y, vh = _runs_list_area(s["height"], s["width"], len(s["rows"]), has_sel=bool(_selected_row(s)))
            if btn == "wheel_up":
                _move_run_selection(s, -3)
            elif btn == "wheel_down":
                _move_run_selection(s, 3)
            elif btn == "click" and start_y <= y < start_y + vh:
                idx = s["scroll"] + (y - start_y)
                if 0 <= idx < len(s["rows"]) and s["rows"][idx].get("selectable"):
                    s["selected_code"] = s["rows"][idx]["code"]
                    _ensure_selected_visible(s)
        elif s["tab"] == "settings":
            nav = _settings_nav_rows(s.get("settings_data"))
            if btn == "wheel_up" and nav:
                s["settings_idx"] = max(0, s["settings_idx"] - 1)
                _ensure_settings_col_editable(s)
            elif btn == "wheel_down" and nav:
                s["settings_idx"] = min(len(nav) - 1, s["settings_idx"] + 1)
                _ensure_settings_col_editable(s)
            elif btn == "click":
                ox_s, cw_s = _content_frame(s["width"])
                tool_x, model_x, effort_x = _settings_role_cols(cw_s)
                for row_y, nav_idx in _settings_row_map(s):
                    if y == row_y:
                        s["settings_idx"] = nav_idx
                        if nav_idx < len(nav) and nav[nav_idx]["kind"] == "role":
                            rx = x - ox_s
                            if rx >= effort_x:
                                s["settings_col"] = 2
                            elif rx >= model_x:
                                s["settings_col"] = 1
                            elif rx >= tool_x:
                                s["settings_col"] = 0
                        _ensure_settings_col_editable(s)
                        break
        return s, actions

    if etype == "key":
        key = event.get("key")
        # 按下任意键时清掉上一条提示文字（新操作若需要会在下面重新写入）
        if s.get("message"):
            _set_msg(s, "", "normal")
        if s["overlay"] is not None:
            _handle_overlay_key(s, key, actions)
            return s, actions

        # 首页按 Esc：清除筛选，绝不退出
        if key == "ESC":
            if s["tab"] == "runs" and s.get("filter_text"):
                s["filter_text"] = ""
                _rebuild_rows(s)
                _set_msg(s, _tr("tui.filter.cleared", lang), "normal")
            return s, actions

        if key == "q":
            s["quit"] = True
            actions.append({"type": "quit"})
            return s, actions
        if key == "?":
            s["overlay"] = {"type": "help", "scroll": 0}
            return s, actions
        if key in ("TAB", "BTAB"):
            _switch_tab(s, TABS[(TABS.index(s["tab"]) + (1 if key == "TAB" else -1)) % len(TABS)], actions)
            return s, actions
        if key in tuple(str(i + 1) for i in range(len(TABS))):
            _switch_tab(s, TABS[int(key) - 1], actions)
            return s, actions
        if key == "r":
            actions.append({"type": "refresh"})
            if s["tab"] == "stats":
                s["stats_at"] = 0.0
                _want_stats(s, actions)
            _set_msg(s, _tr("tui.refreshed", lang), "normal")
            return s, actions

        if s["tab"] == "about":
            if key in ("UP", "k"):
                tui_about.move(s, -1)
            elif key in ("DOWN", "j"):
                tui_about.move(s, 1)
            elif key in ("HOME", "g"):
                tui_about.move(s, -len(about.LINKS))
            elif key in ("END", "G"):
                tui_about.move(s, len(about.LINKS))
            elif key == "ENTER":
                actions.append({"type": "open_link", "name": tui_about.selected(s)})
            return s, actions

        if s["tab"] == "stats":
            if key in ("LEFT", "h"):
                tui_stats.step_range(s, -1)
            elif key in ("RIGHT", "l"):
                tui_stats.step_range(s, 1)
            return s, actions

        if s["tab"] == "runs":
            _, vh = _runs_list_area(s["height"], s["width"], len(s["rows"]), has_sel=bool(_selected_row(s)))
            if key in ("UP", "k"):
                _move_run_selection(s, -1)
            elif key in ("DOWN", "j"):
                _move_run_selection(s, 1)
            elif key == "LEFT":
                _turn_run_page(s, -1)
            elif key == "RIGHT":
                _turn_run_page(s, 1)
            elif key == "PGUP":
                _move_run_selection(s, -max(1, vh - 1))
            elif key == "PGDN":
                _move_run_selection(s, max(1, vh - 1))
            elif key in ("HOME", "g"):
                _jump_run_selection(s, end=False)
            elif key in ("END", "G"):
                _jump_run_selection(s, end=True)
            elif key == "/":
                s["overlay"] = {"type": "filter_input", "input": s["filter_text"]}
            elif key == "a":
                s["only_live"] = not s["only_live"]
                _rebuild_rows(s)
                _set_msg(s, _tr("tui.filter.live_on" if s["only_live"] else "tui.filter.live_off", lang), "normal")
            elif key == "ENTER":
                row = _selected_row(s)
                if row:
                    actions.append({"type": "open_detail", "code": row["code"]})
            elif key == "l":
                row = _selected_row(s)
                if row:
                    actions.append({"type": "open_log", "code": row["code"]})
            elif key == "t":
                _start_tell_or_reject(s)
            elif key == "p":
                row = _selected_row(s)
                if row and row.get("run") and row["run"].get("kind") != "review":
                    actions.append({"type": "toggle_prio", "code": row["code"]})
            elif key == "s":
                row = _selected_row(s)
                if row:
                    actions.append({"type": "prepare_stop", "code": row["code"]})
            return s, actions

        if s["tab"] == "settings":
            sd = s.get("settings_data") or {}
            nav = _settings_nav_rows(sd)
            if not nav:
                return s, actions
            s["settings_idx"] = max(0, min(len(nav) - 1, s.get("settings_idx", 0)))
            if key in ("UP", "k"):
                s["settings_idx"] = max(0, s["settings_idx"] - 1)
                _ensure_settings_col_editable(s, sd)
            elif key in ("DOWN", "j"):
                s["settings_idx"] = min(len(nav) - 1, s["settings_idx"] + 1)
                _ensure_settings_col_editable(s, sd)
            elif key in ("LEFT", "h"):
                _move_settings_col(s, -1)
            elif key in ("RIGHT", "l"):
                _move_settings_col(s, 1)
            elif key in ("HOME", "g"):
                s["settings_idx"] = 0
                _ensure_settings_col_editable(s, sd)
            elif key in ("END", "G"):
                s["settings_idx"] = len(nav) - 1
                _ensure_settings_col_editable(s, sd)
            elif key == "ENTER":
                cur_row = nav[s["settings_idx"]]
                if cur_row["kind"] == "role":
                    col_name = SETTINGS_ROLE_COLS[max(0, min(2, s.get("settings_col", 0)))]
                    cinfo = _role_cell_info(cur_row["role"], col_name, sd, lang)
                    if not cinfo["editable"]:
                        _set_msg(s, cinfo["reason_readonly"], "warn")
                    else:
                        actions.append({"type": "prepare_edit_setting", "item": cinfo["item"]})
                else:
                    actions.append({"type": "prepare_edit_setting", "item": cur_row["item"]})
            elif key in ("d", "DELETE"):
                cur_row = nav[s["settings_idx"]]
                if cur_row["kind"] == "role":
                    col_name = SETTINGS_ROLE_COLS[max(0, min(2, s.get("settings_col", 0)))]
                    cinfo = _role_cell_info(cur_row["role"], col_name, sd, lang)
                    if not cinfo["editable"]:
                        _set_msg(s, cinfo["reason_readonly"], "warn")
                        return s, actions
                    item = cinfo["item"]
                else:
                    item = cur_row["item"]
                if item.get("source") != "global":
                    _set_msg(s, _tr("set.not_global_msg", lang, label=_setting_label(item["alias"], lang)), "warn")
                else:
                    s["overlay"] = {
                        "type": "setting_reset_confirm",
                        "alias": item["alias"],
                        "key": item["key"],
                        "before": item["value"],
                        "default": item["default"],
                        "btn_idx": 0,
                    }
            return s, actions

    return s, actions


def _fit_hint(text, max_w):
    """底栏按键提示：任何宽度不截断出半个词，窄屏依次缩减间距和次要短语。"""
    if max_w <= 0:
        return ""
    if display_width(text) <= max_w:
        return text
    s2 = re.sub(r"\s{3,}", "  ", text)
    if display_width(s2) <= max_w:
        return s2
    s1 = re.sub(r"\s{2,}", " ", text)
    if display_width(s1) <= max_w:
        return s1
    # 按空格分组从右保留关键短语（先省掉说明性次要项）
    parts = [p for p in re.split(r"\s{2,}", text.strip()) if p]
    while len(parts) > 1:
        # 优先去掉中间的 Tab / ? 项以外的说明
        dropped = False
        for token in ("? 帮助", "? Help", "Tab 切换", "Tab Switch"):
            if token in parts:
                parts.remove(token)
                cand = " ".join(parts)
                if display_width(cand) <= max_w:
                    return cand
                dropped = True
                break
        if not dropped:
            parts.pop()
            cand = " ".join(parts)
            if display_width(cand) <= max_w:
                return cand
    return truncate_width(s1, max_w)


def _tab_cells(ox, lang):
    """顶部各页签的位置：[(名字, 起始列, 结束列, 文字)]，绘制和鼠标点击共用。"""
    out, x = [], ox
    for name in TABS:
        txt = _tr(f"tui.tab.{name}", lang)
        w = display_width(txt)
        out.append((name, x, x + w, txt))
        x += w + 3
    return out


def _switch_tab(state, name, actions):
    state["tab"] = name
    if name == "stats":
        _want_stats(state, actions)
    elif name == "about" and state.get("about") is None:
        actions.append({"type": "load_about"})


def _procs_due(state, ov):
    """查进程和端口要起几个外部命令，隔几秒查一次就够。"""
    now = float(state.get("now") or 0.0)
    if now - float(ov.get("procs_at") or 0.0) < PROCS_INTERVAL:
        return False
    ov["procs_at"] = now
    return True


def _want_stats(state, actions):
    """隔一会儿重算一次统计；刚算过就先用旧的，来回切页签不会反复算。"""
    now = float(state.get("now") or 0.0)
    if state.get("stats") is None or now - float(state.get("stats_at") or 0.0) >= STATS_INTERVAL:
        state["stats_at"] = now
        actions.append({"type": "load_stats"})


def _render_top_tabs(state, screen, ox, cw, lang):
    cells = _tab_cells(ox, lang)
    for name, x, _, txt in cells:
        screen.put(0, x, txt, "accent_bold" if state["tab"] == name else "dim")
    clock_fmt = "%H:%M:%S" if (state["tab"] == "runs" and state.get("overlay") is None) else "%H:%M"
    clock = time.strftime(clock_fmt, time.localtime(state.get("now", time.time())))
    clock_x = ox + cw - display_width(clock)
    screen.put(0, clock_x, clock, "dim")

    # 筛选或「含近 7 天已完成」小标（只在任务页主界面显示，设置页和详情标题里不要有）
    extras = []
    if state["tab"] == "runs" and state.get("overlay") is None:
        if not state.get("only_live", True):
            extras.append(_tr("tui.filter.all_shown", lang))
        if state.get("filter_text"):
            extras.append(_tr("tui.filter.active", lang, q=state["filter_text"]))
    if extras:
        ex_x = cells[-1][2] + 4
        ex_w = max(0, clock_x - ex_x - 2)
        if ex_w >= 6:
            _put_cell(screen, 0, ex_x, ex_w, " · ".join(extras), "dim")


def _right_alert_text(footer, lang):
    q = (footer or {}).get("quota")
    parts = []
    if isinstance(q, dict) and q.get("until"):
        if q.get("phase") == "wait":
            hhmm = time.strftime("%H:%M", time.localtime(_num(q["until"])))
            parts.append(_tr("conc.quota_wait", lang, hhmm=hhmm))
        elif q.get("phase") == "half":
            parts.append(_tr("conc.quota_half", lang))
    p = str((footer or {}).get("pressure", "")).strip()
    if p == "4":
        parts.append(_tr("conc.mem_critical", lang))
    elif p == "2":
        parts.append(_tr("conc.mem_tight", lang))
    return "  ".join(parts)


def _get_recent_steps(state, code):
    """优先读后台刷新带回的 recent_steps（纯函数零 I/O）；测试未提供时回退读盘。"""
    rd = state.get("runs_data") or {}
    if "recent_steps" in rd:
        return list((rd.get("recent_steps") or {}).get(code) or [])
    return status.steps(code)[-metrics.RECENT_STEPS_LIMIT:]


def _get_metrics(state):
    rd = state.get("runs_data") or {}
    m = rd.get("metrics")
    if isinstance(m, dict):
        return m
    return metrics.compute_metrics(rd.get("runs") or [], now=state.get("now", time.time()), runs_dir=None, include_recent_steps=False)


def _bar_level(val, peak, levels=BARS_LEVELS):
    """统一柱高规则：零值返回 0；最高值 <=7 时 1 个 = 2 档；超过 7 按最高值缩放到 levels 档（非零至少 1 档）。"""
    if val <= 0 or peak <= 0:
        return 0
    if levels == BARS_LEVELS:
        if peak <= 7:
            return min(levels, 2 * val)
        return max(1, min(levels, round(val * levels / peak)))
    # 7 档回退字符（▁..▇）
    if peak <= 7:
        return min(levels, val)
    return max(1, min(levels, round(val * levels / peak)))


def _metric_val_spans(val_txt):
    m = re.match(r"^(\d+(?:\.\d+)?)(.*)$", str(val_txt or ""))
    if not m:
        return [(str(val_txt or ""), "bold")]
    num, unit = m.groups()
    spans = [(num, "white")]
    if unit:
        spans.append((unit, "bold"))
    return spans


def _render_spark_row(screen, y, ox, cw, label, val_txt, series, max_val, peak_txt, style_base, style_tip, spark_w, use_font=True):
    _put_cell(screen, y, ox, BARS_LABEL_W, label, "dim")
    _put_spans(screen, y, ox + BARS_LABEL_W, BARS_VAL_W, _metric_val_spans(val_txt))
    sx = ox + BARS_START_COL
    raw = list(series or [])
    if len(raw) >= spark_w:
        padded = raw[-spark_w:]
    else:
        padded = ([0] * (spark_w - len(raw))) + raw

    if use_font:
        peak = max(padded) if padded else 0
        # 1 根 1 列 1 分钟，相邻同样式合并成一次输出
        run_start = 0
        run_chars = []
        run_style = None
        for k, v in enumerate(padded):
            lvl = _bar_level(v, peak, BARS_LEVELS)
            ch = chr(BARS_BASE + lvl)
            st = "line" if lvl == 0 else (style_tip if k == len(padded) - 1 else style_base)
            if run_style is None:
                run_start, run_chars, run_style = k, [ch], st
            elif st == run_style:
                run_chars.append(ch)
            else:
                screen.put(y, sx + run_start, "".join(run_chars), run_style)
                run_start, run_chars, run_style = k, [ch], st
        if run_chars:
            screen.put(y, sx + run_start, "".join(run_chars), run_style)
    else:
        # 没装小字体时：每 2 分钟合并取最大，柱 1 列、空 1 列（宽屏 30 根、窄屏 15 根）
        merged = [max(padded[i], padded[i + 1]) for i in range(0, len(padded) - 1, 2)]
        peak = max(merged) if merged else 0
        chars_7 = "▁▂▃▄▅▆▇"
        for k, v in enumerate(merged):
            if v <= 0:
                screen.put(y, sx + 2 * k, "▁", "line")
            else:
                lvl = _bar_level(v, peak, 7)
                st = style_tip if k == len(merged) - 1 else style_base
                screen.put(y, sx + 2 * k, chars_7[lvl - 1], st)

    pw = display_width(peak_txt)
    if sx + spark_w + 2 + pw <= ox + cw:
        _put_cell(screen, y, ox + cw - pw, pw, peak_txt, "dim", "right")


def _render_metrics_rows(state, screen, geo, ox, cw, lang):
    m = _get_metrics(state)
    c_val = i18n.t("tui.conc.val", lang, n=m.get("cur_conc", 0))
    r_val = i18n.t("tui.req.val", lang, n=m.get("cur_req", 0))
    c_lbl = i18n.t("tui.conc.label", lang)
    r_lbl = i18n.t("tui.req.label", lang)
    spark_w = geo["spark_w"]
    if geo["compact_metrics"]:
        # 矮屏（< 18 行）：把并发、请求与其余计数压成一行
        runs_data = state.get("runs_data") or {}
        all_rs = runs_data.get("runs") or []
        footer = runs_data.get("footer") or {}
        cinfo = status.concurrency_info(all_rs, footer=footer, now=state.get("now", time.time()))
        alert = _right_alert_text(footer, lang)
        spans = [
            (f"{c_lbl} ", "dim"), (c_val, "accent_bold" if m.get("cur_conc", 0) > 0 else "dim"),
            ("  ·  ", "dim"),
            (f"{r_lbl} ", "dim"), (r_val, "cyan_bold" if m.get("cur_req", 0) > 0 else "dim"),
        ]
        extras = (
            [("  ·  ", "dim"), ("分身 ", "dim"), (f"{cinfo['forks']}/{cinfo['fork_cap']}", "bold" if cinfo["forks"] > 0 else "dim"),
             ("  ", "dim"), ("codex ", "dim"), (str(cinfo["codex"]), "bold" if cinfo["codex"] > 0 else "dim")]
            if lang == "zh"
            else [("  ·  ", "dim"), ("forks ", "dim"), (f"{cinfo['forks']}/{cinfo['fork_cap']}", "bold" if cinfo["forks"] > 0 else "dim"),
                  ("  ", "dim"), ("codex ", "dim"), (str(cinfo["codex"]), "bold" if cinfo["codex"] > 0 else "dim")]
        )
        max_left = cw
        if alert:
            aw = display_width(alert)
            if _spans_width(spans) + 2 + aw <= cw:
                _put_cell(screen, geo["conc_y"], ox + cw - aw, aw, alert, "warn", "right")
                max_left = cw - aw - 2
        if _spans_width(spans + extras) <= max_left:
            spans = spans + extras
        _put_spans(screen, geo["conc_y"], ox, max_left, spans)
        return
    if spark_w == 0:
        spans = [
            (f"{c_lbl} ", "dim"), (c_val, "accent_bold" if m.get("cur_conc", 0) > 0 else "dim"),
            ("  ·  ", "dim"),
            (f"{r_lbl} ", "dim"), (r_val, "cyan_bold" if m.get("cur_req", 0) > 0 else "dim"),
        ]
        _put_spans(screen, geo["conc_y"], ox, cw, spans)
        _render_concurrency_row(state, screen, geo["count_y"], ox, cw, lang)
        return
    c_series = m.get("conc_series") or []
    r_series = m.get("req_series") or []
    c_slice = c_series[-spark_w:] if len(c_series) >= spark_w else c_series
    r_slice = r_series[-spark_w:] if len(r_series) >= spark_w else r_series
    c_max = max(c_slice) if c_slice else 0
    r_max = max(r_slice) if r_slice else 0
    if spark_w >= 60:
        c_peak = i18n.t("tui.conc.peak_60", lang, n=c_max)
        if BARS_START_COL + spark_w + 2 + display_width(c_peak) > cw:
            c_peak = i18n.t("tui.conc.peak_short", lang, n=c_max)
    else:
        full30 = i18n.t("tui.conc.peak_30", lang, n=c_max)
        # 64-67 列空间紧时缩成「最高 N 个」
        c_peak = full30 if (BARS_START_COL + spark_w + 2 + display_width(full30) <= cw) else i18n.t("tui.conc.peak_short", lang, n=c_max)
    r_peak = i18n.t("tui.req.peak", lang, n=r_max)
    use_font = bool(state.get("bars_font", False))
    _render_spark_row(screen, geo["conc_y"], ox, cw, c_lbl, c_val, c_series, c_max, c_peak, "bar_conc", "accent", spark_w, use_font=use_font)
    _render_spark_row(screen, geo["req_y"], ox, cw, r_lbl, r_val, r_series, r_max, r_peak, "bar_req", "cyan", spark_w, use_font=use_font)
    _render_concurrency_row(state, screen, geo["count_y"], ox, cw, lang)


def step_table_widths(step_infos, cw, lang):
    """「一步一行」共用列宽计算（任务页与查看页复用）。"""
    act_w = 2 if lang == "zh" else 4
    ts_w = 8
    nat_dur_w = max([display_width(x.get("dur_text", "")) for x in step_infos if x.get("dur_text")] + [4])
    nat_res_w = max([display_width(x.get("result", "")) for x in step_infos if x.get("result")] + [0])
    show_ts = cw >= 42
    if cw >= 100:
        dur_w = min(18, max(8, nat_dur_w))
        # 结果列从右边往左数：通常固定在 28 列（最小耗时 8 + 20）；耗时超过 10 列时才左移到 dur_w + 20
        res_offset = 28 if dur_w <= 10 else dur_w + 20
        res_x_rel = max((ts_w + 2 if show_ts else 0) + act_w + 2 + 12, cw - res_offset)
        res_w = min(18, max(0, (cw - dur_w - 2) - res_x_rel))
        show_res = res_w > 0
        return {
            "show_ts": show_ts,
            "ts_w": ts_w,
            "act_w": act_w,
            "show_res": show_res,
            "res_w": res_w,
            "res_x_rel": res_x_rel,
            "dur_w": dur_w,
        }
    dur_w = min(18, nat_dur_w)
    res_w = min(18, nat_res_w)
    show_res = res_w > 0 and cw >= 60
    fixed = (ts_w + 2 if show_ts else 0) + act_w + 2 + 2 + dur_w
    if show_res:
        rem_with_res = cw - fixed - (2 + res_w)
        if rem_with_res < 12:
            shrink = min(res_w, 12 - rem_with_res)
            res_w -= shrink
            if res_w < 6:
                res_w = 0
                show_res = False
    return {
        "show_ts": show_ts,
        "ts_w": ts_w,
        "act_w": act_w,
        "show_res": show_res,
        "res_w": res_w,
        "res_x_rel": None,
        "dur_w": dur_w,
    }


def render_step_row(screen, y, ox, cw, info, widths):
    """「一步一行」共用绘制组件（固定一行，不折行，各列对齐，绝不切半个中文）。"""
    x = ox
    is_thinking = bool(info.get("is_thinking"))
    if widths["show_ts"]:
        _put_cell(screen, y, x, widths["ts_w"], info.get("ts", ""), info.get("ts_style", "dim"))
        x += widths["ts_w"] + 2
    if is_thinking and not widths["show_ts"]:
        _put_cell(screen, y, x, widths["act_w"], "●", "accent")
    elif not is_thinking:
        _put_cell(screen, y, x, widths["act_w"], info.get("action", ""), info.get("action_style", "dim"))
    x += widths["act_w"] + 2

    right = ox + cw
    dur_w = widths["dur_w"]
    dur_x = right - dur_w
    dur_txt = info.get("dur_text", "")
    if dur_txt:
        _put_cell(screen, y, dur_x, dur_w, dur_txt, info.get("dur_style", "dim"), "right")
    right = dur_x - 2

    if widths["show_res"] and widths["res_w"] > 0:
        res_x = (ox + widths["res_x_rel"]) if widths.get("res_x_rel") is not None else (right - widths["res_w"])
        res_txt = info.get("result", "")
        if res_txt:
            _put_cell(screen, y, res_x, widths["res_w"], res_txt, info.get("result_style", "dim"))
        right = res_x - 2

    target_w = max(0, right - x)
    if target_w > 0:
        _put_cell(screen, y, x, target_w, info.get("target", ""), info.get("target_style", "normal"))


def _render_recent_actions(state, screen, geo, ox, cw, lang):
    if geo["bot_sep_y"] is None or geo["panel_steps_h"] <= 0:
        return
    sel = _selected_row(state)
    if not sel:
        return
    r = sel["run"]
    code = r.get("code", "")
    now = state.get("now", time.time())
    screen.put(geo["bot_sep_y"], ox, "─" * cw, "line")
    t_full = i18n.t("tui.recent_actions.title", lang, code=code)
    _put_cell(screen, geo["panel_title_y"], ox, cw, t_full, "dim")
    raw_steps = _get_recent_steps(state, code)
    infos = [i18n.parse_step_row(s, now=now, lang=lang) for s in raw_steps]
    is_live = r.get("st") in ("running", "new")
    if is_live and raw_steps and "e" in raw_steps[-1]:
        infos.append(i18n.thinking_step_row(raw_steps[-1].get("e"), now=now, lang=lang))
    cap = geo["panel_steps_h"]
    shown = infos[-cap:]
    if not shown:
        _put_cell(screen, geo["panel_steps_y"], ox, cw, i18n.t("tui.recent_actions.empty", lang), "dim")
        return
    widths = step_table_widths(shown, cw, lang)
    for i, info in enumerate(shown):
        render_step_row(screen, geo["panel_steps_y"] + i, ox, cw, info, widths)


def _render_concurrency_row(state, screen, y, ox, cw, lang):
    runs_data = state.get("runs_data") or {}
    all_rs = runs_data.get("runs") or []
    footer = runs_data.get("footer") or {}
    now = state.get("now", time.time())
    cinfo = status.concurrency_info(all_rs, footer=footer, now=now)

    alert = _right_alert_text(footer, lang)
    h_run = cinfo.get("heavy_running")
    h_cap = cinfo.get("heavy_cap")
    h_q = cinfo.get("heavy_queued")
    if lang == "zh":
        items = [
            ("分身 ", f"{cinfo['forks']}/{cinfo['fork_cap']}", "white" if cinfo["forks"] > 0 else "dim"),
        ]
        if h_run is not None and h_cap is not None:
            items.append(("重活 ", f"{h_run}/{h_cap}", "white" if h_run > 0 else "dim"))
        else:
            items.append(("重活 ", _tr("footer.heavy_idle", lang), "dim"))
        if h_q is not None:
            items.append(("排队 ", str(h_q), "warn" if h_q > 0 else "dim"))
        items.append(("codex ", str(cinfo["codex"]), "white" if cinfo["codex"] > 0 else "dim"))
        if int(cinfo.get("asks") or 0) > 0:
            items.append(("查 ", str(cinfo["asks"]), "white"))
    else:
        items = [
            ("forks ", f"{cinfo['forks']}/{cinfo['fork_cap']}", "white" if cinfo["forks"] > 0 else "dim"),
        ]
        if h_run is not None and h_cap is not None:
            items.append(("heavy ", f"{h_run}/{h_cap}", "white" if h_run > 0 else "dim"))
        else:
            items.append(("heavy ", _tr("footer.heavy_idle", lang), "dim"))
        if h_q is not None:
            items.append(("queued ", str(h_q), "warn" if h_q > 0 else "dim"))
        items.append(("codex ", str(cinfo["codex"]), "white" if cinfo["codex"] > 0 else "dim"))
        if int(cinfo.get("asks") or 0) > 0:
            items.append(("ask ", str(cinfo["asks"]), "white"))

    def _total_w(gap):
        return sum(display_width(lbl) + display_width(val) for lbl, val, _ in items) + gap * max(0, len(items) - 1)

    # 先决定右侧提示宽度，避免二次覆盖留残影
    alert_shown = ""
    if alert:
        aw = display_width(alert)
        if aw + 2 + _total_w(2) <= cw:
            alert_shown = alert
        elif aw + 2 + _total_w(1) <= cw:
            alert_shown = alert
        else:
            max_aw = max(0, cw - _total_w(1) - 2)
            if max_aw >= 8:
                alert_shown = truncate_width(alert, max_aw)
            elif h_q == 0 and len(items) > 1:
                items = items[:-1]
                max_aw = max(0, cw - _total_w(1) - 2)
                if max_aw >= 8:
                    alert_shown = truncate_width(alert, max_aw)

    if alert_shown:
        aw = display_width(alert_shown)
        _put_cell(screen, y, ox + cw - aw, aw, alert_shown, "warn", "right")
        avail_left = max(0, cw - aw - 2)
    else:
        avail_left = cw

    gap = 3
    while gap > 1 and _total_w(gap) > avail_left:
        gap -= 1
    if _total_w(gap) > avail_left and h_q == 0 and len(items) > 1:
        items = items[:-1]

    x = ox
    for lbl, val, vstyle in items:
        lw = display_width(lbl)
        vw = display_width(val)
        if x + lw + vw > ox + avail_left:
            break
        screen.put(y, x, lbl, "dim")
        screen.put(y, x + lw, val, vstyle)
        x += lw + vw + gap


def _short_proj_name(proj, cw):
    p = _clean_title(proj or "—")
    # 内容宽 < 96（终端宽 < 100 列）时项目名只写最后一段
    if cw < 96 and "/" in p:
        p = p.rsplit("/", 1)[-1] or p
    return p


def _compute_runs_layout(rows, all_rs, ox, cw, now, lang, show_recent_cols=True):
    """按整个列表所有行统一计算各列横坐标与宽度（不按当前页算，设上限）。"""
    gap = 2
    show_end = show_recent_cols and cw >= 86
    show_tok = show_recent_cols and cw >= 72
    show_proj = cw >= 58

    run_rows = [row for row in rows if row.get("kind") == "run"]
    # 编号列：分身行在编号前加 '└ '（占 2 列缩进），宽度取最长编号（不再至少 4）
    code_w = 1
    for row in run_rows:
        need = display_width(row["run"].get("code", "")) + (2 if row.get("is_worker") else 0)
        code_w = max(code_w, need)
    code_w = min(10, code_w)

    # 数字列按全部行算最大值并设上限
    dur_w = 4
    tok_w = 4
    end_w = 5
    title_nat = 8
    proj_nat = 4
    for row in run_rows:
        r = row["run"]
        dur_w = max(dur_w, display_width(_run_dur_text(r, now, lang)))
        tok_w = max(tok_w, display_width(_run_tok_text(r, lang)))
        et = _run_end_text(r, now, lang)
        if et:
            end_w = max(end_w, display_width(et))
        t_extra = 2 if r.get("prio") == "high" else 0
        title_nat = max(title_nat, display_width(_run_title(r, lang, row.get("fork_count", 0), row.get("is_worker", False))) + t_extra)
        if not row.get("is_worker"):
            proj_nat = max(proj_nat, display_width(_short_proj_name(r.get("proj"), cw)))

    dur_w = min(20, dur_w)
    tok_w = min(10, tok_w)
    end_w = min(12, end_w)

    # 右侧固定列坐标（从右往左排）
    cur_right = ox + cw
    end_x = None
    if show_end:
        end_x = cur_right - end_w
        cur_right = end_x - gap
    tok_x = None
    if show_tok:
        tok_x = cur_right - tok_w
        cur_right = tok_x - gap
    dur_x = cur_right - dur_w
    cur_right = dur_x - gap

    # 左侧固定：选中 2 + 图标 2 + 编号 code_w + gap
    sel_x = ox
    icon_x = ox + 2
    code_x = ox + 4
    title_x = code_x + code_w + gap

    rem = max(8, cur_right - title_x)
    # 动作列优先，至少 24 宽；标题列按列表里最长标题给（不按比例给）；放不下项目就整列隐藏
    min_state = 24 if not show_recent_cols else 16
    if rem < min_state + gap + 6:
        min_state = max(0, rem - gap - 10) if rem >= 24 else 0
    if show_proj:
        proj_w = min(26, proj_nat)
        title_w = min(32 if show_recent_cols else 24, title_nat)
        if title_w + gap + proj_w + gap + min_state > rem:
            # 先尝试保标题和动作，压缩项目；项目不够 6 列就整列隐藏
            proj_budget = rem - title_w - gap * 2 - min_state
            if proj_budget >= 6:
                proj_w = min(proj_w, proj_budget)
            else:
                show_proj = False
                proj_w = 0
    if show_proj:
        proj_x = title_x + title_w + gap
        state_x = proj_x + proj_w + gap
        state_w = max(0, cur_right - state_x)
    else:
        proj_w = 0
        proj_x = None
        if min_state > 0:
            title_w = min(title_nat, max(8, rem - gap - min_state))
            state_x = title_x + title_w + gap
            state_w = max(0, cur_right - state_x)
        else:
            title_w = rem
            state_x = None
            state_w = 0

    return {
        "sel_x": sel_x,
        "icon_x": icon_x,
        "code_x": code_x,
        "code_w": code_w,
        "title_x": title_x,
        "title_w": title_w,
        "proj_x": proj_x,
        "proj_w": proj_w,
        "state_x": state_x,
        "state_w": state_w,
        "dur_x": dur_x,
        "dur_w": dur_w,
        "tok_x": tok_x,
        "tok_w": tok_w,
        "end_x": end_x,
        "end_w": end_w,
    }


def _render_runs(state, screen, h, w, ox, cw, lang):
    rows = state.get("rows") or []
    has_sel = bool(_selected_row(state))
    geo = _runs_geometry(h, w, n_rows=len(rows), has_sel=has_sel)
    screen.put(geo["top_sep_y"], ox, "─" * cw, "line")
    _render_metrics_rows(state, screen, geo, ox, cw, lang)
    screen.put(geo["mid_sep_y"], ox, "─" * cw, "line")
    start_y, vh = geo["list_start"], geo["list_h"]
    if not rows:
        if state.get("filter_text"):
            msg_lines = wrap_text(_tr("tui.empty_filter", lang), max(10, cw - 4))
            y0 = start_y + max(0, (vh - len(msg_lines)) // 3)
            for i, line in enumerate(msg_lines):
                if y0 + i >= start_y + vh:
                    break
                screen.put(y0 + i, ox + 2, line, "dim")
        elif state.get("only_live", True):
            t_lines = wrap_text(_tr("tui.empty_idle_title", lang), max(10, cw - 4))
            h_lines = wrap_text(_tr("tui.empty_idle_hint", lang), max(10, cw - 4))
            total_lines = len(t_lines) + 1 + len(h_lines)
            y0 = start_y + max(0, (vh - total_lines) // 3)
            for i, line in enumerate(t_lines):
                if y0 + i < start_y + vh:
                    screen.put(y0 + i, ox + 2, line, "normal")
            hy = y0 + len(t_lines) + 1
            for i, line in enumerate(h_lines):
                if hy + i < start_y + vh:
                    screen.put(hy + i, ox + 2, line, "dim")
        else:
            msg_lines = wrap_text(_tr("tui.empty", lang), max(10, cw - 4))
            y0 = start_y + max(0, (vh - len(msg_lines)) // 3)
            for i, line in enumerate(msg_lines):
                if y0 + i >= start_y + vh:
                    break
                screen.put(y0 + i, ox + 2, line, "dim")
        return

    runs_data = state.get("runs_data") or {}
    all_rs = runs_data.get("runs") or []
    now = state.get("now", time.time())
    show_recent_cols = (not state.get("only_live", True)) or any(row.get("section") == "recent" for row in rows)
    lay = _compute_runs_layout(rows, all_rs, ox, cw, now, lang, show_recent_cols=show_recent_cols)
    sel_idx = _selected_row_index(state)
    scroll = state.get("scroll", 0)

    for i in range(vh):
        ridx = scroll + i
        y = start_y + i
        if ridx >= len(rows):
            break
        row = rows[ridx]
        if row["kind"] == "spacer":
            continue
        if row["kind"] == "section":
            screen.put(y, ox, truncate_width(row["title"], cw), "bold_dim")
            continue
        r = row["run"]
        is_sel = (ridx == sel_idx)
        is_worker = bool(row.get("is_worker"))
        if is_sel:
            screen.put(y, lay["sel_x"], "›", "accent")
        icon, icon_style = _run_icon(r, all_rs)
        if not is_worker:
            screen.put(y, lay["icon_x"], icon, icon_style)
            _put_cell(screen, y, lay["code_x"], lay["code_w"], r.get("code", ""), "dim" if not is_sel else "accent")
        else:
            screen.put(y, lay["code_x"], "└", "dim")
            _put_cell(screen, y, lay["code_x"] + 2, max(1, lay["code_w"] - 2), r.get("code", ""), "dim" if not is_sel else "accent")

        title = _run_title(r, lang, row.get("fork_count", 0), is_worker=is_worker)
        title_style = "accent" if is_sel else "normal"
        if r.get("prio") == "high":
            if lay["title_w"] >= 4:
                shown_t = truncate_width(title, lay["title_w"] - 2)
                _put_spans(screen, y, lay["title_x"], lay["title_w"], [(shown_t, title_style), (" ↑", "warn")])
            else:
                _put_cell(screen, y, lay["title_x"], lay["title_w"], "↑", "warn")
        else:
            _put_cell(screen, y, lay["title_x"], lay["title_w"], title, title_style)

        if lay["proj_x"] is not None and not is_worker:
            _put_cell(screen, y, lay["proj_x"], lay["proj_w"], _short_proj_name(r.get("proj"), cw), "dim")

        if lay["state_x"] is not None and lay["state_w"] > 0:
            wait_raw = activity.waiting_for(r) if r.get("st") in ("running", "queued") else ""
            wait_cands = i18n.waiting_candidates(wait_raw, lang) if wait_raw else None
            if wait_cands:
                w_avail = (
                    max(lay["state_w"], ox + cw - lay["dur_w"] - 2 - lay["state_x"])
                    if row.get("section") == "running"
                    else lay["state_w"]
                )
                _put_spans(screen, y, lay["state_x"], w_avail, [(i18n.fit_candidates(wait_cands, w_avail), "warn")])
                wait_done = True
            else:
                wait_done = False
            if not wait_done:
                rd_steps = (runs_data.get("recent_steps") or {}).get(r.get("code", "")) if "recent_steps" in runs_data else None
                b_spans, sfx_span, tl_span, _ = _run_short_state_spans(r, all_rs, now, lang, recent_steps=rd_steps)
                if b_spans:
                    # 在跑段没有用量和结束时间列，状态列可以延伸到最右侧时长前，避免正在干什么被过早截断
                    if row.get("section") == "running":
                        run_dur_x = ox + cw - lay["dur_w"]
                        run_state_w = max(lay["state_w"], run_dur_x - 2 - lay["state_x"])
                        shown_spans = _fit_doing_spans(b_spans, sfx_span, tl_span, run_state_w)
                        _put_spans(screen, y, lay["state_x"], run_state_w, shown_spans)
                    else:
                        shown_spans = _fit_doing_spans(b_spans, sfx_span, tl_span, lay["state_w"])
                        _put_spans(screen, y, lay["state_x"], lay["state_w"], shown_spans)

        dur_txt = _run_dur_text(r, now, lang)
        if row.get("section") == "running":
            _put_cell(screen, y, ox + cw - lay["dur_w"], lay["dur_w"], dur_txt, "dim" if dur_txt == "—" else "normal", "right")
        else:
            _put_cell(screen, y, lay["dur_x"], lay["dur_w"], dur_txt, "dim" if dur_txt == "—" else "normal", "right")

        if lay["tok_x"] is not None and row.get("section") != "running":
            tok_txt = _run_tok_text(r, lang)
            _put_cell(screen, y, lay["tok_x"], lay["tok_w"], tok_txt, "dim" if tok_txt == "—" else "normal", "right")

        if lay["end_x"] is not None and row.get("section") != "running":
            end_txt = _run_end_text(r, now, lang)
            if end_txt:
                _put_cell(screen, y, lay["end_x"], lay["end_w"], end_txt, "dim", "right")

    _render_recent_actions(state, screen, geo, ox, cw, lang)


def _settings_role_cols(cw):
    """角色表三列相对 ox 的起始偏移：(tool_x, model_x, effort_x)。"""
    if cw >= 78:
        return 23, 37, 65
    if cw >= 60:
        return 12, 25, 50
    return 8, 18, 42


def _settings_vlines_and_scroll(state):
    sd = state.get("settings_data") or {}
    nav = _settings_nav_rows(sd)
    if not nav:
        return [], 0, 0
    idx = max(0, min(len(nav) - 1, state.get("settings_idx", 0)))
    lang = _resolve_state_lang(state)
    vlines = [("role_header", None, None)]
    sel_vline = 1
    by_alias = {x.get("alias"): x for x in sd.get("items") or []}
    nav_pos = 0
    for role in SETTINGS_ROLES:
        if nav_pos == idx:
            sel_vline = len(vlines)
        vlines.append(("role", role, nav_pos))
        nav_pos += 1
    seen = set()
    for role in SETTINGS_ROLES:
        seen.update((role, f"{role}-model", f"{role}-effort"))
    for grp_key, aliases in SETTINGS_GROUPS:
        grp_items = [by_alias[a] for a in aliases if a in by_alias]
        if not grp_items:
            continue
        vlines.append(("spacer", None, None))
        vlines.append(("group", _tr(grp_key, lang), None))
        for item in grp_items:
            if nav_pos == idx:
                sel_vline = len(vlines)
            vlines.append(("item", item, nav_pos))
            seen.add(item.get("alias"))
            nav_pos += 1
    extras = [it for it in sd.get("items") or [] if it.get("alias") not in seen]
    if extras:
        vlines.append(("spacer", None, None))
        vlines.append(("group", _tr("set.group.ui", lang), None))
        for item in extras:
            if nav_pos == idx:
                sel_vline = len(vlines)
            vlines.append(("item", item, nav_pos))
            nav_pos += 1

    list_top = 2
    list_h = max(1, (state.get("height", 24) - 4) - list_top)
    scroll = 0
    if len(vlines) > list_h:
        if sel_vline >= list_h:
            scroll = min(len(vlines) - list_h, sel_vline - list_h + 2)
        if sel_vline <= 1:
            scroll = 0
    return vlines, scroll, list_h


def _settings_row_map(state):
    """返回 [(screen_y, nav_idx), ...] 供鼠标点选和绘制复用（含小屏滚动偏移）。"""
    vlines, scroll, list_h = _settings_vlines_and_scroll(state)
    list_top = 2
    mapping = []
    for i in range(list_h):
        vi = scroll + i
        if vi >= len(vlines):
            break
        kind, _, nav_idx = vlines[vi]
        if kind in ("role", "item"):
            mapping.append((list_top + i, nav_idx))
    return mapping


def _render_settings(state, screen, h, w, ox, cw, lang):
    sd = state.get("settings_data") or {}
    footer = (state.get("runs_data") or {}).get("footer") or {}
    nav = _settings_nav_rows(sd)
    if not nav:
        return
    idx = max(0, min(len(nav) - 1, state.get("settings_idx", 0)))
    cur_col = max(0, min(len(SETTINGS_ROLE_COLS) - 1, state.get("settings_col", 0)))
    tool_x, model_x, effort_x = _settings_role_cols(cw)
    col_starts = (tool_x, model_x, effort_x)
    col_widths = (
        max(4, model_x - tool_x - 2),
        max(6, effort_x - model_x - 2),
        max(4, cw - effort_x),
    )

    non_role_items = [r["item"] for r in nav if r["kind"] == "item"]
    label_w = max((display_width(_setting_label(x["alias"], lang)) for x in non_role_items), default=8)
    if cw >= 78:
        val_rel_x = 23
        lbl_max_w = max(8, val_rel_x - 4)
    else:
        lbl_max_w = min(label_w, max(8, min(18, cw // 2 - 4)))
        val_rel_x = lbl_max_w + 4
    x_sel = ox
    x_lbl = ox + 2
    x_val = ox + val_rel_x
    val_max_w = max(6, ox + cw - x_val)

    screen.put(1, ox, "─" * cw, "line")
    vlines, scroll, list_h = _settings_vlines_and_scroll(state)
    list_top = 2

    for i in range(list_h):
        vi = scroll + i
        if vi >= len(vlines):
            break
        kind, payload, nav_idx = vlines[vi]
        y = list_top + i
        if kind == "spacer":
            continue
        if kind == "role_header":
            _put_cell(screen, y, ox, max(4, tool_x - 1), _tr("set.group.roles", lang), "bold_dim")
            _put_cell(screen, y, ox + tool_x, col_widths[0], _tr("set.col.tool", lang), "dim")
            _put_cell(screen, y, ox + model_x, col_widths[1], _tr("set.col.model", lang), "dim")
            _put_cell(screen, y, ox + effort_x, col_widths[2], _tr("set.col.effort", lang), "dim")
            continue
        if kind == "group":
            screen.put(y, ox, truncate_width(payload, cw), "bold_dim")
            continue
        if kind == "role":
            role = payload
            is_sel = (nav_idx == idx)
            if is_sel:
                screen.put(y, x_sel, "›", "accent")
            _put_cell(screen, y, x_lbl, max(4, tool_x - 3), _tr(f"set.role.{role}", lang), "accent_bold" if is_sel else "normal")
            over_src = ""
            eff_end = ox + effort_x
            for ci, cname in enumerate(SETTINGS_ROLE_COLS):
                cinfo = _role_cell_info(role, cname, sd, lang)
                if cinfo["source"] in ("project", "env") and not over_src:
                    over_src = cinfo["source"]
                cell_st = "btn_active" if (is_sel and ci == cur_col and cinfo["editable"]) else cinfo["style"]
                _put_cell(screen, y, ox + col_starts[ci], col_widths[ci], cinfo["text"], cell_st)
                if ci == 2:
                    eff_end = ox + col_starts[ci] + display_width(truncate_width(cinfo["text"], col_widths[ci]))
            if over_src:
                tag_txt = _tr(f"set.overridden.{over_src}", lang)
                tag_x = eff_end + 3
                if tag_x + display_width(tag_txt) <= ox + cw:
                    _put_cell(screen, y, tag_x, ox + cw - tag_x, tag_txt, "warn")
            continue

        item = payload
        is_sel = (nav_idx == idx)
        src = item.get("source")
        if is_sel:
            screen.put(y, x_sel, "›", "accent")
        _put_cell(screen, y, x_lbl, lbl_max_w, _setting_label(item["alias"], lang), "accent_bold" if is_sel else "normal")
        val_txt = _format_setting_value(item, footer, lang, settings_data=sd)
        if is_sel:
            val_style = "btn_active"
        elif src in ("project", "env"):
            val_style = "warn"
        elif src == "global":
            val_style = "accent"
        else:
            val_style = "normal"
        _put_cell(screen, y, x_val, val_max_w, val_txt, val_style)
        if src in ("project", "env"):
            shown_vw = min(val_max_w, display_width(val_txt))
            x_tag = x_val + shown_vw + 3
            tag_w = max(0, ox + cw - x_tag)
            tag_txt = _tr(f"set.overridden.{src}", lang)
            if tag_w >= display_width(tag_txt):
                _put_cell(screen, y, x_tag, tag_w, tag_txt, "warn")

    cur_row = nav[idx]
    if cur_row["kind"] == "role":
        cinfo = _role_cell_info(cur_row["role"], SETTINGS_ROLE_COLS[cur_col], sd, lang)
        cur_src = cinfo["source"]
        if cur_src == "project":
            desc_txt = _tr("set.overridden.project_note", lang)
            desc_style = "warn"
        elif cur_src == "env":
            desc_txt = _tr("set.overridden.env_note", lang)
            desc_style = "warn"
        else:
            desc_txt = _tr(f"set.role_desc.{cur_row['role']}", lang)
            desc_style = "dim"
    else:
        cur_item = cur_row["item"]
        cur_src = cur_item.get("source")
        if cur_src == "project":
            desc_txt = _tr("set.overridden.project_note", lang)
            desc_style = "warn"
        elif cur_src == "env":
            desc_txt = _tr("set.overridden.env_note", lang)
            desc_style = "warn"
        else:
            desc_txt = _setting_desc(cur_item, lang)
            desc_style = "dim"
    if h >= 7:
        _put_cell(screen, h - 3, ox, cw, desc_txt, desc_style)


def _render_todo_block(screen, y0, x0, col_w, avail_rows, todo_items, lang):
    if not todo_items or avail_rows <= 0 or col_w < 8:
        return
    done_cnt = sum(1 for it in todo_items if it.get("state") == "done")
    hdr_lbl = _tr("tui.detail.todo_sec", lang)
    _put_cell(screen, y0, x0, display_width(hdr_lbl), hdr_lbl, "bold_dim")
    cnt_x = x0 + display_width(hdr_lbl) + 2
    if cnt_x < x0 + col_w:
        _put_cell(screen, y0, cnt_x, x0 + col_w - cnt_x, f"{done_cnt}/{len(todo_items)}", "dim")
    shown, hidden = _todo_window(todo_items, avail_rows)
    for i, it in enumerate(shown):
        ry = y0 + 1 + i
        st = it.get("state", "todo")
        if st == "done":
            icon, ist, tst = "✓", "done", "dim"
        elif st == "doing":
            icon, ist, tst = "●", "accent", "normal"
        else:
            icon, ist, tst = "○", "dim", "normal"
        screen.put(ry, x0, icon, ist)
        if col_w > 2:
            _put_cell(screen, ry, x0 + 2, col_w - 2, _clean_title(it.get("text", "")), tst)
    if hidden > 0 and (1 + len(shown)) < avail_rows:
        _put_cell(screen, y0 + 1 + len(shown), x0, col_w, _tr("tui.detail.todo_more", lang, n=hidden), "dim")


def _render_detail(state, ov, screen, h, w, ox, cw, lang):
    code = ov.get("code", "")
    batch = ov.get("batch") or code
    r = ov.get("run")
    # 顶行：‹ a99  base-5（优先任务标题后加黄色 ↑）
    screen.put(0, ox, "‹", "accent")
    _put_cell(screen, 0, ox + 2, display_width(code), code, "white")
    bx = ox + 2 + display_width(code) + 2
    clock = time.strftime("%H:%M:%S", time.localtime(state.get("now", time.time())))
    clock_x = ox + cw - display_width(clock)
    if bx < clock_x - 2:
        max_bw = max(4, clock_x - bx - 2)
        if r and r.get("prio") == "high" and max_bw >= 4:
            _put_spans(screen, 0, bx, max_bw, [(truncate_width(batch, max_bw - 2), "normal"), (" ↑", "warn")])
        else:
            _put_cell(screen, 0, bx, max_bw, batch, "normal")
    screen.put(0, clock_x, clock, "dim")
    screen.put(1, ox, "─" * cw, "line")

    if not r:
        _put_cell(screen, 2, ox, cw, ov.get("error") or _tr("tui.detail.not_found", lang, code=code), "dim")
        return

    now = state.get("now", time.time())
    all_rs = (state.get("runs_data") or {}).get("runs") or []
    icon, icon_st = _run_icon(r, all_rs)
    is_live = r.get("st") in ("running", "queued", "new")
    # 摘要行 y=2：图标和状态词上色（在跑/审核蓝、等待黄、没成功红、做完绿）
    x = ox
    screen.put(2, x, icon, icon_st)
    x += 2
    if status.is_reviewing(r, all_rs):
        dur_txt = _tr("tui.detail.running_for", lang, dur=_run_dur_text(r, now, lang))
        parts = [(_tr("st.reviewing", lang), "accent"), (dur_txt, "dim")]
    elif is_live:
        st_parts, st_style = _run_short_state_parts(r, all_rs, now, lang)
        if not st_parts[0]:
            st_parts = (_tr("st.running", lang), "", "")
        live_st = "warn" if st_style == "warn" else "accent"
        dur_txt = _tr("tui.detail.running_for", lang, dur=_run_dur_text(r, now, lang))
        dur_w = display_width(dur_txt)
        avail = ox + cw - x
        if dur_w + 4 < avail:
            st_shown = i18n.fit_doing(st_parts, avail - 4 - dur_w)
            parts = [(st_shown, live_st), (dur_txt, "dim")]
        else:
            parts = [(dur_txt, "dim")]
    else:
        if r.get("stopped"):
            w_txt, w_st = _clean_title(status.stopped_word(r, lang)), "dim"
        elif r.get("ask") == "1":
            w_txt, w_st = _tr("st.ask", lang), "warn"
        elif r.get("st") == "gone":
            w_txt, w_st = _tr("st.gone", lang), "failed"
        elif r.get("st") == "failed" or str(r.get("rc", "0")) not in ("0", "?", ""):
            w_txt, w_st = _tr("st.failed", lang), "failed"
        else:
            w_txt, w_st = _tr("st.done", lang), "done"
        dur_txt = _run_dur_text(r, now, lang)
        tok_txt = _tr("tui.detail.tok_cost" if r.get("cost") else "tui.detail.tok_unit", lang,
                      tok=_fmt_tokens(r.get("tokens"), lang), cost=r.get("cost"))
        end_t = _num(r.get("end")) or _num(r.get("last"))
        end_txt = _tr("common.ended_at", lang, when=i18n.rel_time_full(end_t, now, lang)) if end_t else ""
        parts = [(w_txt, w_st), (dur_txt, "normal"), (tok_txt, "normal")]
        if end_txt:
            parts.append((end_txt, "dim"))

    for pi, (ptxt, pstyle) in enumerate(parts):
        pw = display_width(ptxt)
        if x >= ox + cw:
            break
        rem = ox + cw - x
        _put_cell(screen, 2, x, rem, ptxt, pstyle)
        x += min(pw, rem) + (4 if pi < len(parts) - 1 else 0)

    wide = _detail_is_wide(cw)
    left_w = 54 if wide else cw
    right_x = ox + 56
    right_w = max(0, cw - 56)

    # 属性行 y=3 起
    ay = 3
    if wide:
        left_attrs, right_attrs = _detail_attr_pairs(ov, lang)
        n_rows = max(len(left_attrs), len(right_attrs))
        l_lbl_w = max((display_width(k) for k, _ in left_attrs), default=4)
        r_lbl_w = max((display_width(k) for k, _ in right_attrs), default=4)
        for ri in range(n_rows):
            if ri < len(left_attrs):
                kl, vl = left_attrs[ri]
                _put_cell(screen, ay, ox, l_lbl_w, kl, "dim")
                vx = ox + l_lbl_w + 2
                _put_cell(screen, ay, vx, max(1, left_w - l_lbl_w - 2), vl, "normal")
            if ri < len(right_attrs) and right_w > r_lbl_w + 3:
                kr, vr = right_attrs[ri]
                _put_cell(screen, ay, right_x, r_lbl_w, kr, "dim")
                rvx = right_x + r_lbl_w + 2
                _put_cell(screen, ay, rvx, max(1, ox + cw - rvx), vr, "normal")
            ay += 1
    else:
        attr_lines = _detail_attr_lines(ov, cw, lang)
        for line_attrs in attr_lines:
            ax = ox
            for ai, (albl, aval) in enumerate(line_attrs):
                lw = display_width(albl)
                vw = display_width(aval)
                if ax + lw >= ox + cw:
                    break
                screen.put(ay, ax, albl, "dim")
                max_vw = ox + cw - (ax + lw)
                shown_w = min(vw, max_vw)
                _put_cell(screen, ay, ax + lw, shown_w, aval, "normal")
                ax += lw + shown_w + (4 if ai < len(line_attrs) - 1 else 0)
            ay += 1

    # 分身所属行（仅分身详情有）
    if ov.get("parent_label"):
        _put_cell(screen, ay, ox, cw, ov["parent_label"], "dim")

    # 清单区（宽屏限制在左栏 left_w 内，右栏放待办）
    dgeo = _detail_geometry(state, ov)
    items = ov.get("items") or []
    top = dgeo["top"]
    vh = dgeo["list_h"]
    scroll = ov.get("scroll", 0)
    sel_idx = _detail_selected_index(ov)
    list_area_w = left_w if (wide and dgeo["todo_h"] > 0) else cw

    lbl_w = 10
    for it in items:
        if it.get("kind") == "item":
            lbl_w = max(lbl_w, display_width(it.get("label", "")))
    lbl_w = min(18 if list_area_w >= 60 else 14, lbl_w)
    x_sel = ox
    x_lbl = ox + 2
    x_sum = x_lbl + lbl_w + 4

    fork_rows = [it["run"] for it in items if it.get("kind") == "fork"]
    f_code_w = max((display_width(k.get("code", "")) for k in fork_rows), default=4)
    f_dur_w = min(20, max((display_width(_run_dur_text(k, now, lang)) for k in fork_rows), default=4))
    f_tok_w = min(10, max((display_width(_run_tok_text(k, lang)) for k in fork_rows), default=4))
    f_end_w = min(12, max((display_width(_run_end_text(k, now, lang) or "—") for k in fork_rows), default=5))
    # 名字列按还在跑的分身里最长的名字给，省下的宽度留给「正在做什么」
    f_name_w = max((display_width(_clean_title(k.get("name") or k.get("batch") or "?"))
                    for k in fork_rows if k.get("st") in ("running", "queued", "new")), default=8)

    for i in range(vh):
        idx = scroll + i
        y = top + i
        if idx >= len(items):
            break
        it = items[idx]
        if it["kind"] == "spacer":
            continue
        if it["kind"] == "section":
            screen.put(y, ox, truncate_width(it["title"], list_area_w), "bold_dim")
            continue
        is_sel = (idx == sel_idx)
        if is_sel:
            screen.put(y, x_sel, "›", "accent")
        if it["kind"] == "item":
            lstyle = "accent_bold" if is_sel else (it.get("style") or "normal")
            _put_cell(screen, y, x_lbl, min(lbl_w, max(1, list_area_w - 2)), it["label"], lstyle)
            rem = ox + list_area_w - x_sum
            if rem > 4 and it.get("summary"):
                _put_cell(screen, y, x_sum, rem, it["summary"], "dim")
        elif it["kind"] == "fork":
            k = it["run"]
            fi, f_st = _run_icon(k, all_rs)
            screen.put(y, x_lbl, fi, f_st)
            fx_code = x_lbl + 2
            _put_cell(screen, y, fx_code, f_code_w, k.get("code", ""), "dim" if not is_sel else "accent")
            right_edge = ox + list_area_w
            show_fend = list_area_w >= 72 and k.get("st") not in ("running", "queued", "new")
            show_ftok = list_area_w >= 60 and k.get("st") not in ("running", "queued", "new")
            if show_fend:
                fe_x = right_edge - f_end_w
                _put_cell(screen, y, fe_x, f_end_w, _run_end_text(k, now, lang), "dim", "right")
                right_edge = fe_x - 2
            if show_ftok:
                ft_x = right_edge - f_tok_w
                ft_txt = _run_tok_text(k, lang)
                _put_cell(screen, y, ft_x, f_tok_w, ft_txt, "dim" if ft_txt == "—" else "normal", "right")
                right_edge = ft_x - 2
            fd_x = right_edge - f_dur_w
            fd_txt = _run_dur_text(k, now, lang)
            _put_cell(screen, y, fd_x, f_dur_w, fd_txt, "dim" if fd_txt == "—" else "normal", "right")
            fx_name = fx_code + f_code_w + 2
            rem_f = max(4, fd_x - 2 - fx_name)
            fname = _clean_title(k.get("name") or k.get("batch") or "?")
            if k.get("st") in ("running", "queued", "new"):
                nw = min(18, max(4, f_name_w), max(8, rem_f // 2))
                _put_cell(screen, y, fx_name, nw, fname, "accent_bold" if is_sel else "normal")
                b_spans, sfx_span, tl_span, _ = _run_short_state_spans(
                    k, all_rs, now, lang, recent_steps=_get_recent_steps(state, k.get("code", "")))
                sx = fx_name + nw + 2
                sw = fd_x - 2 - sx
                if sw > 4 and b_spans:
                    _put_spans(screen, y, sx, sw, _fit_doing_spans(b_spans, sfx_span, tl_span, sw))
            else:
                _put_cell(screen, y, fx_name, rem_f, fname, "accent_bold" if is_sel else "normal")

    # 待办区（无待办不显示）
    todo_items = _detail_todo_items(ov)
    if todo_items and dgeo["todo_y"] is not None and dgeo["todo_h"] > 0:
        if wide:
            _render_todo_block(screen, dgeo["todo_y"], right_x, right_w, dgeo["todo_h"], todo_items, lang)
        else:
            _render_todo_block(screen, dgeo["todo_y"], ox, cw, dgeo["todo_h"], todo_items, lang)

    # 下方空余位置放「最近动作」（不能选中，填满剩余高度，至少放得下标题加 3 行才显示）
    if dgeo["bot_sep_y"] is not None and dgeo["panel_steps_h"] > 0:
        screen.put(dgeo["bot_sep_y"], ox, "─" * cw, "line")
        t_full = i18n.t("tui.recent_actions.title", lang, code=code)
        _put_cell(screen, dgeo["panel_title_y"], ox, cw, t_full, "dim")
        meta = ov.get("meta") or {}
        if meta.get("steps") is not None:
            raw_steps = list(meta["steps"])
        else:
            raw_steps = _get_recent_steps(state, code)
        infos = [i18n.parse_step_row(s, now=now, lang=lang) for s in raw_steps]
        if is_live and raw_steps and "e" in raw_steps[-1]:
            infos.append(i18n.thinking_step_row(raw_steps[-1].get("e"), now=now, lang=lang))
        shown = infos[-dgeo["panel_steps_h"]:]
        if not shown:
            _put_cell(screen, dgeo["panel_steps_y"], ox, cw, i18n.t("tui.recent_actions.empty", lang), "dim")
        else:
            widths = step_table_widths(shown, cw, lang)
            for si, sinfo in enumerate(shown):
                render_step_row(screen, dgeo["panel_steps_y"] + si, ox, cw, sinfo, widths)


def _render_doc_view(state, ov, screen, h, w, ox, cw, lang):
    otype = ov["type"]
    now = state.get("now", time.time())
    if otype == "log" and ov.get("steps") is not None:
        title = _tr("tui.log.title", lang, code=ov["code"])
        infos, extra = _log_view_data(ov, now, lang)
        summary_txt = i18n.step_summary_text(ov.get("steps") or [], lang)
        state_key = "tui.log.ended" if ov.get("done") else ("tui.log.paused" if ov.get("paused") else "tui.log.follow")
        state_txt = _tr(state_key, lang)
        state_style = "warn" if (ov.get("paused") and not ov.get("done")) else "dim"
        full_tag = f"{summary_txt} · {state_txt}"
        screen.put(0, ox, "‹", "accent")
        max_title_w = max(6, cw - display_width(full_tag) - 4)
        if max_title_w >= display_width(title):
            right_spans = [(f"{summary_txt} · ", "dim"), (state_txt, state_style)]
            right_w = display_width(full_tag)
        else:
            # 80 列等窄屏放不下时先省掉前半，只留状态
            right_spans = [(state_txt, state_style)]
            right_w = display_width(state_txt)
        code = ov["code"]
        if title.startswith(code + " "):
            _put_spans(screen, 0, ox + 2, max(6, cw - right_w - 4), [(code, "white"), (title[len(code):], "normal")])
        else:
            _put_cell(screen, 0, ox + 2, max(6, cw - right_w - 4), title, "normal")
        _put_spans(screen, 0, ox + cw - right_w, right_w, right_spans, "right")
        screen.put(1, ox, "─" * cw, "line")

        rows_model = [("step", x) for x in (infos or [])]
        if extra:
            if rows_model:
                rows_model.append(("spacer", ""))
            rows_model.append(("header", _tr("tui.log.extra_title", lang)))
            for ex in extra:
                rows_model.append(("extra", ex))
        if not rows_model:
            rows_model = [("empty", _tr("tui.log.empty", lang))]

        bh = _text_view_height(h)
        total = len(rows_model)
        scroll = max(0, min(max(0, total - bh), ov.get("scroll", 0)))
        widths = step_table_widths(infos, cw, lang) if infos else None
        sel_i = _log_sel_index(ov) if ov.get("steps") else -1
        for i in range(bh):
            li = scroll + i
            if li >= total:
                break
            rkind, payload = rows_model[li]
            y = 2 + i
            if rkind == "step":
                if li == sel_i and ox >= 2:
                    screen.put(y, ox - 2, "›", "accent")
                render_step_row(screen, y, ox, cw, payload, widths)
            elif rkind == "header":
                _put_cell(screen, y, ox, cw, payload, "bold_dim")
            elif rkind == "extra":
                _put_cell(screen, y, ox, cw, payload, "dim")
            elif rkind == "empty":
                _put_cell(screen, y, ox, cw, payload, "dim")
        return scroll, total, bh

    if otype == "help":
        title = _tr("tui.help.title", lang)
        lines = _help_lines(lang, cw)
        tag = ""
    elif otype == "log":
        title = _tr("tui.log.title", lang, code=ov["code"])
        lines = _doc_lines_for_render(ov, cw)
        if not lines:
            lines = [(_tr("tui.log.empty", lang), "dim")]
        tag_key = "tui.log.ended" if ov.get("done") else ("tui.log.paused" if ov.get("paused") else "tui.log.follow")
        tag = _tr(tag_key, lang)
    else:
        title = ov.get("title") or ov.get("code", "")
        lines = _doc_lines_for_render(ov, cw)
        if not lines:
            lines = [(_tr("tui.detail.empty_doc", lang), "dim")]
        tag = ""

    screen.put(0, ox, "‹", "accent")
    ov_code = ov.get("code") or ""
    if ov_code and title.startswith(ov_code + " "):
        _put_spans(screen, 0, ox + 2, max(6, cw - display_width(tag) - 6), [(ov_code, "white"), (title[len(ov_code):], "normal")])
    else:
        _put_cell(screen, 0, ox + 2, max(6, cw - display_width(tag) - 6), title, "normal")
    if tag:
        tw = display_width(tag)
        _put_cell(screen, 0, ox + cw - tw, tw, tag, "warn" if ov.get("paused") else "dim", "right")
    screen.put(1, ox, "─" * cw, "line")

    bh = _text_view_height(h)
    scroll = max(0, min(max(0, len(lines) - bh), ov.get("scroll", 0)))
    for i in range(bh):
        li = scroll + i
        if li >= len(lines):
            break
        item = lines[li]
        if isinstance(item, list):
            if item:
                _put_spans(screen, 2 + i, ox, cw, item)
        else:
            txt, st = item
            if txt:
                screen.put(2 + i, ox, truncate_width(txt, cw), st)
    return scroll, len(lines), bh


def _render_setting_select(state, ov, screen, h, w, ox, cw, lang):
    title = _tr("set.select_title", lang, label=_setting_label(ov["alias"], lang))
    screen.put(0, ox, "‹", "accent")
    _put_cell(screen, 0, ox + 2, max(6, cw - 4), title, "normal")
    screen.put(1, ox, "─" * cw, "line")

    entries = ov.get("entries") or []
    idx = max(0, min(len(entries) - 1, ov.get("idx", 0))) if entries else 0
    y0 = 2
    err_lines = 0
    if ov.get("error"):
        _put_cell(screen, y0, ox, cw, ov["error"], "failed")
        y0 += 2
        err_lines = 2
    elif ov.get("warning"):
        _put_cell(screen, y0, ox, cw, ov["warning"], "warn")
        y0 += 2
        err_lines = 2
    vh = max(1, (h - 2) - y0)
    start = 0
    if len(entries) > vh:
        start = max(0, min(idx - vh // 2, len(entries) - vh))
    lbl_w = max(8, *(display_width(e["label"]) for e in entries)) if entries else 8
    lbl_w = min(32, lbl_w)
    x_sel = ox
    x_lbl = ox + 2
    x_hint = x_lbl + lbl_w + 4

    for i in range(vh):
        ei = start + i
        if ei >= len(entries):
            break
        e = entries[ei]
        y = y0 + i
        is_sel = (ei == idx)
        is_cur = (e["kind"] == "value" and e["value"] == str(ov.get("cur_value", "")))
        if is_sel:
            screen.put(y, x_sel, "›", "accent_bold")
        lbl_style = "accent_bold" if is_sel else ("accent" if is_cur else "normal")
        _put_cell(screen, y, x_lbl, lbl_w, e["label"], lbl_style)
        hint_parts = []
        if is_cur:
            hint_parts.append(_tr("tui.set.opt_current", lang))
        if e.get("hint"):
            hint_parts.append(e["hint"])
        rem = ox + cw - x_hint
        if hint_parts and rem > 4:
            _put_cell(screen, y, x_hint, rem, " · ".join(hint_parts), "dim")
    return start, len(entries), max(1, vh - (0 if err_lines else 0))


def _render_setting_input(state, ov, screen, h, w, ox, cw, lang):
    title = _tr("set.input_title", lang, label=_setting_label(ov["alias"], lang))
    screen.put(0, ox, "‹", "accent")
    _put_cell(screen, 0, ox + 2, max(6, cw - 4), title, "normal")
    screen.put(1, ox, "─" * cw, "line")
    y = 2
    item = {"alias": ov["alias"]}
    _put_cell(screen, y, ox + 2, max(6, cw - 4), _setting_desc(item, lang), "dim")
    if ov.get("warning"):
        _put_cell(screen, y + 2, ox + 2, max(6, cw - 4), ov["warning"], "warn")
    if ov.get("error"):
        _put_cell(screen, y + 3, ox + 2, max(6, cw - 4), ov["error"], "failed")

    prompt = _tr("set.input_prompt", lang)
    _render_input_line(screen, h - 1, ox, cw, prompt, ov["input"], _fit_hint(_tr("tui.hints.input_val", lang), cw // 2), "normal")


def _render_confirm_inline(screen, h, ox, cw, message, cancel_label, confirm_label, btn_idx, danger=True):
    """原地确认区域（无弹框边框，先清空所在行防止与背景重影，默认停在取消）。"""
    max_y = max(2, h - 4)
    lines = wrap_text(message, max(12, cw - 4))
    btn_y = max_y
    msg_y0 = max(2, btn_y - 1 - len(lines))
    # 清空确认区背景，避免小屏下与底层列表/详情文字重影（保留 row 1 分隔线）
    for cy in range(max(2, msg_y0 - 1), h - 1):
        screen.put(cy, ox, " " * cw, "normal")
    for i, line in enumerate(lines):
        screen.put(msg_y0 + i, ox + 2, line, "normal")
    # 按钮：←→ 选择
    c_style = "btn_active" if btn_idx == 0 else "dim"
    d_style = ("btn_danger" if danger else "btn_active") if btn_idx == 1 else "dim"
    x = ox + 2
    screen.put(btn_y, x, "› " if btn_idx == 0 else "  ", "accent_bold" if btn_idx == 0 else "normal")
    screen.put(btn_y, x + 2, cancel_label, c_style)
    x2 = x + 2 + display_width(cancel_label) + 4
    screen.put(btn_y, x2, "› " if btn_idx == 1 else "  ", "failed_bold" if (btn_idx == 1 and danger) else ("accent_bold" if btn_idx == 1 else "normal"))
    screen.put(btn_y, x2 + 2, confirm_label, d_style)


def _render_input_line(screen, y, ox, cw, prefix, raw_input, right_hint, style):
    pw = display_width(prefix)
    iw = display_width(raw_input)
    hw = display_width(right_hint)
    screen.put(y, ox, prefix, "accent")
    if right_hint and pw + iw + 3 + hw <= cw:
        screen.put(y, ox + pw, raw_input, style)
        screen.put(y, ox + cw - hw, right_hint, "dim")
        screen.set_cursor(y, min(ox + cw - 1, ox + pw + iw), True)
        return
    rem = max(1, cw - pw)
    shown = raw_input
    while display_width(shown) > rem and shown:
        shown = shown[1:]
    screen.put(y, ox + pw, shown, style)
    screen.set_cursor(y, min(ox + cw - 1, ox + pw + display_width(shown)), True)


def _render_bottom_hint(state, screen, h, ox, cw, lang, page_cur=1, page_total=1):
    ov = state.get("overlay")
    y = h - 1
    # 所有页面底栏上方一行画分隔线；有临时消息时这一行先显示消息
    if h >= 5:
        if state.get("message"):
            _put_cell(screen, h - 2, ox, cw, state["message"], state.get("message_style", "normal"))
        else:
            screen.put(h - 2, ox, "─" * cw, "line")

    if ov and ov["type"] == "tell":
        prompt = _tr("tui.tell.prompt", lang, code=ov["code"])
        hint = _fit_hint(_tr("tui.hints.input", lang), max(0, cw // 2))
        _render_input_line(screen, y, ox, cw, prompt, ov["input"], hint, "failed" if ov.get("error") else "normal")
        return
    if ov and ov["type"] == "filter_input":
        prompt = _tr("tui.filter.prompt", lang)
        hint = _fit_hint(_tr("tui.hints.filter", lang), max(0, cw // 2))
        _render_input_line(screen, y, ox, cw, prompt, ov["input"], hint, "normal")
        return
    if ov and ov["type"] == "setting_input":
        return

    screen.set_cursor(0, 0, False)

    if ov and ov["type"] == "detail":
        hint_key = "tui.hints.detail_list"
    elif ov and ov["type"] == "log":
        hint_key = "tui.hints.log"
    elif ov and ov["type"] in ("step", "procs"):
        hint_key = "tui.hints." + ov["type"]
    elif ov and ov["type"] in ("doc", "help"):
        hint_key = "tui.hints.help"
    elif ov and ov["type"] == "setting_select":
        hint_key = "tui.hints.menu"
    elif ov and ov["type"] in ("stop_confirm", "setting_reset_confirm"):
        hint_key = "tui.hints.confirm"
    elif state["tab"] == "runs":
        hint_key = "tui.hints.runs_paged" if page_total > 1 else "tui.hints.runs"
    elif state["tab"] in ("stats", "about"):
        hint_key = "tui.hints." + state["tab"]
    else:
        hint_key = "tui.hints.settings"

    page_txt = _tr("tui.page", lang, cur=page_cur, total=page_total) if page_total > 1 else ""
    pw = display_width(page_txt)
    if page_txt and pw + 12 <= cw:
        _put_cell(screen, y, ox + cw - pw, pw, page_txt, "dim", "right")
        hint_max = cw - pw - 2
    else:
        hint_max = cw
    raw_hint = _tr(hint_key, lang)
    if page_total <= 1:
        raw_hint = re.sub(r"←→\s*(?:翻页|Page)\s*", "", raw_hint)
    hint = _fit_hint(raw_hint, hint_max)
    spans = []
    for tok in re.split(r"(\s{2,})", hint):
        if not tok:
            continue
        if tok.isspace():
            spans.append((tok, "dim"))
        elif " " in tok:
            k_part, d_part = tok.split(" ", 1)
            spans.append((k_part, "normal"))
            spans.append((" " + d_part, "dim"))
        else:
            spans.append((tok, "dim"))
    _put_spans(screen, y, ox, hint_max, spans)


def render(state, screen):
    """把状态画到抽象屏幕（CursesScreen 或 StyledGrid/TextGrid）。"""
    h, w = screen.size()
    screen.clear()
    st = state if (state["width"] == w and state["height"] == h) else dict(state, width=w, height=h)
    lang = st.get("lang") or _resolve_state_lang(st)

    if w < MIN_WIDTH or h < MIN_HEIGHT:
        screen.set_cursor(0, 0, False)
        msg = truncate_width(_tr("tui.too_small", lang), max(1, w))
        mx = max(0, (w - display_width(msg)) // 2)
        my = max(0, h // 2)
        screen.put(my, mx, msg, "dim")
        screen.refresh()
        return

    ox, cw = _content_frame(w)
    ov = st.get("overlay")
    page_cur, page_total = 1, 1

    if ov and ov["type"] == "detail":
        _render_detail(st, ov, screen, h, w, ox, cw, lang)
        vh = _detail_list_height(st, ov)
        page_cur, page_total = _page_info(ov.get("scroll", 0), len(ov.get("items") or []), vh)
    elif ov and ov["type"] in ("doc", "log", "help"):
        sc, tot, bh = _render_doc_view(st, ov, screen, h, w, ox, cw, lang)
        page_cur, page_total = _page_info(sc, tot, bh)
    elif ov and ov["type"] in ("step", "procs"):
        draw = tui_step.render_step if ov["type"] == "step" else tui_step.render_procs
        sc, tot, bh = draw(st, ov, screen, h, ox, cw, lang)
        page_cur, page_total = _page_info(sc, tot, bh)
    elif ov and ov["type"] == "setting_select":
        sc, tot, bh = _render_setting_select(st, ov, screen, h, w, ox, cw, lang)
        page_cur, page_total = _page_info(sc, tot, bh)
    elif ov and ov["type"] == "setting_input":
        _render_setting_input(st, ov, screen, h, w, ox, cw, lang)
    elif ov and ov["type"] == "stop_confirm":
        # 底层画原页面头部和主要内容，底部原地确认
        if st.get("detail_stack") and st["detail_stack"][-1].get("type") == "detail":
            parent = st["detail_stack"][-1]
            _render_detail(st, parent, screen, h - 4 if h > 14 else h, w, ox, cw, lang)
        else:
            _render_top_tabs(st, screen, ox, cw, lang)
            _render_runs(st, screen, h - 4 if h > 14 else h, w, ox, cw, lang)
        forks = ov.get("workers") or []
        if forks:
            msg = _tr("tui.stop.confirm_forks", lang, code=ov["code"], title=ov.get("title", ov["code"]), n=len(forks))
        else:
            msg = _tr("tui.stop.confirm_no_fork", lang, code=ov["code"], title=ov.get("title", ov["code"]))
        _render_confirm_inline(screen, h, ox, cw, msg, _tr("tui.stop.btn_cancel", lang), _tr("tui.stop.btn_stop", lang), ov.get("btn_idx", 0), danger=True)
    elif ov and ov["type"] == "setting_reset_confirm":
        _render_top_tabs(st, screen, ox, cw, lang)
        _render_settings(st, screen, h - 4 if h > 14 else h, w, ox, cw, lang)
        lbl = _setting_label(ov["alias"], lang)
        dflt_lbl = _format_setting_value({"alias": ov["alias"], "value": ov["default"]}, (st.get("runs_data") or {}).get("footer"), lang)
        msg = _tr("set.reset_confirm", lang, label=lbl, val=dflt_lbl)
        _render_confirm_inline(screen, h, ox, cw, msg, _tr("common.cancel", lang), _tr("common.confirm", lang), ov.get("btn_idx", 0), danger=False)
    else:
        _render_top_tabs(st, screen, ox, cw, lang)
        if st["tab"] == "runs":
            _render_runs(st, screen, h, w, ox, cw, lang)
            _, vh = _runs_list_area(h, w, len(st.get("rows") or []), has_sel=bool(_selected_row(st)))
            page_cur, page_total = _page_info(st.get("scroll", 0), len(st.get("rows") or []), vh)
        elif st["tab"] == "about":
            tui_about.render(st, screen, h, w, ox, cw, lang)
        elif st["tab"] == "stats":
            tui_stats.render(st, screen, h, w, ox, cw, lang)
        else:
            _render_settings(st, screen, h, w, ox, cw, lang)

    _render_bottom_hint(st, screen, h, ox, cw, lang, page_cur=page_cur, page_total=page_total)
    screen.refresh()


def _read_text_file(path, max_bytes=262144):
    if not path or not os.path.isfile(path):
        return ""
    try:
        with open(path, "rb") as f:
            data = f.read(max_bytes)
        return data.decode("utf-8", "replace")
    except OSError:
        return ""


def _first_preview_line(text):
    for raw in str(text or "").splitlines():
        s = raw.strip()
        if not s or s.startswith("#") or s.startswith("```") or s.startswith("|---"):
            continue
        cleaned = _clean_md_inline(s.lstrip("-*|> ").strip()).strip()
        if cleaned:
            return cleaned
    return ""


def _collect_detail_meta(r, lang):
    if not r:
        return {}
    code = r.get("code", "")
    state_dir = r.get("state", "")
    batch = r.get("batch", "")
    is_codex = r.get("kind") == "codex"
    is_ask = r.get("kind") == "ask"
    if is_ask:
        doc_path = r.get("ask_file") or (os.path.join(state_dir, "ask", code + ".md") if (state_dir and code) else "")
        q_path = r.get("question_file") or (os.path.join(state_dir, "ask", code + ".q.md") if (state_dir and code) else "")
        doc_text = _read_text_file(doc_path) if doc_path else ""
        if not doc_text and q_path and os.path.isfile(q_path):
            q_only = _read_text_file(q_path).strip()
            if q_only:
                doc_text = f"# 问题\n{q_only}\n\n# 答案\n（还在查）\n"
    else:
        doc_path = os.path.join(state_dir, batch + (".plan.md" if is_codex else ".out.md")) if (state_dir and batch) else ""
        doc_text = _read_text_file(doc_path) if doc_path else ""
    preview_src = doc_text
    if is_ask and "\n# 答案" in doc_text:
        preview_src = doc_text.split("\n# 答案", 1)[1]
    brief_path = os.path.join(state_dir, batch + ".md") if (state_dir and batch) else ""
    brief_file = brief_path if os.path.isfile(brief_path) else ""
    brief_title = boss_info.resolve_title(r)
    ask_path = os.path.join(state_dir, batch + ".ask.md") if (state_dir and batch) else ""
    inbox_path = os.path.join(state_dir, batch + ".inbox.md") if (state_dir and batch) else ""
    review_path = str(r.get("review_file") or "")
    review_text = _read_text_file(review_path) if review_path else ""
    todo = status.read_todo(code, home=status.HOME) if code else None
    steps = activity.steps(code) if code else []
    lp = activity.log_path(r) if r else ""
    has_log = bool(steps or (lp and os.path.isfile(lp)))
    latest_step = ""
    if steps:
        last_s = steps[-1]
        is_act = ("e" not in last_s) and ("s" not in last_s)
        latest_step = i18n.humanize_step(last_s.get("d", "?"), lang, active=is_act)
    return {
        "doc_path": doc_path if os.path.isfile(doc_path) else "",
        "doc_text": doc_text,
        "doc_preview": _first_preview_line(preview_src),
        "brief_path": brief_file,
        "brief_title": brief_title,
        "ask_path": ask_path if os.path.isfile(ask_path) else "",
        "inbox_path": inbox_path if inbox_path and tell.notes(state_dir, batch, code, status.RUNS)[1] else "",
        "review_path": review_path if (review_path and os.path.isfile(review_path)) else "",
        "review_text": review_text,
        "review_verdict": r.get("review_verdict", ""),
        "todo": todo,
        "has_log": has_log,
        "log_path": lp if (lp and os.path.isfile(lp)) else "",
        "latest_step": latest_step,
        "steps": steps,
        "step_summary": i18n.step_summary_text(steps, lang) if steps else "",
    }


def _load_all_data():
    runs_data = status.list_groups(who=status.TERMINAL_WHO, cleanup=False)
    m = metrics.compute_metrics(runs_data.get("runs") or [], now=runs_data.get("now"), runs_dir=status.RUNS, minutes=60, include_recent_steps=True)
    runs_data["metrics"] = m
    runs_data["recent_steps"] = m["recent_steps"]
    settings_data = settings.resolve_all(require_repo=False)
    settings_data["boss_last"] = status.read_boss_last(status.HOME)
    return runs_data, settings_data


def _compute_stats(state):
    return stats.compute((state.get("runs_data") or {}).get("runs") or [], runs_dir=status.RUNS)


def _run_job(act, state):
    """要花点时间的活：算统计、查进程和端口。返回一个事件。"""
    if act["type"] == "load_stats":
        return {"type": "stats_data", "stats": _compute_stats(state)}
    if act["type"] == "load_about":
        return {"type": "about_data", "about": about.info()}
    prev = (state.get("overlay") or {}).get("procs")
    return {"type": "procs_data", "code": act["code"], "procs": procs.snapshot(session.load(activity.rec_path(act["code"])), prev)}


def _read_step(code, i):
    """一步的摘要、完整内容，以及它前后有哪些步骤。"""
    all_steps = activity.steps(code)
    keys = [str(st.get("i")) for st in all_steps]
    if str(i) not in keys:
        return None
    pos = keys.index(str(i))
    return {
        "code": code, "step": all_steps[pos], "keys": keys, "pos": pos,
        "detail": stepstore.load(status.RUNS, code, i),
        "root": session.load(activity.rec_path(code)).get("root", ""),
    }


def _read_detail_payload(code, lang):
    res = status.lookup(code, who=status.TERMINAL_WHO, cleanup=False, lang=lang)
    if not res["ok"]:
        return {"code": code, "run": None, "runs": [], "sessions": {}, "meta": {"error": res["error"]}}
    if res["type"] != "run":
        return {"code": code, "run": None, "runs": [], "sessions": {}, "meta": {"error": _tr("tui.detail.not_found", lang, code=code)}}
    meta = _collect_detail_meta(res["run"], lang)
    return {
        "code": code,
        "run": res["run"],
        "runs": res["runs"],
        "sessions": res["sessions"],
        "meta": meta,
    }


def _read_log_initial(code, lang):
    snap = watch.read_log_snapshot(code, step_limit=None, tail_lines=120, lang=lang)
    if not snap["ok"]:
        return {"code": code, "steps": [], "extra_lines": [snap["error"]], "lines": [], "log_path": "", "log_pos": 0, "seen_steps": {}, "done": True, "replace": True}
    all_steps = list(snap["steps"] or [])
    extra = watch.filter_extra_log_lines(snap["log_lines"])
    seen = {str(s.get("i")): ("e" in s) for s in all_steps}
    return {
        "code": code,
        "steps": all_steps,
        "extra_lines": extra,
        "lines": [],
        "log_path": snap["log_path"],
        "log_pos": snap["log_pos"],
        "seen_steps": seen,
        "done": snap["done"],
        "replace": True,
    }


def _poll_log_delta(ov, lang):
    code = ov["code"]
    log_path = ov.get("log_path", "")
    all_steps = activity.steps(code)
    seen = {str(s.get("i")): ("e" in s) for s in all_steps}
    cur = session.load(activity.rec_path(code))
    done = ("end" in cur) or not session.alive(cur.get("pid", ""))
    pos = ov.get("log_pos", 0)
    new_extra = []
    if log_path:
        try:
            with open(log_path, "rb") as f:
                f.seek(pos)
                data = f.read()
            if not done:
                data = data[: data.rfind(b"\n") + 1]
            if data:
                new_extra = watch.filter_extra_log_lines(data.decode("utf-8", "replace").splitlines())
                pos += len(data)
        except OSError:
            pass
    return {
        "code": code,
        "steps": all_steps,
        "extra_lines": new_extra,
        "lines": [],
        "log_path": log_path,
        "log_pos": pos,
        "seen_steps": seen,
        "done": done,
        "replace": False,
    }


def _probe_options_for_item(item, lang="en"):
    spec = settings.resolve_spec(item["key"])
    if not spec:
        return [], ""
    chk = spec["check"]
    if chk == "lang":
        return list(settings.LANG_VALUES), ""
    if chk == "workers":
        return ["auto", *(str(i) for i in range(settings.WORKERS_RANGE[0], settings.WORKERS_RANGE[1] + 1))], ""
    if chk == "mode":
        return list(settings.MODE_VALUES), ""
    if chk == "worker_mode":
        return list(settings.WORKER_MODES), ""
    if chk == "tier_model":
        opts, reason = settings.probe_agy_models()
        return ["auto", *(opts or [])], ("" if opts else _tr("set.probe_fallback", lang, reason=reason))
    if chk == "cap":
        return ["auto", *(str(i) for i in range(settings.HEAVY_RANGE[0], settings.HEAVY_RANGE[1] + 1))], ""
    if chk == "boss":
        return list(settings.BOSS_VALUES), ""
    if chk == "planner":
        return list(settings.PLANNER_VALUES), ""
    if chk == "reviewer":
        return list(settings.REVIEWER_VALUES), ""
    if chk == "worker":
        return list(settings.WORKER_VALUES), ""
    if chk == "fix_rounds":
        return [str(i) for i in range(settings.FIX_ROUNDS_RANGE[0], settings.FIX_ROUNDS_RANGE[1] + 1)], ""
    if chk == "boss_context":
        return ["0", "100000", "150000", "200000", "300000"], ""
    if chk == "role_model":
        tool = (item.get("tool") or "").strip().lower()
        opts, reason = settings.probe_models_for_tool(tool)
        warn = "" if opts else _tr("set.probe_fallback", lang, reason=reason)
        return ["auto", *(opts or [])], warn
    if chk == "role_effort":
        tool = (item.get("tool") or "").strip().lower()
        opts, reason = settings.probe_efforts_for_tool(tool)
        warn = "" if opts else _tr("set.probe_fallback", lang, reason=reason)
        return ["auto", *(opts or [])], warn
    if chk == "ask_effort":
        opts, reason = settings.probe_agy_efforts()
        warn = "" if opts else _tr("set.probe_fallback", lang, reason=reason)
        return ["auto", *(opts or [])], warn
    if chk == "claude_effort":
        return ["auto", *settings.CLAUDE_EFFORT_VALUES], ""
    if chk == "agy_model":
        opts, reason = settings.probe_agy_models()
        return (opts or []), ("" if opts else _tr("set.probe_fallback", lang, reason=reason))
    if chk == "agy_effort":
        opts, reason = settings.probe_agy_efforts()
        return (opts or []), ("" if opts else _tr("set.probe_fallback", lang, reason=reason))
    if chk == "codex_effort":
        opts, reason = settings.probe_codex_efforts()
        return (opts or []), ("" if opts else _tr("set.probe_fallback", lang, reason=reason))
    return [], ""


def execute_actions(state, actions, async_refresh=None):
    """执行 handle_event 返回的副作用动作；给定 async_refresh 时 refresh 走后台线程。"""
    lang = state.get("lang") or _resolve_state_lang(state)
    for act in actions:
        atype = act["type"]
        if atype == "refresh":
            if async_refresh is not None:
                async_refresh()
            else:
                rd, sd = _load_all_data()
                state, more = handle_event(state, {"type": "data", "runs_data": rd, "settings_data": sd, "now": time.time()})
                if more:
                    state = execute_actions(state, more, async_refresh=async_refresh)
        elif atype in ("load_stats", "load_procs", "load_about"):
            if async_refresh is not None:
                state["jobs"] = [*(state.get("jobs") or []), act]  # 慢活交给主循环的后台线程
            else:
                state, _ = handle_event(state, _run_job(act, state))
        elif atype == "open_link":
            data = state.get("about") or (about.info() if act["name"] == "issue" else None)
            url = about.link(act["name"], data)
            state, _ = handle_event(state, {"type": "link_done", "url": url, "ok": about.open_url(url)})
        elif atype == "open_step":
            data = _read_step(act["code"], act["i"])
            if data:
                state, more = handle_event(state, {"type": "step_data", "refresh": act.get("refresh"), "replace": act.get("replace"), **data})
                if more:
                    state = execute_actions(state, more, async_refresh=async_refresh)
        elif atype == "open_procs":
            state, more = handle_event(state, {"type": "procs_open", "code": act["code"]})
            if more:
                state = execute_actions(state, more, async_refresh=async_refresh)
        elif atype == "open_detail":
            payload = _read_detail_payload(act["code"], lang)
            payload["refresh_in_place"] = bool(act.get("refresh_in_place"))
            state, _ = handle_event(state, {"type": "detail_data", **payload})
        elif atype == "open_doc_file":
            dk = act.get("doc_kind", "brief")
            path = act.get("path", "")
            text = _read_text_file(path)
            tkey = {
                "brief": "tui.detail.brief_title",
                "ask": "tui.detail.ask_title",
                "inbox": "tui.detail.inbox_title",
            }.get(dk, "tui.detail.brief_title")
            state, _ = handle_event(state, {
                "type": "doc_data",
                "code": act.get("code", ""),
                "title": _tr(tkey, lang, code=act.get("code", "")),
                "text": text,
                "is_markdown": True,
            })
        elif atype == "open_log":
            data = _read_log_initial(act["code"], lang)
            state, _ = handle_event(state, {"type": "log_data", **data})
        elif atype == "poll_log":
            ov = state.get("overlay")
            if ov and ov.get("type") == "log" and ov.get("code") == act["code"]:
                delta = _poll_log_delta(ov, lang)
                state, _ = handle_event(state, {"type": "log_data", **delta})
        elif atype == "send_tell":
            res = tell.send_message(act["code"], act["text"], who=status.TERMINAL_WHO, source="terminal", lang=lang)
            state, more = handle_event(state, {"type": "tell_done", "result": res})
            if more:
                state = execute_actions(state, more, async_refresh=async_refresh)
        elif atype == "prepare_stop":
            info = stop.describe_target(act["code"], lang=lang)
            state, _ = handle_event(state, {"type": "stop_info", "result": info})
        elif atype == "do_stop":
            res = stop.stop_run(act["code"], lang=lang, source="agyctl dashboard")
            state, more = handle_event(state, {"type": "stop_done", "result": res})
            if more:
                state = execute_actions(state, more, async_refresh=async_refresh)
        elif atype == "prepare_edit_setting":
            item = act["item"]
            opts, warn = _probe_options_for_item(item, lang=lang)
            state, _ = handle_event(state, {"type": "setting_options", "item": item, "options": opts, "warning": warn})
        elif atype == "toggle_prio":
            code = act["code"]
            cur_r = _find_run(state, code)
            if not cur_r:
                state, _ = handle_event(state, {"type": "prio_done", "code": code, "result": {"ok": False, "error": _tr("tui.detail.prio_not_found", lang, code=code)}})
            else:
                new_prio = "normal" if cur_r.get("prio") == "high" else "high"
                res = status.set_priority(code, new_prio, home=status.HOME)
                state, _ = handle_event(state, {"type": "prio_done", "code": code, "result": res})
        elif atype == "save_setting":
            res = settings.set_value(act["name"], act["value"], role_tool=act.get("role_tool") or None)
            state, more = handle_event(state, {"type": "setting_saved", "result": res})
            if more:
                state = execute_actions(state, more, async_refresh=async_refresh)
        elif atype == "reset_setting":
            res = settings.unset_value(act["name"])
            state, more = handle_event(state, {"type": "setting_reset_done", "result": res})
            if more:
                state = execute_actions(state, more, async_refresh=async_refresh)
    return state


def _translate_wch(ch):
    if isinstance(ch, int):
        mapping = {
            curses.KEY_UP: "UP",
            curses.KEY_DOWN: "DOWN",
            curses.KEY_LEFT: "LEFT",
            curses.KEY_RIGHT: "RIGHT",
            curses.KEY_PPAGE: "PGUP",
            curses.KEY_NPAGE: "PGDN",
            curses.KEY_HOME: "HOME",
            curses.KEY_END: "END",
            curses.KEY_BACKSPACE: "BACKSPACE",
            curses.KEY_BTAB: "BTAB",
            curses.KEY_DC: "DELETE",
            curses.KEY_ENTER: "ENTER",
            curses.KEY_RESIZE: "RESIZE",
            curses.KEY_MOUSE: "MOUSE",
        }
        return mapping.get(ch)
    if ch in ("\n", "\r"):
        return "ENTER"
    if ch == "\t":
        return "TAB"
    if ch == "\x03":
        return "CTRL_C"
    if ch == "\x1b":
        return "ESC"
    if ch in ("\x7f", "\x08"):
        return "BACKSPACE"
    if ch == " ":
        return "SPACE"
    return ch


def _parse_esc_seq(seq):
    """同时解析 CSI (\\x1b[A/B/C/D) 与 SS3 (\\x1bOA/B/C/D) 两种方向键编码。"""
    mapping = {
        "[A": "UP", "[B": "DOWN", "[C": "RIGHT", "[D": "LEFT",
        "OA": "UP", "OB": "DOWN", "OC": "RIGHT", "OD": "LEFT",
        "[H": "HOME", "[F": "END", "OH": "HOME", "OF": "END",
        "[5~": "PGUP", "[6~": "PGDN", "[3~": "DELETE", "[Z": "BTAB",
    }
    return mapping.get(seq)


def _read_curses_esc_key(stdscr):
    """收到裸 \\x1b 时短超时探查后续字节，兼容双方向键编码且不拖慢 Esc。"""
    stdscr.timeout(25)
    try:
        try:
            c1 = stdscr.get_wch()
        except curses.error:
            return "ESC"
        if c1 not in ("[", "O"):
            # 不是方向键，是紧跟着按的下一个键（机器忙时两个键会一起到），放回去别吞掉
            if isinstance(c1, int):
                curses.ungetch(c1)
            else:
                curses.unget_wch(c1)
            return "ESC"
        seq = c1
        for _ in range(3):
            try:
                nxt = stdscr.get_wch()
            except curses.error:
                break
            if isinstance(nxt, int):
                break
            seq += nxt
            hit = _parse_esc_seq(seq)
            if hit:
                return hit
            if nxt.isalpha() or nxt == "~":
                break
        return "ESC"
    finally:
        stdscr.timeout(100)


def _curses_main(stdscr, initial_tab="runs", changed_colors=None):
    try:
        curses.curs_set(0)
    except curses.error:
        pass
    try:
        stdscr.keypad(True)
    except curses.error:
        pass
    try:
        stdscr.timeout(100)
    except curses.error:
        pass
    try:
        if _use_color():
            curses.mousemask(curses.ALL_MOUSE_EVENTS | curses.REPORT_MOUSE_POSITION)
    except curses.error:
        pass

    screen = CursesScreen(stdscr)
    if changed_colors is not None:
        changed_colors[:] = list(screen.changed_colors)
    h, w = screen.size()
    rd, sd = _load_all_data()
    init_now = time.time()
    state = new_state(runs_data=rd, settings_data=sd, now=init_now, width=w, height=h, initial_tab=initial_tab)
    last_refresh = init_now
    last_sec = int(init_now)

    # 后台刷新线程（读 300 条记录 > 50 ms，绝不阻塞按键响应）
    res_q = queue.Queue()
    in_flight = threading.Event()
    jobs_busy = set()

    def _trigger_refresh():
        if in_flight.is_set():
            return
        in_flight.set()

        def _worker():
            try:
                cur_rd, cur_sd = _load_all_data()
                res_q.put(("data", cur_rd, cur_sd, time.time()))
            except Exception:
                pass
            finally:
                in_flight.clear()

        threading.Thread(target=_worker, daemon=True).start()

    def _start_job(act):
        """慢活在后台线程里做（第一次算统计要读一周的步骤文件），绝不能卡住按键；同类的一次只跑一个。"""
        if act["type"] in jobs_busy:
            return
        jobs_busy.add(act["type"])
        snap = dict(state)

        def _worker():
            try:
                res_q.put(("event", _run_job(act, snap), None, 0))
            except Exception:
                pass
            finally:
                jobs_busy.discard(act["type"])

        threading.Thread(target=_worker, daemon=True).start()

    if state["tab"] in ("stats", "about"):
        _start_job({"type": "load_" + state["tab"]})
    render(state, screen)

    while not state["quit"]:
        for job in state.pop("jobs", None) or ():
            _start_job(job)
        dirty = False
        while True:
            try:
                kind, cur_rd, cur_sd, ts = res_q.get_nowait()
            except queue.Empty:
                break
            if kind == "data":
                state, more = handle_event(state, {"type": "data", "runs_data": cur_rd, "settings_data": cur_sd, "now": ts})
                if more:
                    state = execute_actions(state, more, async_refresh=_trigger_refresh)
                dirty = True
            elif kind == "event":
                state, _ = handle_event(state, cur_rd)
                dirty = True

        now = time.time()
        if state.get("message") and (now - float(state.get("message_at") or 0.0)) >= 3.0:
            _set_msg(state, "", "normal")
            dirty = True
        if int(now) > last_sec:
            last_sec = int(now)
            state, _ = handle_event(state, {"type": "clock", "now": now})
            dirty = True
        if now - last_refresh >= REFRESH_INTERVAL:
            last_refresh = now
            state, actions = handle_event(state, {"type": "tick", "now": now})
            state = execute_actions(state, actions, async_refresh=_trigger_refresh)
            dirty = True

        if dirty:
            render(state, screen)

        try:
            ch = stdscr.get_wch()
        except curses.error:
            continue
        key = _translate_wch(ch)
        if key == "ESC":
            key = _read_curses_esc_key(stdscr)
        if key == "RESIZE":
            nh, nw = screen.size()
            state, actions = handle_event(state, {"type": "resize", "width": nw, "height": nh})
            state = execute_actions(state, actions, async_refresh=_trigger_refresh)
            render(state, screen)
            continue
        if key == "MOUSE":
            try:
                _, mx, my, _, bstate = curses.getmouse()
            except curses.error:
                continue
            btn = None
            if bstate & getattr(curses, "BUTTON4_PRESSED", 0):
                btn = "wheel_up"
            elif bstate & getattr(curses, "BUTTON5_PRESSED", 0):
                btn = "wheel_down"
            elif bstate & (curses.BUTTON1_CLICKED | curses.BUTTON1_PRESSED | curses.BUTTON1_RELEASED):
                btn = "click"
            if btn:
                state, actions = handle_event(state, {"type": "mouse", "x": mx, "y": my, "button": btn})
                state = execute_actions(state, actions, async_refresh=_trigger_refresh)
                render(state, screen)
            continue
        if key is None:
            continue
        if key == "CTRL_C":
            break
        state, actions = handle_event(state, {"type": "key", "key": key})
        state = execute_actions(state, actions, async_refresh=_trigger_refresh)
        if state["quit"]:
            break
        render(state, screen)
    return 0


def _decode_raw_keys(text):
    """在 TERM=dumb 原始字节流里解析普通字符与两种方向键编码。"""
    keys = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\x1b":
            if i + 1 < n and text[i + 1] in ("[", "O"):
                for step in (3, 4):
                    if i + step <= n:
                        hit = _parse_esc_seq(text[i + 1 : i + step])
                        if hit:
                            keys.append(hit)
                            i += step
                            break
                else:
                    keys.append("ESC")
                    i += 1
            else:
                keys.append("ESC")
                i += 1
        else:
            keys.append(_translate_wch(ch))
            i += 1
    return keys


def _dumb_main(initial_tab="runs"):
    """TERM=dumb 退化模式：整屏输出 StyledGrid 纯文本，退出恢复终端。"""
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setcbreak(fd)
        sz = os.get_terminal_size(fd)
        w, h = max(1, sz.columns), max(1, sz.lines)
        rd, sd = _load_all_data()
        state = new_state(runs_data=rd, settings_data=sd, now=time.time(), width=w, height=h, initial_tab=initial_tab)
        if initial_tab in ("stats", "about"):
            state = execute_actions(state, [{"type": "load_" + initial_tab}])
        last_refresh = time.time()

        def draw():
            grid = StyledGrid(state["height"], state["width"])
            render(state, grid)
            sys.stdout.write("\n" + grid.text() + "\n")
            sys.stdout.flush()

        draw()
        while not state["quit"]:
            now = time.time()
            if now - last_refresh >= REFRESH_INTERVAL:
                last_refresh = now
                state, actions = handle_event(state, {"type": "tick", "now": now})
                state = execute_actions(state, actions)
                draw()
            r, _, _ = select.select([fd], [], [], 0.2)
            if not r:
                continue
            raw = os.read(fd, 64)
            if not raw:
                break
            text = raw.decode("utf-8", "replace")
            if "\x03" in text:
                break
            for key in _decode_raw_keys(text):
                if key == "CTRL_C":
                    return 0
                if key is None:
                    continue
                state, actions = handle_event(state, {"type": "key", "key": key})
                state = execute_actions(state, actions)
                if state["quit"]:
                    return 0
                draw()
        return 0
    except KeyboardInterrupt:
        return 0
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def run_tui(initial_tab="runs"):
    """启动全屏 TUI；initial_tab 是 TABS 里的一个，退出后自动恢复终端状态与自定义颜色。"""
    os.environ.setdefault("ESCDELAY", "25")
    if (os.environ.get("TERM") or "").lower() == "dumb":
        return _dumb_main(initial_tab=initial_tab)
    changed_colors = []
    try:
        return curses.wrapper(_curses_main, initial_tab, changed_colors)
    except KeyboardInterrupt:
        return 0
    finally:
        seq = palette.reset_colors_seq(changed_colors)
        if seq:
            try:
                sys.stdout.write(seq)
                sys.stdout.flush()
            except OSError:
                pass
