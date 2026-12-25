"""读 agy --output-format stream-json 的输出（agy-run.sh 用管道接过来）。
- 一开始拿到会话 ID 就记进登记，批次的 .json 还没有时先写一份只含会话 ID 的，中途被打断也能续接；
- 每开始、结束一个工具步骤，记一行到 runs/<编号>.steps，查状态时能看到 agy 正在干啥、上一步结果；
- 发现调用自带子代理（subagent、swarm、workflow、teamwork）就记下次数；
- 每一步的命令原文、输出和改动写进 runs/<编号>.detail，给 agyctl 的步骤详情页看（见 stepstore.py）；
- 上下文压缩了几次还没动过一处代码，就留话提醒它先动手（见 nudge）；
- 最后的结果原样写成批次的 .json，内容和以前 --output-format json 一样，记账照旧。
用法：python3 -I stream.py <批次.json> <runs 目录> <编号>"""
import hashlib
import json
import os
import re
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cmdparse  # noqa: E402
import stepstore  # noqa: E402

KEYS = ("CommandLine", "Command", "Path", "AbsolutePath", "TargetFile", "File", "Query", "Pattern", "Url", "Uri")
SUBAGENT = ("subagent", "swarm", "workflow", "teamwork")
_NON_TEXT_STEPS = ("tool", "thinking", "thought", "reasoning", "system", "user")
_TODO_DONE_STATES = ("done", "completed", "skipped", "failed")
_TODO_DOING_STATES = ("in_progress", "doing", "active")
IDLE_COMPACTS = 3  # 每压缩这么多次看一眼，还一处没改就提醒一次


def _map_todo_state(raw_state):
    s = str(raw_state or "").strip().lower()
    if s in _TODO_DONE_STATES:
        return "done"
    if s in _TODO_DOING_STATES:
        return "doing"
    return "todo"


def _extract_todo_items(su):
    info = su.get("tool_info") or {}
    name = str(su.get("tool_name") or info.get("name") or "").strip().lower()
    if name != "update_steps" and not name.endswith("_update_steps"):
        return None
    params = info.get("parameters")
    if isinstance(params, str):
        try:
            params = json.loads(params)
        except ValueError:
            return None
    if not isinstance(params, dict):
        return None
    raw_steps = params.get("steps")
    if not isinstance(raw_steps, list):
        for alt in ("items", "todos"):
            if isinstance(params.get(alt), list):
                raw_steps = params.get(alt)
                break
    if not isinstance(raw_steps, list):
        return None
    items = []
    for entry in raw_steps:
        if not isinstance(entry, dict):
            continue
        raw_text = entry.get("title")
        if not raw_text:
            raw_text = entry.get("text") or entry.get("content") or ""
        text = " ".join(str(raw_text).split())
        if not text:
            continue
        raw_status = entry.get("status") if "status" in entry else entry.get("state")
        items.append({"text": text, "state": _map_todo_state(raw_status)})
    return items


def _write_todo(runs, code, items):
    todo_path = os.path.join(runs, code + ".todo")
    payload = {"t": int(time.time()), "items": items}
    put(todo_path, json.dumps(payload, ensure_ascii=False))


def append(path, line):
    with open(path, "a", encoding="utf-8") as f:
        f.write(line + "\n")


def put(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def short(s, n):
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 3] + "..."


def _basename_short(path):
    p = str(path or "").strip().strip("'\"")
    if not p:
        return ""
    return os.path.basename(p.rstrip("/")) or p


def _format_multi_items(items, max_head=100):
    uniq = []
    for x in items:
        s = " ".join(str(x or "").split())
        if s and s not in uniq:
            uniq.append(s)
    if not uniq:
        return ""
    head = short(uniq[0], max_head)
    if len(uniq) == 1:
        return head
    return f"{head} (+{len(uniq) - 1})"


def _extract_search_target(params):
    if not isinstance(params, dict):
        return ""
    qs = params.get("queries")
    if isinstance(qs, list):
        pats = []
        for q in qs:
            if isinstance(q, dict):
                val = q.get("pattern") or q.get("query") or q.get("Pattern") or q.get("Query")
                if isinstance(val, str) and val.strip():
                    pats.append(val.strip())
        if pats:
            return _format_multi_items(pats, max_head=100)
    for k in ("Query", "query", "Pattern", "pattern"):
        v = params.get(k)
        if isinstance(v, str) and v.strip():
            return short(v.strip(), 100)
    return ""


def _extract_edit_targets(params):
    if not isinstance(params, dict):
        return ""
    edits = params.get("edits")
    if isinstance(edits, list):
        names = []
        for item in edits:
            if isinstance(item, dict):
                p = item.get("path") or item.get("Path") or item.get("file") or item.get("TargetFile")
                b = _basename_short(p)
                if b:
                    names.append(b)
        if names:
            return _format_multi_items(names, max_head=100)
    return ""


def _extract_list_paths(params):
    if not isinstance(params, dict):
        return ""
    names = []
    for key in ("paths", "outlines"):
        vals = params.get(key)
        if isinstance(vals, list):
            for p in vals:
                if isinstance(p, str) and p.strip():
                    names.append(_basename_short(p))
    slices = params.get("slices")
    if isinstance(slices, list):
        for s in slices:
            if isinstance(s, dict) and isinstance(s.get("path"), str):
                names.append(_basename_short(s["path"]))
    lr = params.get("lineRanges")
    if isinstance(lr, list):
        for item in lr:
            if isinstance(item, str) and ":" in item:
                names.append(_basename_short(item.split(":", 1)[0]))
    if names:
        return _format_multi_items(names, max_head=100)
    return ""


def _extract_run_checks(params):
    if not isinstance(params, dict):
        return ""
    cmds = params.get("commands")
    if isinstance(cmds, list):
        items = []
        for c in cmds:
            if isinstance(c, dict):
                nm = c.get("name")
                cmd = c.get("command")
                if isinstance(nm, str) and nm.strip():
                    items.append(nm.strip())
                elif isinstance(cmd, str) and cmd.strip():
                    cleaned = cmdparse.clean_command(cmd, 100)
                    if cleaned:
                        items.append(cleaned)
        if items:
            return _format_multi_items(items, max_head=100)
    return ""


def describe(su):
    info = su.get("tool_info") or {}
    name = su.get("tool_name") or info.get("name") or "工具"
    params = info.get("parameters") or {}
    low = name.lower()
    tail_tool = low.split("_")[-1] if low.startswith("mcp_") and "_" in low else low
    if tail_tool in ("run_command", "command") and isinstance(params, dict):
        raw_cmd = params.get("CommandLine") or params.get("Command") or ""
        if isinstance(raw_cmd, str) and raw_cmd.strip():
            # 先剥外壳并去除环境变量赋值（防泄漏口令），再截断
            cleaned = cmdparse.clean_command(raw_cmd, 140)
            return name, short("$ " + cleaned, 140) if cleaned else "$ "
    if isinstance(params, dict):
        if tail_tool == "run_checks" or low.endswith("_run_checks"):
            target = _extract_run_checks(params)
            if target:
                return name, short(f"{name} {target}", 140)
        if "search" in tail_tool or tail_tool in ("grep_search", "find_by_name", "batch_search", "search_web"):
            target = _extract_search_target(params)
            if target:
                return name, short(f"{name} {target}", 140)
        if tail_tool in ("apply_edits", "edits"):
            target = _extract_edit_targets(params)
            if target:
                return name, short(f"{name} {target}", 140)
        if tail_tool in ("quick_outline", "read_slices", "outline", "slices"):
            target = _extract_list_paths(params)
            if target:
                return name, short(f"{name} {target}", 140)
    arg = ""
    if isinstance(params, dict):
        for k in KEYS:
            if isinstance(params.get(k), str) and params[k].strip():
                arg = params[k]
                break
        else:
            for v in params.values():
                if isinstance(v, str) and v.strip():
                    arg = v
                    break
    if name == "run_command" and arg:
        cleaned = cmdparse.clean_command(arg, 140)
        return name, short("$ " + cleaned, 140) if cleaned else "$ "
    return name, short(f"{name} {arg}".strip(), 140)


def test_mark(su):
    """跑命令的步骤顺手记下是不是在跑测试、点了哪些测试文件，交活前自查用。只记文件名：命令原文可能带口令。"""
    info = su.get("tool_info") or {}
    name = (su.get("tool_name") or info.get("name") or "").lower()
    if not name.endswith(("run_command", "command", "run_checks")):
        return {}
    try:
        text = json.dumps(info.get("parameters") or {}, ensure_ascii=False)
    except (TypeError, ValueError):
        return {}
    if not cmdparse.runs_tests(text):
        return {}
    files = cmdparse.test_files(text)[:60]
    return {"test": 1, "tests": files} if files else {"test": 1}


_READ_TOOL_RE = re.compile(r"(?:^|_)(?:read|view|list|search|find|outline|slices|fetch)(?:_|$)|^manage_task$")


def write_mark(su):
    """问答是只读的：记下这一步有没有可能写过东西（w=1）。期间仓库变了，就靠它分清是问答改的还是别人改的。"""
    info = su.get("tool_info") or {}
    name = (su.get("tool_name") or info.get("name") or "").lower()
    if name.endswith(("run_command", "command")):
        params = info.get("parameters") or {}
        return {"w": 0 if cmdparse.reads_only(params.get("CommandLine") or params.get("Command")) else 1}
    return {"w": 0 if _READ_TOOL_RE.search(name) else 1}


def last_line(output):
    if not isinstance(output, str):
        return ""
    for line in reversed(output.splitlines()):
        if line.strip():
            return short(line, 100)
    return ""


def _extract_event_text(obj):
    if not isinstance(obj, dict):
        return "", False
    for key in ("delta", "text_delta"):
        v = obj.get(key)
        if isinstance(v, str) and v:
            return v, True
    for key in ("text", "content", "message", "response"):
        v = obj.get(key)
        if isinstance(v, str) and v:
            return v, False
        if isinstance(v, dict):
            sub, is_d = _extract_event_text(v)
            if sub:
                return sub, is_d
    return "", False


def _rec_value(rec, key):
    """登记里某个键最后一次写的值，没有就是空串。"""
    try:
        with open(rec, encoding="utf-8", errors="replace") as f:
            vals = [ln.split("=", 1)[1].strip() for ln in f if ln.startswith(key + "=")]
    except OSError:
        return ""
    return vals[-1] if vals else ""


def _budget(rec):
    """登记里写的单批用量上限，没有就是不限。"""
    val = _rec_value(rec, "budget")
    return int(val) if val.isdigit() else 0


def wrap_up(runs, code, used, budget):
    """这一批用量过了上限：留话让它收尾，不强行停掉，免得没提交的改动白做。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import tell
    append(os.path.join(runs, code + ".rec"), f"over_budget={used}")
    tell.send_message(
        code,
        f"用量上限：这一批已经用了 {used // 10000} 万 token，上限是 {budget // 10000} 万。"
        "把手上这一项做完、测试通过就提交，不要再开新的项；没做的写进汇报第 6 项，然后结束。",
        who={}, source="agyctl", home=os.path.dirname(os.path.abspath(runs)),
    )


def tree_state(root):
    """工作目录现在的样子（提交到哪、改了什么）压成一小串，拿来比有没有动过；读不出来是空串。"""
    out = b""
    for args in (["rev-parse", "HEAD"], ["status", "--porcelain"], ["diff", "HEAD", "--shortstat"]):
        try:
            p = subprocess.run(["git", "-C", root, *args], capture_output=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return ""
        if p.returncode:
            return ""
        out += p.stdout + b"\0"
    return hashlib.sha1(out).hexdigest()[:12]


def nudge(runs, code, times):
    """压缩好几次还一处没改：前面读的都丢了，再通读还是会丢。留话让它从第一项做起。"""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import tell
    append(os.path.join(runs, code + ".rec"), f"nudged={int(time.time())}")
    tell.send_message(
        code,
        f"先动手：上下文已经压缩了 {times} 次，还一处没改。压缩会丢掉前面读的内容，再通读一遍还是会丢。"
        "现在只看第一项要改的文件，改完、测过就提交，再看第二项。这一批本来就不用改代码的，不用管这条。",
        who={}, source="agyctl", home=os.path.dirname(os.path.abspath(runs)),
    )


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    out_json, runs, code = args[:3]
    rec = os.path.join(runs, code + ".rec")
    steps = os.path.join(runs, code + ".steps")
    started = {}
    compact_steps = set()
    subs = 0
    text_steps = {}
    last_text_idx = None
    last_msg = ""
    last_todo = None
    beat, beat_at = os.path.join(runs, code + ".beat"), 0.0
    marks = write_mark if code.startswith("q") else test_mark  # 问答看有没有写过，干活看测了哪些
    used = {}  # 每一步的用量（不含缓存读），和记账一个口径
    budget = _budget(rec)
    root = _rec_value(rec, "root")
    # 断网续接会重新进来，开工时的样子以第一次记的为准
    untouched = _rec_value(rec, "tree")
    if root and not untouched:
        untouched = tree_state(root)
        if untouched:
            append(rec, "tree=" + untouched)
    store = stepstore.Store(runs, code, root)
    for raw in iter(sys.stdin.buffer.readline, b""):
        # 心跳：agy 还在吐东西（哪怕只是思考过程）就每 10 秒碰一下 runs/<编号>.beat，等它的脚本据此知道它没卡住
        if time.time() - beat_at >= 10:
            beat_at = time.time()
            try:
                with open(beat, "a"):
                    os.utime(beat, None)
            except OSError:
                pass
        try:
            ev = json.loads(raw)
        except Exception:
            continue
        try:
            kind = ev.get("event")
            if kind == "init":
                conv = ev.get("conversation_id") or (ev.get("init") or {}).get("conversation_id")
                if conv:
                    append(rec, "conv=" + conv)
                    if not os.path.exists(out_json):
                        put(out_json, json.dumps({"conversation_id": conv}))
            elif kind == "step_update":
                su = ev.get("step_update") or {}
                stype = str(su.get("step_type") or "").lower()
                tok = (su.get("usage") or {}).get("total_tokens")
                if tok and su.get("state") == "DONE":
                    store.used(su["usage"])
                if budget and isinstance(tok, (int, float)):
                    used[su.get("step_index")] = int(tok)
                    if sum(used.values()) > budget:
                        wrap_up(runs, code, sum(used.values()), budget)
                        budget = 0
                if stype == "checkpoint" and su.get("state") == "DONE":
                    cidx = str(su.get("step_index"))
                    if cidx not in compact_steps:
                        compact_steps.add(cidx)
                        append(rec, f"compact={int(time.time())}")
                        if untouched and len(compact_steps) % IDLE_COMPACTS == 0:
                            if tree_state(root) == untouched:
                                nudge(runs, code, len(compact_steps))
                            else:
                                untouched = ""  # 动过手了，不用再看
                    continue
                if stype != "tool":
                    if stype and stype not in _NON_TEXT_STEPS:
                        txt, is_delta = _extract_event_text(su)
                        if txt:
                            tidx = str(su.get("step_index", f"msg-{len(text_steps)}"))
                            if is_delta and tidx in text_steps:
                                text_steps[tidx] += txt
                            else:
                                text_steps[tidx] = txt
                            last_text_idx = tidx
                            last_msg = text_steps[tidx]
                    continue
                idx, state = str(su.get("step_index")), su.get("state")
                if state in ("ACTIVE", "DONE"):
                    todo_items = _extract_todo_items(su)
                    if todo_items:
                        todo_path = os.path.join(runs, code + ".todo")
                        if todo_items != last_todo or not os.path.exists(todo_path):
                            _write_todo(runs, code, todo_items)
                            last_todo = todo_items
                name, desc = describe(su)
                if state == "ACTIVE":
                    if idx not in started:
                        if any(w in name.lower() for w in SUBAGENT):
                            subs += 1
                            desc = "[子代理] " + desc
                        started[idx] = desc
                        append(steps, json.dumps({"i": idx, "t": int(time.time()), "d": desc, **marks(su)}, ensure_ascii=False))
                        store.started(idx, su)
                    elif desc != started[idx] and started[idx].count(" ") == 0:
                        # 第一次只拿到工具名，参数后到：补上说明
                        started[idx] = desc
                        append(steps, json.dumps({"i": idx, "d": desc, **marks(su)}, ensure_ascii=False))
                        store.started(idx, su)
                elif state in ("DONE", "ERROR"):
                    dur = su.get("duration_seconds")
                    info = su.get("tool_info") or {}
                    if state == "ERROR":
                        # 失败的步骤也算结束，不然「正在干什么」会一直停在它上面；原因写在报错的第一行
                        err = info.get("error")
                        msg = str((err.get("message") if isinstance(err, dict) else err) or "").strip()
                        done = {"i": idx, "e": int(time.time()), "o": last_line(msg.split("\n")[0]), "x": 1}
                    else:
                        done = {"i": idx, "e": int(time.time()), "o": last_line(info.get("output"))}
                        exit_code = stepstore.split_exit(info.get("output"))[0]
                        if exit_code is not None:
                            done["c"] = exit_code
                    if isinstance(dur, (int, float)):
                        done["s"] = round(dur)
                    if idx not in started:
                        started[idx] = desc
                        done["d"] = desc
                    append(steps, json.dumps(done, ensure_ascii=False))
                    store.finished(idx, su)
            elif kind in ("assistant", "message", "text"):
                txt, is_delta = _extract_event_text(ev)
                if txt:
                    last_msg = (last_msg + txt) if is_delta else txt
            elif kind == "result":
                r = ev.get("result")
                if isinstance(r, dict):
                    final_last = text_steps.get(last_text_idx, last_msg) if last_text_idx is not None else last_msg
                    if final_last and final_last.strip() and "last_response" not in r:
                        r = dict(r)
                        r["last_response"] = final_last.strip()
                    put(out_json, json.dumps(r, ensure_ascii=False))
        except Exception:
            continue
    if subs:
        append(rec, f"subagents={subs}")


if __name__ == "__main__":
    main()
