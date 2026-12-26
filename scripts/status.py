"""/agy status 的实现：按主会话分组，看 agy 和 codex 在干啥。分组规则见 session.py。
也提供不打印的结构化查询与格式化函数，供 agyctl（命令行与 TUI）复用。
用法（status.sh 转过来；开头多写的 status、状态 会被忽略）：
  status.sh                 本组（主会话，侧边聊天和带着对话开出来的子会话也在里面），外加当前项目的模式、最近提交
  status.sh <编号>           某一个 agy（如 a12）或 codex（如 c3）：在干啥、用了多久、最近几步、结果
  status.sh <组编号>         某一组：应用里的会话编号或会话 ID 的前几位（至少 4 位，可带 local_ 前缀）；
                            给的是侧边聊天、子会话的编号，就显示它所在的组
  status.sh list             所有组（跨项目）
登记在 AGY_HOME（默认 ~/.local/state/agy）/runs；结束超过 7 天的自动清掉。"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import activity  # noqa: E402
import boss_info  # noqa: E402
import gate  # noqa: E402
import goal  # noqa: E402
import i18n  # noqa: E402
import session  # noqa: E402
import settings  # noqa: E402
import tell  # noqa: E402

HOME = session.HOME
RUNS = os.path.join(HOME, "runs")
KEEP = 7 * 86400
LIVE = ("running", "queued", "new")
TERMINAL_WHO = {"client": "terminal", "sid": "", "host": "", "kind": "", "group": ""}
load = session.load
alive = session.alive
dur = activity.dur
steps = activity.steps


def read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def num(v, default=0):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return default


def hm(t, fmt="%m-%d %H:%M"):
    return time.strftime(fmt, time.localtime(t)) if t else "?"


def tok(v, lang=None):
    cur_lang = i18n.resolve_lang(lang)
    if cur_lang == "zh":
        return i18n.tokens_fmt(v, "zh")
    try:
        return f"{int(v):,}"
    except (TypeError, ValueError):
        return v or "?"


def short(s, n):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 3] + "..."


def term_cols(default=80):
    """获取终端宽度：优先读取 COLUMNS，其次终端尺寸，最低 40 列；不在终端里时用 200 列。"""
    raw = (os.environ.get("COLUMNS") or "").strip()
    if raw:
        try:
            return max(40, int(raw))
        except ValueError:
            pass
    if not sys.stdout.isatty():
        return 200  # 不在终端里（多半是派活的会话在读），放宽，免得把内容截掉
    try:
        cols = shutil.get_terminal_size((default, 24)).columns
    except (OSError, ValueError):
        cols = default
    return max(40, int(cols))


def _clip(text, max_w):
    if max_w is None:
        return text
    return i18n.truncate_width(text, max_w)


def _runs_dir(home=None):
    return os.path.join(home or HOME, "runs")


_BOSS_APP_NAMES = {
    "claude": "Claude Code",
    "codex": "Codex",
    "agy": "Antigravity",
}


def read_boss_last(home=None):
    """读取最近一次派活登记的老板信息（优先复用 boss_info 模块，否则读 $AGY_HOME/boss.last）。"""
    base = home or HOME
    try:
        import boss_info  # type: ignore

        if hasattr(boss_info, "load_last_boss"):
            res = boss_info.load_last_boss(home=base)
            if isinstance(res, dict):
                return res
    except Exception:
        pass
    path = os.path.join(base, "boss.last")
    return load(path)


def format_boss_summary(r):
    """把记录里的 boss_* 字段拼成一行人类可读信息（无登记则返回空串）。"""
    if not r:
        return ""
    tool = str(r.get("boss_tool") or "").strip()
    app = str(r.get("boss_app") or "").strip()
    ver = str(r.get("boss_ver") or "").strip()
    model = str(r.get("boss_model") or "").strip()
    effort = str(r.get("boss_effort") or "").strip()
    if not any((tool, app, ver, model, effort)):
        return ""
    head = app or _BOSS_APP_NAMES.get(tool.lower(), tool)
    if ver:
        head = f"{head} {ver}".strip()
    return " · ".join(p for p in (head, model, effort) if p)


def read_todo(code, home=None):
    """读取 $AGY_HOME/runs/<code>.todo（JSON），无效或为空返回 None。"""
    if not code:
        return None
    path = os.path.join(_runs_dir(home), f"{code}.todo")
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    raw_items = data.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        return None
    items = []
    for it in raw_items:
        if not isinstance(it, dict):
            continue
        text = str(it.get("text") or "").strip()
        if not text:
            continue
        st = str(it.get("state") or "todo").strip().lower()
        if st not in ("done", "doing", "todo"):
            st = "todo"
        items.append({"text": text, "state": st})
    if not items:
        return None
    return {"t": data.get("t"), "items": items}


def is_reviewing(r, all_rs=None):
    """判断任务是否处于「正在审核」状态。"""
    if not r or r.get("kind") == "review":
        return False
    if r.get("review_state") == "running":
        return True
    code = r.get("code", "")
    if not code or not all_rs:
        return False
    return any(
        k.get("kind") == "review" and k.get("parent") == code and k.get("st") in LIVE
        for k in all_rs
    )


def review_verdict_label(verdict, lang=None):
    cur_lang = i18n.resolve_lang(lang)
    v = str(verdict or "").strip().lower()
    mapping = {
        "pass": "review.pass",
        "rework": "review.rework",
        "rework_limit": "review.rework_limit",
        "ask": "review.ask",
        "running": "review.running",
    }
    key = mapping.get(v)
    return i18n.t(key, cur_lang) if key else v


def set_priority(code, prio, home=None):
    """追加写 prio=high|normal 到 runs/<code>.rec，并同步给其非审核分身。"""
    val = str(prio or "").strip().lower()
    if val not in ("high", "normal"):
        return {"ok": False, "error": f"Invalid priority: {prio}", "code": code, "prio": val, "updated": []}
    runs_dir = _runs_dir(home)
    rec_path = os.path.join(runs_dir, f"{code}.rec")
    if not os.path.isfile(rec_path):
        return {"ok": False, "error": f"{code} not found", "code": code, "prio": val, "updated": []}
    targets = [code]
    for p in glob.glob(os.path.join(runs_dir, "*.rec")):
        kcode = os.path.basename(p)[:-4]
        if kcode == code:
            continue
        krec = load(p)
        if krec.get("parent") == code and krec.get("kind") != "review":
            targets.append(kcode)
    for tcode in targets:
        tp = os.path.join(runs_dir, f"{tcode}.rec")
        try:
            with open(tp, "a", encoding="utf-8") as f:
                f.write(f"prio={val}\n")
        except OSError as e:
            return {"ok": False, "error": str(e), "code": code, "prio": val, "updated": []}
    return {"ok": True, "error": "", "code": code, "prio": val, "updated": targets, "forks": targets[1:]}


def all_runs(now=None, home=None, cleanup=True):
    now = time.time() if now is None else now
    runs_dir = _runs_dir(home)
    runs, prios = [], {}
    for p in glob.glob(os.path.join(runs_dir, "*.rec")):
        code = os.path.basename(p)[:-4]
        r = load(p)
        r["code"] = code
        try:
            mtime = os.path.getmtime(p)
        except OSError:
            continue
        if "end" in r:
            st = "done"
        elif r.get("pid"):
            st = ("running" if "run" in r else "queued") if alive(r["pid"]) else "gone"
        else:
            st = "new" if now - mtime < 60 else "failed"
        r["st"] = st
        r["last"] = num(r.get("end")) or num(r.get("start")) or int(mtime)
        if cleanup and st not in LIVE and now - r["last"] > KEEP:
            for ext in (".rec", ".steps", ".beat", ".out", ".vars", ".todo", ".detail", ".use"):
                try:
                    os.remove(os.path.join(runs_dir, code + ext))
                except OSError:
                    pass
            continue
        if st in LIVE and r.get("kind") == "agy" and not r.get("prio"):
            r["prio"] = gate.read_prio(code, home=os.path.dirname(runs_dir), _cache=prios)  # 跟着原来那批的也要看得见
        runs.append(r)
    return runs


def _stuck_heavy_info(r, now=None):
    if r.get("st") != "running" or not r.get("code"):
        return None
    home_dir = os.path.dirname(activity.RUNS)
    return gate.stuck_for_who(r.get("code"), home=home_dir, now=now)


def doing_parts(r, now=None, lang=None, with_sec=True):
    """返回 (body, suffix, tail)：有起点时间且需显示秒数时把秒数单独放进 suffix，便于窄列截断时保留秒数。"""
    cur_lang = i18n.resolve_lang(lang)
    now = time.time() if now is None else now
    w = activity.waiting_for(r)
    if w:
        return (i18n.translate_waiting(w, cur_lang), "", "")
    stuck = _stuck_heavy_info(r, now=now)
    if stuck:
        cmd_disp = "重活" if (cur_lang == "zh" and stuck["cmd"] == "heavy job") else stuck["cmd"]
        return (i18n.t("doing.stuck_heavy", cur_lang, cmd=cmd_disp, dur=i18n.dur(stuck["idle_sec"], cur_lang)), "", "")
    if r.get("kind") == "review":
        return (i18n.t("st.reviewing", cur_lang), "", "")
    if r.get("kind") == "ask":
        return (i18n.t("st.asking", cur_lang), "", "")
    if r.get("kind") == "codex":
        who = "Claude" if (cur_lang == "zh" and r.get("planner") == "claude") else ("claude" if r.get("planner") == "claude" else "codex")
        m = r.get("model", "")
        if cur_lang == "zh":
            txt = i18n.t("doing.planning_model", cur_lang, model=m) if m else i18n.t("doing.planning", cur_lang)
        else:
            txt = f"{who} planning (read-only)" + (f" · {m}" if m else "")
        return (txt, "", "")
    if r["st"] == "queued":
        txt = i18n.t("doing.queued_dir", cur_lang) if cur_lang == "zh" else "queued: another agy running in same directory"
        return (txt, "", "")
    ss = steps(r["code"])
    if not ss:
        txt = i18n.t("doing.starting", cur_lang) if cur_lang == "zh" else "starting up, reading rules and brief"
        return (txt, "", "")
    last = ss[-1]
    if "e" not in last:
        t_val = num(last.get("t"))
        sec_txt = i18n.dur_hms(now - t_val, cur_lang) if (with_sec and t_val > 0) else ""
        if cur_lang == "zh":
            body = i18n.humanize_step(last.get("d", "?"), cur_lang)
            return (body, f" · {sec_txt}" if sec_txt else "", "")
        body = f"running {last.get('d', '?')}"
        return (body, f" ({sec_txt})" if sec_txt else "", "")
    e_val = num(last.get("e"))
    sec_txt = i18n.dur_hms(now - e_val, cur_lang) if (with_sec and e_val > 0) else ""
    if cur_lang == "zh":
        body = i18n.t("doing.thinking", cur_lang)
        return (body, f" · {sec_txt}" if sec_txt else "", "")
    if sec_txt:
        return ("thinking", f" {sec_txt}", f" (last: {last.get('d', '?')})")
    return (f"thinking (last: {last.get('d', '?')})", "", "")


def doing(r, now=None, lang=None, with_sec=True):
    return "".join(doing_parts(r, now=now, lang=lang, with_sec=with_sec))


def last_move(r, runs=None):
    """最后一次动静（日志、步骤、心跳、输出、登记更新；负责人算上正在跑的分身）。"""
    all_rs = activity.load_runs() if runs is None else runs
    return activity.last_activity(r, all_rs)


def quiet_note(r, runs=None, now=None, lang=None):
    """在跑的：最后动静是多久以前，久了给个提示；在等别的任务（排队、重活、内存）时不算没动静。"""
    cur_lang = i18n.resolve_lang(lang)
    now = time.time() if now is None else now
    if activity.waiting_for(r) or _stuck_heavy_info(r, now=now):
        return ""
    q = now - last_move(r, runs)
    if q < min(120, activity.HINT):
        return ""
    d_txt = i18n.dur(q, cur_lang)
    if q >= activity.IDLE:
        return " · " + i18n.t("doing.idle_stall", cur_lang, dur=d_txt) if cur_lang == "zh" else f" · idle {dur(q)}, may be stalled"
    if q >= activity.HINT:
        return " · " + i18n.t("doing.idle_hint", cur_lang, dur=d_txt) if cur_lang == "zh" else f" · idle {dur(q)}, may be thinking or running a long command"
    return " · " + i18n.t("doing.idle", cur_lang, dur=d_txt) if cur_lang == "zh" else f" · idle {dur(q)}"


def stopped_word(r, lang=None):
    """已停掉，知道是谁停的就写上。"""
    by = r.get("stopped_by")
    return i18n.t("st.stopped_by", lang, by=by) if by else i18n.t("st.stopped", lang)


def state_word(r, brief=False, runs=None, now=None, lang=None):
    cur_lang = i18n.resolve_lang(lang)
    now = time.time() if now is None else now
    st = r["st"]
    if is_reviewing(r, runs):
        rev_word = i18n.t("st.reviewing", cur_lang)
        since = num(r.get("run")) or num(r.get("start")) or now
        return rev_word if brief else f"{rev_word} · {i18n.dur_hms(now - since, cur_lang)}"
    if st == "new":
        return i18n.t("st.starting", cur_lang) if cur_lang == "zh" else "registered, starting"
    if st in ("running", "queued"):
        since = num(r.get("run")) or num(r.get("start")) or now
        qn = quiet_note(r, runs=runs, now=now, lang=cur_lang)
        d_txt = i18n.dur_hms(now - since, cur_lang)
        if brief:
            st_txt = i18n.t("st.queued" if st == "queued" else "st.running", cur_lang)
            return f"{st_txt} · {d_txt}{qn}"
        return f"{d_txt} · {doing(r, now=now, lang=cur_lang, with_sec=not qn)}{qn}"
    if st == "gone":
        if cur_lang == "zh":
            return i18n.t("cli.status.gone_at", cur_lang, hm=hm(num(r.get("start"))))
        return f"process gone (killed?), started {hm(num(r.get('start')))}"
    if st == "failed":
        return i18n.t("st.fail_start", cur_lang) if cur_lang == "zh" else "failed to start"
    rc = r.get("rc", "?")
    if cur_lang == "zh":
        word = i18n.t("st.done", cur_lang) if rc == "0" else (i18n.t("st.interrupted", cur_lang) if rc == "130" else i18n.t("st.failed_rc", cur_lang, rc=rc))
        if r.get("stopped"):
            word = stopped_word(r, cur_lang)
        if r.get("ask") == "1":
            word = i18n.t("st.ask", cur_lang)
        took = num(r.get("end")) - (num(r.get("run")) or num(r.get("start")) or num(r.get("end")))
        ended = i18n.t("common.ended_at", cur_lang, when=hm(num(r.get("end"))))
        s = f"{word} · {i18n.dur_hms(took, cur_lang)} · {tok(r.get('tokens'), cur_lang)} token · {ended}"
        if r.get("subagents"):
            s += " · " + i18n.t("st.subagents", cur_lang, n=r["subagents"])
        return s
    word = "done" if rc == "0" else ("interrupted" if rc == "130" else f"failed exit={rc}")
    if r.get("stopped"):
        word = stopped_word(r, "en")
    if r.get("ask") == "1":
        word = "waiting for answer"
    took = num(r.get("end")) - (num(r.get("run")) or num(r.get("start")) or num(r.get("end")))
    s = f"{word} · {i18n.dur_hms(took, 'en')} · {tok(r.get('tokens'), 'en')} tokens · ended {hm(num(r.get('end')))}"
    if r.get("subagents"):
        s += f" · {r['subagents']} built-in subagent(s)"
    return s


def _client_map(runs):
    out = {}
    for r in sorted(runs or [], key=lambda x: num(x.get("last"))):
        c = r.get("client", "")
        gid = r.get("group", "")
        if c and gid:
            out[gid] = c
    return out


def label(gid, sessions=None, client="", lang=None):
    if i18n.resolve_lang(lang) == "zh":
        return i18n.format_group_label(gid, sessions, client=client, lang="zh")
    return session.label(gid, sessions, client=client)


def tag(gid, who=None, long=False, lang=None):
    cur_lang = i18n.resolve_lang(lang)
    who = TERMINAL_WHO if who is None else who
    me, sid = who.get("group", ""), who.get("sid", "")
    if not me or gid != me:
        return ""
    if not sid or sid == me:
        return i18n.t("cli.status.tag_this_session", cur_lang)
    if not long:
        return i18n.t("cli.status.tag_this_group", cur_lang)
    kind_txt = i18n.kind_word(who.get("kind", ""), cur_lang)
    return i18n.t("cli.status.tag_this_group_kind", cur_lang, kind=kind_txt)


def via(r, sessions=None, who=None, lang=None):
    """不是主会话自己派的，标出是哪个侧边聊天或子会话派的。"""
    cur_lang = i18n.resolve_lang(lang)
    by = r.get("by")
    if not by or by == r.get("group"):
        return ""
    sid = (who or TERMINAL_WHO).get("sid", "")
    here = i18n.t("cli.status.here", cur_lang) if sid and by == sid else ""
    sender = i18n.format_sender_label(by, r.get("via", ""), sessions=sessions, client=r.get("client", ""), lang=cur_lang)
    return i18n.t("cli.status.via", cur_lang, who=sender, here=here)


def line(r, runs=None, now=None, sessions=None, who=None, group_prefix=False, lang=None):
    cur_lang = i18n.resolve_lang(lang)
    sw = state_word(r, runs=runs, now=now, lang=cur_lang)
    if r.get("role") == "worker":
        head = i18n.t("cli.status.fork_line", cur_lang, code=r["code"], name=r.get("name", "?"))
        return f"{head}  {sw}"
    if r.get("kind") == "ask":
        title = r.get("title") or r.get("batch", "?")
        grp_client = r.get("client", "") or _client_map(runs).get(r.get("group", ""), "")
        g_word = "组" if cur_lang == "zh" else "group"
        grp = f"[{g_word} {label(r.get('group', '?'), sessions, client=grp_client, lang=cur_lang)}] " if group_prefix else ""
        kword = i18n.t("cli.status.kind_ask", cur_lang)
        return f"{grp}{r['code']} {kword} {title}  {r.get('proj', '?')}  {sw}{via(r, sessions, who, lang=cur_lang)}"
    if cur_lang == "zh":
        kind = (("Claude " if r.get("planner") == "claude" else "codex ") if r.get("kind") == "codex" else "")
    else:
        kind = (("claude " if r.get("planner") == "claude" else "codex ") if r.get("kind") == "codex" else "")
    grp_client = r.get("client", "") or _client_map(runs).get(r.get("group", ""), "")
    g_word = "组" if cur_lang == "zh" else "group"
    grp = f"[{g_word} {label(r.get('group', '?'), sessions, client=grp_client, lang=cur_lang)}] " if group_prefix else ""
    return f"{grp}{r['code']} {kind}{r.get('batch', '?')}  {r.get('proj', '?')}  {sw}{via(r, sessions, who, lang=cur_lang)}"


def tree(rs):
    top = [r for r in rs if not r.get("parent")]
    kids = {}
    for r in rs:
        if r.get("parent"):
            kids.setdefault(r["parent"], []).append(r)
    for v in kids.values():
        v.sort(key=lambda r: num(r["code"][1:]))
    return top, kids


def busy(r, kids):
    return r["st"] in LIVE or any(k["st"] in LIVE for k in kids.get(r["code"], []))


def total(rs):
    return sum(num(r.get("tokens")) for r in rs)


def _workers_setting(home=None):
    sdata = settings.resolve_all(home=home, require_repo=False)
    for item in sdata.get("items") or []:
        if item.get("key") == "AGY_MAX_WORKERS":
            return item.get("value") or "auto"
    return "auto"


def footer_info(home=None):
    base = home or HOME
    gs = gate.snapshot(home=base)
    fork_cap, fork_why = gate.forks(_workers_setting(home=base), home=base)
    old = os.path.join(os.environ.get("TMPDIR") or "/tmp", "agy-codex.lock")
    opid = read(os.path.join(old, "pid"))
    old_lock = read(os.path.join(old, "who")) if opid and alive(opid) else ""
    return {
        "heavy": gs["heavy"],
        "pressure": gs["pressure"],
        "old_lock": old_lock,
        "running": gs["running"],
        "queued": gs["queued"],
        "light_running": gs["light_running"],
        "light_queued": gs["light_queued"],
        "mode": gs["mode"],
        "mode_label": gs["mode_label"],
        "cap": gs["cap"],
        "r": gs["r"],
        "cpu_idle": gs["cpu_idle"],
        "solo_busy": gs["solo_busy"],
        "quota": gs.get("quota"),
        "fork_cap": fork_cap,
        "fork_why": fork_why,
    }


def _quota_short_text(quota, lang=None):
    cur_lang = i18n.resolve_lang(lang)
    if not isinstance(quota, dict) or not quota.get("until"):
        return ""
    if quota.get("phase") == "wait":
        hhmm = hm(num(quota["until"]), "%H:%M")
        return i18n.t("conc.quota_wait", cur_lang, hhmm=hhmm) if cur_lang == "zh" else f"quota {hhmm}"
    if quota.get("phase") == "half":
        return i18n.t("conc.quota_half", cur_lang) if cur_lang == "zh" else "quota recovery"
    return ""


def concurrency_info(runs, footer=None, home=None, now=None):
    """统计当前在跑的负责人/分身/codex/查询数量，并合并重活与限流信息。"""
    footer = footer or {}
    leaders = forks = codex = asks = 0
    for r in runs or []:
        if r.get("st") not in LIVE:
            continue
        if r.get("kind") == "codex":
            codex += 1
        elif r.get("kind") == "ask":
            asks += 1
        elif r.get("role") == "worker":
            forks += 1
        else:
            leaders += 1
    fork_cap = footer.get("fork_cap")
    fork_why = footer.get("fork_why", "")
    if fork_cap is None:
        base = home or HOME
        fork_cap, fork_why = gate.forks(_workers_setting(home=base), home=base, now=now)
    return {
        "leaders": leaders,
        "forks": forks,
        "codex": codex,
        "asks": asks,
        "fork_cap": fork_cap,
        "fork_why": fork_why,
        "heavy_running": footer.get("running"),
        "heavy_cap": footer.get("cap"),
        "heavy_queued": footer.get("queued"),
        "heavy_text": footer.get("heavy", "idle"),
        "mode": footer.get("mode_label") or footer.get("mode", ""),
        "quota": footer.get("quota"),
        "quota_short": _quota_short_text(footer.get("quota")),
    }


def format_concurrency(info, max_w=None, width_fn=None, lang=None):
    """格式化并发汇总行；给定 max_w 时按顺序省略。"""
    cur_lang = i18n.resolve_lang(lang)
    wfn = i18n.display_width if width_fn is None else width_fn
    lead_n = info["leaders"]
    fork_n = info["forks"]
    codex_n = info["codex"]
    ask_n = int(info.get("asks") or 0)
    fork_cap = info["fork_cap"]
    q_short = _quota_short_text(info.get("quota"), cur_lang) if info.get("quota") else (info.get("quota_short") or "")
    mode = info.get("mode") or ""
    h_run, h_cap, h_q = info.get("heavy_running"), info.get("heavy_cap"), info.get("heavy_queued")
    if cur_lang == "zh":
        heavy = (
            i18n.t("conc.heavy", "zh", run=h_run, cap=h_cap)
            if (h_run is not None and h_cap is not None)
            else i18n.t("conc.heavy_idle", "zh", text=i18n.t("footer.heavy_idle", "zh"))
        )
        parts = [
            f"agy {lead_n}",
            i18n.t("conc.forks", "zh", n=fork_n, cap=fork_cap),
            i18n.t("conc.codex", "zh", n=codex_n),
        ]
        if ask_n > 0:
            parts.append(i18n.t("conc.ask", "zh", n=ask_n))
        parts.append(heavy)
        if h_q is not None:
            parts.append(i18n.t("conc.queued", "zh", n=h_q))
        if mode:
            parts.append(i18n.mode_label(mode, "zh"))
        if q_short:
            parts.append(q_short)
        full = " · ".join(parts)
        return i18n.truncate_width(full, max_w) if max_w is not None else full
    heavy = f"heavy {h_run}/{h_cap}" if (h_run is not None and h_cap is not None) else f"heavy {info.get('heavy_text', 'idle')}"
    lead_word = "leader" if lead_n == 1 else "leaders"
    fork_word = "fork" if fork_n == 1 else "forks"

    def build(compact_agy=False, compact_cap=False, include_codex=True, include_queued=True, include_mode=True):
        agy_part = (
            f"agy {lead_n}L+{fork_n}F"
            if compact_agy
            else f"agy {lead_n} {lead_word} + {fork_n} {fork_word}"
        )
        cap_part = f"(cap {fork_cap})" if compact_cap else f"(fork cap {fork_cap})"
        parts = [f"Concurrency: {agy_part} {cap_part}"]
        if include_codex:
            parts.append(f"codex {codex_n}")
        if ask_n > 0:
            parts.append(f"ask {ask_n}")
        parts.append(heavy)
        if include_queued and h_q is not None:
            parts.append(f"{h_q} queued")
        if include_mode and mode:
            parts.append(mode)
        if q_short:
            parts.append(q_short)
        return " · ".join(parts)

    full = build()
    if max_w is None or wfn(full) <= max_w:
        return full

    candidates = [full]
    if h_q == 0:
        candidates.append(build(include_queued=False))
    if mode:
        candidates.append(build(include_queued=(h_q != 0), include_mode=False))
    candidates.append(build(compact_cap=True, include_queued=(h_q != 0), include_mode=False))
    candidates.append(build(compact_agy=True, compact_cap=True, include_queued=(h_q != 0), include_mode=False))
    if codex_n == 0:
        candidates.append(build(compact_agy=True, compact_cap=True, include_codex=False, include_queued=(h_q != 0), include_mode=False))
    if h_q:
        candidates.append(build(compact_agy=True, compact_cap=True, include_codex=(codex_n > 0), include_queued=False, include_mode=False))
    if codex_n > 0:
        candidates.append(build(compact_agy=True, compact_cap=True, include_codex=False, include_queued=False, include_mode=False))
    for text in candidates:
        if wfn(text) <= max_w:
            return text
    return i18n.truncate_width(candidates[-1], max_w)


def format_footer(info, lang=None, max_w=None):
    cur_lang = i18n.resolve_lang(lang)
    if cur_lang == "zh":
        h_run, h_q = info.get("running"), info.get("queued")
        l_run = int(info.get("light_running") or 0)
        if h_run is not None and h_q is not None:
            if h_run == 0 and h_q == 0 and l_run == 0:
                heavy_txt = i18n.t("footer.heavy_idle", "zh")
            else:
                heavy_txt = i18n.t("footer.heavy_busy", "zh", run=h_run, q=h_q)
                if l_run > 0:
                    heavy_txt += " · " + i18n.t("footer.light_busy", "zh", n=l_run)
        else:
            raw_h = info.get("heavy", "idle")
            heavy_txt = i18n.t("footer.heavy_idle", "zh") if raw_h == "idle" else raw_h
        mode_part = ""
        if info.get("mode") and info.get("cap") is not None:
            m_label = i18n.mode_label(info["mode"], "zh")
            mode_part = i18n.t("footer.mode_cap", "zh", mode=m_label, cap=info["cap"])
        idle_part = ""
        if info.get("cpu_idle") is not None:
            pct = max(0, min(100, int(round(float(info["cpu_idle"]) * 100))))
            idle_part = " · " + i18n.t("footer.cpu_idle", "zh", pct=pct)
        lines = [i18n.t("footer.heavy", "zh", heavy=heavy_txt, mode=mode_part, pressure=i18n.pressure_label(info.get("pressure"), "zh")) + idle_part]
        q = info.get("quota")
        if isinstance(q, dict) and q.get("until"):
            if q.get("phase") == "wait":
                hhmm = hm(num(q["until"]), "%H:%M")
                what = f"（{q['what']}）" if q.get("what") else ""
                lines.append(i18n.t("footer.quota_wait", "zh", hhmm=hhmm, what=what))
            elif q.get("phase") == "half":
                hhmm = hm(num(q["until"]) + gate.QUOTA_HALF_WINDOW, "%H:%M")
                lines.append(i18n.t("footer.quota_half", "zh", hhmm=hhmm))
        if info.get("old_lock"):
            lines.append(i18n.t("footer.old_lock", "zh", who=info["old_lock"]))
        return "\n".join(_clip(ln, max_w) for ln in lines)
    mode_part = ""
    if info.get("mode") and info.get("cap") is not None:
        m_label = info.get("mode_label") or gate.MODES.get(info["mode"], {}).get("label", info["mode"])
        mode_part = f" · {m_label} (cap {info['cap']})"
    head = f"Heavy queue: {info['heavy']}{mode_part} · memory pressure {info['pressure']} (1 normal, 2 warning, 4 critical)"
    if info.get("cpu_idle") is not None:
        pct = max(0, min(100, int(round(float(info["cpu_idle"]) * 100))))
        head += f" · CPU idle {pct}%"
    if max_w is not None and i18n.display_width(head) > max_w:
        head = f"Heavy queue: {info['heavy']}{mode_part} · memory pressure {info['pressure']}"
        if info.get("cpu_idle") is not None:
            head += f" · CPU idle {pct}%"
    lines = [head]
    q = info.get("quota")
    if isinstance(q, dict) and q.get("until"):
        if q.get("phase") == "wait":
            hhmm = hm(num(q["until"]), "%H:%M")
            what = f" ({q['what']})" if q.get("what") else ""
            lines.append(f"Quota backoff: resuming at {hhmm}, forks paused{what}")
        elif q.get("phase") == "half":
            hhmm = hm(num(q["until"]) + gate.QUOTA_HALF_WINDOW, "%H:%M")
            lines.append(f"Quota recovery: fork cap halved until {hhmm}")
    if info.get("old_lock"):
        lines.append(f"Legacy script running: {info['old_lock']} (untracked)")
    return "\n".join(_clip(ln, max_w) for ln in lines)


def _row_fields(r, runs=None, now=None, sessions=None, who=None, lang=None):
    """提取任务行的对齐字段：编号、批次、项目、状态/正在干什么、时长、用量、时间、派活来源。"""
    cur_lang = i18n.resolve_lang(lang)
    now = time.time() if now is None else now
    if r.get("role") == "worker":
        name = r.get("name", "?")
        batch = f"分身 {name}" if cur_lang == "zh" else f"fork {name}"
    elif r.get("kind") == "ask":
        batch = str(r.get("title") or r.get("batch") or "?")
    elif r.get("kind") == "codex":
        if cur_lang == "zh":
            prefix = "Claude " if r.get("planner") == "claude" else "codex "
        else:
            prefix = "claude " if r.get("planner") == "claude" else "codex "
        batch = prefix + str(r.get("batch", "?"))
    else:
        batch = str(r.get("batch", "?"))
    if r.get("prio") == "high":
        batch = f"{batch} ↑"
    proj = str(r.get("proj", "?"))
    st = r["st"]
    dur_txt = "—"
    tok_txt = "—"
    when_txt = "—"
    state_parts = None
    waiting_cands = None
    if is_reviewing(r, runs):
        state = i18n.t("st.reviewing", cur_lang)
        state_parts = (state, "", "")
        since = num(r.get("run")) or num(r.get("start")) or now
        if st in ("running", "queued"):
            dur_txt = i18n.dur_hms(now - since, cur_lang)
    elif st == "new":
        state = i18n.t("st.starting", cur_lang) if cur_lang == "zh" else "registered, starting"
    elif st in ("running", "queued"):
        since = num(r.get("run")) or num(r.get("start")) or now
        qn = quiet_note(r, runs=runs, now=now, lang=cur_lang)
        w_raw = activity.waiting_for(r)
        if w_raw:
            waiting_cands = i18n.waiting_candidates(w_raw, cur_lang)
        parts = doing_parts(r, now=now, lang=cur_lang, with_sec=not qn)
        state = f"{''.join(parts)}{qn}"
        state_parts = (state, "", "") if qn else parts
        dur_txt = i18n.dur_hms(now - since, cur_lang)
    elif st == "gone":
        state = i18n.t("st.gone", cur_lang) if cur_lang == "zh" else "process gone"
        when_txt = i18n.rel_time(num(r.get("start")), now, cur_lang)
    elif st == "failed":
        state = i18n.t("st.fail_start", cur_lang) if cur_lang == "zh" else "failed to start"
    else:
        rc = r.get("rc", "?")
        if cur_lang == "zh":
            state = i18n.t("st.done", cur_lang) if rc == "0" else (i18n.t("st.interrupted", cur_lang) if rc == "130" else i18n.t("st.failed_rc", cur_lang, rc=rc))
            if r.get("stopped"):
                state = i18n.t("st.stopped", cur_lang)
            if r.get("ask") == "1":
                state = i18n.t("st.ask", cur_lang)
            if r.get("subagents"):
                state += " · " + i18n.t("st.subagents", "zh", n=r["subagents"])
            took = num(r.get("end")) - (num(r.get("run")) or num(r.get("start")) or num(r.get("end")))
            dur_txt = i18n.dur_hms(took, "zh")
            tok_txt = i18n.tokens_fmt(r.get("tokens"), "zh")
            when_txt = i18n.rel_time(num(r.get("end")), now, "zh")
        else:
            state = "done" if rc == "0" else ("interrupted" if rc == "130" else f"failed exit={rc}")
            if r.get("stopped"):
                state = "stopped"
            if r.get("ask") == "1":
                state = "waiting for answer"
            if r.get("subagents"):
                state += f" · {r['subagents']} subagent(s)"
            took = num(r.get("end")) - (num(r.get("run")) or num(r.get("start")) or num(r.get("end")))
            dur_txt = i18n.dur_hms(took, "en")
            tok_txt = i18n.tokens_fmt(r.get("tokens"), "en")
            when_txt = i18n.rel_time(num(r.get("end")), now, "en")
    via_txt = via(r, sessions, who, lang=cur_lang) if r.get("role") != "worker" else ""
    return {
        "code": str(r["code"]), "batch": batch, "proj": proj,
        "state": state, "state_parts": state_parts, "waiting_cands": waiting_cands,
        "dur": dur_txt, "tok": tok_txt, "when": when_txt, "via": via_txt,
    }


def _compute_table_widths(entries, max_w=None, show_group=False):
    """按全部行统一计算显示列宽（中文按 2 列宽），各列设上限且不超出 max_w。"""
    dw = i18n.display_width
    id_w = max(dw(indent + f["code"]) for indent, _, f in entries)
    grp_w = max((dw(g) for _, g, _ in entries), default=0) if show_group else 0
    batch_w = max(dw(f["batch"]) for _, _, f in entries)
    proj_w = max(dw(f["proj"]) for _, _, f in entries)
    state_w = max(dw(f["state"]) for _, _, f in entries)
    dur_w = max(1, max(dw(f["dur"]) for _, _, f in entries))
    tok_w = max(1, max(dw(f["tok"]) for _, _, f in entries))
    when_w = max(1, max(dw(f["when"]) for _, _, f in entries))
    gap = 1 if (max_w is not None and max_w < 100 and show_group) else 2
    if max_w is None:
        return {
            "gap": gap, "id_w": id_w, "grp_w": grp_w, "batch_w": batch_w, "proj_w": proj_w,
            "state_w": state_w, "dur_w": dur_w, "tok_w": tok_w, "when_w": when_w,
            "show_group": show_group,
        }

    if show_group:
        grp_cap = 15 if max_w >= 80 else 10
        grp_w = min(grp_w, max(8, min(20, max(grp_cap, int(max_w * 0.16)))))
    batch_w = min(batch_w, max(8, min(26, int(max_w * 0.22))))
    proj_w = min(proj_w, max(6, min(14, int(max_w * 0.13))))
    dur_w = min(dur_w, 20)
    tok_w = min(tok_w, 10)
    when_w = min(when_w, 12)

    def total_need(sw):
        left = id_w + gap + (grp_w + gap if show_group else 0) + batch_w + gap + proj_w + gap
        right = gap + dur_w + gap + tok_w + gap + when_w
        return left + sw + right

    min_state = 12 if max_w >= 80 else 4
    while total_need(min_state) > max_w:
        if batch_w > (12 if max_w >= 80 else 6):
            batch_w -= 1
        elif proj_w > (8 if max_w >= 80 else 4):
            proj_w -= 1
        elif show_group and grp_w > (12 if max_w >= 80 else 6):
            grp_w -= 1
        elif batch_w > 6:
            batch_w -= 1
        elif proj_w > 4:
            proj_w -= 1
        elif show_group and grp_w > 6:
            grp_w -= 1
        elif when_w > 5:
            when_w -= 1
        elif tok_w > 4:
            tok_w -= 1
        elif dur_w > 4:
            dur_w -= 1
        else:
            break

    avail_state = max(4, max_w - (total_need(0)))
    state_w = min(state_w, avail_state)
    return {
        "gap": gap, "id_w": id_w, "grp_w": grp_w, "batch_w": batch_w, "proj_w": proj_w,
        "state_w": state_w, "dur_w": dur_w, "tok_w": tok_w, "when_w": when_w,
        "show_group": show_group,
    }


def _render_table_row(indent, grp_label, fields, widths, max_w=None):
    pad = i18n.pad_width
    sep = " " * widths["gap"]
    parts = [pad(indent + fields["code"], widths["id_w"])]
    if widths["show_group"]:
        parts.append(pad(grp_label, widths["grp_w"]))
    parts.append(pad(fields["batch"], widths["batch_w"]))
    parts.append(pad(fields["proj"], widths["proj_w"]))
    if fields.get("waiting_cands"):
        state_txt = i18n.fit_candidates(fields["waiting_cands"], widths["state_w"])
    elif fields.get("state_parts"):
        state_txt = i18n.fit_doing(fields["state_parts"], widths["state_w"])
    else:
        state_txt = fields["state"]
    parts.append(pad(state_txt, widths["state_w"]))
    parts.append(pad(fields["dur"], widths["dur_w"], align="right"))
    parts.append(pad(fields["tok"], widths["tok_w"], align="right"))
    parts.append(pad(fields["when"], widths["when_w"], align="right"))
    main_line = sep.join(parts)
    out = []
    via_txt = fields.get("via") or ""
    if via_txt:
        if max_w is None or i18n.display_width(main_line + via_txt) <= max_w:
            out.append(_clip(main_line + via_txt, max_w))
        else:
            out.append(_clip(main_line, max_w))
            out.append(_clip(indent + "  " + via_txt.lstrip(), max_w))
    else:
        out.append(_clip(main_line, max_w))
    return out


def format_group(gid, rs, limit=5, now=None, sessions=None, who=None, all_rs=None, lang=None, max_w=None):
    cur_lang = i18n.resolve_lang(lang)
    now = time.time() if now is None else now
    top, kids = tree(rs)
    active = sorted([r for r in top if busy(r, kids)], key=lambda r: num(r.get("start")))
    done = sorted([r for r in top if not busy(r, kids)], key=lambda r: r["last"], reverse=True)
    ref = rs if all_rs is None else all_rs
    g_client = _client_map(ref).get(gid, "") or (who.get("client", "") if who and who.get("group") == gid else "")
    head = i18n.t(
        "cli.status.group_head", cur_lang,
        label=label(gid, sessions, client=g_client, lang=cur_lang),
        tag=tag(gid, who, True, lang=cur_lang),
        active=len(active),
        count=len(rs),
        tok=tok(total(rs), cur_lang),
    )
    lines = [_clip(head, max_w)]
    entries = []
    for r in active + done[:limit]:
        entries.append(("  ", "", _row_fields(r, runs=ref, now=now, sessions=sessions, who=who, lang=cur_lang)))
        for k in kids.get(r["code"], []):
            entries.append(("    └ ", "", _row_fields(k, runs=ref, now=now, sessions=sessions, who=who, lang=cur_lang)))
    if entries:
        widths = _compute_table_widths(entries, max_w=max_w, show_group=False)
        for indent, grp_label, fields in entries:
            lines.extend(_render_table_row(indent, grp_label, fields, widths, max_w=max_w))
    if len(done) > limit:
        lines.append(_clip("  " + i18n.t("cli.status.earlier", cur_lang, n=len(done) - limit), max_w))
    return "\n".join(lines)


def format_project(cwd=None, lang=None):
    cur_lang = i18n.resolve_lang(lang)
    def git(*a):
        try:
            return subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, timeout=10).stdout
        except Exception:
            return ""
    root = git("rev-parse", "--show-toplevel").strip()
    if not root:
        return ""
    state = os.environ.get("AGY_STATE")
    if not state:
        ignored = subprocess.run(["git", "-C", root, "check-ignore", "-q", "notes/agy/probe"]).returncode == 0
        state = os.path.join(root, "notes/agy" if ignored else ".agy")
    fa = os.path.join(state, "full-auto")
    if os.path.exists(fa):
        mode = i18n.t("cli.status.project_auto", cur_lang, info=read(fa))
    else:
        mode = i18n.t("cli.status.project_normal", cur_lang)
    lines = [i18n.t("cli.status.project", cur_lang, name=os.path.basename(root), mode=mode)]
    every = goal.items(state)
    if every:
        todo = [f"{no} {text}" for no, done, text in every if not done]
        left = ("；" if cur_lang == "zh" else "; ").join(todo[:3]) + ("…" if len(todo) > 3 else "")
        lines.append(i18n.t("cli.status.goal", cur_lang, done=len(every) - len(todo), total=len(every))
                     + (i18n.t("cli.status.goal_left", cur_lang, text=left) if todo else ""))
    log = git("-C", root, "--no-optional-locks", "log", "-3", "--format=  %h %cd %<(50,trunc)%s",
              "--date=format:%m-%d %H:%M").rstrip()
    if log:
        lines.append(i18n.t("cli.status.recent_commits", cur_lang) + "\n" + log)
    n = len([x for x in git("-C", root, "--no-optional-locks", "status", "--short").splitlines() if x.strip()])
    lines.append(i18n.t("cli.status.uncommitted", cur_lang, n=n))
    return "\n".join(lines)


def format_detail(r, runs, now=None, sessions=None, who=None, lang=None, max_w=None):
    cur_lang = i18n.resolve_lang(lang)
    now = time.time() if now is None else now
    if r.get("kind") == "review":
        kind = i18n.t("set.role.reviewer", cur_lang)
    elif r.get("kind") == "ask":
        kind = i18n.t("cli.status.kind_ask", cur_lang)
    elif r.get("kind") == "codex":
        kind = ("Claude" if cur_lang == "zh" else "claude") if r.get("planner") == "claude" else "codex"
    else:
        kind = i18n.t("cli.status.kind_fork", cur_lang) if r.get("role") == "worker" else "agy"
    gid = r.get("group", "?")
    g_client = r.get("client", "") or _client_map(runs).get(gid, "")
    via_txt = via(r, sessions, who, lang=cur_lang)
    head = i18n.t(
        "cli.status.detail_head", cur_lang,
        code=r["code"], kind=kind, batch=r.get("batch", "?"),
        group=label(gid, sessions, client=g_client, lang=cur_lang),
        tag=tag(gid, who, lang=cur_lang),
        proj=r.get("proj", "?"),
        via=via_txt,
    )
    if max_w is not None and via_txt and i18n.display_width(head) > max_w:
        head_no_via = i18n.t(
            "cli.status.detail_head", cur_lang,
            code=r["code"], kind=kind, batch=r.get("batch", "?"),
            group=label(gid, sessions, client=g_client, lang=cur_lang),
            tag=tag(gid, who, lang=cur_lang),
            proj=r.get("proj", "?"),
            via="",
        )
        lines = [head_no_via, via_txt.lstrip()]
    else:
        lines = [head]
    if r.get("role") == "worker":
        lines.append(i18n.t(
            "cli.status.detail_fork", cur_lang,
            name=r.get("name", "?"), lead=r.get("parent", "?"),
            branch=r.get("branch", "?"), wt=r.get("wt", "?"),
        ))
    title = boss_info.resolve_title(r)
    if title and title != r.get("batch"):
        lines.append(i18n.t("cli.status.detail_title", cur_lang, title=title))
    q_list = [x.strip() for x in str(r.get("queue") or "").split(",") if x.strip()]
    if q_list:
        lines.append(i18n.t("cli.status.detail_queued", cur_lang, batches=", ".join(q_list)))
    if r.get("prio") == "high":
        lines.append(i18n.t("cli.status.detail_prio", cur_lang))
    boss_txt = format_boss_summary(r)
    if boss_txt:
        lines.append(i18n.t("cli.status.detail_boss", cur_lang, boss=boss_txt))
    verdict = r.get("review_verdict") or ("running" if is_reviewing(r, runs) else "")
    if verdict:
        lines.append(i18n.t("cli.status.detail_review", cur_lang, verdict=review_verdict_label(verdict, cur_lang)))
    if r.get("review_file"):
        lines.append(i18n.t("cli.status.detail_review_file", cur_lang, path=r["review_file"]))
    started = i18n.t("common.started_at", cur_lang, when=hm(num(r.get("start"))))
    lines.append(i18n.t(
        "cli.status.detail_status", cur_lang,
        status=state_word(r, brief=True, runs=runs, now=now, lang=cur_lang),
        started=started,
    ))
    todo = read_todo(r.get("code", ""))
    if todo:
        titems = todo["items"]
        done_n = sum(1 for it in titems if it["state"] == "done")
        lines.append(i18n.t("cli.status.detail_todo", cur_lang, done=done_n, total=len(titems)))
        marks = {"done": "✓", "doing": "●", "todo": "○"}
        for it in titems[:6]:
            lines.append(f"  {marks.get(it['state'], '○')} {it['text']}")
        if len(titems) > 6:
            lines.append(f"  {i18n.t('tui.detail.todo_more', cur_lang, n=len(titems) - 6)}")
    if r["st"] in ("running", "queued"):
        qn = quiet_note(r, runs=runs, now=now, lang=cur_lang)
        lines.append(i18n.t("cli.status.detail_now", cur_lang, doing=doing(r, now=now, lang=cur_lang, with_sec=not qn)))
        t = last_move(r, runs)
        lines.append(i18n.t(
            "cli.status.detail_last_active", cur_lang,
            hm=hm(t, "%H:%M:%S"), ago=i18n.dur(now - t, cur_lang),
        ))
    lines.append(i18n.t(
        "cli.status.detail_model", cur_lang,
        model=r.get("model", "?"), effort=r.get("effort", "?"), conv=r.get("conv") or "?",
    ))
    if r.get("cost"):
        lines.append(i18n.t(
            "cli.status.detail_usage", cur_lang, tok=i18n.tokens_fmt(r.get("tokens"), cur_lang),
            cache=i18n.tokens_fmt(r.get("cache_read"), cur_lang), cost=r["cost"],
        ))
    ss = steps(r["code"])[-6:]
    if ss:
        lines.append(i18n.t("cli.status.detail_steps", cur_lang))
        for s in ss:
            lines.append(i18n.humanize_step_detail(s, cur_lang))
    kids = sorted([k for k in runs if k.get("parent") == r["code"]], key=lambda k: num(k["code"][1:]))
    if kids:
        lines.append(i18n.t("cli.status.detail_forks", cur_lang))
        entries = [("  ", "", _row_fields(k, runs=runs, now=now, sessions=sessions, who=who, lang=cur_lang)) for k in kids]
        widths = _compute_table_widths(entries, max_w=max_w, show_group=False)
        for indent, grp_label, fields in entries:
            lines.extend(_render_table_row(indent, grp_label, fields, widths, max_w=max_w))
    state, batch = r.get("state", ""), r.get("batch", "")
    if r.get("kind") == "ask":
        q_file = r.get("question_file") or os.path.join(state, "ask", r["code"] + ".q.md")
        ans_file = r.get("ask_file") or os.path.join(state, "ask", r["code"] + ".md")
        q_txt = " ".join(read(q_file).split()) if (q_file and os.path.exists(q_file)) else (r.get("title") or "")
        if q_txt:
            lines.append(i18n.t("cli.status.detail_question", cur_lang, question=short(q_txt, 120)))
        if ans_file and os.path.exists(ans_file):
            lines.append(i18n.t("cli.status.detail_ask_answer", cur_lang, path=ans_file))
            ans_body = read(ans_file)
            if "\n# 答案" in ans_body:
                ans_body = ans_body.split("\n# 答案", 1)[1]
            elif ans_body.startswith("# 答案"):
                ans_body = ans_body.split("# 答案", 1)[1]
            for x in [x for x in ans_body.splitlines() if x.strip()][:15]:
                lines.append("  " + short(x, 120))
        return "\n".join(_clip(ln, max_w) for ln in lines)
    if r.get("kind") == "codex":
        plan = os.path.join(state, batch + ".plan.md")
        if os.path.exists(plan):
            lines.append(i18n.t("cli.status.detail_plan", cur_lang, path=plan))
        return "\n".join(_clip(ln, max_w) for ln in lines)
    out = os.path.join(state, batch + ".out.md")
    if r["st"] == "done" and os.path.exists(out):
        lines.append(i18n.t("cli.status.detail_report", cur_lang, path=out))
        for x in [x for x in read(out).splitlines() if x.strip()][:8]:
            lines.append("  " + short(x, 120))
    p = os.path.join(state, batch + ".ask.md")
    if os.path.exists(p):
        lines.append(i18n.t("cli.status.detail_ask", cur_lang, path=p))
    unread = tell.notes(state, batch, r["code"], RUNS)[1]
    if unread:
        lines.append(i18n.t("cli.status.detail_inbox", cur_lang, n=len(unread), age=i18n.dur(tell.waited(unread, now), cur_lang),
                            path=os.path.join(state, batch + ".inbox.md")))
    return "\n".join(_clip(ln, max_w) for ln in lines)


def snapshot(now=None, home=None, who=None, cleanup=True):
    """采集当前全机运行快照，不打印。"""
    now = time.time() if now is None else now
    if who is None:
        who = TERMINAL_WHO
    sessions = session.all_sessions()
    runs = all_runs(now=now, home=home, cleanup=cleanup)
    return {
        "now": now,
        "who": who,
        "sessions": sessions,
        "runs": runs,
        "footer": footer_info(home=home),
    }


def _grouped(runs, sessions):
    groups = {}
    for r in runs:
        groups.setdefault(r.get("group", "?"), []).append(r)
    clients = _client_map(runs)
    order = sorted(groups.items(), key=lambda kv: (not any(r["st"] in LIVE for r in kv[1]),
                                                   -max(r["last"] for r in kv[1])))
    out = []
    for gid, rs in order:
        top, kids = tree(rs)
        active = sorted([r for r in top if busy(r, kids)], key=lambda r: num(r["code"][1:]))
        done = sorted([r for r in top if not busy(r, kids)], key=lambda r: r["last"], reverse=True)
        out.append({
            "gid": gid,
            "client": clients.get(gid, ""),
            "label": label(gid, sessions, client=clients.get(gid, "")),
            "runs": rs,
            "top": top,
            "kids": kids,
            "active": active,
            "done": done,
            "projs": sorted({r.get("proj", "?") for r in top}),
            "tokens": total(rs),
        })
    return out


def list_groups(now=None, home=None, who=None, cleanup=True):
    """返回所有组的结构化列表，不打印。"""
    snap = snapshot(now=now, home=home, who=who, cleanup=cleanup)
    snap["groups"] = _grouped(snap["runs"], snap["sessions"])
    return snap


def format_list(data, lang=None, max_w=None):
    cur_lang = i18n.resolve_lang(lang)
    groups = data["groups"]
    sessions = data["sessions"]
    who = data["who"]
    now = data["now"]
    all_rs = data["runs"]
    lines = []
    if not groups:
        lines.append(_clip(i18n.t("cli.status.no_runs_7d", cur_lang), max_w))
    all_entries = []
    blocks = []
    for g in groups:
        g_lbl = label(g["gid"], sessions, client=g.get("client", ""), lang=cur_lang)
        g_tag = tag(g["gid"], who, lang=cur_lang)
        g_projs = i18n.format_projects(g["projs"], max_items=2, lang=cur_lang)
        head = i18n.t(
            "cli.status.list_group_head", cur_lang,
            label=g_lbl, tag=g_tag, projs=g_projs,
            active=len(g["active"]), count=len(g["runs"]), tok=tok(g["tokens"], cur_lang),
        )
        if max_w is not None and i18n.display_width(head) > max_w:
            short_tok = i18n.tokens_fmt(g["tokens"], cur_lang)
            head = (
                f"{g_lbl}{g_tag}  {g_projs}  {len(g['active'])} 在跑 · 近 7 天 {len(g['runs'])} 次 · {short_tok}"
                if cur_lang == "zh"
                else f"{g_lbl}{g_tag}  {g_projs}  {len(g['active'])} running · {len(g['runs'])} in 7d · {short_tok}"
            )
        shown = g["active"] or sorted(g["top"], key=lambda r: r["last"], reverse=True)[:1]
        g_entries = []
        for r in shown:
            e = ("  ", "", _row_fields(r, runs=all_rs, now=now, sessions=sessions, who=who, lang=cur_lang))
            g_entries.append(e)
            all_entries.append(e)
            for k in g["kids"].get(r["code"], []):
                ke = ("    └ ", "", _row_fields(k, runs=all_rs, now=now, sessions=sessions, who=who, lang=cur_lang))
                g_entries.append(ke)
                all_entries.append(ke)
        blocks.append((head, g_entries))
    widths = _compute_table_widths(all_entries, max_w=max_w, show_group=False) if all_entries else None
    for head, g_entries in blocks:
        lines.append(_clip(head, max_w))
        for indent, grp_label, fields in g_entries:
            lines.extend(_render_table_row(indent, grp_label, fields, widths, max_w=max_w))
    lines.append(format_footer(data["footer"], lang=cur_lang, max_w=max_w))
    return "\n".join(lines)


def global_overview(now=None, home=None, limit=3, cleanup=True):
    """终端全机概览数据：在跑置顶（标上组），再按组列最近几次，末尾带重活队列和内存压力。"""
    data = list_groups(now=now, home=home, who=TERMINAL_WHO, cleanup=cleanup)
    top, kids = tree(data["runs"])
    active = sorted([r for r in top if busy(r, kids)], key=lambda r: num(r.get("start")))
    data["active_top"] = active
    data["kids"] = kids
    data["limit"] = limit
    return data


def format_global_overview(data, lang=None, max_w=None):
    cur_lang = i18n.resolve_lang(lang)
    now = data["now"]
    sessions = data["sessions"]
    all_rs = data["runs"]
    active = data["active_top"]
    kids = data["kids"]
    limit = data["limit"]
    clients = _client_map(all_rs)
    run_entries = []
    if active:
        for r in active:
            gid = r.get("group", "?")
            g_label = label(gid, sessions, client=r.get("client", "") or clients.get(gid, ""), lang=cur_lang)
            run_entries.append(("  ", g_label, _row_fields(r, runs=all_rs, now=now, sessions=sessions, who=TERMINAL_WHO, lang=cur_lang)))
            for k in kids.get(r["code"], []):
                run_entries.append(("    └ ", "", _row_fields(k, runs=all_rs, now=now, sessions=sessions, who=TERMINAL_WHO, lang=cur_lang)))
    groups = data["groups"]
    all_recent = []
    g_blocks = []
    g_word = "组" if cur_lang == "zh" else "group"
    for g in groups:
        g_label = label(g["gid"], sessions, client=g.get("client", ""), lang=cur_lang)
        projs = i18n.format_projects(g["projs"], max_items=2, lang=cur_lang)
        count_word = (
            f"{len(g['active'])} 在跑 · 近 7 天 {len(g['runs'])} 次 · {tok(g['tokens'], cur_lang)} token"
            if cur_lang == "zh"
            else f"{len(g['active'])} running · {len(g['runs'])} in 7d · {tok(g['tokens'], cur_lang)} tokens"
        )
        g_head = f"  {g_word} {g_label}  {projs}  {count_word}"
        if max_w is not None and i18n.display_width(g_head) > max_w:
            short_tok = i18n.tokens_fmt(g["tokens"], cur_lang)
            short_cnt = (
                f"{len(g['active'])} 在跑 · 近 7 天 {len(g['runs'])} 次 · {short_tok}"
                if cur_lang == "zh"
                else f"{len(g['active'])} running · {len(g['runs'])} in 7d · {short_tok}"
            )
            g_head = f"  {g_word} {g_label}  {projs}  {short_cnt}"
        recent = sorted(g["done"], key=lambda r: -r["last"])[:limit]
        g_entries = []
        for r in recent:
            e = ("    ", "", _row_fields(r, runs=all_rs, now=now, sessions=sessions, who=TERMINAL_WHO, lang=cur_lang))
            g_entries.append(e)
            all_recent.append(e)
            for k in g["kids"].get(r["code"], []):
                ke = ("      └ ", "", _row_fields(k, runs=all_rs, now=now, sessions=sessions, who=TERMINAL_WHO, lang=cur_lang))
                g_entries.append(ke)
                all_recent.append(ke)
        g_blocks.append((g_head, g, g_entries, recent))

    # 全表统一列宽（在跑区与最近区共享编号、批次、项目、时长、用量、时间列宽）
    all_entries = run_entries + all_recent
    run_widths = _compute_table_widths(all_entries, max_w=max_w, show_group=bool(run_entries)) if all_entries else None
    rec_widths = None
    if run_widths is not None:
        rec_widths = dict(run_widths)
        if run_widths["show_group"]:
            rec_widths["state_w"] = run_widths["state_w"] + run_widths["grp_w"] + run_widths["gap"]
        rec_widths["show_group"] = False

    lines = [_clip(format_concurrency(concurrency_info(all_rs, footer=data["footer"], now=now), max_w=max_w, lang=cur_lang), max_w)]
    if active:
        lines.append(_clip(i18n.t("cli.status.running_count", cur_lang, n=len(active)), max_w))
        for indent, grp_label, fields in run_entries:
            lines.extend(_render_table_row(indent, grp_label, fields, run_widths, max_w=max_w))
    else:
        lines.append(_clip(i18n.t("cli.status.running_none", cur_lang), max_w))
    if not groups:
        lines.append(_clip(i18n.t("cli.status.no_runs_7d", cur_lang), max_w))
    else:
        lines.append(_clip(i18n.t("cli.status.recent_by_group", cur_lang), max_w))
        for g_head, g, g_entries, recent in g_blocks:
            lines.append(_clip(g_head, max_w))
            for indent, grp_label, fields in g_entries:
                lines.extend(_render_table_row(indent, grp_label, fields, rec_widths, max_w=max_w))
            if not recent and g["active"]:
                lines.append(_clip("    " + i18n.t("cli.status.listed_above", cur_lang), max_w))
            if len(g["done"]) > limit:
                lines.append(_clip("    " + i18n.t("cli.status.earlier", cur_lang, n=len(g["done"]) - limit), max_w))
    lines.append(format_footer(data["footer"], lang=cur_lang, max_w=max_w))
    return "\n".join(lines)


def lookup(target, now=None, home=None, who=None, cleanup=True, lang=None):
    """按编号或组编号查找，不打印。返回 ok=True/False 的结构化字典。"""
    cur_lang = i18n.resolve_lang(lang)
    a = (target or "").strip()
    snap = snapshot(now=now, home=home, who=who, cleanup=cleanup)
    runs = snap["runs"]
    sessions = snap["sessions"]
    if re.fullmatch(r"[acqACQ]\d+", a):
        hit = [r for r in runs if r["code"] == a.lower()]
        if hit:
            return {
                "ok": True,
                "type": "run",
                "run": hit[0],
                "runs": runs,
                "now": snap["now"],
                "sessions": sessions,
                "who": snap["who"],
                "footer": snap["footer"],
            }
        if len(a) < 6:
            return {
                "ok": False,
                "error": i18n.t("cli.status.not_found", cur_lang, target=a),
            }
    prefix = a.lower().removeprefix("local_")
    if len(prefix) < 4:
        return {
            "ok": False,
            "error": i18n.t("cli.status.bad_group_len", cur_lang),
        }
    gids = set()
    for r in runs:
        if any(r.get(k, "").lower().startswith(prefix) for k in ("group", "by", "host")):
            gids.add(r.get("group", "?"))
    for sid, s in sessions.items():
        if sid.lower().startswith(prefix) or s.get("host", "").lower().startswith(prefix):
            gids.add(s.get("group") or sid)
    gids = sorted(gids)
    if not gids:
        return {"ok": False, "error": i18n.t("cli.status.group_not_found", cur_lang, target=a)}
    if len(gids) > 1:
        clients = _client_map(runs)
        names = ", ".join(label(g, sessions, client=clients.get(g, ""), lang=cur_lang) for g in gids)
        return {"ok": False, "error": i18n.t("cli.status.group_ambiguous", cur_lang, list=names)}
    rs = [r for r in runs if r.get("group") == gids[0]]
    return {
        "ok": True,
        "type": "group",
        "gid": gids[0],
        "runs": rs,
        "all_runs": runs,
        "now": snap["now"],
        "sessions": sessions,
        "who": snap["who"],
        "footer": snap["footer"],
    }


def main(argv=None):
    cur_lang = i18n.resolve_lang()
    cols = term_cols()
    raw_args = sys.argv[1:] if argv is None else argv
    args = [a.strip() for a in raw_args if a.strip()]
    while args and args[0].lower() in ("status", "st"):
        args.pop(0)
    a = args[0] if args else ""
    who = session.who()
    me = who["group"]
    if not a:
        snap = snapshot(who=who, cleanup=True)
        runs, sessions, now = snap["runs"], snap["sessions"], snap["now"]
        mine = [r for r in runs if r.get("group") == me]
        if mine:
            print(format_group(me, mine, now=now, sessions=sessions, who=who, all_rs=runs, lang=cur_lang, max_w=cols))
        else:
            print(_clip(i18n.t(
                "cli.status.group_empty", cur_lang,
                label=label(me, sessions, client=who.get("client", ""), lang=cur_lang),
                tag=tag(me, who, True, lang=cur_lang),
            ), cols))
        others = {}
        clients = _client_map(runs)
        for r in runs:
            if r.get("group") != me and r["st"] in LIVE:
                others.setdefault(r.get("group", "?"), []).append(r["code"])
        if others:
            parts = []
            for g, cs in sorted(others.items(), key=lambda kv: label(kv[0], sessions, client=clients.get(kv[0], ""), lang=cur_lang)):
                cs.sort(key=lambda c: num(c[1:]))
                more_cs = "…" if (cur_lang == "zh" and len(cs) > 4) else ("..." if len(cs) > 4 else "")
                sep = "、" if cur_lang == "zh" else ", "
                parts.append(f"{label(g, sessions, client=clients.get(g, ''), lang=cur_lang)} ({sep.join(cs[:4])}{more_cs})")
            n = sum(len(v) for v in others.values())
            more = ("…" if cur_lang == "zh" else "...") if len(parts) > 4 else ""
            sep_g = "；" if cur_lang == "zh" else "; "
            print(_clip(i18n.t("cli.status.other_sessions", cur_lang, n=n, parts=sep_g.join(parts[:4]), more=more) + " · agyctl status <id>", cols))
        proj = format_project(lang=cur_lang)
        if proj:
            print("\n".join(_clip(ln, cols) for ln in proj.splitlines()))
        print(format_footer(snap["footer"], lang=cur_lang, max_w=cols))
        return 0
    if a.lower() in ("list", "all", "--all", "-a", "ls"):
        print(format_list(list_groups(who=who, cleanup=True), lang=cur_lang, max_w=cols))
        return 0
    res = lookup(a, who=who, cleanup=True, lang=cur_lang)
    if not res["ok"]:
        print(_clip(res["error"], cols))
        return 0
    if res["type"] == "run":
        print(format_detail(res["run"], res["runs"], now=res["now"], sessions=res["sessions"], who=who, lang=cur_lang, max_w=cols))
        return 0
    if res["runs"]:
        print(format_group(res["gid"], res["runs"], limit=10, now=res["now"],
                           sessions=res["sessions"], who=who, all_rs=res["all_runs"], lang=cur_lang, max_w=cols))
    else:
        g_client = res["who"].get("client", "") if res["gid"] == me else ""
        print(_clip(i18n.t(
            "cli.status.group_empty_7d", cur_lang,
            label=label(res["gid"], res["sessions"], client=g_client, lang=cur_lang),
            tag=tag(res["gid"], who, True, lang=cur_lang),
        ), cols))
    print(format_footer(res["footer"], lang=cur_lang, max_w=cols))
    return 0


if __name__ == "__main__":
    sys.exit(main())
