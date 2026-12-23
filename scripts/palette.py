"""全项目唯一颜色表：深色/浅色 256 色编号、加粗/下划线属性与 ANSI / Hex 换算。

tui.py、scripts/agyctl 与 tests/shot_html.py 均从本模块读取，保证真终端与截图一致。
"""

BG_HEX = {
    "dark": "#0f1117",
    "light": "#ffffff",
}

DEFAULT_FG_HEX = {
    "dark": "#dadada",
    "light": "#1f2328",
}

# 256 色编号；None 表示终端默认前景色（curses 里为 -1）
DARK_256 = {
    "normal": 253,
    "white": 231,
    "bold": 231,
    "dim": 244,
    "bold_dim": 244,
    "accent": 75,
    "accent_bold": 75,
    "done": 71,
    "warn": 179,
    "failed": 203,
    "failed_bold": 203,
    "cyan": 80,
    "cyan_bold": 80,
    "violet": 141,
    "line": 236,
    "bar_conc": 67,
    "bar_req": 73,
    "btn_active": 75,
    "btn_danger": 203,
}

# 设计稿原色覆盖（终端支持 init_color 时精准写入，不支持时回退到上面 256 色编号）
DARK_HEX_OVERRIDE = {
    "bar_conc": "#4983be",
    "bar_req": "#49a0a1",
    "line": "#2b2f38",
    "normal": "#d7dae0",
}

LIGHT_HEX_OVERRIDE = {
    "bar_conc": "#478ce2",
    "bar_req": "#47a9a9",
}

LIGHT_256 = {
    "normal": None,
    "white": None,
    "bold": None,
    "dim": 242,
    "bold_dim": 242,
    "accent": 26,
    "accent_bold": 26,
    "done": 28,
    "warn": 130,
    "failed": 160,
    "failed_bold": 160,
    "cyan": 30,
    "cyan_bold": 30,
    "violet": 97,
    "line": 252,
    "bar_conc": 68,
    "bar_req": 73,
    "btn_active": 26,
    "btn_danger": 160,
}

BOLD_STYLES = frozenset({
    "bold",
    "bold_dim",
    "accent_bold",
    "failed_bold",
    "cyan_bold",
    "btn_active",
    "btn_danger",
})

UNDERLINE_STYLES = frozenset({
    "btn_active",
    "btn_danger",
})

_ANSI16_HEX = (
    "#000000", "#800000", "#008000", "#808000",
    "#000080", "#800080", "#008080", "#c0c0c0",
    "#808080", "#ff0000", "#00ff00", "#ffff00",
    "#0000ff", "#ff00ff", "#00ffff", "#ffffff",
)


def colors_256(theme="dark"):
    """返回指定主题（dark/light）的 256 色编号表。"""
    return LIGHT_256 if theme == "light" else DARK_256


def xterm256_to_hex(code):
    """把 xterm 256 色编号换算为 #rrggbb 十六进制颜色。"""
    n = int(code)
    if n < 0 or n > 255:
        raise ValueError(f"xterm 256 color out of range: {code}")
    if n < 16:
        return _ANSI16_HEX[n]
    if n < 232:
        n -= 16
        r = n // 36
        g = (n // 6) % 6
        b = n % 6
        vals = (0 if c == 0 else 55 + c * 40 for c in (r, g, b))
        rv, gv, bv = vals
        return f"#{rv:02x}{gv:02x}{bv:02x}"
    v = 8 + (n - 232) * 10
    return f"#{v:02x}{v:02x}{v:02x}"


def style_hex(style, theme="dark"):
    """返回样式在指定主题下的 #rrggbb 颜色（有原色覆盖时优先返回原色）。"""
    is_light = (theme == "light")
    overrides = LIGHT_HEX_OVERRIDE if is_light else DARK_HEX_OVERRIDE
    if style in overrides:
        return overrides[style]
    tbl = colors_256(theme)
    code = tbl.get(style, tbl["normal"])
    if code is None:
        return DEFAULT_FG_HEX["light" if is_light else "dark"]
    return xterm256_to_hex(code)


def hex_to_curses_rgb(hex_str):
    """把 #rrggbb 换算为 curses.init_color 的 0-1000 三元组（向上取整，确保换回来一致）。"""
    s = str(hex_str or "").lstrip("#")
    if len(s) != 6:
        raise ValueError(f"invalid hex color: {hex_str!r}")
    r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    return tuple((c * 1000 + 254) // 255 for c in (r, g, b))


def custom_colors_for_theme(theme="dark"):
    """返回需要用 init_color 写入的原色清单：[(color_idx, r, g, b), ...]。"""
    is_light = (theme == "light")
    tbl = colors_256("light" if is_light else "dark")
    overrides = LIGHT_HEX_OVERRIDE if is_light else DARK_HEX_OVERRIDE
    by_idx = {}
    for name, hx in overrides.items():
        idx = tbl.get(name)
        if idx is None:
            continue
        r, g, b = hex_to_curses_rgb(hx)
        by_idx[int(idx)] = (int(idx), r, g, b)
    return [by_idx[k] for k in sorted(by_idx)]


def reset_colors_seq(changed_indices):
    """返回还原改过颜色编号的 OSC 104 序列；没改过颜色时返回空串。"""
    uniq = sorted({int(i) for i in (changed_indices or [])})
    if not uniq:
        return ""
    return "\x1b]104;" + ";".join(str(i) for i in uniq) + "\x07"


def ansi_palette(light=False):
    """返回命令行工具使用的 ANSI 256 色转义序列字典。"""
    tbl = colors_256("light" if light else "dark")
    out = {}
    for name, code in tbl.items():
        parts = []
        if name in BOLD_STYLES:
            parts.append("1")
        if name in UNDERLINE_STYLES:
            parts.append("4")
        if code is not None:
            parts.append(f"38;5;{code}")
        out[name] = f"\x1b[{';'.join(parts)}m" if parts else ""
    return out
