"""关于页：去 GitHub 点星、报告问题、提建议、开 PR，以及这台电脑上的版本信息。"""
import os

import about
import i18n
import tui as T

INFO_ROWS = ("version", "system", "python", "agy", "terminal", "home")
LIST_Y = 6


def _t(key, lang, **kw):
    return i18n.t(key, lang, **kw)


def move(state, delta):
    state["about_idx"] = max(0, min(len(about.LINKS) - 1, state.get("about_idx", 0) + delta))


def selected(state):
    return about.LINKS[max(0, min(len(about.LINKS) - 1, state.get("about_idx", 0)))]


def render(state, screen, h, w, ox, cw, lang):
    screen.put(1, ox, "─" * cw, "line")
    data = state.get("about") or {}
    head = [("agyctl", "bold")]
    if data.get("version"):
        head.append(("  " + data["version"], "accent"))
    T._put_spans(screen, 2, ox, cw, head)
    T._put_cell(screen, 3, ox, cw, _t("about.tagline", lang), "dim")
    T._put_cell(screen, 5, ox, cw, "GitHub", "bold_dim")
    cur = selected(state)
    label_w = max(T.display_width(_t(f"about.{k}", lang)) for k in about.LINKS)
    for i, name in enumerate(about.LINKS):
        y = LIST_Y + i
        if y >= h - 3:
            break
        if name == cur:
            screen.put(y, ox, "›", "accent")
        T._put_cell(screen, y, ox + 2, label_w, _t(f"about.{name}", lang), "accent_bold" if name == cur else "normal")
        T._put_cell(screen, y, ox + label_w + 6, cw - label_w - 6, _t(f"about.{name}.desc", lang), "dim")
    y = LIST_Y + len(about.LINKS) + 1
    if y + 2 < h - 3:
        T._put_cell(screen, y, ox, cw, _t("about.sec.machine", lang), "bold_dim")
        info_w = max(T.display_width(_t(f"about.info.{k}", lang)) for k in INFO_ROWS)
        info_w = max(info_w, label_w)
        for i, k in enumerate(INFO_ROWS):
            if y + 1 + i >= h - 3:
                break
            T._put_cell(screen, y + 1 + i, ox + 2, info_w, _t(f"about.info.{k}", lang), "normal")
            val = data.get(k) or ("…" if not data else "—")
            if k == "home":
                val = str(val).replace(os.path.expanduser("~"), "~", 1)
            T._put_cell(screen, y + 1 + i, ox + info_w + 6, cw - info_w - 6, val, "dim")
    note = about.short_url(about.link(cur))
    if cur == "issue":
        note += " · " + _t("about.issue.note", lang)
    T._put_cell(screen, h - 3, ox, cw, note, "dim")
