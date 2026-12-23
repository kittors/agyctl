"""实时并发与每分钟模型请求走势计算（纯标准库，按文件大小与修改时间缓存）。"""
import json
import os
import time

SPARK_CHARS = "▁▂▃▄▅▆▇"
RECENT_STEPS_LIMIT = 40
_CACHE = {}


def _num(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def _parse_int_idx(v):
    try:
        return int(str(v).strip())
    except (TypeError, ValueError):
        return None


def _parse_steps_file(path):
    """解析单个 .steps 文件，返回 (req_timestamps, max_step_ts, recent_steps)。"""
    items = {}
    order = []
    max_ts = 0
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict):
                    continue
                for tk in ("t", "e"):
                    tv = _num(e.get(tk))
                    if tv > max_ts:
                        max_ts = tv
                i = e.get("i")
                if i not in items:
                    items[i] = {}
                    order.append(i)
                items[i].update(e)
    except OSError:
        return [], 0, []

    req_ts = []
    prev_i = None
    for key in order:
        st = items[key]
        cur_i = _parse_int_idx(st.get("i"))
        if cur_i is None:
            continue
        if prev_i is not None and cur_i > prev_i + 1:
            t_val = _num(st.get("t")) or _num(st.get("e"))
            if t_val > 0:
                req_ts.append(t_val)
        prev_i = cur_i
    recent = [items[k] for k in order[-RECENT_STEPS_LIMIT:]]
    return req_ts, max_ts, recent


def load_steps_cached(runs_dir, code):
    """按 (runs_dir, code) + (st_size, st_mtime_ns) 缓存读取步骤信息。"""
    path = os.path.join(runs_dir, f"{code}.steps")
    ckey = (runs_dir, code)
    try:
        st = os.stat(path)
    except OSError:
        _CACHE.pop(ckey, None)
        return [], 0, []
    sig = (st.st_size, st.st_mtime_ns)
    hit = _CACHE.get(ckey)
    if hit and hit[0] == sig:
        return hit[1], hit[2], hit[3]
    req_ts, max_ts, recent = _parse_steps_file(path)
    _CACHE[ckey] = (sig, req_ts, max_ts, recent)
    return req_ts, max_ts, recent


def clear_cache():
    _CACHE.clear()


def sparkline(values, width=60, max_val=None):
    """把数值序列画成 ▁▂▃▄▅▆▇ 字符走势图；<=0 留空，最高只到 ▇。"""
    width = max(0, int(width))
    if width == 0:
        return ""
    raw = list(values or [])
    if len(raw) >= width:
        sliced = raw[-width:]
    else:
        sliced = ([0] * (width - len(raw))) + raw
    peak = max(sliced) if max_val is None else max_val
    if not peak or peak <= 0:
        return " " * width
    out = []
    for v in sliced:
        if v <= 0:
            out.append(" ")
        else:
            lvl = min(len(SPARK_CHARS) - 1, int((v * len(SPARK_CHARS) - 1) // peak))
            out.append(SPARK_CHARS[max(0, lvl)])
    return "".join(out)


def compute_metrics(runs, now=None, runs_dir=None, minutes=60, include_recent_steps=True):
    """计算最近 minutes 分钟的并发峰值走势、模型请求次数走势及当前数字。"""
    cur_now = float(time.time() if now is None else now)
    now_i = int(cur_now)
    minutes = max(1, int(minutes))
    cur_min = now_i // 60
    start_min = cur_min - (minutes - 1)
    win_start = start_min * 60
    win_end = (cur_min + 1) * 60 - 1

    bucket_events = [[] for _ in range(minutes)]
    req_series = [0] * minutes
    cur_conc = 0
    cur_req = 0
    req_cut = cur_now - 60.0
    recent_steps = {}

    for r in runs or []:
        code = r.get("code") or ""
        if not code:
            continue
        req_ts = []
        max_step_ts = 0
        if runs_dir:
            req_ts, max_step_ts, rec = load_steps_cached(runs_dir, code)
            if include_recent_steps and rec:
                recent_steps[code] = rec

        if r.get("kind") == "codex":
            continue

        for ts in req_ts:
            if req_cut <= ts <= cur_now:
                cur_req += 1
            b = (int(ts) // 60) - start_min
            if 0 <= b < minutes:
                req_series[b] += 1

        st = r.get("st") or ""
        is_live = st in ("running", "new")
        if is_live:
            cur_conc += 1

        s = _num(r.get("run")) or _num(r.get("start"))
        if s <= 0:
            continue
        end_t = _num(r.get("end"))
        if end_t > 0:
            e = end_t
        elif is_live:
            e = now_i
        elif st == "gone":
            # 进程没了又没写 end：绝不算到现在，只算到最后一步时间（无步骤则仅计启动那一刻）
            e = max(s, max_step_ts) if max_step_ts > 0 else s
        else:
            continue
        if e < s:
            e = s
        if e < win_start or s > win_end:
            continue

        b_lo = max(0, (max(s, win_start) // 60) - start_min)
        b_hi = min(minutes - 1, (min(e, win_end) // 60) - start_min)
        for b in range(b_lo, b_hi + 1):
            b0 = (start_min + b) * 60
            ls = max(s, b0)
            le = min(e, b0 + 59)
            if ls <= le:
                bucket_events[b].append((ls, 1))
                bucket_events[b].append((le + 1, -1))

    conc_series = [0] * minutes
    for b, evs in enumerate(bucket_events):
        if not evs:
            continue
        evs.sort(key=lambda x: (x[0], x[1]))
        cur = 0
        best = 0
        for _, delta in evs:
            cur += delta
            if cur > best:
                best = cur
        conc_series[b] = best

    return {
        "now": cur_now,
        "minutes": minutes,
        "cur_conc": cur_conc,
        "cur_req": cur_req,
        "conc_series": conc_series,
        "req_series": req_series,
        "max_conc": max(conc_series) if conc_series else 0,
        "max_req": max(req_series) if req_series else 0,
        "recent_steps": recent_steps,
    }
