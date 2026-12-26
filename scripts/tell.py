"""/agy 插话（tell）：给某个 agy 留话，它做完手上这一项、或者下次跑重活前会看到。
提供不打印的 send_message 函数供 agyctl 复用。
用法：tell.sh <编号> <内容…>；内容也可以从标准输入给。
哪个会话都能用：内容追加到它的插话文件（<状态目录>/<批次>.inbox.md），标明时间和来自哪个会话，不覆盖别人的插话。
回答提问、续接和验收仍由派它的会话做。"""
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import i18n  # noqa: E402
import session  # noqa: E402


def put_away(inbox, path):
    """看过的插话接到 <批次>.inbox.md.seen 后面，审核从那里看；path 是看过的那一份，收完就删。"""
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    with open(inbox + ".seen", "a", encoding="utf-8") as f:
        f.write(text)
    os.remove(path)


def notes(state, batch, code, runs):
    """<批次>.inbox.md 里的插话分成 (看过的, 没看过的)，每段是原文。跑重活前送到的已经挪去 .seen；
    干活的自己看过、忘了改名的还在这里，按步骤记录里它最后一次看的时间分。"""
    inbox = os.path.join(state, batch + ".inbox.md")
    try:
        with open(inbox, encoding="utf-8", errors="replace") as f:
            parts = [x for x in re.split(r"(?m)^(?=## \d\d-\d\d \d\d:\d\d from )", f.read()) if x.strip()]
        put = os.path.getmtime(inbox)
    except OSError:
        return [], []
    import selfcheck  # 只有真有插话时才用得着
    looked = max([s.get("t") or 0 for s in selfcheck.load_steps(os.path.join(runs, code + ".steps")) if not s.get("x")
                  and re.search(rf"read-inbox|/{re.escape(batch)}\.inbox\.md$", s.get("d") or "")] or [0])
    at = time.strftime("%m-%d %H:%M", time.localtime(looked)) if looked else ""
    old = [x for x in parts if put <= looked or x[3:14] < at]  # 和看的那次同一分钟的，算没看过
    return old, [x for x in parts if x not in old]


def waited(unread, now=None):
    """最早一段没看过的插话等了多少秒；看不出时间是 0。"""
    now = time.time() if now is None else now
    try:
        year = time.localtime(now).tm_year
        ago = [now - time.mktime(time.strptime(f"{y}-{unread[0][3:14]}", "%Y-%m-%d %H:%M")) for y in (year, year - 1)]
    except (IndexError, ValueError):
        return 0
    return max(0, ago[1] if ago[0] < -86400 else ago[0])  # 只记了月日：跨年时是去年写的


def send_message(code, text, who=None, source=None, home=None, lang="en"):
    """给某个在跑的 agy 追加插话，不打印。返回 ok、exit_code、message/error。"""
    cur_lang = i18n.resolve_lang(lang)
    code = (code or "").strip().lower()
    if not re.fullmatch(r"[ac]\d+", code):
        err = (
            i18n.t("cli.err.usage", cur_lang, usage="agyctl tell <id> <message>")
            if cur_lang == "zh"
            else "Usage: tell.sh <id> <message> (e.g. a12; run agyctl list)"
        )
        return {
            "ok": False,
            "code": code,
            "exit_code": 2,
            "error": err,
        }
    text = (text or "").strip()
    if not text:
        err = i18n.t("cli.tell.empty", cur_lang) if cur_lang == "zh" else "Message is empty."
        return {"ok": False, "code": code, "exit_code": 2, "error": err}
    if code.startswith("c"):
        err = (
            i18n.t("cli.tell.readonly", cur_lang, code=code)
            if cur_lang == "zh"
            else f"{code} is a read-only planner run and does not accept messages."
        )
        return {
            "ok": False,
            "code": code,
            "exit_code": 2,
            "error": err,
        }
    base = home or session.HOME
    r = session.load(os.path.join(base, "runs", code + ".rec"))
    if not r:
        err = (
            i18n.t("cli.tell.not_found", cur_lang, code=code)
            if cur_lang == "zh"
            else f"{code} not found (records older than 7 days are pruned; run agyctl list)."
        )
        return {
            "ok": False,
            "code": code,
            "exit_code": 1,
            "error": err,
        }
    if "end" in r:
        err = (
            i18n.t("cli.tell.finished", cur_lang, code=code)
            if cur_lang == "zh"
            else f"{code} has already finished; message will not be read. Resume it to continue."
        )
        return {
            "ok": False,
            "code": code,
            "exit_code": 1,
            "error": err,
        }
    if r.get("pid") and not session.alive(r["pid"]):
        err = (
            i18n.t("cli.tell.gone", cur_lang, code=code)
            if cur_lang == "zh"
            else f"{code} process is gone; message will not be read."
        )
        return {
            "ok": False,
            "code": code,
            "exit_code": 1,
            "error": err,
        }
    state, batch = r.get("state", ""), r.get("batch", "")
    if not batch or not os.path.isdir(state):
        err = (
            i18n.t("cli.tell.incomplete", cur_lang, code=code)
            if cur_lang == "zh"
            else f"{code} record is incomplete; inbox path not found."
        )
        return {
            "ok": False,
            "code": code,
            "exit_code": 1,
            "error": err,
        }
    me = session.who() if who is None else who
    if source:
        src = source
    elif me.get("sid"):
        src = session.source_label(me)
    else:
        src = "terminal"
    inbox = os.path.join(state, batch + ".inbox.md")
    if os.path.exists(inbox + ".read"):
        put_away(inbox, inbox + ".read")  # 干活的看完这一段又会改名成 .read，把上一份盖掉
    with open(inbox, "a", encoding="utf-8") as f:
        f.write(f"\n## {time.strftime('%m-%d %H:%M')} from {src}\n\n{text}\n")
    queued = bool(r.get("pid") and "run" not in r)
    msg = i18n.t("cli.tell.sent_queued" if queued else "cli.tell.sent", cur_lang, code=code)
    same_group = r.get("group") == me.get("group")
    note = "" if same_group else "Note: started by another group; replies, resume, and review belong to that session."
    return {
        "ok": True,
        "code": code,
        "queued": queued,
        "same_group": same_group,
        "inbox": inbox,
        "message": msg,
        "note": note,
    }


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    while args and args[0].strip().lower() == "tell":
        args.pop(0)
    code = args[0] if args else ""
    text = " ".join(args[1:]).strip()
    if not text and not sys.stdin.isatty():
        text = sys.stdin.read().strip()
    res = send_message(code, text)
    if not res["ok"]:
        print(res["error"])
        return res["exit_code"]
    print(res["message"])
    if res["note"]:
        print(res["note"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
