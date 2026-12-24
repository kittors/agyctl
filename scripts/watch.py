"""等一次 agy 或 codex 跑完。agy-run.sh、codex-plan.sh 做完准备、把活交给脱离出去的进程后转到这里；agy-wait.sh 也用它。
也提供 wait_run、read_log_snapshot 供 agyctl 复用。
- 把它的输出原样转发出来；它跑完，就以它的退出码结束。
- 不按时长停：有动静（日志、步骤、心跳、输出、登记在更新，进程在用 CPU、进程有增减，网络还在收数据），
  或者在等别的任务（排队、重活、内存紧），跑多久都接着等。agy 自己的零星 CPU 和保活流量不算，只看它跑的命令。
- 连续 AGY_IDLE 分钟（默认 30）既没动静、又不在等别的任务，就打印现场、发确认请求，以 75 结束。
  它还在跑，没有停：像在干活就用 agy-wait.sh 接着等，确认卡死才用 agy-stop.sh 停掉，再续接。
用法：watch.py <编号> [--again]（--again：接着等，不重发旧输出，没动静的时间从现在算）"""
import os
import signal
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import activity  # noqa: E402
import i18n  # noqa: E402
import session  # noqa: E402

POLL = float(os.environ.get("AGY_POLL") or 15)
CONFIRM = 75


def _write(stream, text):
    out = sys.stdout if stream is None else stream
    out.write(text)
    out.flush()


def forward(path, pos, final=False, stream=None):
    """输出文件从 pos 开始的新内容（没跑完时只输出完整的行），返回新的位置。"""
    try:
        with open(path, "rb") as f:
            f.seek(pos)
            data = f.read()
    except OSError:
        return pos
    if not final:
        data = data[: data.rfind(b"\n") + 1]
    if data:
        _write(stream, data.decode("utf-8", "replace"))
    return pos + len(data)


def tail(path, n, max_bytes=8192):
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            f.seek(max(0, f.tell() - max_bytes))
            lines = f.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    return [x for x in lines if x.strip()][-n:]


_START_META_RE = __import__("re").compile(r"^start\s+.*\b(?:code=[acq]\d+|model=|timeout=)")
_IDLE_WAIT_BG_RE = __import__("re").compile(r"^root agent idle;\s+waiting for \d+ background task\(s\) to finish$")
_END_EXIT0_RE = __import__("re").compile(r"^end\s+\d{4}-\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\s+exit=0$")


def filter_extra_log_lines(lines):
    """过滤空行以及 start ...、root agent idle 等背景任务、end ... exit=0 这类非报错行。"""
    out = []
    for raw in lines or []:
        s = str(raw).rstrip("\r\n")
        st = s.strip()
        if not st:
            continue
        if _START_META_RE.match(st) or _IDLE_WAIT_BG_RE.match(st) or _END_EXIT0_RE.match(st):
            continue
        out.append(s)
    return out


def read_log_snapshot(code, step_limit=12, tail_lines=40, home=None, lang="en"):
    """读取某个运行的步骤（step_limit=None 时读全部）与日志尾部，并给出后续跟读的字节偏移（不打印）。"""
    cur_lang = i18n.resolve_lang(lang)
    code = (code or "").strip().lower()
    rp = activity.rec_path(code) if home is None else os.path.join(home, "runs", code + ".rec")
    r = session.load(rp)
    if not r:
        err = i18n.t("cli.log.not_found", cur_lang, code=code) if cur_lang == "zh" else f"{code} not found (run agyctl list)"
        return {"ok": False, "error": err}
    r["code"] = code
    is_alive = session.alive(r.get("pid", "")) if r.get("pid") else False
    done = ("end" in r) or not is_alive
    all_steps = activity.steps(code)
    ss = all_steps if step_limit is None else all_steps[-step_limit:]
    lp = activity.log_path(r)
    log_lines, log_pos = [], 0
    if lp and os.path.exists(lp):
        try:
            with open(lp, "rb") as f:
                data = f.read()
            if done:
                usable = data
                log_pos = len(data)
            else:
                log_pos = data.rfind(b"\n") + 1
                usable = data[:log_pos]
            text = usable.decode("utf-8", "replace")
            log_lines = text.splitlines()[-tail_lines:]
        except OSError:
            pass
    out_path = r.get("out", "")
    out_lines = tail(out_path, tail_lines, max_bytes=65536) if out_path else []
    return {
        "ok": True,
        "code": code,
        "run": r,
        "alive": is_alive,
        "done": done,
        "steps": ss,
        "log_path": lp,
        "log_lines": log_lines,
        "log_pos": log_pos,
        "out_path": out_path,
        "out_lines": out_lines,
    }


def format_confirm(r, runs, quiet, plist, net_note, lang="en"):
    cur_lang = i18n.resolve_lang(lang)
    code = r["code"]
    kind = "codex" if r.get("kind") == "codex" else ("ask" if r.get("kind") == "ask" else "agy")
    now = time.time()
    since = float(r.get("run") or r.get("start") or now)
    if cur_lang == "zh":
        lines = [
            "\n" + i18n.t("cli.wait.confirm_title", cur_lang, code=code),
            i18n.t("cli.wait.confirm_body", cur_lang, kind=kind, code=code, batch=r.get("batch", "?"),
                   elapsed=i18n.dur_hms(now - since, cur_lang), quiet=i18n.dur(quiet, cur_lang)),
        ]
        ss = activity.steps(code)
        if ss:
            lines.append(i18n.t("cli.wait.confirm_step", cur_lang, step=i18n.humanize_step(ss[-1].get("d", "?"), cur_lang)))
        lines.append(i18n.t("cli.wait.confirm_next", cur_lang, code=code))
        return "\n".join(lines) + "\n"
    lines = [
        f"\n-- Confirmation needed: {code} may be stalled --",
        f"{kind} {code} (batch {r.get('batch', '?')}) has run for {i18n.dur_hms(now - since, 'en')} "
        f"with no activity for {activity.dur(quiet)} and is not waiting on anything. It is still running.",
    ]
    ss = activity.steps(code)
    if ss:
        s = ss[-1]
        t = int(s.get("t") or s.get("e") or now)
        state = "running" if "e" not in s else "done" + (f" -> {s['o']}" if s.get("o") else "")
        lines.append(f"Last step: {s.get('d', '?')} (started {time.strftime('%H:%M', time.localtime(t))}, {state})")
    for label, p in (("Log", activity.log_path(r)), ("Output", r.get("out", ""))):
        tlines = tail(p, 3) if p else []
        if tlines:
            lines.append(f"{label} tail:")
            for x in tlines:
                lines.append("  " + x[:160])
    if plist:
        lines.append("Processes: " + ", ".join(f"{name} (CPU {cpu:.0f}s)" for _, cpu, name in plist[:10]))
    lines.append("Network: " + net_note)
    for k in activity.live_workers(r, runs):
        lines.append(f"Fork {k['code']} {k.get('name', '?')}: last active {activity.dur(now - activity.last_activity(k, runs))} ago")
    lines.append(f"If still working: run {activity.SCRIPTS}/agy-wait.sh {code} in background to keep waiting.")
    lines.append(f"If stalled: run {activity.SCRIPTS}/agy-stop.sh {code} to stop, then resume with {activity.resume_hint(r)}.")
    return "\n".join(lines) + "\n"


def confirm(r, runs, quiet, plist, net_note, stream=None, lang="en"):
    _write(stream, format_confirm(r, runs, quiet, plist, net_note, lang=lang))


def finished(code, rp, out, pos, stream=None, lang="en"):
    """进程已经不在了：转发剩下的输出，返回它的退出码。"""
    cur_lang = i18n.resolve_lang(lang)
    time.sleep(0.3)
    if out:
        forward(out, pos, final=True, stream=stream)
    r = session.load(rp)
    if "end" not in r:
        msg = i18n.t("cli.wait.gone", cur_lang, code=code) if cur_lang == "zh" else f"{code} process is gone (killed?); no result recorded."
        _write(stream, msg + "\n")
        return 1
    try:
        return int(r.get("rc", "1")) & 255
    except ValueError:
        return 1


def _rec_path(code, home=None):
    return activity.rec_path(code) if home is None else os.path.join(home, "runs", code + ".rec")


def _next_code(r, visited, home=None):
    nxt = (r.get("next") or "").strip().lower()
    if not nxt or nxt in visited:
        return ""
    return nxt if os.path.exists(_rec_path(nxt, home)) else ""


def _is_agy(r):
    return r.get("kind") == "agy" or (r.get("kind") == "review" and r.get("reviewer") == "agy")


def _progressed(prev, cur, dt):
    """两次采样（进程号 -> CPU 秒）之间有没有进展：进程有增减，或有进程用了 3% 以上的 CPU。"""
    need = max(0.2, 0.03 * dt)
    return set(cur) != set(prev) or any(c - prev.get(p, 0.0) >= need for p, c in cur.items())


def wait_run(code, again=False, stream=None, err_stream=None, home=None, lang="en"):
    """等待某个运行（及 next= 串联的整条链）结束或长时间没动静（返回 75）。"""
    cur_lang = i18n.resolve_lang(lang)
    code = (code or "").strip().lower()
    err_out = stream if err_stream is None else err_stream
    if not code:
        msg = i18n.t("cli.err.usage", cur_lang, usage="agyctl wait <id>") if cur_lang == "zh" else "Usage: agy-wait.sh <id>"
        _write(err_out, msg + "\n")
        return 2
    rp = _rec_path(code, home)
    r = session.load(rp)
    if not r:
        msg = i18n.t("cli.stop.not_found", cur_lang, code=code) if cur_lang == "zh" else f"{code} not found (run agyctl list)"
        _write(err_out, msg + "\n")
        return 2
    visited = {code}
    if again:
        # 续等时先顺着 next= 走到链上最新一环（防环）
        while True:
            nxt = _next_code(r, visited, home)
            if not nxt:
                break
            visited.add(nxt)
            code = nxt
            rp = _rec_path(code, home)
            r = session.load(rp)
    out = r.get("out", "")
    pos = 0
    if again:
        if "end" in r or not activity.running(r.get("pid", "")):
            msg = i18n.t("cli.wait.already_done", cur_lang, code=code) if cur_lang == "zh" else f"{code} has already finished. Last output:"
            _write(stream, msg + "\n")
            for x in tail(out, 12) if out else []:
                _write(stream, x + "\n")
            return finished(code, rp, "", 0, stream=stream, lang=cur_lang)
        try:
            with open(out, "rb") as f:
                data = f.read()
            pos = data.rfind(b"\n") + 1  # 从最后一个完整行之后接着转发
        except OSError:
            pos = 0
        msg = (
            i18n.t("cli.wait.waiting", cur_lang, code=code, batch=r.get("batch", "?"))
            if cur_lang == "zh"
            else f"Waiting for {code} (batch {r.get('batch', '?')}) until finished or idle."
        )
        _write(stream, msg + "\n")
    start = time.time()
    moved = start  # 进程最后一次有动静（CPU、进程增减、网络）的时间
    prev, prev_at = None, start
    tick = start  # 上一轮的时刻，用来认出电脑刚睡醒
    last_net = None
    net_at = 0.0
    net_note = "not checked (quiet period still short)"
    while True:
        if out:
            pos = forward(out, pos, stream=stream)
        r = session.load(rp)
        r["code"] = code
        nxt = _next_code(r, visited, home)
        if nxt:
            nrp = _rec_path(nxt, home)
            nr = session.load(nrp)
            new_out = nr.get("out", "")
            if out and new_out != out:
                pos = forward(out, pos, final=True, stream=stream)
                pos = 0
            out = new_out
            visited.add(nxt)
            code, rp, r = nxt, nrp, nr
            prev, prev_at = None, time.time()
            last_net, net_at = None, 0.0
            continue
        pid = r.get("pid", "")
        if not session.alive(pid):
            # 退出前再看一次是否刚写入 next=
            r = session.load(rp)
            nxt = _next_code(r, visited, home)
            if nxt:
                continue
            return finished(code, rp, out, pos, stream=stream, lang=cur_lang)
        now = time.time()
        if now - tick > max(60.0, POLL * 3):
            moved = now  # 两轮隔这么久是电脑睡着了：睡着的时间不算没动静，醒来重新计时
        tick = now
        runs = activity.load_runs()
        workers = activity.live_workers(r, runs)
        is_agy = _is_agy(r)
        plist = activity.procs([x.get(k, "") for x in [r] + workers for k in ("pid", "agy_pid")])
        cur = {p: c for p, c, _ in plist}
        busy = False
        if is_agy:
            # 只看没结束的步骤里那些命令进程有没有进展：死锁的命令、丢了结束标记的步骤不能一直算忙
            cmds = None if any(not _is_agy(k) for k in workers) else activity.command_pids([r] + workers)
            busy = cmds is None
            cur = {p: cur.get(p, 0.0) for p in cmds or ()}
        if prev is not None and _progressed(prev, cur, now - prev_at):
            moved = now
        prev, prev_at = cur, now
        t = max(activity.last_activity(r, runs), moved, start)
        if busy or activity.waiting_for(r) or any(activity.waiting_for(k) for k in workers):
            t = now
        quiet = now - t
        if not is_agy and quiet >= activity.IDLE / 2 and now - net_at >= 60:
            # 非 agy 工具每分钟看一次网络；agy 只看流式输出、步骤和它跑的命令有没有进展
            net_at = now
            n = activity.net_in(list(cur))
            if n is None:
                net_note = "unavailable for these processes"
            elif last_net is None:
                net_note = "connected (first sample, no delta yet)"
            elif n > last_net:
                moved, quiet = time.time(), 0
                net_note = "receiving data"
            else:
                net_note = "connected, no new data recently"
            last_net = n
        elif is_agy:
            net_note = "skipped for agy (stream, steps and command progress only)"
        if quiet >= activity.IDLE:
            confirm(r, runs, quiet, plist, net_note, stream=stream, lang=cur_lang)
            return CONFIRM
        time.sleep(POLL)


def _file_sig(paths):
    sig = []
    for p in paths:
        try:
            st = os.stat(p)
            sig.append((p, st.st_mtime_ns, st.st_size))
        except OSError:
            sig.append((p, 0, 0))
    return tuple(sig)


def _read_steps_from_dir(runs_dir, code):
    import json
    items, order = {}, []
    try:
        with open(os.path.join(runs_dir, code + ".steps"), encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                i = e.get("i")
                if i not in items:
                    items[i] = {}
                    order.append(i)
                items[i].update(e)
    except OSError:
        pass
    return [items[i] for i in order]


def _guard_env_float(key, default_val):
    raw = str(os.environ.get(key, "")).strip()
    if raw:
        try:
            v = float(raw)
            if v > 0:
                return v
        except ValueError:
            pass
    return float(default_val)


def stall_limit():
    return _guard_env_float("AGY_STALL_SEC", 360.0)


def format_stall_label(sec=None):
    val = stall_limit() if sec is None else float(sec)
    rounded = int(round(val))
    if val >= 60.0 and abs(val - rounded) < 1e-6:
        m, s = divmod(rounded, 60)
        return f"{m} 分钟" if s == 0 else f"{m} 分 {s} 秒"
    if abs(val - rounded) < 1e-6:
        return f"{rounded} 秒"
    return f"{val:g} 秒"


def exec_with_guard(out_json, runs_dir, code, log_path, cmd_argv, stall_sec=None, poll_sec=None):
    """运行 agy | stream.py 管道并监控无动静卡死（仅 agy 用，默认 6 分钟；睡眠时间不算）。

    没有命令在跑、不在排队/等重活/等内存/等限流、也不在等仍活着的后台任务且无动静超过 stall_sec，
    就只停掉 agy 子进程并返回 124，交由外层等网通后续接。"""
    import gate
    if not cmd_argv:
        return 2
    stall_lim = stall_limit() if stall_sec is None else float(stall_sec)
    poll = _guard_env_float("AGY_GUARD_POLL", min(5.0, max(0.05, stall_lim / 4.0))) if poll_sec is None else float(poll_sec)
    stream_py = os.path.join(os.path.dirname(os.path.abspath(__file__)), "stream.py")
    rec_file = os.path.join(runs_dir, code + ".rec")
    steps_file = os.path.join(runs_dir, code + ".steps")
    beat_file = os.path.join(runs_dir, code + ".beat")
    watch_paths = (rec_file, steps_file, beat_file, log_path)
    home_dir = os.path.dirname(os.path.abspath(runs_dir))

    log_fp = open(log_path, "ab")
    agy_proc = None
    stream_proc = None
    stop_sig = [0]
    old_handlers = {}

    def _on_sig(signum, _frame):
        stop_sig[0] = signum

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            old_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _on_sig)
        except (ValueError, OSError):
            pass

    def _stop_agy(proc):
        if not proc or proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except OSError:
            try:
                proc.terminate()
            except OSError:
                return
        end_t = time.time() + 3.0
        while time.time() < end_t and proc.poll() is None:
            time.sleep(0.05)
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                try:
                    proc.kill()
                except OSError:
                    pass
            try:
                proc.wait(timeout=3.0)
            except Exception:
                pass

    try:
        agy_proc = subprocess.Popen(
            cmd_argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=log_fp,
            start_new_session=True,
        )
        stream_proc = subprocess.Popen(
            [sys.executable, "-I", stream_py, out_json, runs_dir, code],
            stdin=agy_proc.stdout,
        )
        # 父进程关闭 stdout 写端引用，确保 agy 退出时 stream.py 立刻看到 EOF
        agy_proc.stdout.close()
        # 登记里的 pid 是外层脚本；30 分钟提醒要从 agy 本身往下找它跑的命令
        if os.path.exists(rec_file):
            try:
                with open(rec_file, "a", encoding="utf-8") as f:
                    f.write(f"agy_pid={agy_proc.pid}\n")
            except OSError:
                pass

        active_quiet = 0.0
        prev_sig = _file_sig(watch_paths)
        prev_wall = time.time()
        sleep_cap = max(60.0, poll * 3.0)
        stalled = False

        while True:
            if stop_sig[0]:
                _stop_agy(agy_proc)
                return 128 + stop_sig[0]
            rc = agy_proc.poll()
            if rc is not None:
                break
            # 小步睡：agy 一退出、或收到停止信号就往下走，不等满一个间隔
            nap_end = time.monotonic() + poll
            while not stop_sig[0] and agy_proc.poll() is None:
                left = nap_end - time.monotonic()
                if left <= 0:
                    break
                time.sleep(min(0.25, left))
            if stop_sig[0]:
                continue
            rc = agy_proc.poll()
            if rc is not None:
                break
            now_wall = time.time()
            wall_dt = max(0.0, now_wall - prev_wall)
            prev_wall = now_wall

            cur_sig = _file_sig(watch_paths)
            moved = cur_sig != prev_sig
            prev_sig = cur_sig

            # 只看两样：有没有新的流式输出（watch_paths 变更），以及有没有命令进程/排队/后台任务。
            # 常驻插件进程（如 MCP）、零星 CPU、网络字节，和没有命令进程的未结束步骤都不算。
            r_cur = session.load(rec_file)
            r_cur["code"] = code
            step_list = _read_steps_from_dir(runs_dir, code)
            runs_all = []
            try:
                for fn in os.listdir(runs_dir):
                    if fn.endswith(".rec"):
                        item = session.load(os.path.join(runs_dir, fn))
                        item["code"] = fn[:-4]
                        runs_all.append(item)
            except OSError:
                runs_all = []

            busy = activity.has_active_work(
                r_cur, runs=runs_all, step_list=step_list, log_file=log_path,
                agy_pid=agy_proc.pid, runs_dir=runs_dir,
            )
            if not busy and gate.quota_state(home=home_dir):
                # 仅在等待限流期间豁免
                qs = gate.quota_state(home=home_dir)
                if qs and qs["phase"] == "wait" and str(r_cur.get("wait") or "").startswith("quota:"):
                    busy = True

            if moved or busy:
                active_quiet = 0.0
                continue

            # 电脑睡眠跳变不计入无动静时长
            if wall_dt <= sleep_cap:
                active_quiet += min(wall_dt, poll + 5.0)
            if active_quiet >= stall_lim:
                try:
                    log_fp.write(
                        f"\nAGY_STALL: model idle for {int(active_quiet)}s (no active command/queue/bg task)\n".encode("utf-8")
                    )
                    log_fp.flush()
                except OSError:
                    pass
                _stop_agy(agy_proc)
                stalled = True
                break

        if stream_proc is not None:
            try:
                stream_proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                stream_proc.kill()
                stream_proc.wait(timeout=3)
        if stalled:
            return 124
        return agy_proc.returncode if agy_proc is not None else 1
    finally:
        for sig, handler in old_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
        if stream_proc is not None and stream_proc.poll() is None:
            try:
                stream_proc.wait(timeout=5)
            except Exception:
                try:
                    stream_proc.kill()
                except OSError:
                    pass
        try:
            log_fp.close()
        except OSError:
            pass


def main(argv=None):
    raw = sys.argv[1:] if argv is None else argv
    if raw and raw[0] == "--stall-label":
        print(format_stall_label())
        return 0
    if raw and raw[0] == "--exec-guard":
        out_json = runs_dir = code = log_path = ""
        cmd_argv = []
        i = 1
        while i < len(raw):
            a = raw[i]
            if a == "--":
                cmd_argv = raw[i + 1 :]
                break
            if a == "--json" and i + 1 < len(raw):
                out_json = raw[i + 1]; i += 2
            elif a == "--runs" and i + 1 < len(raw):
                runs_dir = raw[i + 1]; i += 2
            elif a == "--code" and i + 1 < len(raw):
                code = raw[i + 1]; i += 2
            elif a == "--log" and i + 1 < len(raw):
                log_path = raw[i + 1]; i += 2
            else:
                i += 1
        if not (out_json and runs_dir and code and log_path and cmd_argv):
            sys.stderr.write("Usage: watch.py --exec-guard --json <f> --runs <d> --code <c> --log <l> -- <cmd...>\n")
            return 2
        return exec_with_guard(out_json, runs_dir, code, log_path, cmd_argv)
    args = [a.strip() for a in raw if a.strip()]
    again = "--again" in args
    args = [a for a in args if a.lower() not in ("--again", "wait")]
    if not args:
        print("Usage: agy-wait.sh <id>")
        return 2
    return wait_run(args[0], again=again)


if __name__ == "__main__":
    sys.exit(main())
