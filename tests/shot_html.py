"""测试/审阅用彩色截图工具：把 StyledGrid 导出为自包含 HTML，并用本机无头 Chrome 截成 PNG。"""
import base64
import html
import os
import shutil
import subprocess
import sys
import tempfile

_REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SCRIPTS_DIR = os.path.join(_REPO_DIR, "scripts")
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import palette  # noqa: E402

DEFAULT_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
BARS_FONT_PATH = os.path.join(_REPO_DIR, "assets", "agyctl-bars.ttf")
BARS_BASE = 0xF5000
BARS_END = 0xF500E
BLOCKS = "▁▂▃▄▅▆▇█"


def _theme_colors(theme):
    if theme not in palette.BG_HEX:
        raise ValueError(f"Unsupported theme: {theme}")
    return {
        "bg": palette.BG_HEX[theme],
        "fg": palette.style_hex("normal", theme),
        "white": palette.style_hex("white", theme),
        "dim": palette.style_hex("dim", theme),
        "accent": palette.style_hex("accent", theme),
        "done": palette.style_hex("done", theme),
        "warn": palette.style_hex("warn", theme),
        "failed": palette.style_hex("failed", theme),
        "cyan": palette.style_hex("cyan", theme),
        "violet": palette.style_hex("violet", theme),
        "line": palette.style_hex("line", theme),
        "bar_conc": palette.style_hex("bar_conc", theme),
        "bar_req": palette.style_hex("bar_req", theme),
        "rule": palette.style_hex("line", theme),
    }


THEMES = {name: _theme_colors(name) for name in ("dark", "light")}

FONT_STACK = '"JetBrainsMono Nerd Font", Menlo, "PingFang SC", "Hiragino Sans GB", monospace'
CELL_W = 8
LINE_H = 20
PAD_X = 16
PAD_Y = 14


def _bars_font_face_css():
    if not os.path.isfile(BARS_FONT_PATH):
        return ""
    try:
        with open(BARS_FONT_PATH, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
    except OSError:
        return ""
    return (
        "@font-face {\n"
        '  font-family: "agyctl-bars";\n'
        f'  src: url(data:font/ttf;base64,{b64}) format("truetype");\n'
        "  font-weight: 400;\n"
        "  font-style: normal;\n"
        f"  unicode-range: U+{BARS_BASE:X}-{BARS_END:X};\n"
        "}"
    )


def _style_class(style):
    mapping = {
        "normal": "s-normal",
        "white": "s-white",
        "dim": "s-dim",
        "bold": "s-bold",
        "bold_dim": "s-bold-dim",
        "accent": "s-accent",
        "accent_bold": "s-accent-bold",
        "done": "s-done",
        "warn": "s-warn",
        "failed": "s-failed",
        "failed_bold": "s-failed-bold",
        "cyan": "s-cyan",
        "cyan_bold": "s-cyan-bold",
        "violet": "s-violet",
        "line": "s-line",
        "bar_conc": "s-bar-conc",
        "bar_req": "s-bar-req",
        "btn_active": "s-btn-active",
        "btn_danger": "s-btn-danger",
        # 兼容旧样式名
        "running": "s-accent",
        "waiting": "s-warn",
        "selected": "s-accent",
        "group": "s-bold",
        "modal": "s-bold",
        "bar": "s-normal",
        "tab_active": "s-accent-bold",
    }
    return mapping.get(style or "normal", "s-normal")


def grid_to_html(grid, theme="dark", title=""):
    """把 StyledGrid/TextGrid 渲染为自包含 HTML 字符串（颜色取自 scripts/palette.py，内嵌走势小字体，每格 8×20 逐格定位）。"""
    if theme not in palette.BG_HEX:
        raise ValueError(f"Unsupported theme: {theme}")
    tbl = _theme_colors(theme)
    h, w = grid.size()
    page_title = html.escape(str(title or f"agyctl ({theme})"))
    board_w = w * CELL_W
    board_h = h * LINE_H
    cells_html = []
    for y in range(h):
        row = grid.cells[y]
        top = y * LINE_H
        x = 0
        while x < w:
            ch, st = row[x]
            if ch == "" or ch == " ":
                x += 1
                continue
            cls = _style_class(st)
            is_wide = (x + 1 < w and row[x + 1][0] == "")
            cp = ord(ch)
            is_bar = (BARS_BASE <= cp <= BARS_END)
            extra_cls = " c-bar" if is_bar else ""
            wpx = CELL_W * 2 if is_wide else CELL_W
            left = x * CELL_W
            if ch in BLOCKS:
                # 方块字符按格子画成矩形，和真终端一样上下左右都不留缝
                n = BLOCKS.index(ch) + 1
                bh = LINE_H * n / 8
                cells_html.append(f'<i class="cell {cls}" style="left:{left}px;top:{top + LINE_H - bh:g}px;width:{wpx}px;height:{bh:g}px;background:currentColor"></i>')
                x += 1
                continue
            if ch in "━":
                cells_html.append(f'<i class="cell {cls}" style="left:{left}px;top:{top + LINE_H // 2 - 2}px;width:{wpx}px;height:4px;background:currentColor"></i>')
                x += 1
                continue
            esc = html.escape(ch, quote=False)
            cells_html.append(
                f'<span class="cell {cls}{extra_cls}" style="left:{left}px;top:{top}px;width:{wpx}px">{esc}</span>'
            )
            x += 2 if is_wide else 1

    style_css_lines = []
    for st_name in (
        "normal", "white", "dim", "bold", "bold_dim", "accent", "accent_bold",
        "done", "warn", "failed", "failed_bold", "cyan", "cyan_bold",
        "violet", "line", "bar_conc", "bar_req", "btn_active", "btn_danger",
    ):
        cls = _style_class(st_name)
        decls = [f"color: {palette.style_hex(st_name, theme)};"]
        if st_name in palette.BOLD_STYLES:
            decls.append("font-weight: 700;")
        if st_name in palette.UNDERLINE_STYLES:
            decls.append("text-decoration: underline;")
            decls.append("text-underline-offset: 4px;")
        style_css_lines.append(f".{cls} {{ {' '.join(decls)} }}")

    font_face = _bars_font_face_css()
    css = "\n".join(filter(None, [
        font_face,
        f"""
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{
  background: {tbl["bg"]};
  color: {tbl["fg"]};
  font-family: {FONT_STACK};
  font-size: 14px;
  line-height: {LINE_H}px;
  -webkit-font-smoothing: antialiased;
  overflow: hidden;
}}
.screen {{
  padding: {PAD_Y}px {PAD_X}px;
  width: {board_w + PAD_X * 2}px;
  height: {board_h + PAD_Y * 2}px;
  background: {tbl["bg"]};
}}
.grid {{
  position: relative;
  width: {board_w}px;
  height: {board_h}px;
}}
.cell {{
  position: absolute;
  height: {LINE_H}px;
  line-height: {LINE_H}px;
  white-space: pre;
  text-align: center;
}}
.c-bar {{
  font-family: "agyctl-bars", {FONT_STACK};
  font-weight: 400 !important;
  text-align: left;
  font-size: 14px;
}}
""".strip(),
        "\n".join(style_css_lines),
    ]))

    body = "\n".join(cells_html)
    return (
        "<!doctype html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f"<title>{page_title}</title>\n"
        f"<style>\n{css}\n</style>\n"
        "</head>\n"
        "<body>\n"
        f'<div class="screen" data-theme="{html.escape(theme)}"><div class="grid">\n{body}\n</div></div>\n'
        "</body>\n"
        "</html>\n"
    )


def find_chrome(chrome_path=None):
    """查找本机 Chrome 可执行文件路径。"""
    candidates = []
    if chrome_path:
        candidates.append(chrome_path)
    candidates.extend([
        DEFAULT_CHROME,
        shutil.which("google-chrome") or "",
        shutil.which("chromium") or "",
        shutil.which("chromium-browser") or "",
    ])
    for path in candidates:
        if path and os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    raise FileNotFoundError("Chrome executable not found for headless screenshot")


def render_png(grid, out_path, theme="dark", title="", chrome_path=None, scale=2, timeout=30):
    """使用无头 Chrome 把 StyledGrid 截成 PNG 图片（不打开可见窗口）。"""
    chrome = find_chrome(chrome_path)
    h, w = grid.size()
    win_w = w * CELL_W + PAD_X * 2
    win_h = h * LINE_H + PAD_Y * 2
    abs_out = os.path.abspath(out_path)
    os.makedirs(os.path.dirname(abs_out), exist_ok=True)
    doc = grid_to_html(grid, theme=theme, title=title)
    fd, tmp_html = tempfile.mkstemp(prefix="agy-shot-", suffix=".html")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(doc)
        cmd = [
            chrome,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--hide-scrollbars",
            "--disable-extensions",
            "--disable-background-networking",
            f"--force-device-scale-factor={int(scale)}",
            f"--window-size={win_w},{win_h}",
            f"--screenshot={abs_out}",
            f"file://{tmp_html}",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if res.returncode != 0 or not os.path.isfile(abs_out):
            raise RuntimeError(f"Chrome screenshot failed ({res.returncode}): {res.stderr.strip()}")
    finally:
        try:
            os.remove(tmp_html)
        except OSError:
            pass
    return abs_out
