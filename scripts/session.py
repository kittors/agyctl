"""当前是哪个 Claude Code 会话、算哪一组。agy 的脚本都靠它分组。

组就是主会话：侧边聊天、带着对话开出来的子会话，都算进原会话那组；全新开的子会话、终端里的 claude 自成一组。
认法：应用给侧边聊天设 CLAUDE_CODE_SIDE_CHAT=1，给子会话设 CLAUDE_CODE_CHILD_SESSION=1；
带着对话开出来的会话，对话记录（~/.claude/projects/*/<会话ID>.jsonl）第一行写着原会话的 ID。
每个会话跑 agy 脚本时登记到 AGY_HOME/sessions/<会话ID>（组、应用里的编号、类型），
这样别的会话能用应用里的编号查到它，侧边聊天的侧边聊天也能顺着认到主会话。

直接运行时输出一行，用 | 分隔：组|发起的会话|类型（side、child 或空）|应用里的编号|组的显示编号
"""
import glob
import os
import re
import sys
import time

HOME = os.environ.get("AGY_HOME") or os.path.expanduser("~/.local/state/agy")
SESS = os.path.join(HOME, "sessions")
PROJECTS = os.path.expanduser("~/.claude/projects")
SID_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z_-]{7,63}")
KIND_WORD = {"side": "side chat", "child": "child session"}
HOST_VARS = (
    ("claude", "CLAUDE_CODE_SESSION_ID"),
    ("codex", "CODEX_THREAD_ID"),
    ("antigravity", "ANTIGRAVITY_CONVERSATION_ID"),
)
NAMED_CLIENTS = ("claude", "codex", "antigravity")


def load(path):
    d = {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                k, sep, v = line.rstrip("\n").partition("=")
                if sep:
                    d[k] = v
    except OSError:
        pass
    return d


def alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except PermissionError:
        return True
    except (ValueError, OSError):
        return False


def origin(sid):
    """带着对话开出来的会话，返回原会话的 ID；自己就是源头或找不到记录时返回空。"""
    if not SID_RE.fullmatch(sid):
        return ""
    up = ""
    for p in glob.glob(os.path.join(PROJECTS, "*", sid + ".jsonl")):
        try:
            with open(p, encoding="utf-8", errors="replace") as f:
                first = f.readline(65536)
        except OSError:
            continue
        # 只取第一行里的 sessionId，别的字段一概不读
        m = re.search(r'"sessionId"\s*:\s*"([0-9A-Za-z_-]{8,64})"', first)
        s = m.group(1) if m else ""
        if not s or s == sid:
            return ""
        up = up or s
    return up


def group_of(sid, depth=0):
    """会话 sid 所在的组：登记过就用登记；带着对话开出来的就顺着往上找；否则就是它自己。"""
    known = load(os.path.join(SESS, sid)).get("group") if SID_RE.fullmatch(sid) else ""
    if known or depth >= 5:
        return known or sid
    up = origin(sid)
    return group_of(up, depth + 1) if up else sid


def remember(me):
    path = os.path.join(SESS, me["sid"])
    want = f"group={me['group']}\nhost={me['host']}\nkind={me['kind']}\nclient={me.get('client', '')}\n"
    try:
        with open(path, encoding="utf-8") as f:
            if f.read() == want:
                os.utime(path)  # 清理按最后使用时间算
                return
    except OSError:
        pass
    try:
        os.makedirs(SESS, exist_ok=True)
        tmp = f"{path}.{os.getpid()}"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(want)
        os.replace(tmp, path)
    except OSError:
        pass


def detect_client(env=None):
    """统一识别当前宿主与会话 ID：claude > codex > antigravity > terminal。"""
    cur = os.environ if env is None else env
    for client, var in HOST_VARS:
        raw = cur.get(var, "")
        if SID_RE.fullmatch(raw):
            return client, raw
    return "terminal", ""


def who(env=None, register=True):
    """当前会话：client 宿主，sid 会话 ID，host 应用里的编号，kind 是 side、child 或空，group 所在的组。"""
    cur = os.environ if env is None else env
    client, sid = detect_client(cur)
    if client == "claude":
        host = cur.get("CLAUDE_CODE_HOST_SESSION_ID", "").removeprefix("local_")
        if cur.get("CLAUDE_CODE_SIDE_CHAT") == "1":
            kind = "side"
        elif cur.get("CLAUDE_CODE_CHILD_SESSION") == "1":
            kind = "child"
        else:
            kind = ""
    else:
        host = ""
        kind = ""
    forced = cur.get("AGY_GROUP", "")  # agy 跑起来以后（含分身）沿用发起时算好的组
    if not sid:
        if forced and forced != "terminal":
            known_client = load(os.path.join(SESS, forced)).get("client", "") if SID_RE.fullmatch(forced) else ""
            return {"client": known_client, "sid": "", "host": "", "kind": "", "group": forced}
        return {"client": "terminal", "sid": "", "host": "", "kind": "", "group": forced or "terminal"}
    if forced:
        if forced == "terminal":
            c = "terminal"
        else:
            known = load(os.path.join(SESS, forced)) if SID_RE.fullmatch(forced) else {}
            c = known.get("client") or (client if forced == sid else "")
        return {"client": c, "sid": sid, "host": host, "kind": kind, "group": forced}
    up = origin(sid) if (client == "claude" and kind) else ""
    me = {"client": client, "sid": sid, "host": host, "kind": kind, "group": group_of(up) if up else sid}
    if register:
        remember(me)
    return me


def all_sessions(keep_days=30):
    """所有登记过的会话（会话 ID → 登记）；超过 keep_days 没用过的顺手清掉。"""
    out, now = {}, time.time()
    for p in glob.glob(os.path.join(SESS, "*")):
        name = os.path.basename(p)
        if not SID_RE.fullmatch(name):
            continue
        try:
            if now - os.path.getmtime(p) > keep_days * 86400:
                os.remove(p)
                continue
        except OSError:
            continue
        out[name] = load(p)
    return out


def label(gid, sessions=None, client=""):
    """组的显示编号：登记过宿主时标出宿主（如 codex 1a2b3c4d）；无宿主的老记录沿用前 8 位。"""
    if not gid or gid == "terminal":
        return "terminal"
    if sessions is not None:
        s = sessions.get(gid, {})
    else:
        s = load(os.path.join(SESS, gid)) if SID_RE.fullmatch(gid) else {}
    short_id = (s.get("host") or gid)[:8]
    c = client or s.get("client", "")
    if c in NAMED_CLIENTS:
        return f"{c} {short_id}"
    return short_id


def sender_label(sid, kind="", sessions=None, client=""):
    """派活人（插话来源或侧边聊天/子会话）的显示名，带宿主。"""
    if not sid or sid == "terminal":
        return "terminal"
    if sessions is not None:
        s = sessions.get(sid, {})
    else:
        s = load(os.path.join(SESS, sid)) if SID_RE.fullmatch(sid) else {}
    short_id = (s.get("host") or sid)[:8]
    c = client or s.get("client", "")
    if c in ("codex", "antigravity"):
        return f"{c} {short_id}"
    where = KIND_WORD.get(kind or s.get("kind", ""), "session")
    if c == "claude":
        return f"{where} {short_id} (claude)"
    return f"{where} {short_id}"


def source_label(me):
    """由 who() 返回值生成派活来源名。"""
    sid = (me or {}).get("sid", "")
    if not sid:
        return "terminal"
    sessions = {
        sid: {
            "host": me.get("host", ""),
            "kind": me.get("kind", ""),
            "client": me.get("client", ""),
        }
    }
    return sender_label(sid, me.get("kind", ""), sessions=sessions, client=me.get("client", ""))


def caller_label(env=None):
    """当前调用者的简短标识（不写入会话登记），供 heavy/gate 使用。"""
    me = who(env=env, register=False)
    return label(me["group"], client=me["client"])


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--label":
        print(caller_label())
    else:
        me = who()
        print("|".join([me["group"], me["sid"], me["kind"], me["host"], label(me["group"], client=me["client"]), me["client"]]))
