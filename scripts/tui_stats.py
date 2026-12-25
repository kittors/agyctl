"""统计页的绘制：范围切换、五个大数字、用量柱状图、模型和项目排行、时间花在哪。

数字由 stats.py 算好放在 state["stats"]，这里只管排版；窗口矮了先收起时间和排行，再压低柱状图。"""
import time

import i18n
import stats
import tui as T

BLOCKS = "▁▂▃▄▅▆▇█"
TIME_STYLES = (("think", "accent"), ("run", "violet"), ("files", "bar_req"), ("wait", "warn"))
AXIS_W = 9


def _t(key, lang, **kw):
    return i18n.t(key, lang, **kw)


def current(state):
    """当前范围的数字；还没算好时返回 None。"""
    return (state.get("stats") or {}).get(state.get("stats_range") or "today")


def step_range(state, delta):
    names = stats.RANGES
    i = names.index(state.get("stats_range") or "today") if (state.get("stats_range") or "today") in names else 0
    state["stats_range"] = names[max(0, min(len(names) - 1, i + delta))]


def range_cells(ox, lang):
    """范围切换三个字样的位置：[(名字, 起始列, 结束列, 文字)]，绘制和鼠标点击共用。"""
    out, x = [], ox
    for name in stats.RANGES:
        txt = _t(f"stats.range.{name}", lang)
        w = T.display_width(txt)
        out.append((name, x, x + w, txt))
        x += w + 3
    return out


def _day_text(ts, lang, year=False):
    lt = time.localtime(ts)
    wd = _t("stats.weekdays", lang).split()[lt.tm_wday]
    if lang == "zh":
        return f"{lt.tm_mon} 月 {lt.tm_mday} 日 {wd}"
    return f"{wd}, {time.strftime('%b', lt)} {lt.tm_mday}"


def _range_note(S, now, lang):
    if S["name"] == "week":
        return f"{_day_text(S['lo'], lang)} – {_day_text(now, lang)}"
    if S["name"] == "yesterday":
        return _day_text(S["lo"], lang)
    return _t("stats.asof", lang, day=_day_text(now, lang), hhmm=time.strftime("%H:%M", time.localtime(now)))


def _pct(a, b):
    return int(round(a * 100.0 / b)) if b else 0


def _pct_text(a, b):
    p = _pct(a, b)
    return f"{p}%" if p or a <= 0 else "<1%"


def _money(v):
    return f"${v:,.2f}" if v < 1000 else f"${v:,.0f}"


def kpis(S, now, lang):
    """五个大数字：[(名称, 数值, 说明, 说明样式)]。"""
    note = ""
    if S["name"] == "week":
        days = max(1, sum(1 for b in S["buckets"] if sum(b)))
        note = _t("stats.kpi.per_day", lang, n=i18n.tokens_fmt(S["tokens"] // days, lang))
    elif S.get("prev_tokens"):
        note = _change(S, lang)
    tasks_note = _t("stats.kpi.live", lang, n=S["live"]) if S["live"] else (_t("stats.kpi.fixes", lang, n=S["fixes"]) if S["fixes"] else "")
    if S["first_total"]:
        rate, rate_note = f"{_pct(S['first_pass'], S['first_total'])}%", _t("stats.kpi.of", lang, a=S["first_pass"], b=S["first_total"])
    else:
        rate, rate_note = "—", _t("stats.kpi.no_review", lang)
    if S["cost"] > 0:
        money = (_t("stats.kpi.cost", lang), _money(S["cost"]), _t("stats.kpi.review_one" if S["reviews"] == 1 else "stats.kpi.reviews", lang, n=S["reviews"]), "dim")
    else:
        money = (_t("stats.kpi.review_n", lang), str(S["reviews"]), _t("stats.kpi.used", lang, n=i18n.tokens_fmt(S["review_tokens"], lang)) if S["review_tokens"] else "", "dim")
    return [
        (_t("stats.kpi.tokens", lang), i18n.tokens_fmt(S["tokens"], lang), note, "dim"),
        (_t("stats.kpi.tasks", lang), str(S["tasks"]), tasks_note, "accent" if S["live"] else "dim"),
        (_t("stats.kpi.first", lang), rate, rate_note, "dim"),
        (_t("stats.kpi.work", lang), i18n.dur(S["work_sec"], lang), _t("stats.kpi.peak", lang, n=S["peak"]) if S["peak"] else "", "dim"),
        money,
    ]


def _change(S, lang):
    """和昨天同一时刻（或前一天）比：翻倍以上写倍数，其余写百分比。"""
    prev, cur = S["prev_tokens"], S["tokens"]
    key = "stats.kpi.vs_same" if S["name"] == "today" else "stats.kpi.vs_day"
    if cur >= prev * 2:
        x = cur / prev
        return _t(key + ".times", lang, n=f"{x:.1f}" if x < 10 else str(int(round(x))))
    return _t(key + (".more" if cur >= prev else ".less"), lang, n=_pct(abs(cur - prev), prev))


def nice_top(v):
    """纵轴顶端取整到 1、1.5、2、3、4、5、6、8 开头的整数，比最高的柱子略高。"""
    if v <= 0:
        return 0
    base = 1
    while base * 10 <= v:
        base *= 10
    for m in (1, 1.5, 2, 3, 4, 5, 6, 8, 10):
        if m * base >= v:
            return int(m * base)
    return int(10 * base)


def column_cells(work, review, top, height):
    """一根柱子从下到上每格的 (字符, 样式)：总高按八分之一格取整，两段的分界取整到格。"""
    total = work + review
    if total <= 0 or top <= 0:
        return []
    eighths = max(1, int(round(total * height * 8 / top)))
    n = (eighths + 7) // 8
    cut = int(round(work / total * n))
    if n >= 2 and work > 0 and review > 0:
        cut = max(1, min(n - 1, cut))
    elif n == 1:
        cut = 1 if work >= review else 0
    out = []
    for i in range(n):
        lvl = 8 if (i + 1) * 8 <= eighths else eighths - i * 8
        out.append((BLOCKS[lvl - 1], "bar_conc" if i < cut else "bar_req"))
    return out


def _draw_chart(screen, y, ox, cw, height, S, now, lang):
    """柱状图连同纵轴和时间轴，共占 height + 1 行（近 7 天多一行写每天的用量）。"""
    vals = S["buckets"]
    n = len(vals)
    top = nice_top(max((a + b for a, b in vals), default=0))
    step = max(1, (cw - AXIS_W + 1) // n)
    bar = max(1, step - max(1, step // 4))
    x0 = ox + cw - (step * (n - 1) + bar)  # 最后一根贴齐右边，刻度贴齐左边
    if top:
        T._put_cell(screen, y, ox, AXIS_W - 2, i18n.tokens_fmt(top, lang), "dim")
        T._put_cell(screen, y + height // 2, ox, AXIS_W - 2, i18n.tokens_fmt(top / 2, lang), "dim")
    cur = next((i for i in range(n) if S["edges"][i] <= now < S["edges"][i + 1]), None)
    for i, (work, review) in enumerate(vals):
        x = x0 + i * step
        cells = column_cells(work, review, top, height)
        if not cells:
            screen.put(y + height - 1, x, "▁" * bar, "line")
        for k, (ch, st) in enumerate(cells):
            screen.put(y + height - 1 - k, x, ch * bar, st)
        if S["name"] == "week":
            st = "accent" if i == cur else "dim"
            T._put_cell(screen, y + height, x, bar, _day_short(S["edges"][i], lang), st, "center")
            if work + review > 0:
                T._put_cell(screen, y + height + 1, x, bar, i18n.tokens_fmt(work + review, lang), "normal" if i == cur else "dim", "center")
        elif i % 3 == 0 or i == cur:
            near = cur is not None and i != cur and abs(i - cur) * step < 5
            if not near:
                screen.put(y + height, x, time.strftime("%H:%M" if step >= 6 else "%H", time.localtime(S["edges"][i])), "accent" if i == cur else "dim")


def _day_short(ts, lang):
    lt = time.localtime(ts)
    wd = _t("stats.weekdays", lang).split()[lt.tm_wday]
    return f"{wd} {lt.tm_mday}"


def _draw_rank(screen, y, x, w, title, rows, total, n, lang, first=None):
    """排行：名字、占比条、百分比、用量。first 是每个模型的 [一次过审, 审过] 批数，放得下才显示。"""
    T._put_cell(screen, y, x, w, title, "bold_dim")
    if not rows:
        T._put_cell(screen, y + 1, x, w, _t("stats.none", lang), "dim")
        return
    tok_w, pct_w = 9, 5
    name_w = max(10, min(26, w - tok_w - pct_w - 12, max(T.display_width(_short_name(k, 26)) for k, _ in rows[:n])))
    bar_w = max(0, w - name_w - tok_w - pct_w - 2)
    first_w = T.display_width(_t("stats.kpi.first", lang)) + 1
    first_w = first_w if first and bar_w >= first_w + 4 else 0
    if first_w:
        bar_w -= first_w
        T._put_cell(screen, y, x + name_w + 2 + bar_w, first_w, _t("stats.kpi.first", lang), "dim", "right")
    peak = rows[0][1]
    for i, (name, val) in enumerate(rows[:n]):
        yy = y + 1 + i
        T._put_cell(screen, yy, x, name_w, _short_name(name, name_w), "normal")
        if bar_w >= (4 if first_w else 6):
            k = max(1, int(round(bar_w * val / peak)))
            screen.put(yy, x + name_w + 2, "━" * k, "bar_conc")
            if k < bar_w:
                screen.put(yy, x + name_w + 2 + k, "━" * (bar_w - k), "line")
        if first_w:
            T._put_cell(screen, yy, x + name_w + 2 + bar_w, first_w, "/".join(map(str, first.get(name) or "—")), "dim", "right")
        T._put_cell(screen, yy, x + w - tok_w - pct_w, pct_w, _pct_text(val, total), "dim", "right")
        T._put_cell(screen, yy, x + w - tok_w, tok_w, i18n.tokens_fmt(val, lang), "normal", "right")


def _short_name(name, w):
    """放不下时先去掉前面的目录，再从中间省略。"""
    s = str(name)
    if T.display_width(s) > w and "/" in s:
        s = s.split("/")[-1]
    return s


def split_widths(vals, width):
    """按比例分宽度：有数的至少占一格，加起来正好是 width。"""
    total = sum(vals)
    if total <= 0 or width <= 0:
        return [0] * len(vals)
    out = [max(1, int(v * width / total)) if v > 0 else 0 for v in vals]
    while sum(out) != width:
        d = 1 if sum(out) < width else -1
        gaps = [(v * width / total - o) * d if v > 0 and (d > 0 or o > 1) else float("-inf") for v, o in zip(vals, out)]
        out[gaps.index(max(gaps))] += d
    return out


def _draw_time(screen, y, ox, cw, S, lang):
    vals = [S["time"][k] for k, _ in TIME_STYLES]
    total = sum(vals)
    T._put_cell(screen, y, ox, cw, _t("stats.time.title", lang), "bold_dim")
    if not total:
        T._put_cell(screen, y + 1, ox, cw, _t("stats.none", lang), "dim")
        return
    x = ox
    for (_, st), w in zip(TIME_STYLES, split_widths(vals, cw)):
        screen.put(y + 1, x, "━" * w, st)
        x += w
    spans = []
    for (k, st), v in zip(TIME_STYLES, vals):
        if v > 0:
            spans += [("■ ", st), (_t(f"stats.time.{k}", lang) + " ", "normal"), (_pct_text(v, total), "white"), (" " + i18n.dur(v, lang) + "    ", "dim")]
    if T._spans_width(spans) > cw:
        spans = [(s if not s.startswith(" ") else "   ", st) for s, st in spans]
    T._put_spans(screen, y + 2, ox, cw, spans)


def _draw_commands(screen, y, ox, cw, S, n, lang):
    T._put_cell(screen, y, ox, cw, _t("stats.cmds.title", lang), "bold_dim")
    rows = S["commands"][:n]
    if not rows:
        T._put_cell(screen, y + 1, ox, cw, _t("stats.none", lang), "dim")
        return
    dur_w = max(T.display_width(i18n.dur(r[1], lang)) for r in rows)
    cnt_w = max(T.display_width(_t("stats.cmds.count", lang, n=r[2])) for r in rows)
    for i, (label, sec, cnt) in enumerate(rows):
        yy = y + 1 + i
        T._put_cell(screen, yy, ox, cw - dur_w - cnt_w - 5, label, "normal")
        T._put_cell(screen, yy, ox + cw - dur_w - cnt_w - 3, cnt_w, _t("stats.cmds.count", lang, n=cnt), "dim", "right")
        T._put_cell(screen, yy, ox + cw - dur_w, dur_w, i18n.dur(sec, lang), "normal", "right")


def layout(h, week=False, ranks=6):
    """窗口高度 → 各块的行号；放不下的块是 None。ranks 是排行实际有几行，用不完的高度让给图表。"""
    ranks = max(1, min(6, ranks))
    last = h - 3  # 底栏分隔线上面那行
    out = {"range": 2, "kpi": 4, "chart": None, "chart_h": 0, "rank": None, "rank_n": 0, "time": None, "cmds": None, "cmds_n": 0}
    axis = 2 if week else 1
    free = last - 8 + 1  # 从第 8 行到底可用的行数
    if free < 4 + axis:
        return out
    out["chart"] = 8
    # 每块自带上面一行空白：时间 3+1，排行 1+n+1
    want_time = free >= (1 + 4 + axis) + (2 + 3) + 4
    rest = free - (4 if want_time else 0)
    rank_n = min(ranks, 4 if rest >= 1 + 6 + axis + 6 else (3 if rest >= 1 + 4 + axis + 5 else 0))
    chart_h = rest - 1 - axis - (rank_n + 2 if rank_n else 0)
    if chart_h > 8:
        # 窗口够高：先把图加到 9 行，再把排行加到 6 行，剩下的给命令排行
        spare = chart_h - 8
        chart_h = 8
        grow = min(spare, ranks - rank_n) if rank_n else 0
        rank_n += grow
        spare -= grow
        if spare >= 5 and want_time:
            out["cmds_n"] = min(8, spare - 2)
            spare -= out["cmds_n"] + 2
        chart_h = min(14, chart_h + spare)
    chart_h -= chart_h % 2  # 取偶数，纵轴中间那个刻度才正好落在一格的顶上
    out["chart_h"] = chart_h
    y = 8 + 1 + chart_h + axis + 1
    if rank_n:
        out["rank"], out["rank_n"] = y, rank_n
        y += 1 + rank_n + 1
    if want_time:
        out["time"] = y
        y += 4
    if out["cmds_n"]:
        out["cmds"] = y
    return out


def render(state, screen, h, w, ox, cw, lang):
    screen.put(1, ox, "─" * cw, "line")
    now = state.get("now", time.time())
    S = current(state)
    sel = state.get("stats_range") or "today"
    for name, x0, _, txt in range_cells(ox, lang):
        screen.put(2, x0, txt, "btn_active" if name == sel else "dim")
    if S is None:
        T._put_cell(screen, 4, ox, cw, _t("stats.loading", lang), "dim")
        return
    note = _range_note(S, now, lang)
    left = range_cells(ox, lang)[-1][2] - ox + 3
    if left + T.display_width(note) <= cw:
        T._put_cell(screen, 2, ox + left, cw - left, note, "dim", "right")
    # 按三个时间范围里最长的排行留位置，来回切换时各块不会上下跳
    ranks = max(len(state["stats"][k][b]) for k in stats.RANGES for b in ("models", "projects"))
    L = layout(h, S["name"] == "week", ranks)
    cards = kpis(S, now, lang)
    if cw < 100:  # 窄窗口放不下五个：先收起干活时长，再收起费用
        cards = cards[:3] + (cards[4:] if cw >= 70 else [])
    col = cw // len(cards)
    for i, (label, val, sub, sub_st) in enumerate(cards):
        x = ox + i * col
        width = (cw - i * col) if i == len(cards) - 1 else col - 2
        T._put_cell(screen, L["kpi"], x, width, label, "dim")
        T._put_cell(screen, L["kpi"] + 1, x, width, val, "bold")
        T._put_cell(screen, L["kpi"] + 2, x, width, sub, sub_st)
    if L["chart"] is None:
        return
    y = L["chart"]
    legend = [("■ ", "bar_conc"), (_t("stats.legend.work", lang), "dim"), ("   ", "dim"), ("■ ", "bar_req"), (_t("stats.legend.review", lang), "dim")]
    title = _t("stats.chart.day" if S["name"] == "week" else "stats.chart.hour", lang)
    T._put_cell(screen, y, ox, cw, title, "bold_dim")
    lw = T._spans_width(legend)
    if T.display_width(title) + 3 + lw <= cw:
        T._put_spans(screen, y, ox + cw - lw, lw, legend)
    _draw_chart(screen, y + 1, ox, cw, L["chart_h"], S, now, lang)
    if L["rank"] is not None:
        half = (cw - 4) // 2
        _draw_rank(screen, L["rank"], ox, half, _t("stats.rank.models", lang), S["models"], S["tokens"], L["rank_n"], lang, S["first"])
        _draw_rank(screen, L["rank"], ox + cw - half, half, _t("stats.rank.projects", lang), S["projects"], S["tokens"], L["rank_n"], lang)
    if L["time"] is not None:
        _draw_time(screen, L["time"], ox, cw, S, lang)
    if L["cmds"] is not None:
        _draw_commands(screen, L["cmds"], ox, cw, S, L["cmds_n"], lang)
