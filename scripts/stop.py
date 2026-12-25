"""停掉一次 agy 或 codex（看过确认请求、确认卡死后才用），连同它正在跑的分身。
提供不打印的 describe_target、stop_run 函数供 agyctl 复用。
登记里记下 stopped 和 stopped_by（是哪个会话、终端还是界面停的）；停完打印续接的命令，接着同一个会话做，已经做的不白费。分身的工作目录和分支都留着。
用法：stop.py <编号>"""
import os
import signal
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import activity  # noqa: E402
import i18n  # noqa: E402
import session  # noqa: E402


def send(pid, sig):
    """它自己是进程组的头就整组发（连同它跑的命令），不是就只发给它。"""
    try:
        pid = int(pid)
        if os.getpgid(pid) == pid:
            os.killpg(pid, sig)
        else:
            os.kill(pid, sig)
    except (ValueError, OSError):
        pass


def _rec_path(code, home=None):
    if home is None:
        return activity.rec_path(code)
    return os.path.join(home, "runs", code + ".rec")


def _load_runs(home=None):
    if home is None:
        return activity.load_runs()
    import glob
    out = []
    for p in glob.glob(os.path.join(home, "runs", "*.rec")):
        r = session.load(p)
        r["code"] = os.path.basename(p)[:-4]
        out.append(r)
    return out


def add(code, line, home=None):
    with open(_rec_path(code, home), "a", encoding="utf-8") as f:
        f.write(line + "\n")


def _is_reviewing_live(r, all_rs):
    """登记里可能已写 end=，但 review_state=running 且进程还活着（或有活着的审核子记录）时仍视为在跑。"""
    if r.get("review_state") == "running" and activity.running(r.get("pid", "")):
        return True
    code = r.get("code", "")
    return any(
        k.get("kind") == "review" and k.get("parent") == code and activity.running(k.get("pid", ""))
        for k in all_rs
    )


def _chain_targets(r, all_rs):
    """收集目标自身、在跑分身、在跑审核子记录以及顺着 next= 的在跑后续节点（带 visited 防环）。"""
    by_code = {k.get("code"): k for k in all_rs if k.get("code")}
    visited = {r["code"]}
    targets = []
    # 沿 next= 链收集仍在跑的后续记录
    cur_next = r.get("next", "")
    while cur_next and cur_next not in visited:
        visited.add(cur_next)
        nr = by_code.get(cur_next)
        if not nr:
            break
        if activity.running(nr.get("pid", "")) and ("end" not in nr or nr.get("review_state") == "running"):
            targets.append(nr)
        cur_next = nr.get("next", "")
    # 收集所有分身与审核子记录（包括链上各节点的）
    parent_codes = {r["code"], *(t["code"] for t in targets)}
    workers = [k for k in activity.live_workers(r, all_rs) if k.get("code") not in visited]
    for w in workers:
        visited.add(w["code"])
        targets.append(w)
    for k in all_rs:
        kc = k.get("code", "")
        if not kc or kc in visited:
            continue
        if k.get("parent") in parent_codes and activity.running(k.get("pid", "")) and (
            k.get("kind") == "review" or "end" not in k
        ):
            visited.add(kc)
            targets.append(k)
    return workers, targets


def describe_target(code, home=None, lang="en"):
    """检查目标是否可停并返回展示信息（不打印）。"""
    cur_lang = i18n.resolve_lang(lang)
    code = (code or "").strip().lower()
    if not code:
        return {"ok": False, "exit_code": 2, "already_stopped": False, "error": "Usage: agy-stop.sh <id>"}
    r = session.load(_rec_path(code, home))
    if not r:
        err = i18n.t("cli.stop.not_found", cur_lang, code=code) if cur_lang == "zh" else f"{code} not found (run agyctl list)"
        return {"ok": False, "exit_code": 2, "already_stopped": False, "error": err}
    r["code"] = code
    all_rs = _load_runs(home)
    workers, extra_targets = _chain_targets(r, all_rs)
    self_live = ("end" not in r and activity.running(r.get("pid", ""))) or _is_reviewing_live(r, all_rs)
    if not self_live and not extra_targets:
        err = i18n.t("cli.stop.already", cur_lang, code=code) if cur_lang == "zh" else f"{code} is already stopped."
        return {"ok": False, "exit_code": 0, "already_stopped": True, "error": err}
    now = time.time()
    try:
        since = float(r.get("run") or r.get("start") or now)
    except (TypeError, ValueError):
        since = now
    elapsed = max(0, int(now - since))
    return {
        "ok": True,
        "code": code,
        "run": r,
        "workers": workers,
        "extra_targets": extra_targets,
        "elapsed": elapsed,
        "elapsed_text": i18n.dur_hms(elapsed, cur_lang),
    }


def stop_run(code, home=None, timeout=15.0, lang="en", source=None):
    """停掉目标、正在跑的分身、审核子记录及 next= 后续链，不打印。返回结构化结果。source 是谁停的，不传就看当前会话。"""
    cur_lang = i18n.resolve_lang(lang)
    info = describe_target(code, home=home, lang=cur_lang)
    if not info["ok"]:
        return info
    code = info["code"]
    r = info["run"]
    workers = info["workers"]
    targets = [r] + list(info.get("extra_targets") or [])
    seen_pids = set()
    now = int(time.time())
    by = source or session.source_label(session.who(register=False))
    # 先全部记上 stopped 再发信号：agy-run.sh 靠它分清是用户要停，还是被 Claude Code 重启带停的
    for k in targets:
        add(k["code"], f"stopped_by={by}\nstopped={now}", home=home)
    for k in targets:
        pid = str(k.get("pid") or "").strip()
        if pid and pid not in seen_pids:
            seen_pids.add(pid)
            send(pid, signal.SIGTERM)
    deadline = time.time() + timeout
    while time.time() < deadline and any(activity.running(k.get("pid", "")) for k in targets):
        time.sleep(0.5)
    for k in targets:
        if activity.running(k.get("pid", "")):
            send(k.get("pid"), signal.SIGKILL)
    time.sleep(0.5)
    for k in targets:
        cur = session.load(_rec_path(k["code"], home))
        if cur.get("review_state") == "running":
            add(k["code"], "review_state=done", home=home)
        if "end" not in cur:
            add(k["code"], f"end={int(time.time())}", home=home)
            add(k["code"], "rc=137", home=home)
    names = ", ".join(f"{k['code']} ({k.get('name', '?')})" for k in workers)
    hint = activity.resume_hint(r)
    if cur_lang == "zh":
        lines = [
            i18n.t("cli.stop.done_forks", cur_lang, code=code, names=names)
            if names
            else i18n.t("cli.stop.done", cur_lang, code=code),
            i18n.t("cli.stop.resume", cur_lang, hint=hint),
        ]
        if names:
            lines.append(i18n.t("cli.stop.forks_kept", cur_lang))
    else:
        lines = [
            f"Stopped {code}" + (f" and forks {names}" if names else "") + ".",
            f"Resume: {hint}",
        ]
        if names:
            lines.append("Fork worktrees and branches were preserved for resume.")
    return {
        "ok": True,
        "code": code,
        "workers": workers,
        "resume_hint": hint,
        "lines": lines,
    }


def main(argv=None):
    raw = sys.argv[1:] if argv is None else argv
    args = [a.strip().lower() for a in raw if a.strip() and a.strip().lower() != "stop"]
    if not args:
        print("Usage: agy-stop.sh <id>")
        return 2
    res = stop_run(args[0])
    if not res["ok"]:
        print(res["error"])
        return res["exit_code"]
    for line in res["lines"]:
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
