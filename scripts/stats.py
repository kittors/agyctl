"""统计页的数字：今天、昨天、近 7 天的用量、任务、一次过审、时长、费用，以及模型和项目排行。

只读 runs/ 里的登记和步骤文件（保留 7 天），不联网。每批的步骤先汇总成半小时一格，
汇总结果按文件大小和修改时间缓存在 stats.cache 里：跑完的批次只解析一次，打开统计页不用等。"""
import functools
import json
import os
import time

import i18n
import metrics

RANGES = ("today", "yesterday", "week")
TIME_KINDS = ("think", "run", "files", "wait")
LIVE = ("running", "queued", "new")
SLOT = 1800
CACHE_VERSION = 1
_FILE_KINDS = ("read", "search", "edit")
_CACHE = {}
_num = metrics._num


@functools.lru_cache(maxsize=4000)
def _classify(desc):
    kind, target, _ = i18n.classify_step(desc, "en")
    return kind, target


def _what(desc):
    """步骤描述 → 时间花在哪一类。命令占绝大多数，看开头就能认出来，不走完整的解析。"""
    if desc.startswith("$ "):
        return "run"
    kind = _classify(desc)[0]
    return "run" if kind == "run" else ("files" if kind in _FILE_KINDS else "think")


def day_start(now, offset=0):
    """本地时区里 now 那天零点，offset 是往后几天（负数往前）；交给 mktime 处理夏令时。"""
    lt = time.localtime(now)
    return int(time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday + offset, 0, 0, 0, 0, 0, -1)))


def _spread(table, beg, end):
    """把一段时间按半小时格子拆开累加。"""
    while beg < end:
        slot = beg // SLOT
        cut = min(end, (slot + 1) * SLOT)
        table[slot] = table.get(slot, 0) + cut - beg
        beg = cut


def _json_lines(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict):
                    yield e
    except OSError:
        return


def _digest(steps_path, use_path):
    """一批的步骤和用量记录 → 半小时一格的汇总；没结束的步骤单独留着，算的时候再补到当前时刻。"""
    items = {}
    for e in _json_lines(steps_path):
        items.setdefault(e.get("i"), {}).update(e)
    req, prev_i, rows, top = {}, None, [], 0
    for key, st in items.items():
        end, sec, beg = _num(st.get("e")), _num(st.get("s")), _num(st.get("t"))
        cur_i = metrics._parse_int_idx(key)
        if cur_i is not None:
            if prev_i is not None and cur_i > prev_i + 1 and (beg or end):
                slot = (beg or end) // SLOT
                req[slot] = req.get(slot, 0) + 1
            prev_i = cur_i
        # 写文件这类步骤写完才上报，开始时刻要从结束时刻往回推
        if end and (not beg or end - sec < beg):
            beg = end - sec
        if beg > 0:
            top = max(top, beg, end)
            rows.append((beg, end, str(st.get("d") or "")))
    rows.sort()
    busy, cmds, open_, last = {"run": {}, "files": {}}, {}, [], 0
    for beg, end, desc in rows:
        what = _what(desc)
        if not end:
            open_.append([beg, what, desc])
            continue
        if what == "run":
            c = cmds.setdefault(day_start(beg), {}).setdefault(desc, [0, 0])
            c[0] += end - beg
            c[1] += 1
        if what in busy:
            # 同一轮并行的几步会重叠，只算没被前面盖住的那段
            _spread(busy[what], max(beg, last), end)
        last = max(last, end)
    use = {}
    for e in _json_lines(use_path):
        t, k = _num(e.get("t")), _num(e.get("k"))
        if t > 0 and k > 0:
            use[t // SLOT] = use.get(t // SLOT, 0) + k
    return {
        "req": sorted(req.items()), "use": sorted(use.items()), "top": top, "last": last, "open": open_,
        "run": sorted(busy["run"].items()), "files": sorted(busy["files"].items()),
        "cmds": [[d, _label_commands(t)] for d, t in cmds.items()],
    }


def _label_commands(table, n=12):
    """同一条命令换几个参数算一类；只给耗时靠前的原文取短名，剩下的短命令不影响排名。"""
    out = {}
    for desc, (sec, cnt) in sorted(table.items(), key=lambda x: -x[1][0])[:40]:
        row = out.setdefault(_classify(desc)[1], [0, 0])
        row[0] += sec
        row[1] += cnt
    return sorted(([k, v[0], v[1]] for k, v in out.items() if v[0] >= 1), key=lambda x: (-x[1], x[0]))[:n]


def _sig(path):
    try:
        st = os.stat(path)
        return [st.st_size, st.st_mtime_ns]
    except OSError:
        return [0, 0]


def _load_cache(path):
    if path in _CACHE:
        return _CACHE[path]
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        runs = data["runs"] if data.get("v") == CACHE_VERSION and data.get("tz") == list(time.tzname) else {}
    except (OSError, ValueError, KeyError, AttributeError):
        runs = {}
    _CACHE[path] = runs if isinstance(runs, dict) else {}
    return _CACHE[path]


def _save_cache(path, runs):
    tmp = f"{path}.{os.getpid()}"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"v": CACHE_VERSION, "tz": list(time.tzname), "runs": runs}, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError:
        pass


def clear_cache():
    _CACHE.clear()
    _classify.cache_clear()


def _token_points(r, facts, beg, end):
    """一批的用量落在哪些时刻：有逐次记录就用它，没有就按请求时刻或运行时段平摊。"""
    total = _num(r.get("tokens"))
    pts = facts.get("use") or ()
    got = sum(k for _, k in pts)
    if got:
        scale = total / got if total > 0 and "end" in r else 1
        return [(slot * SLOT, k * scale) for slot, k in pts]
    if total <= 0:
        return ()
    pts = facts.get("req") or ()
    got = sum(n for _, n in pts)
    if got:
        return [(slot * SLOT, total * n / got) for slot, n in pts]
    table = {}
    _spread(table, beg, max(end, beg + 1))
    return [(slot * SLOT, total * sec / max(1, end - beg)) for slot, sec in table.items()]


def _peak(spans):
    evs = sorted([(a, 1) for a, _ in spans] + [(b, -1) for _, b in spans])
    cur = best = 0
    for _, d in evs:
        cur += d
        best = max(best, cur)
    return best


def _top(table, n=8):
    return sorted(((k, int(round(v))) for k, v in table.items() if v >= 1), key=lambda x: (-x[1], x[0]))[:n]


def _blank(name, lo, hi, edges):
    return {
        "name": name, "lo": lo, "hi": hi, "edges": edges, "buckets": [[0, 0] for _ in edges[1:]],
        "tokens": 0, "prev_tokens": None, "tasks": 0, "live": 0, "fixes": 0,
        "first_total": 0, "first_pass": 0, "work_sec": 0, "peak": 0,
        "cost": 0.0, "reviews": 0, "review_tokens": 0,
        "models": {}, "first": {}, "projects": {}, "commands": {}, "time": dict.fromkeys(TIME_KINDS, 0),
        "spans": [],
    }


def compute(runs, now=None, runs_dir=""):
    """返回 {"now": 时刻, "today": {...}, "yesterday": {...}, "week": {...}}。"""
    now = int(time.time() if now is None else now)
    d0, d1, y0 = day_start(now), day_start(now, 1), day_start(now, -1)

    def hours(lo, hi):
        return [lo + (hi - lo) * i // 24 for i in range(25)]

    out = {
        "today": _blank("today", d0, d1, hours(d0, d1)),
        "yesterday": _blank("yesterday", y0, d0, hours(y0, d0)),
        "week": _blank("week", day_start(now, -6), d1, [day_start(now, i) for i in range(-6, 2)]),
    }
    before = {"today": (y0, now - (d0 - y0)), "yesterday": (day_start(now, -2), y0)}
    prev = {"today": 0, "yesterday": 0}
    oldest = now
    cache_path = os.path.join(os.path.dirname(os.path.abspath(runs_dir)), "stats.cache") if runs_dir else ""
    old, kept, fresh = (_load_cache(cache_path) if cache_path else {}), {}, 0

    for r in runs or []:
        code = r.get("code")
        if not code:
            continue
        kind, live = r.get("kind") or "agy", r.get("st") in LIVE
        asked = _num(r.get("start")) or _num(r.get("run"))
        beg = _num(r.get("run")) or asked
        if beg <= 0:
            continue
        oldest = min(oldest, asked)
        facts = {}
        if kind == "agy" and runs_dir:
            steps_path, use_path = os.path.join(runs_dir, code + ".steps"), os.path.join(runs_dir, code + ".use")
            sig = _sig(steps_path) + _sig(use_path)
            hit = old.get(code)
            if not hit or hit.get("sig") != sig:
                hit = dict(_digest(steps_path, use_path), sig=sig)
                fresh += not live
            facts = kept[code] = hit
        end = _num(r.get("end")) or (now if live else max(beg, facts.get("top", 0)))
        end = max(beg, end)
        pts = _token_points(r, facts, beg, end)
        for name, (lo, hi) in before.items():
            prev[name] += sum(k * min(1, (hi - t) / SLOT) for t, k in pts if lo <= t < hi)
        for S in out.values():
            _add(S, r, kind, live, asked, beg, end, pts, facts, now)
    if cache_path:
        _CACHE[cache_path] = kept
        if fresh:
            _save_cache(cache_path, kept)

    for name, S in out.items():
        # 登记只留 7 天：前一段没有完整数据时不比，免得显示一个假的涨幅
        if name in prev and prev[name] >= 1 and oldest <= before[name][0] + 6 * 3600:
            S["prev_tokens"] = int(prev[name])
        S["peak"] = _peak(S.pop("spans"))
        S["tokens"] = int(round(S["tokens"]))
        S["models"], S["projects"] = _top(S["models"]), _top(S["projects"])
        S["commands"] = sorted(((k, v[0], v[1]) for k, v in S["commands"].items()), key=lambda x: (-x[1], x[0]))[:8]
        S["buckets"] = [(int(round(a)), int(round(b))) for a, b in S["buckets"]]
    out["now"] = now
    return out


def _add(S, r, kind, live, asked, beg, end, pts, facts, now):
    lo, hi = S["lo"], S["hi"]
    if end < lo or asked >= hi:
        return
    edges, col = S["edges"], 0 if kind == "agy" else 1
    got = 0
    for t, k in pts:
        if lo <= t < hi:
            got += k
            i = min(len(edges) - 2, int((t - lo) * (len(edges) - 1) // (hi - lo)))
            while i > 0 and t < edges[i]:
                i -= 1
            while i < len(edges) - 2 and t >= edges[i + 1]:
                i += 1
            S["buckets"][i][col] += k
    S["tokens"] += got
    if got:
        for key, name in (("models", r.get("model")), ("projects", r.get("proj"))):
            if name:
                S[key][name] = S[key].get(name, 0) + got

    ended_here = lo <= end < hi and not live
    if kind != "agy":
        if ended_here:
            try:
                S["cost"] += float(r.get("cost") or 0)
            except ValueError:
                pass
            if kind == "review":
                S["reviews"] += 1
                S["review_tokens"] += _num(r.get("tokens"))
        return

    if r.get("role") != "worker":
        if lo <= asked < hi:
            S["fixes" if r.get("fix_of") else "tasks"] += 1
        if live and lo <= now < hi:
            S["live"] += 1
        if ended_here and not r.get("fix_of") and r.get("review_verdict") in ("pass", "rework", "rework_limit"):
            S["first_total"] += 1
            S["first_pass"] += r["review_verdict"] == "pass"
            one = S["first"].setdefault(r.get("model") or "", [0, 0])
            one[0] += r["review_verdict"] == "pass"
            one[1] += 1

    a, b = max(lo, beg), min(hi, end)
    S["time"]["wait"] += max(0, min(hi, beg) - max(lo, asked))
    if b <= a:
        return
    S["work_sec"] += b - a
    S["spans"].append((a, b))
    busy = {k: sum(sec for slot, sec in facts.get(k) or () if lo <= slot * SLOT < hi) for k in ("run", "files")}
    last = facts.get("last", 0)
    for s0, what, desc in facts.get("open") or ():
        x, y = max(a, s0, last), b
        if y > x and what in busy:
            busy[what] += y - x
            last = y
        if live and what == "run" and y > max(a, s0):
            c = S["commands"].setdefault(_classify(desc)[1], [0, 0])
            c[0] += y - max(a, s0)
            c[1] += 1
    for day, rows in facts.get("cmds") or ():
        if lo <= day < hi:
            for label, sec, cnt in rows:
                c = S["commands"].setdefault(label, [0, 0])
                c[0] += sec
                c[1] += cnt
    if facts.get("top"):
        for k, sec in busy.items():
            S["time"][k] += min(sec, b - a)
        S["time"]["think"] += max(0, b - a - sum(busy.values()))
