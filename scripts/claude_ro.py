#!/usr/bin/env python3
"""用只读的 Claude 会话跑一次提示词，审核和出方案共用。提示词从标准输入读。

开头带的东西每个新会话都要按写缓存的价钱付一遍。默认会带上 CLAUDE.md、技能、插件、MCP 和全部工具的说明，
实测四万多 token；这里只留读文件的工具和一句系统提示，约三千五。
缓存用 5 分钟档：几轮之间隔不了那么久，写入比 1 小时档便宜。

用法：claude_ro.py --out <结果文件> --log <日志> (--session-id <ID> | --resume <ID>) [--beat <心跳文件>] [--model M] [--effort E] [--web]
标准输出一行，用制表符隔开：token（不含缓存读）、会话、缓存读、费用（美元）、请求次数；拿不到的写 ?。
退出码和 claude 一样。失败时不动结果文件，原因写进日志。"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time

READ_TOOLS = ("Read", "Grep", "Glob")
WEB_TOOLS = ("WebSearch", "WebFetch")
DENIED_TOOLS = ("Edit", "Write", "NotebookEdit", "Bash")
SYSTEM = "你只读代码和资料，不修改任何文件。按用户消息里的规则和格式做，用中文回答。"


def clean_env(env):
    """去掉老板会话带下来的内部变量（会话编号、推理强度等），登录凭据留着。"""
    out = {}
    for k, v in env.items():
        inner = k.startswith(("CLAUDE_CODE_", "CLAUDE_AGENT_SDK_")) or k == "CLAUDE_EFFORT"
        if inner and not any(t in k.upper() for t in ("TOKEN", "KEY", "AUTH", "CRED")):
            continue
        if k in ("AGY_CODE", "AGY_ROLE", "AGY_BATCH"):
            continue
        out[k] = v
    out.setdefault("FORCE_PROMPT_CACHING_5M", "1")
    return out


def build_cmd(a):
    tools = READ_TOOLS + (WEB_TOOLS if a.web else ())
    cmd = ["claude", "-p", "--permission-mode", "default"]
    if a.model:
        cmd += ["--model", a.model]
    if a.effort:
        cmd += ["--effort", a.effort]
    # 逐行输出才数得出请求了几次：结果里的 num_turns 把每次工具调用也算一轮
    cmd += ["--output-format", "stream-json", "--verbose"]
    cmd += ["--resume", a.resume] if a.resume else ["--session-id", a.session_id]
    cmd += ["--safe-mode", "--strict-mcp-config", "--system-prompt", SYSTEM, "--tools", *tools]
    cmd += ["--allowedTools", *tools, "--disallowedTools", *DENIED_TOOLS]
    return cmd


def _num(v):
    return v if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def read_stream(lines):
    """读 claude 逐行输出的 JSON，返回（结果那一行、请求次数、不是 JSON 的原文）。
    一次请求会拆成几条消息，编号相同，所以不同的编号有几个就是请求了几次。"""
    result, ids, other = None, set(), []
    for line in lines:
        line = line.decode("utf-8", "replace")
        try:
            obj = json.loads(line)
        except ValueError:
            obj = None
        if not isinstance(obj, dict):
            other.append(line)
        elif obj.get("type") == "assistant":
            ids.add((obj.get("message") or {}).get("id"))
        elif obj.get("type") == "result":
            result = obj
    return result, len(ids - {None}), "".join(other)


def beating(lines, path):
    """有输出就每 10 秒碰一下心跳文件。日志到结束才写，只看它的话，正常在读代码的也会显示成没动静。"""
    at = 0.0
    for line in lines:
        if path and time.time() - at >= 10:
            at = time.time()
            try:
                with open(path, "a"):
                    os.utime(path, None)
            except OSError:
                pass
        yield line


def summarize(obj, calls, other, sid):
    """取正文和用量；没有结果那一行就把原文当正文。"""
    info = {"text": other, "sid": sid, "tokens": "?", "cache_read": "?", "cost": "?", "calls": str(calls) if calls else "?"}
    if obj is None:
        return info
    info["text"] = obj["result"] if isinstance(obj.get("result"), str) else json.dumps(obj, ensure_ascii=False)
    if isinstance(obj.get("session_id"), str) and obj["session_id"].strip():
        info["sid"] = obj["session_id"].strip()
    u = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
    # 和 agy、codex 一个口径：缓存读单独记，不算进 token
    nums = [_num(u.get(k)) for k in ("input_tokens", "cache_creation_input_tokens", "output_tokens")]
    if any(n is not None for n in nums):
        info["tokens"] = str(int(sum(n or 0 for n in nums)))
    if _num(u.get("cache_read_input_tokens")) is not None:
        info["cache_read"] = str(int(u["cache_read_input_tokens"]))
    if _num(obj.get("total_cost_usd")) is not None:
        info["cost"] = f"{obj['total_cost_usd']:.2f}"
    return info


def main(argv=None):
    ap = argparse.ArgumentParser(add_help=False)
    ap.add_argument("--out", required=True)
    ap.add_argument("--log", required=True)
    ap.add_argument("--beat", default="")
    ap.add_argument("--model", default="")
    ap.add_argument("--effort", default="")
    ap.add_argument("--web", action="store_true")
    ap.add_argument("--session-id", default="")
    ap.add_argument("--resume", default="")
    a = ap.parse_args(argv)
    sid = a.resume or a.session_id
    with open(a.log, "a", encoding="utf-8") as log:
        try:
            p = subprocess.Popen(build_cmd(a), stdin=sys.stdin, stdout=subprocess.PIPE, stderr=log, env=clean_env(os.environ))
        except OSError as e:
            log.write(f"claude 启动失败：{e}\n")
            print(f"?\t{sid}\t?\t?\t?")
            return 127
        for s in (signal.SIGTERM, signal.SIGINT):
            signal.signal(s, lambda n, _f: p.send_signal(n))
        info = summarize(*read_stream(beating(p.stdout, a.beat)), sid)
        rc = p.wait()
        rc = rc if rc >= 0 else 128 - rc
        if sid and info["sid"] != sid:
            log.write(f"session id mismatch: expected={sid} actual={info['sid']}\nsession id: {info['sid']}\n")
        if rc == 0:
            tmp = f"{a.out}.tmp.{os.getpid()}"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(info["text"])
            os.replace(tmp, a.out)
        elif info["text"].strip():
            log.write("\n".join(info["text"].strip().splitlines()[-20:]) + "\n")
    print("\t".join(info[k] for k in ("tokens", "sid", "cache_read", "cost", "calls")))
    return rc


if __name__ == "__main__":
    sys.exit(main())
