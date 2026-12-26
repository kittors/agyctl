"""流程闭环测试：plan.sh、check.py、review.sh、agy-run.sh 自动审核返工与 watch.py next= 链式等待。"""
import glob
import io
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import check as check_mod  # noqa: E402
import gate  # noqa: E402
import session  # noqa: E402
import watch  # noqa: E402


def _make_fake_agy_flow(bin_dir, rec_file):
    """支持干活、编排、审核三种场景的假 agy，通过环境变量或提示词区分行为。"""
    script = f"""#!/usr/bin/env python3
import json, os, sys, time

args = sys.argv[1:]
if "--help" in args or "-h" in args:
    print("Usage of agy:")
    print("  --effort  Reasoning effort (none|low|medium|high|xhigh|max)")
    print("  --model   Model")
    sys.exit(0)
if args and args[0] == "models":
    print("gemini-4-carbon-high\\tGemini 4 Carbon (High)")
    for m in ("gemini-helium-high", "gemini-helium-xhigh", "gemini-4-neon-medium", "gemini-4-neon-high", "gemini-4-neon-xhigh"):
        print(m + "\\t" + m)
    sys.exit(0)

if args and args[0] == "usage":
    print(json.dumps({{"command": {{"data": {{"groups": [{{"buckets": [{{"id": "gemini-5h", "remaining_fraction": 0.1, "reset_time": "2099-01-01T00:00:00Z"}}]}}]}}}}}}))
    sys.exit(0)

prompt = args[args.index("-p") + 1] if "-p" in args and args.index("-p") + 1 < len(args) else ""
rec = {json.dumps(rec_file)}
role_kind = "review" if "你是只读的独立审核员" in prompt else ("plan" if "你是只读的技术方案顾问" in prompt else "work")
cnt_file = rec + f".{{role_kind}}.count"
n = 1
if os.path.exists(cnt_file):
    try:
        n = int(open(cnt_file, encoding="utf-8").read().strip()) + 1
    except Exception:
        n = 1
with open(cnt_file, "w", encoding="utf-8") as cf:
    cf.write(str(n))

with open(rec, "a", encoding="utf-8") as f:
    f.write(json.dumps({{
        "role_kind": role_kind,
        "call_n": n,
        "argv": args,
        "prompt": prompt,
        "cwd": os.getcwd(),
        "env": {{k: v for k, v in os.environ.items() if k.startswith(("AGY_", "CLAUDE_", "GIT_CONFIG"))}},
    }}, ensure_ascii=False) + "\\n")

if role_kind == "plan":
    if os.environ.get("FAKE_PLAN_MUTATE_REPO"):
        with open(os.path.join(os.getcwd(), "dirty_by_plan.txt"), "w", encoding="utf-8") as df:
            df.write("bad\\n")
    conv = args[args.index("--conversation") + 1] if "--conversation" in args else "conv-plan-001"
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    resp = os.environ.get("FAKE_PLAN_TEXT") or (
        "# 1. 结论\\n拆成两块并行推进。\\n第 2 行说明。\\n\\n"
        "# 2. 关键取舍\\n保持简单。\\n\\n"
        "<!-- BATCH: demo-1 -->\\n## 本批任务：第一块\\n做第一块。\\n并行：可与 demo-2 同时做\\n<!-- END BATCH -->\\n"
        "<!-- BATCH: demo-2 -->\\n## 本批任务：第二块\\n做第二块。\\n<!-- END BATCH -->\\n"
        "<!-- BATCH: ../evil -->\\n非法路径不应写入\\n<!-- END BATCH -->\\n"
        "<!-- BATCH: oldbatch -->\\n已有旧批次不应覆盖\\n<!-- END BATCH -->\\n"
    )
    print(json.dumps({{"event": "result", "result": {{
        "conversation_id": conv, "status": "SUCCESS", "response": resp,
        "usage": {{"total_tokens": 300, "input_tokens": 200, "output_tokens": 100}},
    }}}}), flush=True)
    sys.exit(0)

if role_kind == "review":
    sleep_s = float(os.environ.get("FAKE_REVIEW_SLEEP", "0") or 0)
    if sleep_s > 0:
        time.sleep(sleep_s)
    if os.environ.get("FAKE_REVIEW_MUTATE_REPO"):
        with open(os.path.join(os.getcwd(), "dirty_by_review.txt"), "w", encoding="utf-8") as df:
            df.write("bad\\n")
    if n <= int(os.environ.get("FAKE_REVIEW_HANG", "0")):
        time.sleep(60)
    mode = os.environ.get("FAKE_REVIEW_MODE", "pass")
    if mode.startswith("ask_on:"):
        target_b = mode.split(":", 1)[1]
        mode = "ask" if f"/{{target_b}}.md" in prompt else "pass"
    if mode.startswith("halt_on:"):
        mode = "halt" if f"/{{mode.split(':', 1)[1]}}.md" in prompt else "pass"
    if mode == "error_once":
        mode = "empty" if n == 1 else "pass"
    if mode == "error":
        sys.stderr.write("boom internal error\\n")
        sys.exit(1)
    if mode == "ratelimit":
        sys.stderr.write("HTTP 429 rate limit exceeded quota\\n")
        sys.exit(1)
    if mode == "empty":
        print(json.dumps({{"event": "init", "conversation_id": f"conv-rev-{{n}}"}}), flush=True)
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": f"conv-rev-{{n}}", "status": "SUCCESS", "response": "   ",
            "usage": {{"total_tokens": 50}},
        }}}}), flush=True)
        sys.exit(0)
    if mode == "garbled":
        resp = "我先分析一下代码\\n看起来还行吧\\n"
    elif mode == "net_once":
        if n == 1:
            sys.stderr.write("connection reset by peer\\n")
            sys.exit(1)
        resp = "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n"
    elif mode == "evidence_only":
        resp = "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n建议（不返工）：\\n- 无\\n\\n核验依据：\\n- a.py:1 已实现\\n- b.py:2 测试通过\\n"
    elif mode == "checked":
        resp = "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n建议（不返工）：\\n- 无\\n核对过：两条标准都对到了代码；看了 a.png，深色图没看\\n"
    elif mode == "accept_verify_only":
        resp = "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n建议（不返工）：\\n- 无\\n\\n验收核验：\\n- a.py:1 已实现\\n- b.py:2 测试通过\\n"
    elif mode == "empty_rework":
        resp = "结论：返工\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n建议（不返工）：\\n- 无\\n"
    elif mode == "garbled_rework":
        resp = "结论：返工\\n1. 格式写乱没有节标题\\n"
    elif mode == "ask":
        resp = "结论：问老板\\n必须改：\\n- 无\\n需要老板看：\\n- 请确认方案\\n"
    elif mode == "halt":
        resp = "结论：问老板\\n必须改：\\n- 无\\n需要老板看：\\n- 后面先停：接口要换，照现在的往下做会白做\\n"
    elif mode == "severe_until_rest":
        resp = ("结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n" if "-rest.md" in prompt else
                "结论：返工\\n必须改：\\n- [类别3][验收 1] 重启后草稿丢了（app.txt:1）\\n  - 原因：没落盘\\n需要老板看：\\n- 无\\n")
    elif mode == "lesson":
        resp = ("结论：返工\\n必须改：\\n- [类别1][1] 清理没接上（a.py:1）\\n  - 原因：没人调\\n  - 教训：新函数要接进流程\\n需要老板看：\\n- 无\\n"
                if n <= 1 else "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n")
    elif mode == "whole":
        again = "### 上一轮必须改" in prompt
        resp = ("结论：返工\\n必须改：\\n- [类别1][0.2] 退出后没回首页（app.txt:1）\\n需要老板看：\\n- 无\\n"
                if "## 这一批是成品总验收" in prompt and not again and n < 6 else
                "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n" + (
                    "建议（不返工）：\\n- [看得见] 按钮偏了（a.css:1）\\n- [看不见] 函数可以拆小（a.ts:9）\\n" if n < 3 else ""))
    elif mode == "pass_but_must":
        resp = ("结论：通过\\n必须改：\\n- [类别 1][验收 1] README.md:1 还缺一句\\n需要老板看：\\n- 无\\n" if n == 1 else
                "结论：通过\\n必须改：\\n- 无\\n上一轮一条的复核：\\n- 第 1 条：已改好。\\n需要老板看：\\n- 无\\n")
    elif mode == "suggest_only_rework":
        sugs = "\\n".join(f"- 建议 {{i}}" for i in range(1, 13))
        resp = "结论：返工\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n建议（不返工）：\\n" + sugs + "\\n"
    elif mode == "rework_once":
        if n == 1:
            resp = "结论：返工\\n必须改：\\n- README.md:1 补充说明\\n需要老板看：\\n- 无\\n"
        else:
            resp = "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- README.md:1 请确认措辞\\n"
    elif mode == "rework_always" or (mode.startswith("rework_until:") and n < int(mode.split(":")[1])):
        resp = (
            f"结论：返工\\n必须改：\\n- [类别1][验收 1] README.md:1 第 {{n}} 次仍缺内容\\n"
            "  - 原因：写到了别的文件\\n  - 改法：写进 README.md\\n  - 同因：无\\n  - 验证：README.md 里能看到\\n"
            "需要老板看：\\n- 无\\n"
        )
    elif mode == "long_review":
        extra = "\\n".join(f"- src/a.py:{{i}} 留意第 {{i}} 项" for i in range(1, 95))
        resp = "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n" + extra + "\\n"
    else:
        resp = "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n"
    print(json.dumps({{"event": "init", "conversation_id": f"conv-rev-{{n}}"}}), flush=True)
    print(json.dumps({{"event": "result", "result": {{
        "conversation_id": f"conv-rev-{{n}}", "status": "SUCCESS", "response": resp,
        "usage": {{"total_tokens": 120, "input_tokens": 80, "output_tokens": 40}},
    }}}}), flush=True)
    sys.exit(0)

# role_kind == "work"
conv = args[args.index("--conversation") + 1] if "--conversation" in args else os.environ.get("FAKE_WORK_CONV", "conv-work-001")
wmode = os.environ.get("FAKE_WORK_MODE", "")
# 模拟真 agy 始终带着两个常驻 MCP 插件子进程（如 magpie artifacts 与 agy-fast）
import atexit, subprocess as _sp
_mcp_procs = [_sp.Popen(["sleep", "300"]) for _ in range(2)]
_res_file = os.environ.get("FAKE_RESIDENT_PIDS_FILE", "")
if _res_file:
    with open(_res_file, "w", encoding="utf-8") as _rf:
        _rf.write("\\n".join(str(_p.pid) for _p in _mcp_procs) + "\\n")
def _cleanup_mcp():
    for _p in _mcp_procs:
        if _p.poll() is None:
            _p.kill()
atexit.register(_cleanup_mcp)
if wmode == "check_fails" and prompt.startswith("交活前自查"):
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    sys.stderr.write("cannot open the session\\n")
    sys.exit(1)
if wmode == "net_once" and n == 1:
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    sys.stderr.write('AGY_ERROR: {{"status":"UNAVAILABLE","retryable":true,"short_error":"no such host"}}\\n')
    sys.exit(1)
if wmode == "cold_once" and n == 1:
    sys.stderr.write("warning: --mode auto is not available for this account; continuing in the default mode.\\n"
                     'error: invalid model selection (--model "m-high" --effort "high"): --effort is not supported for model "m-high"\\n')
    sys.exit(1)
if wmode == "net_always":
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    sys.stderr.write('AGY_ERROR: {{"status":"UNAVAILABLE","retryable":true,"short_error":"no such host"}}\\n')
    sys.exit(1)
if n <= int(os.environ.get("FAKE_WORK_HANG", "0")):
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    time.sleep(60)
    sys.exit(0)
if wmode == "stall_once" and n == 1:
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    time.sleep(30)
    sys.exit(0)
if wmode == "child_cmd":
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    print(json.dumps({{"event": "step_update", "step_update": {{
        "step_index": 2, "step_type": "tool", "state": "ACTIVE",
        "tool_name": "run_command", "tool_info": {{"name": "run_command", "parameters": {{"CommandLine": "sleep 2"}}}}
    }}}}), flush=True)
    _sp.run(["sleep", "2"], check=False)
    print(json.dumps({{"event": "step_update", "step_update": {{
        "step_index": 2, "step_type": "tool", "state": "DONE",
        "tool_name": "run_command", "duration_seconds": 2, "tool_info": {{"name": "run_command", "output": "ok"}}
    }}}}), flush=True)
elif wmode == "bg_wait":
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    _bg = _sp.Popen(["sleep", "30"])
    try:
        sys.stderr.write("root agent idle; waiting for 1 background task(s) to finish\\n")
        sys.stderr.flush()
        time.sleep(1.8)
    finally:
        if _bg.poll() is None:
            _bg.kill()
            _bg.wait()
elif wmode == "bg_stale_once" and "--conversation" not in args:
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    sys.stderr.write("root agent idle; waiting for 1 background task(s) to finish\\n")
    sys.stderr.flush()
    time.sleep(30)
    sys.exit(0)
elif wmode == "open_step_once" and "--conversation" not in args:
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    print(json.dumps({{"event": "step_update", "step_update": {{
        "step_index": 2, "step_type": "tool", "state": "ACTIVE",
        "tool_name": "read_file", "tool_info": {{"name": "read_file", "parameters": {{"AbsolutePath": "app.txt"}}}}
    }}}}), flush=True)
    time.sleep(30)
    sys.exit(0)
elif wmode == "queue_wait":
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    ag_code = os.environ.get("AGY_CODE", "")
    home_d = os.environ.get("AGY_HOME", "")
    if ag_code and home_d:
        rp = os.path.join(home_d, "runs", ag_code + ".rec")
        with open(rp, "a", encoding="utf-8") as rf:
            rf.write(f"wait=mem:{{os.getpid()}}\\n")
    time.sleep(1.8)
else:
    sleep_s = float(os.environ.get("FAKE_WORK_SLEEP", "0") or 0)
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    if sleep_s > 0:
        time.sleep(sleep_s)
if os.environ.get("FAKE_WORK_COMMIT") and os.path.exists(os.path.join(os.getcwd(), ".git")):
    import subprocess
    target = os.path.join(os.getcwd(), "app.txt")
    with open(target, "a", encoding="utf-8") as tf:
        tf.write(f"work-{{n}}\\n")
    subprocess.run(["git", "-C", os.getcwd(), "add", "app.txt"], check=False)
    subprocess.run(["git", "-C", os.getcwd(), "commit", "-q", "-m", f"work round {{n}}"], check=False)
cut_n = int(os.environ.get("FAKE_WORK_CUTS", "0"))
state_d, batch_n = os.environ.get("AGY_STATE_DIR", ""), os.environ.get("AGY_BATCH", "")
for ci in range(2, 2 + cut_n if n == 1 else 0):
    with open(os.path.join(state_d, f"{{batch_n}}-cut{{ci}}.md"), "w", encoding="utf-8") as cf:
        cf.write(f"# 第 {{ci}} 段\\n\\n## 本批任务\\n做第 {{ci}} 段。\\n")
ask_mode = os.environ.get("FAKE_WORK_ASK", "")
own_call = prompt.startswith("没有人在等着回答")
if ask_mode and (own_call and ask_mode != "soft" or not own_call and n == 1):
    with open(os.path.join(state_d, batch_n + ".ask.md"), "w", encoding="utf-8") as af:
        af.write("要不要删掉旧数据？建议删。\\n" + (f"挡住：{{ask_mode}}\\n" if ask_mode not in ("soft", "hard") else ""))
shot_note = os.environ.get("FAKE_WORK_SHOT", "")
no_proof = os.environ.get("FAKE_WORK_NO_PROOF") and not prompt.startswith("交活前")
resp = (
    f"用户现在能看到第 {{n}} 轮修改后的内容。\\n"
    f"Ran 3 tests in 0.01s OK\\n"
    + (f"截图：{{shot_note}}\\n" if shot_note else "")
    + "1. 完成了修改并提交\\n"
    + ("" if no_proof else "| 要求 | 证据 | 结果 |\\n|---|---|---|\\n| 能用 | app.txt:1 | 达到 |\\n真实环境：起了服务，页面能打开\\n")
)
tok_total = 1000 * n
print(json.dumps({{"event": "result", "result": {{
    "conversation_id": conv, "status": "SUCCESS", "response": resp,
    "usage": {{"total_tokens": tok_total, "input_tokens": 600 * n, "output_tokens": 400 * n, "thinking_tokens": 0, "cache_read_tokens": 0}},
}}}}), flush=True)
"""
    return helpers.write_exec(os.path.join(bin_dir, "agy"), script)


def _make_fake_codex_flow(bin_dir, rec_file):
    script = f"""#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
if len(args) >= 2 and args[0] == "debug" and args[1] == "models":
    print(json.dumps({{"models": [{{"supported_reasoning_levels": [{{"effort": "low"}}, {{"effort": "high"}}]}}]}}))
    sys.exit(0)
rec = {json.dumps(rec_file)}
with open(rec, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": args, "cwd": os.getcwd()}}, ensure_ascii=False) + "\\n")
if os.environ.get("FAKE_CODEX_MUTATE_REPO"):
    with open(os.path.join(os.getcwd(), "dirty_by_codex.txt"), "w", encoding="utf-8") as df:
        df.write("bad\\n")
out_path = args[args.index("-o") + 1] if "-o" in args else ""
prompt = args[-1] if args else ""
print("session id: fake-codex-01")
if out_path:
    with open(out_path, "w", encoding="utf-8") as f:
        if "你是只读的独立审核员" in prompt:
            f.write(os.environ.get("FAKE_CODEX_OUT", "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n"))
        else:
            f.write(
                "# 1. 结论\\nCodex 方案。\\n\\n"
                "<!-- BATCH: cx-1 -->\\n## 本批任务：CX1\\n做 CX1\\n<!-- END BATCH -->\\n"
                "<!-- BATCH: cx-2 -->\\n## 本批任务：CX2\\n做 CX2\\n<!-- END BATCH -->\\n"
            )
print("tokens used\\n234")
"""
    return helpers.write_exec(os.path.join(bin_dir, "codex"), script)


def _make_fake_claude_flow(bin_dir, rec_file):
    script = f"""#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
prompt = sys.stdin.read()
rec = {json.dumps(rec_file)}
with open(rec, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": args, "prompt": prompt, "env": dict(os.environ)}}, ensure_ascii=False) + "\\n")
sid = args[args.index("--resume") + 1] if "--resume" in args else args[args.index("--session-id") + 1]
if "你是只读的独立审核员" in prompt:
    text = os.environ.get("FAKE_CLAUDE_OUT", "结论：通过\\n必须改：\\n- 无\\n需要老板看：\\n- 无\\n")
else:
    text = (
        "# 1. 结论\\nClaude 方案。\\n\\n"
        "<!-- BATCH: cl-1 -->\\n## 本批任务：CL1\\n做 CL1\\n<!-- END BATCH -->\\n"
        "<!-- BATCH: cl-2 -->\\n## 本批任务：CL2\\n做 CL2\\n<!-- END BATCH -->\\n"
    )
print(json.dumps({{"type": "assistant", "message": {{"id": "msg-1"}}, "session_id": sid}}))
print(json.dumps({{
    "type": "result", "result": text, "session_id": sid,
    "usage": {{"input_tokens": 100, "output_tokens": 50}},
}}, ensure_ascii=False))
"""
    return helpers.write_exec(os.path.join(bin_dir, "claude"), script)


def _read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _tail_section(stdout):
    marker = "--- 自动审核闭环结论 ---"
    idx = stdout.rfind(marker)
    return stdout[idx:].splitlines() if idx >= 0 else stdout.splitlines()


class FlowTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-flow-home-")
        self.repo = helpers.make_temp_dir("agy-flow-repo-")
        self.bin_dir = helpers.make_temp_dir("agy-flow-bin-")
        self.state = helpers.init_repo(self.repo)
        self.agy_rec = os.path.join(self.home, "agy.jsonl")
        self.codex_rec = os.path.join(self.home, "codex.jsonl")
        self.claude_rec = os.path.join(self.home, "claude.jsonl")
        _make_fake_agy_flow(self.bin_dir, self.agy_rec)
        _make_fake_codex_flow(self.bin_dir, self.codex_rec)
        _make_fake_claude_flow(self.bin_dir, self.claude_rec)

    def tearDown(self):
        # 清理本用例中所有脱离出去的 agy-run/review/plan 进程组，避免删除临时目录后子进程在锁循环里残留
        runs_dir = os.path.join(self.home, "runs")
        if os.path.isdir(runs_dir):
            pids = set()
            for fn in os.listdir(runs_dir):
                if not fn.endswith(".rec"):
                    continue
                d = session.load(os.path.join(runs_dir, fn))
                raw_pid = str(d.get("pid") or "").strip()
                if raw_pid.isdigit() and int(raw_pid) > 1:
                    pids.add(int(raw_pid))
            for pid in pids:
                try:
                    pgid = os.getpgid(pid)
                    if pgid == pid:
                        os.killpg(pid, signal.SIGTERM)
                    else:
                        os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
            deadline = time.time() + 2.0
            while time.time() < deadline:
                alive_any = False
                for pid in pids:
                    try:
                        os.kill(pid, 0)
                        alive_any = True
                    except OSError:
                        pass
                if not alive_any:
                    break
                time.sleep(0.05)
            for pid in pids:
                try:
                    pgid = os.getpgid(pid)
                    if pgid == pid:
                        os.killpg(pid, signal.SIGKILL)
                    else:
                        os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)
        helpers.rmtree_safe(self.bin_dir)

    def _env(self, extra=None):
        merged = {"AGY_POLL": "0.1", "AGY_REVIEW_RETRY_WAIT": "0", "AGY_SELF_CHECK": "off"}  # 自查会多调一次 agy，只在专门的用例里打开
        if extra:
            merged.update(extra)
        return helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=merged)

    def _write_brief(self, name, text="## 本批任务：测试功能\n\n完成小改动并提交。\n", cases=True):
        p = os.path.join(self.state, f"{name}.md")
        with open(p, "w", encoding="utf-8") as f:
            f.write(text if "用例" in text or not cases else text + helpers.CASES)
        return p

    def _text(self, name):
        with open(os.path.join(self.state, name), encoding="utf-8") as f:
            return f.read()

    def _long_ago(self):
        """当成以前的活派的：一条用例里派很多批、测的又不是总清单时用。"""
        for f in glob.glob(os.path.join(self.state, "*.json")):
            os.utime(f, (1, 1))

    def _already_cleaned(self, batch):
        """当成已经单独清理过：再没过就交给老板收口。"""
        with open(os.path.join(self.state, batch + "-rest.json"), "w", encoding="utf-8") as f:
            f.write("{}")

    def test_auto_review_pass(self):
        self._write_brief("b-pass")
        r = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "b-pass"],
            cwd=self.repo, env=self._env({"FAKE_WORK_COMMIT": "1", "FAKE_REVIEW_MODE": "checked"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        tail = _tail_section(r.stdout)
        self.assertLessEqual(len(tail), 20, "\n".join(tail))
        joined = "\n".join(tail)
        self.assertIn("结果：通过（返工 0 轮）\n", joined)  # 「核对过」不算一条建议
        self.assertIn("审核核对过：两条标准都对到了代码；看了 a.png，深色图没看", joined)
        self.assertIn("合计 token=1120", joined)
        self.assertIn("改了几个文件：1", joined)
        self.assertIn("Ran 3 tests", joined)
        rec_a = session.load(os.path.join(self.home, "runs", "a1.rec"))
        rec_c = session.load(os.path.join(self.home, "runs", "c2.rec"))
        self.assertEqual(rec_a["title"], "测试功能")
        self.assertTrue(rec_a["base"])
        self.assertEqual(rec_a["review_code"], "c2")
        self.assertEqual(rec_a["review_verdict"], "pass")
        self.assertEqual(rec_a["final_verdict"], "pass")
        self.assertEqual(rec_c["kind"], "review")
        self.assertEqual(rec_c["parent"], "a1")
        self.assertEqual(rec_c["reviewer"], "agy")
        self.assertEqual(rec_c["tokens"], "120")

    def test_auto_review_rework_once_then_pass(self):
        self._write_brief("b-rw")
        r = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "b-rw"],
            cwd=self.repo, env=self._env({"FAKE_WORK_COMMIT": "1", "FAKE_REVIEW_MODE": "rework_once"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        tail = _tail_section(r.stdout)
        self.assertLessEqual(len(tail), 20, "\n".join(tail))
        joined = "\n".join(tail)
        self.assertIn("结果：通过（返工 1 轮）", joined)
        # work1=1000 + rev1=120 + work2(增量)=1000 + rev2=120 = 2240
        self.assertIn("合计 token=2240", joined)
        self.assertIn("README.md:1 请确认措辞", joined)

        fix_brief = os.path.join(self.state, "b-rw-fix1.md")
        self.assertTrue(os.path.exists(fix_brief))
        with open(fix_brief, encoding="utf-8") as f:
            self.assertIn("README.md:1 补充说明", f.read())

        rec_a1 = session.load(os.path.join(self.home, "runs", "a1.rec"))
        rec_a3 = session.load(os.path.join(self.home, "runs", "a3.rec"))
        self.assertEqual(rec_a1["next"], "a3")
        self.assertEqual(rec_a3["fix_of"], "a1")
        self.assertEqual(rec_a3["fix_round"], "1")
        self.assertEqual(rec_a3["resume"], "conv-work-001")
        self.assertEqual(rec_a3["review_verdict"], "pass")

        calls = _read_jsonl(self.agy_rec)
        work_calls = [c for c in calls if c["role_kind"] == "work"]
        self.assertEqual(len(work_calls), 2)
        self.assertIn("--conversation", work_calls[1]["argv"])
        self.assertEqual(work_calls[1]["argv"][work_calls[1]["argv"].index("--conversation") + 1], "conv-work-001")

    def _models(self):
        """每次干活用的 (模型, 是否接着旧会话)。"""
        return [(c["argv"][c["argv"].index("--model") + 1], "--conversation" in c["argv"])
                for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"]

    def test_each_batch_uses_the_model_its_difficulty_asks_for(self):
        """连续派批：模型没变接着同一会话，变了就新开；点名的照点名的；登记里记着是哪一档。"""
        for name, head in (("t-1", "难度：难"), ("t-2", "难度：普通"), ("t-3", "难度：简单"), ("t-4", ""), ("t-5", "干活模型：neon medium")):
            self._write_brief(name, f"# {name}\n{head}\n\n## 本批任务：测试功能\n\n完成小改动并提交。\n")
        for names in (("t-1", "t-2", "t-3"), ("t-4", "t-5")):
            r = self._run_batches(*names, FAKE_WORK_COMMIT="1")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self._long_ago()
        self.assertEqual(self._models(), [
            ("gemini-4-neon-high", False), ("gemini-4-neon-high", True), ("gemini-helium-high", False),
            ("gemini-4-neon-high", False), ("gemini-4-neon-medium", False)])
        recs = [session.load(os.path.join(self.home, "runs", f)) for f in os.listdir(os.path.join(self.home, "runs")) if f.endswith(".rec")]
        self.assertEqual({d["batch"]: d["tier"] for d in recs if d.get("kind") == "agy"},
                         {"t-1": "hard", "t-2": "normal", "t-3": "easy", "t-4": "normal", "t-5": "named"})

    def test_easy_batch_sent_back_is_redone_by_a_stronger_model(self):
        self._write_brief("e-1", "# e-1\n难度：简单\n\n## 本批任务：测试功能\n\n改一处文案。\n")
        r = self._run_batches("e-1", FAKE_WORK_COMMIT="1", FAKE_REVIEW_MODE="rework_once")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self._models(), [("gemini-helium-high", False), ("gemini-4-neon-high", False)])

    def test_pass_with_a_must_fix_item_is_reworked(self):
        """第一行写通过、「必须改」里却有正式条目：照返工办；「- 无」后面跟着复核说明的还是通过。"""
        self._write_brief("p-1")
        r = self._run_batches("p-1", FAKE_WORK_COMMIT="1", FAKE_REVIEW_MODE="pass_but_must")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("结果：通过（返工 1 轮）", r.stdout)
        self.assertIn("还缺一句", self._text("p-1-fix1.md"))
        self.assertTrue(self._text("p-1.review.md").startswith("结论：返工"))

    def test_low_quota_moves_new_logic_batches_to_the_cheaper_model(self):
        """额度紧：新开工的逻辑批用 helium，界面批照旧，被退回的由 neon 返工；结论里写明为什么换。"""
        self._write_brief("q-1")
        self._write_brief("q-2", "## 本批任务：改按钮\n\n换样式。\n\n## 截图\n- 目录：shots/q-2/\n")
        r = self._run_batches("q-1", "q-2", FAKE_WORK_COMMIT="1", FAKE_REVIEW_MODE="rework_once", AGY_QUOTA_CHECK="on")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual([m for m, _ in self._models()][:2], ["gemini-helium-xhigh", "gemini-4-neon-high"])
        self.assertEqual(self._models()[-1], ("gemini-4-neon-high", True))
        self.assertIn("5 小时额度剩 10%，这批改用 gemini-helium-xhigh", r.stdout)

    def test_single_mode_uses_one_model_for_everything(self):
        for name, head in (("s-1", "难度：难"), ("s-2", "难度：简单")):
            self._write_brief(name, f"# {name}\n{head}\n\n## 本批任务：测试功能\n\n完成小改动并提交。\n")
        r = self._run_batches("s-1", "s-2", FAKE_WORK_COMMIT="1", AGY_WORKER_MODE="helium")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self._models(), [("gemini-helium-xhigh", False), ("gemini-helium-xhigh", True)])

    def test_unknown_named_model_is_refused_before_anything_runs(self):
        self._write_brief("u-1", "# u-1\n干活模型：neon ultra-9\n\n## 本批任务：测试功能\n\n小改动。\n")
        self._write_brief("u-2", "# u-2\n干活模型：gemini-9-argon-high\n\n## 本批任务：测试功能\n\n小改动。\n")
        r = self._run_batches("u-2")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("gemini-9-argon-high", r.stdout)
        self.assertEqual(self._models() if os.path.exists(self.agy_rec) else [], [])

    def test_self_check_runs_once_before_review(self):
        self._write_brief("b-sc", "## 本批任务：测试功能\n\n`pkg/foo_test.go` 要过。\n")
        r = self._run_batches("b-sc", FAKE_WORK_COMMIT="1", FAKE_REVIEW_MODE="rework_once", AGY_SELF_CHECK="on")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = _read_jsonl(self.agy_rec)
        # 首批 → 自查 → 审核 → 返工 → 复审：返工批已经有具体意见，不再自查
        self.assertEqual([c["role_kind"] for c in calls], ["work", "work", "review", "work", "review"])
        first, check, _, fix = calls[:4]
        self.assertNotIn("交活前自查", first["prompt"])
        self.assertTrue(check["prompt"].startswith("交活前自查"), check["prompt"][:200])
        self.assertIn("foo_test.go", check["prompt"])
        self.assertIn(os.path.join(self.state, "b-sc.md"), check["prompt"])
        self.assertEqual(check["argv"][check["argv"].index("--conversation") + 1], "conv-work-001")
        self.assertNotIn("交活前自查", fix["prompt"])
        rec = session.load(os.path.join(self.home, "runs", "a1.rec"))
        self.assertEqual((rec["selfcheck"], rec["selfcheck_tokens"], rec["tokens"]), ("1", "1000", "2000"))
        self.assertEqual(rec["next"], "a3")  # 自查算在原来这一批里，不另占编号
        self.assertEqual([f for f in os.listdir(self.state) if f.startswith(".first-")], [])

    def test_self_check_failure_does_not_lose_finished_work(self):
        self._write_brief("b-scf", "## 本批任务：测试功能\n\n`pkg/foo_test.go` 要过。\n")
        r = self._run_batches("b-scf", FAKE_WORK_COMMIT="1", FAKE_WORK_MODE="check_fails", AGY_SELF_CHECK="on")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("结果：通过（返工 0 轮）", r.stdout)
        rec = session.load(os.path.join(self.home, "runs", "a1.rec"))
        self.assertEqual((rec["rc"], rec["selfcheck"], rec["tokens"]), ("0", "failed", "1000"))
        with open(os.path.join(self.state, "b-scf.out.md"), encoding="utf-8") as f:
            self.assertIn("Ran 3 tests", f.read())

    def _run_batches(self, *args, **env):
        return subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), *args],
            cwd=self.repo, env=self._env(env), capture_output=True, text=True, timeout=120,
        )

    def _write_ledger(self, *batches):
        with open(os.path.join(self.state, "ledger.tsv"), "a", encoding="utf-8") as f:
            for b in batches:
                f.write(f"12-22 10:00\tagy\t{b}\t0\t100\ta1 conv\n")

    def test_replans_in_new_session_when_rework_does_not_help(self):
        """上限设得比返工轮数大，照审核意见又改不好：自动重新出方案，开新会话换个做法，中途不叫醒老板。"""
        self._write_brief("rp", "# 补用法\n\n验收：1. README 写明用法\n")
        r = self._run_batches("rp", AGY_FIX_ROUNDS="1", AGY_FIX_TOTAL="4", FAKE_REVIEW_MODE="rework_until:3")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("结果：通过（返工 2 轮）", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.state, "leftover.md")))
        calls = _read_jsonl(self.agy_rec)
        self.assertEqual([c["role_kind"] for c in calls], ["work", "review", "work", "review", "plan", "work", "review"])
        fix1, plan, fix2 = calls[2], calls[4], calls[5]

        # 第 1 轮：续接原会话，审核写的原因和改法原样带给干活的
        self.assertIn("--conversation", fix1["argv"])
        self.assertIn("  - 原因：写到了别的文件\n  - 改法：写进 README.md", fix1["prompt"])
        self.assertNotIn("上一轮照审核意见改过", fix1["prompt"])
        # 方案：带上历轮材料，要求说清为什么没改好；不拆批次
        self.assertIn(os.path.join(self.state, "rp-fix1.out.md"), plan["prompt"])
        self.assertIn("为什么改了几轮还没好", plan["prompt"])
        self.assertIn("第 2 次仍缺内容", plan["prompt"])
        self.assertNotIn("END BATCH", plan["prompt"])
        # 第 2 轮：新会话，带完整长期规则和方案
        self.assertNotIn("--conversation", fix2["argv"])
        self.assertIn(os.path.join(self.state, "rp-replan.plan.md"), fix2["prompt"])
        with open(os.path.join(helpers.REPO_ROOT, "references", "agy-rules.md"), encoding="utf-8") as f:
            self.assertIn(f.readline().strip(), fix2["prompt"])

        # 链：干活 a1 → 审核 c2 → 返工 a3 → 审核 c4 → 方案 c5 → 换做法 a6 → 审核 c7
        rec_c5 = session.load(os.path.join(self.home, "runs", "c5.rec"))
        self.assertEqual((rec_c5["kind"], rec_c5["parent"], rec_c5["batch"]), ("codex", "a3", "rp-replan"))
        rec_a3 = session.load(os.path.join(self.home, "runs", "a3.rec"))
        self.assertEqual((rec_a3["plan_code"], rec_a3["review_state"], rec_a3["next"]), ("c5", "done", "a6"))
        rec_a6 = session.load(os.path.join(self.home, "runs", "a6.rec"))
        self.assertEqual((rec_a6["fix_of"], rec_a6["fix_round"]), ("a1", "2"))
        self.assertIn("换个做法", rec_a6["title"])
        self.assertIn("a3 -> c4 -> c5 -> a6", r.stdout)

    def test_rework_limit_leaves_leftover_and_clears_it_later(self):
        """换了做法还不过：记进遗留、打印怎么收口，不等用户；之后那批过了就划掉。"""
        self._write_brief("b-lim")
        self._already_cleaned("b-lim")
        # 编排设成老板时脚本出不了方案：照样换做法，由干活的自己重新查原因
        r = self._run_batches("b-lim", AGY_FIX_TOTAL="4", AGY_PLANNER="boss", FAKE_REVIEW_MODE="rework_always")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        tail = _tail_section(r.stdout)
        self.assertLessEqual(len(tail), 20, "\n".join(tail))
        self.assertIn("结果：返工已达上限（返工 2 轮）", "\n".join(tail))
        self.assertIn("不用问用户", tail[-1])
        self.assertIn("b-lim-fix3.md 再派一次", tail[-1])
        rec_a1 = session.load(os.path.join(self.home, "runs", "a1.rec"))
        self.assertEqual((rec_a1["final_verdict"], rec_a1["fix_rounds"]), ("rework_limit", "2"))
        rec_a5 = session.load(os.path.join(self.home, "runs", "a5.rec"))
        self.assertEqual(rec_a5["review_verdict"], "rework_limit")
        with open(os.path.join(self.state, "b-lim-fix2.md"), encoding="utf-8") as f:
            self.assertIn("先重新查清原因", f.read())
        leftover = os.path.join(self.state, "leftover.md")
        with open(leftover, encoding="utf-8") as f:
            left = f.read()
        self.assertIn("## b-lim（", left)
        self.assertIn("第 3 次仍缺内容", left)
        self.assertNotIn("  - 原因", left)

        self._write_brief("b-lim-fix3")
        r3 = self._run_batches("b-lim-fix3", "--resume", "b-lim-fix2", AGY_FIX_TOTAL="4")
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        self.assertIn("结果：通过", r3.stdout)
        self.assertFalse(os.path.exists(leftover))

    def test_rework_total_closes_one_batch_without_user(self):
        """一批返工到上限就收口，不等用户：这一批不再返工，同一件需求的其他批照常派。"""
        for name in ("one-1", "one-1-fix4", "one-2"):
            self._write_brief(name)
        self._write_ledger("one-1", "one-1-fix1", "one-1-fix2", "one-1-fix3")
        self._already_cleaned("one-1")

        # 前面已返工 3 轮，这次是第 4 轮，再被打回就到上限
        r = self._run_batches("one-1-fix4", FAKE_REVIEW_MODE="rework_always", AGY_FIX_TOTAL="4")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        tail = _tail_section(r.stdout)
        self.assertLessEqual(len(tail), 20, "\n".join(tail))
        self.assertIn("one-1 返工 4 轮还没过", tail[-1])
        rec_a1 = session.load(os.path.join(self.home, "runs", "a1.rec"))
        self.assertEqual(rec_a1["final_verdict"], "rework_limit")

        self._write_brief("one-1-fix5")
        before = sorted(os.listdir(os.path.join(self.home, "runs")))
        r_block = self._run_batches("one-1-fix5", AGY_FIX_TOTAL="4")
        self.assertEqual(r_block.returncode, 2, r_block.stdout + r_block.stderr)
        self.assertIn("不用问用户", r_block.stdout)
        self.assertEqual(sorted(os.listdir(os.path.join(self.home, "runs"))), before, "拦下时不登记")

        r_new = self._run_batches("one-2")
        self.assertEqual(r_new.returncode, 0, r_new.stdout + r_new.stderr)
        self.assertIn("结果：通过", r_new.stdout)

    def test_unfixed_goes_to_top_of_next_batch_without_stopping(self):
        """默认只返工一次：还没好的写进下一批开头先补，接着往下跑；最后一批没有下一批可带，自己排一批清理。"""
        for name in ("tot-1", "tot-2"):
            self._write_brief(name, f"# 做 {name}\n\n## 本批任务\n完成 {name}。\n")
        r = self._run_batches("tot-1", "tot-2", FAKE_REVIEW_MODE="rework_until:3")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertLessEqual(len(r.stdout.splitlines()), 30, r.stdout)
        self.assertIn("全部完成（2 批）", r.stdout)
        self.assertIn("没全过，剩下的带进 tot-2（返工 1 轮", r.stdout)
        # 干活 → 审核 → 返工 → 审核 → 下一批 → 审核：不换方案、不叫醒老板
        calls = _read_jsonl(self.agy_rec)
        self.assertEqual([c["role_kind"] for c in calls], ["work", "review", "work", "review", "work", "review"])
        self.assertIn("## 先补上一批没改好的（tot-1），单独提交", calls[4]["prompt"])
        self.assertIn("第 2 次仍缺内容（", calls[4]["prompt"].replace("缺内容\n", "缺内容（"))
        with open(os.path.join(self.state, "tot-2.md"), encoding="utf-8") as f:
            brief = f.read()
        self.assertTrue(brief.startswith("# 做 tot-2\n"), brief)
        self.assertLess(brief.index("先补上一批"), brief.index("完成 tot-2"))
        # 下一批过了，带过去的也算补好了
        self.assertFalse(os.path.exists(os.path.join(self.state, "leftover.md")))
        rec = session.load(os.path.join(self.home, "runs", "a3.rec"))
        self.assertEqual((rec["review_verdict"], rec["carried_to"]), ("rework_limit", "tot-2"))

        self._write_brief("last-1")
        r2 = self._run_batches("last-1", "--resume", "tot-2", FAKE_REVIEW_MODE="rework_always")
        self.assertIn("全部完成（2 批）", r2.stdout)
        self.assertIn("没全过，剩下的带进 last-1-rest（返工 1 轮", r2.stdout)
        self.assertIn("[last-1-rest] 结果：没全过，剩下的记进遗留（返工 1 轮）", r2.stdout)
        self.assertIn("[last-1] 结果：返工已达上限（剩下的由 last-1-rest 接着做", r2.stdout, "按派的批次名也找得到结论")
        self.assertIn("last-1-rest 清理过还有 1 处没好", r2.stdout)
        left = self._text("leftover.md")
        self.assertIn("## last-1-rest（", left)
        self.assertNotIn("## last-1（", left, "清理批接手了，不记两遍")

    def _prios(self, batch, prio="high"):
        """给这一批设上优先级以后，各批实际按什么排队。"""
        runs = os.path.join(self.home, "runs")
        code = {session.load(os.path.join(runs, f)).get("batch"): f[:-4] for f in os.listdir(runs) if re.fullmatch(r"a\d+\.rec", f)}
        with open(os.path.join(runs, code[batch] + ".rec"), "a", encoding="utf-8") as f:
            f.write(f"prio={prio}\n")
        return {b: gate.read_prio(c, home=self.home) for b, c in code.items()}

    def test_severe_leftover_gets_its_own_batch_before_moving_on(self):
        """丢数据这类不能带着往下走：先单独排一批清理，过了再跑原来的下一批。"""
        for name in ("sv-1", "sv-2"):
            self._write_brief(name)
        r = self._run_batches("sv-1", "sv-2", FAKE_REVIEW_MODE="severe_until_rest")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        batches = [c["env"]["AGY_BATCH"] for c in self._calls()]
        self.assertEqual(batches[:4], ["sv-1", "sv-1-fix1", "sv-1-rest", "sv-2"])
        self.assertIn("重启后草稿丢了", self._text("sv-1-rest.md"))
        self.assertNotIn("先补上一批", self._text("sv-2.md"))
        self.assertEqual(self._prios("sv-1"), {"sv-1": "high", "sv-1-fix1": "high", "sv-1-rest": "high", "sv-2": "normal", "sv-2-fix1": "normal", "sv-2-rest": "normal"},
                         "返工、清理跟着原来那批，排在后面的另一件事不跟")
        self.assertEqual(self._prios("sv-1-fix1", "normal")["sv-1-rest"], "normal", "对返工批单独设过的，后面跟它")
        # 老板自己接着派的也跟；分身跟负责人的规则不变
        self._write_brief("sv-1-cont")
        self.assertEqual(self._run_batches("sv-1-cont", "--no-review").returncode, 0)
        self.assertEqual(self._prios("sv-1-rest")["sv-1-cont"], "high")
        self.assertNotIn("## sv-1（", self._text("leftover.md") if os.path.exists(os.path.join(self.state, "leftover.md")) else "")

    def test_brief_without_cases_is_refused_before_anything_runs(self):
        self._write_brief("ok-1")
        self._write_brief("bare", cases=False)
        self._write_brief("half", "# 半份\n\n- 用例：点保存 → 刷新还在\n")
        r = self._run_batches("ok-1", "bare", "half")
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("bare.md 缺：用例、「真实环境验收」一节", r.stdout)
        self.assertIn("half.md 缺：「真实环境验收」一节", r.stdout)
        self.assertNotIn("ok-1.md", r.stdout)
        self.assertEqual(self._calls(), [])
        # 不送审的由老板自己看，不拦
        self.assertEqual(self._run_batches("bare", "--no-review").returncode, 0)

    def test_review_sees_what_the_boss_said_midway(self):
        self._write_brief("td-1")
        with open(os.path.join(self.state, "td-1.inbox.md.read"), "w", encoding="utf-8") as f:
            f.write("\n## 12-26 09:57 from session boss-tol (claude)\n\n全量门禁由合并线跑\n")
        r = self._run_batches("td-1", CLAUDE_CODE_SESSION_ID="boss-told-0001")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        prompt = next(c["prompt"] for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "review")
        self.assertIn("### 12-26 09:57 派这批活的老板（session boss-tol (claude)）\n全量门禁由合并线跑", prompt)

    def test_fourth_batch_without_a_list_is_refused(self):
        for n in ("ls-1", "ls-2", "ls-3", "ls-4", "ls-3-fix1"):
            self._write_brief(n)
        self.assertEqual(self._run_batches("ls-1", "ls-2", "ls-3").returncode, 0)
        ran = len(self._calls())
        for args in (("ls-4",), ("ls-4", "--resume", "ls-3")):
            r = self._run_batches(*args)
            self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
            self.assertIn("goal.md 里没有清单条目：最近派的连这次一共 4 批", r.stdout)
        self.assertEqual(len(self._calls()), ran, "一个都没派")
        self.assertEqual(self._run_batches("ls-3-fix1", "--resume", "ls-3").returncode, 0, "同一批接着返工的照派")

    def test_brief_written_before_the_upgrade_still_runs(self):
        """升级时已经排着的说明没有用例：照常派，不停在半路。"""
        self._write_brief("old-1", cases=False)
        os.utime(os.path.join(self.state, "old-1.md"), (1, 1))
        r = self._run_batches("old-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("结果：通过", r.stdout)

    def test_worker_question_is_settled_by_its_own_advice(self):
        """干活的提问：没人在等着回答，回同一个会话让它按自己的建议定，照常送审。"""
        self._write_brief("q-1")
        r = self._run_batches("q-1", FAKE_WORK_ASK="soft")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("结果：通过", r.stdout)
        self.assertNotIn("等用户点头", r.stdout)
        first, second = self._calls()
        self.assertTrue(second["prompt"].startswith("没有人在等着回答"), second["prompt"][:80])
        self.assertIn("--conversation", second["argv"])
        self.assertIn("删除用户的数据；改门禁、CI 或上限；放宽白名单", second["prompt"])
        self.assertEqual(len(glob.glob(os.path.join(self.state, "q-1.ask.*.md"))), 1, "原来的提问留底")

    def test_user_only_question_is_listed_and_other_batches_go_on(self):
        """必须用户点头的：不替用户定，记下来接着跑后面的批；要等答案的那批先不跑。"""
        for name in ("n-1", "n-2", "n-3"):
            self._write_brief(name)
        r = self._run_batches("n-1", "n-2", "n-3", FAKE_WORK_ASK="n-2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertLessEqual(len(r.stdout.splitlines()), 30, r.stdout)
        self.assertEqual([c["env"]["AGY_BATCH"] for c in self._calls()], ["n-1", "n-1", "n-3"])
        self.assertIn("- n-2（", self._calls()[1]["prompt"], "后面排着哪几批要告诉它")
        self.assertIn("全部完成（2 批）", r.stdout)
        self.assertIn("通过，有事等用户点头", r.stdout)
        self.assertIn(f"等用户点头：{os.path.realpath(self.state)}/n-1.ask.md", r.stdout)
        self.assertIn("要等这个答案的批先没跑：n-2（答完用 agy-run.sh n-2 --resume n-1 接着派）", r.stdout)
        review = self._calls("review")[0]["prompt"]
        self.assertIn("## 等用户点头的", review)
        self.assertIn("要不要删掉旧数据", review)

    def test_broken_review_is_retried_once(self):
        self._write_brief("rt-1")
        r = self._run_batches("rt-1", FAKE_REVIEW_MODE="error_once")
        self.assertIn("结果：通过", r.stdout)
        self.assertEqual(len(self._calls("review")), 2)

    def test_goal_progress_and_stop_when_nothing_moves(self):
        """有总清单：批次过了就打勾、结论里写还剩什么；连着三批没往前就停下来换办法。"""
        with open(os.path.join(self.state, "goal.md"), "w", encoding="utf-8") as f:
            f.write("# 做完登录\n\n- [ ] 1. 能登录\n- [ ] 2. 能退出\n- [ ] 3. 忘记密码\n\n## 用户原话\n- 「登录要全」→ 1、2、3\n")
        self._write_brief("g-0")
        r0 = self._run_batches("g-0")
        self.assertEqual(r0.returncode, 2)
        self.assertIn("缺：「对应总清单：<序号>」", r0.stdout)
        self.assertIn("- 「总验收」一节", r0.stdout)
        with open(os.path.join(self.state, "goal.md"), "a", encoding="utf-8") as f:
            f.write("\n## 总验收\n- 从登录走到退出\n")
        self._write_brief("g-1", "# 登录\n\n对应总清单：1、2（部分）\n")
        r1 = self._run_batches("g-1")
        self.assertIn("总进度 1/3（这批加 1 条），还剩 2 条：2 能退出；3 忘记密码", r1.stdout)
        self.assertIn("- [x] 1. 能登录\n- [ ] 2. 能退出", self._text("goal.md"))
        for i in range(2, 6):
            self._write_brief(f"g-{i}", f"# 杂活 {i}\n\n对应总清单：无\n")
        r2 = self._run_batches("g-2", "g-3", "g-4", "g-5", "--resume", "g-1")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("停在：g-4（总进度没往前）", r2.stdout)
        self.assertIn("还剩：g-5", r2.stdout)
        self.assertIn("连着 3 批总进度没往前", r2.stdout)

    def test_many_flaws_run_as_several_tidy_batches(self):
        """小毛病太多：分好的几批自动一批接一批跑完，每批都按收尾来审，老板不用管。"""
        with open(os.path.join(self.state, "goal.md"), "w", encoding="utf-8") as f:
            f.write("# 做完登录\n\n## 用户原话\n- 「要能登录」→ 1\n\n## 清单\n- [ ] 1. 能登录\n\n## 总验收\n- 从头登录一次\n")
        with open(os.path.join(self.state, "minor.md"), "w", encoding="utf-8") as f:
            f.write("### w-0\n" + "".join(f"- [看得见] 第 {i} 处（f{i}.tsx:1）\n" for i in range(31)))
        self._write_brief("w-1", "# 登录\n\n对应总清单：1\n")
        r = self._run_batches("w-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        work = {c["env"]["AGY_BATCH"]: c["prompt"] for c in reversed(self._calls())}
        self.assertEqual(sorted(work), ["w-1", "w-1-final-tidy", "w-1-final-tidy2"])
        self.assertIn("第 0 处", work["w-1-final-tidy"])
        self.assertNotIn("第 30 处", work["w-1-final-tidy"])
        self.assertIn("第 30 处", work["w-1-final-tidy2"])
        self.assertEqual(sum("## 这一批是交付前收尾" in c["prompt"] for c in self._calls("review")), 2)
        self.assertIn("可以交付", r.stdout)

    def test_whole_product_is_tidied_and_checked_before_delivery(self):
        """清单做完后自动收尾：看得见的小毛病先改完，再把成品从头用一遍；不合格改一次再验，不用老板派。"""
        with open(os.path.join(self.state, "goal.md"), "w", encoding="utf-8") as f:
            f.write("# 做完登录\n\n## 用户原话\n- 「要能登录」→ 1\n- 「也要能退出」→ 2\n\n## 清单\n- [ ] 1. 能登录\n- [ ] 2. 能退出\n\n"
                    "## 总验收\n- 用例：\n  - 1.1 登录再退出 → 回到首页\n")
        self._write_brief("w-1", "# 登录\n\n对应总清单：1\n")
        self._write_brief("w-2", "# 退出\n\n对应总清单：2\n")
        r = self._run_batches("w-1", "w-2", FAKE_REVIEW_MODE="whole")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self._calls()
        self.assertEqual([c["env"]["AGY_BATCH"] for c in calls],
                         ["w-1", "w-2", "w-2-final-tidy", "w-2-final-check", "w-2-final-check", "w-2-final-check-fix1"])
        work = {c["env"]["AGY_BATCH"]: c["prompt"] for c in reversed(calls)}
        proof = [c["prompt"] for c in calls if c["prompt"].startswith("交活前补证据")]
        self.assertEqual(len(proof), 1, "总验收没改代码也要有证据，缺了先补再送审")
        self.assertIn("- [看得见] 按钮偏了", work["w-2-final-tidy"])
        self.assertNotIn("函数可以拆小", work["w-2-final-tidy"])
        self.assertIn("0.2 「也要能退出」（清单 2）", work["w-2-final-check"])
        tidy = [c["prompt"] for c in self._calls("review") if "## 这一批是交付前收尾" in c["prompt"]]
        self.assertEqual(len(tidy), 1)
        self.assertNotIn("## 这一批是成品总验收", tidy[0])
        checks = [c["prompt"] for c in self._calls("review") if "## 这一批是成品总验收" in c["prompt"]]
        self.assertEqual(len(checks), 2, "改完再验一次")
        self.assertIn("细审", checks[0])
        self.assertIn("总验收过了，可以交付", r.stdout)
        self.assertIn("[w-2-final-check] 结果：通过（返工 1 轮）", r.stdout)
        # 老板自己打完勾的，用 --accept 单独做一次
        r2 = self._run_batches("--accept")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("可以交付", r2.stdout)

    def test_batch_prompt_and_review_carry_the_users_words(self):
        with open(os.path.join(self.state, "goal.md"), "w", encoding="utf-8") as f:
            f.write("# 做完登录\n\n## 用户原话\n- 「要能登录」→ 1\n- 「也要能退出」→ 2\n\n## 清单\n- [ ] 1. 能登录\n- [ ] 2. 能退出\n\n## 总验收\n- 走一遍\n")
        self._write_brief("w-1", "# 登录\n\n对应总清单：1\n", cases=False)
        with open(os.path.join(self.state, "w-1.md"), "a", encoding="utf-8") as f:
            f.write("- 用例：登录 → 进去\n\n## 真实环境验收\n不需要：测试\n")
        r = self._run_batches("w-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("final-", r.stdout, "清单没做完不收尾")
        for c in (self._calls()[0], self._calls("review")[0]):
            self.assertIn("## 用户原话（这一批要做到的", c["prompt"])
            self.assertIn("- 「要能登录」", c["prompt"])
            self.assertNotIn("也要能退出", c["prompt"])

    def test_lesson_from_a_rework_reaches_the_next_batch(self):
        """首审退回时写的教训进错题本，下一批的干活和审核都看得到；复审不重复记。"""
        for name in ("l-1", "l-2"):
            self._write_brief(name)
        r = self._run_batches("l-1", FAKE_REVIEW_MODE="lesson")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("错题本", self._calls()[0]["prompt"].split("---")[-1], "本子是空的就不带")
        r = self._run_batches("l-2", "--resume", "l-1", FAKE_REVIEW_MODE="lesson")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        work = {c["env"]["AGY_BATCH"]: c["prompt"] for c in self._calls()}
        self.assertIn("交活前逐条对一遍）\n- 新函数要接进流程", work["l-2"])
        self.assertNotIn("交活前逐条对一遍", work["l-1-fix1"])
        self.assertIn("照抄下面的原文。没犯的不用提。\n\n- 新函数要接进流程", self._calls("review")[-1]["prompt"])
        books = glob.glob(os.path.join(self.home, "lessons", "*.md"))
        self.assertEqual(len(books), 1)
        with open(books[0], encoding="utf-8") as f:
            self.assertIn("- 新函数要接进流程（1 次，", f.read())

    def test_auto_rework_off_still_stops_for_boss(self):
        for name in ("off-1", "off-2"):
            self._write_brief(name)
        r = self._run_batches("off-1", "off-2", AGY_FIX_ROUNDS="0", FAKE_REVIEW_MODE="rework_always")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("停在：off-1（返工已达上限（0 轮））", r.stdout)
        self.assertIn("接着跑：agy-run.sh off-2 --resume off-1", r.stdout)
        self.assertEqual(len([c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"]), 1)

    def test_oversized_batch_is_cut_and_queued_automatically(self):
        """干活的把放不下的切出去：排在这一批后面、原来的下一批前面，单独派一批也会接着跑。"""
        self._write_brief("big")
        self._write_brief("after")
        r = self._run_batches("big", "after", FAKE_WORK_CUTS="2")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("全部完成（4 批）", r.stdout)
        calls = _read_jsonl(self.agy_rec)
        work = [c for c in calls if c["role_kind"] == "work"]
        self.assertEqual([c["env"]["AGY_BATCH"] for c in work], ["big", "big-cut2", "big-cut3", "after"])
        self.assertIn(os.path.join(self.state, "big-cut2.md"), work[0]["prompt"], "说明写到哪要告诉它")
        self.assertNotIn("@CUT_BRIEF@", work[0]["prompt"])
        # 审核知道哪些挪到了后面，切出来的那批自己不再带这段
        reviews = [c["prompt"] for c in calls if c["role_kind"] == "review"]
        self.assertIn("## 已经切到后面几批的", reviews[0])
        self.assertIn("做第 3 段。", reviews[0])
        self.assertNotIn("## 已经切到后面几批的", reviews[1])
        rec = session.load(os.path.join(self.home, "runs", "a1.rec"))
        self.assertEqual(rec["cut"], "big-cut2,big-cut3")
        self.assertEqual(self._prios("big"), {"big": "high", "big-cut2": "high", "big-cut3": "high", "after": "normal"})

        os.remove(self.agy_rec + ".work.count")
        self._write_brief("solo")
        r2 = self._run_batches("solo", FAKE_WORK_CUTS="1")
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("全部完成（2 批）", r2.stdout)
        self.assertTrue(os.path.exists(os.path.join(self.state, "solo-cut2.json")))

    def test_report_without_proof_is_sent_back_before_review(self):
        """自查关着，汇报没写证据：先让同一个会话补上，再送审。"""
        self._write_brief("np")
        r = self._run_batches("np", FAKE_WORK_COMMIT="1", FAKE_WORK_NO_PROOF="1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = _read_jsonl(self.agy_rec)
        self.assertEqual([c["role_kind"] for c in calls], ["work", "work", "review"])
        self.assertTrue(calls[1]["prompt"].startswith("交活前补证据"), calls[1]["prompt"][:200])
        self.assertIn("没有对照表", calls[1]["prompt"])
        self.assertIn("--conversation", calls[1]["argv"])
        self.assertIn("| 能用 | app.txt:1 | 达到 |", calls[2]["prompt"])

    def test_boss_context_over_cap_only_reminds(self):
        """老板上下文超过提醒线：照常派活，只在结论末尾提醒一行，不要求换会话。"""
        fake_home = os.path.join(self.home, "fake-home")
        proj_dir = os.path.join(fake_home, ".claude", "projects", "p1")
        os.makedirs(proj_dir)
        with open(os.path.join(proj_dir, "boss-ctx-0001.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"message": {"usage": {"input_tokens": 1000, "cache_read_input_tokens": 230000}}}) + "\n")
        self._write_brief("ctx-1")
        r = self._run_batches("ctx-1", HOME=fake_home, CLAUDE_CODE_SESSION_ID="boss-ctx-0001", AGY_LANG="zh")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("结果：通过", r.stdout)
        self.assertIn("老板上下文已约 23.1万 token", r.stdout)
        self.assertIn("不用换会话", r.stdout)

    def test_review_error_ratelimit_empty_garbled_and_line_cap(self):
        for mode, expect_word in (
            ("error", "运行出错"),
            ("ratelimit", "触发限流"),
            ("empty", "输出为空"),
            ("garbled", "无法识别"),
        ):
            name = f"b-{mode}"
            self._write_brief(name)
            r = subprocess.run(
                ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), name],
                cwd=self.repo, env=self._env({"FAKE_REVIEW_MODE": mode}),
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(r.returncode, 0, f"{mode}: {r.stdout}{r.stderr}")
            tail = _tail_section(r.stdout)
            self.assertLessEqual(len(tail), 20, f"{mode}: {tail}")
            self.assertIn("结果：问老板", "\n".join(tail), mode)
            with open(os.path.join(self.state, f"{name}.review.md"), encoding="utf-8") as f:
                rev = f.read()
            self.assertTrue(rev.startswith("结论：问老板\n"), mode)
            self.assertIn(expect_word, rev, mode)
            self._long_ago()

        # 超 80 行审核输出截断
        self._write_brief("b-long")
        r_long = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "b-long"],
            cwd=self.repo, env=self._env({"FAKE_REVIEW_MODE": "long_review"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r_long.returncode, 0, r_long.stdout + r_long.stderr)
        with open(os.path.join(self.state, "b-long.review.md"), encoding="utf-8") as f:
            rev_lines = f.read().splitlines()
        self.assertEqual(len(rev_lines), 80)
        self.assertLessEqual(len(_tail_section(r_long.stdout)), 20)

    def test_no_review_and_boss_reviewer_skip_auto_review(self):
        self._write_brief("b-nr")
        r1 = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "b-nr", "--no-review"],
            cwd=self.repo, env=self._env(), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertNotIn("自动审核闭环结论", r1.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.state, "b-nr.review.md")))

        self._write_brief("b-boss")
        r2 = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "b-boss"],
            cwd=self.repo, env=self._env({"AGY_REVIEWER": "boss"}), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertNotIn("自动审核闭环结论", r2.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.state, "b-boss.review.md")))

    def test_boss_disconnect_chain_finishes_in_detached_process(self):
        self._write_brief("b-detach")
        env = self._env({"FAKE_WORK_SLEEP": "0.8", "FAKE_REVIEW_MODE": "rework_once"})
        proc = subprocess.Popen(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "b-detach"],
            cwd=self.repo, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        rec_a1_path = os.path.join(self.home, "runs", "a1.rec")
        deadline = time.time() + 120
        while time.time() < deadline:
            r1 = session.load(rec_a1_path)
            if r1.get("pid"):
                break
            time.sleep(0.05)
        self.assertTrue(session.load(rec_a1_path).get("pid"))
        # 模拟老板会话突然关掉：直接杀掉 wait/watch 外壳进程
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=120)

        deadline = time.time() + 120
        while time.time() < deadline:
            r1 = session.load(rec_a1_path)
            if r1.get("final_verdict") == "pass":
                break
            time.sleep(0.1)
        r1 = session.load(rec_a1_path)
        self.assertEqual(r1.get("final_verdict"), "pass")
        self.assertTrue(os.path.exists(os.path.join(self.state, "b-detach-fix1.review.md")))
        with open(os.path.join(self.home, "runs", "a1.out"), encoding="utf-8") as f:
            out_txt = f.read()
        self.assertIn("结果：通过（返工 1 轮）", out_txt)

    def test_plan_sh_all_tools_batches_summary_cap_and_guards(self):
        with open(os.path.join(self.state, "oldbatch.json"), "w", encoding="utf-8") as f:
            f.write('{"conversation_id": "keep-me"}\n')
        with open(os.path.join(self.state, "p.md"), "w", encoding="utf-8") as f:
            f.write("规划两块任务\n")

        # boss 退出码 2 并提示自己出方案
        rb = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "plan.sh"), "p"],
            cwd=self.repo, env=self._env({"AGY_PLANNER": "boss"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rb.returncode, 2)
        self.assertIn("由当前老板会话自己出方案", rb.stdout)

        # agy 出方案 + 生成 demo-1.md/demo-2.md + 忽略非法路径与旧批次 + 摘要 <= 15 行
        ra = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "plan.sh"), "p"],
            cwd=self.repo, env=self._env({"AGY_PLANNER": "agy"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(ra.returncode, 0, ra.stdout + ra.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.state, "demo-1.md")))
        self.assertTrue(os.path.exists(os.path.join(self.state, "demo-2.md")))
        self.assertFalse(os.path.exists(os.path.join(self.state, "..", "evil.md")))
        self.assertFalse(os.path.exists(os.path.join(self.repo, "evil.md")))
        self.assertFalse(os.path.exists(os.path.join(self.state, "oldbatch.md")))
        self.assertLessEqual(len([x for x in ra.stdout.splitlines() if x.strip()]), 15, ra.stdout)
        self.assertIn("demo-1.md", ra.stdout)
        self.assertIn("demo-2.md", ra.stdout)
        self.assertIn("跳过：", ra.stdout)

        # codex-plan.sh 转发到 plan.sh；codex auto 时不传 -m 和 effort
        with open(os.path.join(self.state, "pcx.md"), "w", encoding="utf-8") as f:
            f.write("Codex 规划\n")
        rx = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "codex-plan.sh"), "pcx"],
            cwd=self.repo, env=self._env({"AGY_PLANNER": "codex"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rx.returncode, 0, rx.stdout + rx.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.state, "cx-1.md")))
        self.assertTrue(os.path.exists(os.path.join(self.state, "cx-2.md")))
        codex_argv = _read_jsonl(self.codex_rec)[-1]["argv"]
        self.assertNotIn("-m", codex_argv)
        self.assertIn("read-only", codex_argv)

        # claude auto 时不传 --model，只传 --effort xhigh
        with open(os.path.join(self.state, "pcl.md"), "w", encoding="utf-8") as f:
            f.write("Claude 规划\n")
        rcl = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "plan.sh"), "pcl"],
            cwd=self.repo, env=self._env({"AGY_PLANNER": "claude"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rcl.returncode, 0, rcl.stdout + rcl.stderr)
        self.assertTrue(os.path.exists(os.path.join(self.state, "cl-1.md")))
        claude_argv = _read_jsonl(self.claude_rec)[-1]["argv"]
        self.assertNotIn("--model", claude_argv)
        self.assertTrue(glob.glob(os.path.join(self.home, "runs", "c*.beat")), "出方案中途要有心跳，否则状态会显示没动静")
        self.assertEqual(claude_argv[claude_argv.index("--effort") + 1], "xhigh")

        # agy 编排期间修改仓库会报警并返回非 0，且不生成批次文件
        with open(os.path.join(self.state, "pdirty.md"), "w", encoding="utf-8") as f:
            f.write("脏规划\n")
        rd = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "plan.sh"), "pdirty"],
            cwd=self.repo,
            env=self._env({
                "AGY_PLANNER": "agy",
                "FAKE_PLAN_MUTATE_REPO": "1",
                "FAKE_PLAN_TEXT": "<!-- BATCH: bad-1 -->\n不应生成\n<!-- END BATCH -->\n",
            }),
            capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(rd.returncode, 0)
        self.assertIn("仓库被修改", rd.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.state, "bad-1.md")))
        # 账本备注：仓库真被改了才写「仓库被改」
        with open(os.path.join(self.state, "ledger.tsv"), encoding="utf-8") as f:
            notes = {row[2]: row[5] for row in (ln.rstrip("\n").split("\t") for ln in f)}
        self.assertNotIn("仓库被改", notes["p"])
        self.assertIn("仓库被改", notes["pdirty"])

    def test_review_sh_guards_tools_and_standalone_record(self):
        self._write_brief("r-demo")
        with open(os.path.join(self.state, "r-demo.out.md"), "w", encoding="utf-8") as f:
            f.write("完成修改\n")
        shot_dir = os.path.join(self.state, "shots")
        os.makedirs(shot_dir, exist_ok=True)
        shot_file = os.path.join(shot_dir, "demo.png")
        with open(shot_file, "wb") as f:
            f.write(b"\x89PNG\r\n\x1a\n")

        # reviewer=boss 返回 2
        rb = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "r-demo"],
            cwd=self.repo, env=self._env({"AGY_REVIEWER": "boss"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rb.returncode, 2)
        self.assertIn("由当前老板会话自己审核", rb.stdout)

        # 独立调用（非 inline）+ codex 空 model/effort + 截图路径传入
        rx = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "r-demo"],
            cwd=self.repo, env=self._env({"AGY_REVIEWER": "codex"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rx.returncode, 0, rx.stdout + rx.stderr)
        rec_c = session.load(os.path.join(self.home, "runs", "c1.rec"))
        for k in ("pid", "start", "end", "rc", "tokens", "reviewer"):
            self.assertTrue(rec_c.get(k), f"缺少字段 {k}: {rec_c}")
        codex_call = _read_jsonl(self.codex_rec)[-1]
        self.assertNotIn("-m", codex_call["argv"])
        self.assertIn(shot_file, codex_call["argv"][-1])

        # 审核期间修改仓库报警并强制降为 问老板
        rm = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "r-demo"],
            cwd=self.repo, env=self._env({"AGY_REVIEWER": "agy", "FAKE_REVIEW_MUTATE_REPO": "1"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(rm.returncode, 0)
        self.assertIn("仓库被修改", rm.stdout)
        with open(os.path.join(self.state, "r-demo.review.md"), encoding="utf-8") as f:
            rev_txt = f.read()
        self.assertTrue(rev_txt.startswith("结论：问老板\n"))
        self.assertIn("仓库被修改", rev_txt)
        rec_m = session.load(os.path.join(self.home, "runs", "c2.rec"))
        self.assertEqual(rec_m["review_verdict"], "ask")
        self.assertEqual(rec_m["dirty_repo"], "1")
        with open(os.path.join(self.state, "ledger.tsv"), encoding="utf-8") as f:
            notes = {row[5].split()[0]: row[5] for row in (ln.rstrip("\n").split("\t") for ln in f)}
        self.assertNotIn("仓库被改", notes["c1"])
        self.assertIn("仓库被改", notes["c2"])

    def test_check_py_all_items_and_exclusions(self):
        # 只有 1 次提交时自动使用空树
        single = check_mod.run_check(self.repo)
        self.assertTrue(single["ok"])
        self.assertEqual(single["range"], "HEAD")

        # 准备第 2 次提交覆盖所有检查项与排除项
        os.makedirs(os.path.join(self.repo, ".github", "workflows"), exist_ok=True)
        os.makedirs(os.path.join(self.repo, ".husky"), exist_ok=True)
        os.makedirs(os.path.join(self.repo, "tests"), exist_ok=True)
        with open(os.path.join(self.repo, "tests", "test_sample.py"), "w", encoding="utf-8") as f:
            f.write("def test_x():\n    assert 1 == 1\n    expect(True)\n")
        subprocess.run(["git", "-C", self.repo, "add", "tests/test_sample.py"], check=True)
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "-m", "add test"], check=True)

        with open(os.path.join(self.repo, "tests", "test_sample.py"), "w", encoding="utf-8") as f:
            f.write("import unittest\n@unittest.skip('later')\ndef test_x():\n    pass\n")
        with open(os.path.join(self.repo, ".github", "workflows", "ci.yml"), "w", encoding="utf-8") as f:
            f.write("name: ci\n")
        with open(os.path.join(self.repo, ".husky", "pre-commit"), "w", encoding="utf-8") as f:
            f.write("#!/bin/sh\n")
        with open(os.path.join(self.repo, "gate.py"), "w", encoding="utf-8") as f:
            f.write("# gate\n")
        with open(os.path.join(self.repo, "whitelist.json"), "w", encoding="utf-8") as f:
            f.write("{}\n")
        for fn in (
            "package-lock.json", "pnpm-lock.yaml", "go.sum", "Cargo.lock",
            "poetry.lock", "yarn.lock", "uv.lock", "shot.png", "bundle.min.js", "api.pb.go",
        ):
            with open(os.path.join(self.repo, fn), "w", encoding="utf-8") as f:
                f.write("generated\n")
        with open(os.path.join(self.repo, "src_real.py"), "w", encoding="utf-8") as f:
            f.write("VALUE = 42\n")
        subprocess.run(["git", "-C", self.repo, "add", "-A"], check=True)
        subprocess.run(
            ["git", "-C", self.repo, "commit", "-q", "-m", "bad change\n\nCo-Authored-By: Bot <b@x.com>\nGenerated with AI"],
            check=True,
        )
        # 遗留分身分支（未登记的不列；本批登记的列）与未提交文件
        subprocess.run(["git", "-C", self.repo, "branch", "agy/leftover"], check=True)
        subprocess.run(["git", "-C", self.repo, "branch", "agy/owned-worker"], check=True)
        runs_dir = os.path.join(self.home, "runs")
        helpers.write_rec(self.home, "a10", {"kind": "agy", "role": "lead", "batch": "b10"})
        helpers.write_rec(self.home, "a11", {
            "kind": "agy", "role": "worker", "parent": "a10", "batch": "b10-w", "branch": "agy/owned-worker",
        })
        with open(os.path.join(self.repo, "untracked.txt"), "w", encoding="utf-8") as f:
            f.write("wip\n")

        diff_out = os.path.join(self.state, "check.diff")
        r = subprocess.run(
            ["python3", "-I", os.path.join(helpers.SCRIPTS_DIR, "check.py"),
             "--repo", self.repo, "--parent-code", "a10", "--runs", runs_dir, "--out", diff_out, "--json"],
            capture_output=True, text=True, check=True,
        )
        res = json.loads(r.stdout)
        self.assertEqual(res["range"], "HEAD~1..HEAD")
        self.assertTrue(res["authors"])
        self.assertGreaterEqual(len(res["ai_signatures"]), 2)
        for p in (".github/workflows/ci.yml", ".husky/pre-commit", "gate.py", "whitelist.json"):
            self.assertIn(p, res["ci_gate_files"])
        self.assertGreaterEqual(len(res["deleted_assertions"]), 2)
        self.assertGreaterEqual(len(res["added_skips"]), 1)
        self.assertIn("?? untracked.txt", res["uncommitted"])
        self.assertNotIn("agy/leftover", res["agy_branches"])
        self.assertIn("agy/owned-worker", res["agy_branches"])
        self.assertNotIn("hard_issues", res)
        with open(diff_out, encoding="utf-8") as f:
            diff_txt = f.read()
        self.assertIn("src_real.py", diff_txt)
        for fn in (
            "package-lock.json", "pnpm-lock.yaml", "go.sum", "Cargo.lock",
            "poetry.lock", "yarn.lock", "uv.lock", "shot.png", "bundle.min.js", "api.pb.go",
        ):
            self.assertNotIn(f"b/{fn}", diff_txt)

    def test_watch_follows_next_chain_and_stops_on_cycle(self):
        # 1. 不同 out 文件链：a1 -> a2 -> a3，返回链尾退出码 7
        o1 = os.path.join(self.home, "o1.out")
        o2 = os.path.join(self.home, "o2.out")
        o3 = os.path.join(self.home, "o3.out")
        for p, t in ((o1, "step1\n"), (o2, "step2\n"), (o3, "step3\n")):
            with open(p, "w", encoding="utf-8") as f:
                f.write(t)
        helpers.write_rec(self.home, "a1", {"pid": "999999", "out": o1, "end": "1", "rc": "0", "next": "a2"})
        helpers.write_rec(self.home, "a2", {"pid": "999999", "out": o2, "end": "2", "rc": "0", "next": "a3"})
        helpers.write_rec(self.home, "a3", {"pid": "999999", "out": o3, "end": "3", "rc": "7"})
        buf = io.StringIO()
        rc = watch.wait_run("a1", stream=buf, home=self.home)
        self.assertEqual(rc, 7)
        self.assertEqual(buf.getvalue(), "step1\nstep2\nstep3\n")

        # 2. 共享同一 out 文件时不重发
        os_shared = os.path.join(self.home, "shared.out")
        with open(os_shared, "w", encoding="utf-8") as f:
            f.write("line1\nline2\n")
        helpers.write_rec(self.home, "a10", {"pid": "999999", "out": os_shared, "end": "1", "rc": "0", "next": "a11"})
        helpers.write_rec(self.home, "a11", {"pid": "999999", "out": os_shared, "end": "2", "rc": "0"})
        buf2 = io.StringIO()
        rc2 = watch.wait_run("a10", stream=buf2, home=self.home)
        self.assertEqual(rc2, 0)
        self.assertEqual(buf2.getvalue(), "line1\nline2\n")

        # 3. again=True 从 a20 跳到还在跑的 a21
        sl = helpers.spawn_sleeper()
        self.addCleanup(helpers.kill_proc, sl)
        o21 = os.path.join(self.home, "o21.out")
        with open(o21, "w", encoding="utf-8") as f:
            f.write("init\n")
        helpers.write_rec(self.home, "a20", {"pid": "999999", "out": o1, "end": "1", "rc": "0", "next": "a21"})
        helpers.write_rec(self.home, "a21", {"pid": str(sl.pid), "out": o21, "batch": "b21"})

        def _finish_a21():
            time.sleep(0.25)
            with open(o21, "a", encoding="utf-8") as f:
                f.write("done-later\n")
            with open(os.path.join(self.home, "runs", "a21.rec"), "a", encoding="utf-8") as f:
                f.write("end=10\nrc=5\n")
            helpers.kill_proc(sl)

        t = threading.Thread(target=_finish_a21)
        t.start()
        buf3 = io.StringIO()
        rc3 = watch.wait_run("a20", again=True, stream=buf3, home=self.home)
        t.join(timeout=120)
        self.assertEqual(rc3, 5)
        self.assertIn("a21", buf3.getvalue())
        self.assertIn("done-later", buf3.getvalue())

        # 4. 环路防死循环
        helpers.write_rec(self.home, "a30", {"pid": "999999", "out": o1, "end": "1", "rc": "0", "next": "a31"})
        helpers.write_rec(self.home, "a31", {"pid": "999999", "out": o2, "end": "2", "rc": "0", "next": "a30"})
        buf4 = io.StringIO()
        rc4 = watch.wait_run("a30", stream=buf4, home=self.home)
        self.assertEqual(rc4, 0)

    def test_summary_extracts_real_review_and_skips_fixed_headings(self):
        # 复刻真实小任务 smoke-1 的 review 内容（需要老板看后面另起「核验依据：」段）
        with open(os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), encoding="utf-8") as f:
            script = f.read()
        marker = 'python3 -I - "$RUNS" "$STATE" "$ROOT" "$BASE_REV" "$ORIG_CODE" "$CUR_B" "$LAST_REVIEW_FILE" "$FINAL_VERDICT" "$round" "$CHAIN_START" "$chain_failed" "$BOSS_HINT" "${CHAIN_CODES[@]}" <<\'PY\'\n'
        idx = script.index(marker) + len(marker)
        end = script.index("\nPY\n", idx)
        snippet = script[idx:end]

        runs_dir = os.path.join(self.home, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        helpers.write_rec(self.home, "a1", {"tokens": "17559"})
        helpers.write_rec(self.home, "c2", {"tokens": "33530"})
        out_md = os.path.join(self.state, "smoke-1.out.md")
        rev_md = os.path.join(self.state, "smoke-1.review.md")
        # 情况 1：汇报第一行是固定标题「1. 做完了哪几项」，review 在「需要老板看：」后跟「核验依据：」
        with open(out_md, "w", encoding="utf-8") as f:
            f.write(
                "1. 做完了哪几项\n"
                "已把问候语从 hi 改为 hello，用户传 world 会返回 hello, world!。\n"
                "3. 测试结果：Ran 1 test in 0.000s | OK\n"
            )
        with open(rev_md, "w", encoding="utf-8") as f:
            f.write(
                "结论：通过\n"
                "必须改：\n"
                "- 无\n"
                "需要老板看：\n"
                "- 无\n"
                "核验依据：\n"
                "- 目标与代码改动：hello.py:1-2 已返回 hello\n"
                "- 测试验证：只读运行 python3 -B -m unittest test_hello.py 通过\n"
            )
        r = subprocess.run(
            ["python3", "-I", "-", runs_dir, self.state, self.repo, "", "a1", "smoke-1", rev_md, "pass", "0", "100", "0", "", "a1", "c2"],
            input=snippet, capture_output=True, text=True, timeout=120, env={**os.environ, "AGY_SCRIPTS": helpers.SCRIPTS_DIR},
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("用户能看到的变化：已把问候语从 hi 改为 hello", r.stdout)
        self.assertNotIn("做完了哪几项", r.stdout)
        self.assertIn("需要老板看：无", r.stdout)
        self.assertNotIn("核验依据", r.stdout)
        self.assertNotIn("目标与代码改动", r.stdout)

        # 情况 2：「需要老板看」有真实条目，后跟新段落应停在「核验依据：」之前
        with open(rev_md, "w", encoding="utf-8") as f:
            f.write(
                "结论：问老板\n"
                "必须改：\n"
                "- 无\n"
                "需要老板看：\n"
                "- hello.py:2 默认标点是否保留感叹号\n"
                "核验依据：\n"
                "- 这行不应混入\n"
            )
        r2 = subprocess.run(
            ["python3", "-I", "-", runs_dir, self.state, self.repo, "", "a1", "smoke-1", rev_md, "ask", "0", "100", "0", "", "a1", "c2"],
            input=snippet, capture_output=True, text=True, timeout=120, env={**os.environ, "AGY_SCRIPTS": helpers.SCRIPTS_DIR},
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("hello.py:2 默认标点是否保留感叹号", r2.stdout)
        self.assertNotIn("这行不应混入", r2.stdout)

    def test_plan_sh_records_boss_info(self):
        with open(os.path.join(self.state, "boss-plan.md"), "w", encoding="utf-8") as f:
            f.write("出个小方案\n")
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={
            "AGY_POLL": "0.1",
            "AGY_PLANNER": "agy",
            "CLAUDE_CODE_SESSION_ID": "sess-plan-boss-1234",
            "AI_AGENT": "claude-code_2-1-354_agent",
            "CLAUDE_EFFORT": "max",
        })
        r = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "plan.sh"), "boss-plan"],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = session.load(os.path.join(self.home, "runs", "c1.rec"))
        self.assertEqual(rec.get("boss_tool"), "claude")
        self.assertEqual(rec.get("boss_app"), "Claude Code")
        self.assertEqual(rec.get("boss_ver"), "2.1.354")
        self.assertEqual(rec.get("boss_effort"), "max")

    def _start_detached(self, batch, extra):
        """派一批，等它登记好就关掉等待的外壳，像 Claude Code 退出时那样；返回登记文件。"""
        self._write_brief(batch)
        proc = subprocess.Popen(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), batch], cwd=self.repo,
            env=self._env({"AGY_RESUME_WAIT": "0.2", **extra}), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        rec = os.path.join(self.home, "runs", "a1.rec")
        self._until(lambda: session.load(rec).get("pid"))
        proc.kill()
        proc.wait(timeout=30)
        return rec

    def _until(self, ok, sec=60):
        deadline = time.time() + sec
        while not ok():
            self.assertLess(time.time(), deadline, "等太久了")
            time.sleep(0.05)

    def _calls(self, kind="work"):
        try:
            with open(self.agy_rec, encoding="utf-8") as f:
                return [c for c in map(json.loads, f) if c["role_kind"] == kind]
        except OSError:
            return []

    def _kill_from_outside(self, rec):
        r = session.load(rec)
        for pid in (r.get("agy_pid"), r["pid"]):
            try:
                os.killpg(int(pid), signal.SIGTERM)
            except (OSError, TypeError, ValueError):
                pass

    def test_batch_stopped_from_outside_carries_on_in_same_session(self):
        rec = self._start_detached("b-restart", {"FAKE_WORK_HANG": "1", "FAKE_WORK_COMMIT": "1"})
        self._until(lambda: session.load(rec).get("conv") and self._calls("work"))
        self._kill_from_outside(rec)
        # 干活被打断：同一个编号、同一个会话接着做
        self._until(lambda: len(self._calls("work")) == 2)
        again = self._calls("work")[1]
        self.assertIn("--conversation", again["argv"])
        self.assertTrue(again["prompt"].startswith("刚才被打断，先看 git status"), again["prompt"][:80])
        self._until(lambda: session.load(rec).get("final_verdict"))
        r = session.load(rec)
        self.assertEqual((r["final_verdict"], r["rc"]), ("pass", "0"))
        self.assertTrue(r["interrupted"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "runs", "a2.rec")))

    def test_review_stopped_from_outside_is_done_again(self):
        """审核审到一半被停：重审，不当成问老板；紧挨着又停一下，算同一次。"""
        rec = self._start_detached("b-rerev", {"FAKE_REVIEW_HANG": "1", "FAKE_WORK_COMMIT": "1"})
        self._until(lambda: self._calls("review"))
        self._kill_from_outside(rec)
        time.sleep(0.3)
        self._kill_from_outside(rec)
        self._until(lambda: session.load(rec).get("final_verdict"))
        r = session.load(rec)
        self.assertEqual((r["final_verdict"], r["rc"], len(self._calls("work"))), ("pass", "0", 1))
        self.assertGreaterEqual(len(self._calls("review")), 2)
        self.assertTrue(r["interrupted"])

    def test_agyctl_stop_is_final_and_recorded_as_interrupted(self):
        import stop as stop_mod
        rec = self._start_detached("b-stop", {"FAKE_WORK_HANG": "1"})
        self._until(lambda: session.load(rec).get("conv") and self._calls("work"))
        self.assertTrue(stop_mod.stop_run("a1", home=self.home, source="session 1234abcd (claude)")["ok"])
        r = session.load(rec)
        self.assertEqual((r["rc"], r["stopped_by"]), ("130", "session 1234abcd (claude)"))
        self.assertNotIn("interrupted", r)
        self.assertEqual(len(self._calls("work")), 1)

    def test_second_outside_stop_within_two_minutes_is_obeyed(self):
        clock = os.path.join(self.home, "clock")
        helpers.write_exec(os.path.join(self.bin_dir, "date"), f"""#!/bin/sh
[ "$*" = +%s ] && [ -s "{clock}" ] && exec expr "$(/bin/date +%s)" + "$(cat "{clock}")"
exec /bin/date "$@"
""")
        rec = self._start_detached("b-insist", {"FAKE_WORK_HANG": "2"})
        self._until(lambda: session.load(rec).get("conv") and self._calls("work"))
        self._kill_from_outside(rec)
        self._until(lambda: len(self._calls("work")) == 2)
        with open(clock, "w", encoding="utf-8") as f:
            f.write("30")
        self._kill_from_outside(rec)
        # 第二次照停，登记成被打断，不是正常结束
        self._until(lambda: "end" in session.load(rec))
        self.assertEqual(session.load(rec)["rc"], "130")
        self.assertEqual(len(self._calls("work")), 2)

    def test_stop_during_review_and_detail_has_stop(self):
        import stop as stop_mod
        import tui as tui_mod

        p_lead = helpers.spawn_sleeper()
        p_rev = helpers.spawn_sleeper()
        p_next = helpers.spawn_sleeper()
        self.addCleanup(helpers.kill_proc, p_lead)
        self.addCleanup(helpers.kill_proc, p_rev)
        self.addCleanup(helpers.kill_proc, p_next)
        now = int(time.time())
        # a50 已写 end= 但 review_state=running 且进程还活着，同时有 c51 审核子记录和 next=a52
        helpers.write_rec(self.home, "a50", {
            "kind": "agy", "role": "lead", "batch": "rev-stop", "pid": str(p_lead.pid),
            "start": str(now - 60), "run": str(now - 50), "end": str(now - 5), "rc": "0",
            "review_state": "running", "next": "a52", "state": self.state, "root": self.repo,
        })
        helpers.write_rec(self.home, "c51", {
            "kind": "review", "role": "review", "parent": "a50", "batch": "rev-stop",
            "pid": str(p_rev.pid), "start": str(now - 5), "run": str(now - 5),
            "state": self.state, "root": self.repo,
        })
        helpers.write_rec(self.home, "a52", {
            "kind": "agy", "role": "lead", "batch": "rev-stop-fix1", "pid": str(p_next.pid),
            "start": str(now - 2), "run": str(now - 2), "state": self.state, "root": self.repo,
        })
        # 详情页在「已写 end= 但正在审核」时仍应显示「停掉」
        r50 = dict(session.load(os.path.join(self.home, "runs", "a50.rec")), code="a50", st="done")
        r51 = dict(session.load(os.path.join(self.home, "runs", "c51.rec")), code="c51", st="running")
        ov = tui_mod._build_detail_overlay("a50", r50, [r50, r51], {}, now, "zh")
        self.assertIn("act:stop", [it.get("key") for it in ov["items"]])

        # stop.py 应识别为可停并停掉整条链
        res = stop_mod.stop_run("a50", home=self.home, timeout=5.0, lang="zh")
        self.assertTrue(res["ok"], res)
        for p in (p_lead, p_rev, p_next):
            p.wait(timeout=120)
        self.assertEqual(session.load(os.path.join(self.home, "runs", "a50.rec")).get("review_state"), "done")
        self.assertIn("end", session.load(os.path.join(self.home, "runs", "c51.rec")))
        self.assertIn("end", session.load(os.path.join(self.home, "runs", "a52.rec")))

    def test_review_tier_classification_and_diff_fallback(self):
        # 1a. 纯小源码改动走快审且 diff 用 -W
        with open(os.path.join(self.repo, "app.py"), "w", encoding="utf-8") as f:
            f.write("def greet(name):\n    return f'hello {name}'\n")
        subprocess.run(["git", "-C", self.repo, "add", "app.py"], check=True)
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "-m", "tiny source"], check=True)
        res_tiny = check_mod.run_check(self.repo, base="HEAD~1")
        self.assertEqual(res_tiny["review_tier"], "fast", res_tiny)
        self.assertEqual(res_tiny["source_lines"], 2)
        self.assertEqual(res_tiny["diff_mode"], "-W")

        # 1b. 小改动叠加大量测试/文档/锁文件/生成文件仍走快审（不算这些文件行数）；diff 过大退回 -U15
        with open(os.path.join(self.repo, "app.py"), "a", encoding="utf-8") as f:
            f.write("def bye():\n    return 'bye'\n")
        with open(os.path.join(self.repo, "README.md"), "w", encoding="utf-8") as f:
            f.write("docs\n" * 260)
        os.makedirs(os.path.join(self.repo, "tests"), exist_ok=True)
        with open(os.path.join(self.repo, "tests", "test_app.py"), "w", encoding="utf-8") as f:
            f.write("x = 1\n" * 260)
        with open(os.path.join(self.repo, "gen_file.py"), "w", encoding="utf-8") as f:
            f.write("# Code generated by tool. DO NOT EDIT.\n" + "y = 1\n" * 260)
        with open(os.path.join(self.repo, "pnpm-lock.yaml"), "w", encoding="utf-8") as f:
            f.write("k: v\n" * 260)
        subprocess.run(["git", "-C", self.repo, "add", "-A"], check=True)
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "-m", "small source with docs tests"], check=True)
        res_fast = check_mod.run_check(self.repo, base="HEAD~1")
        self.assertEqual(res_fast["review_tier"], "fast", res_fast)
        self.assertEqual(res_fast["source_lines"], 2)
        self.assertEqual(res_fast["diff_mode"], "-U15")

        # 2. 大改动（>200 行源码）走细审，且 -W 超阈值退回 -U15
        with open(os.path.join(self.repo, "big.py"), "w", encoding="utf-8") as f:
            f.write("".join(f"V_{i} = '{'x' * 140}'\n" for i in range(220)))
        subprocess.run(["git", "-C", self.repo, "add", "big.py"], check=True)
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "-m", "big source"], check=True)
        res_big = check_mod.run_check(self.repo, base="HEAD~1")
        self.assertEqual(res_big["review_tier"], "deep", res_big)
        self.assertGreater(res_big["source_lines"], 200)
        self.assertEqual(res_big["diff_mode"], "-U15")

        # 3. 动了界面走细审
        with open(os.path.join(self.repo, "panel.vue"), "w", encoding="utf-8") as f:
            f.write("<template>hi</template>\n")
        subprocess.run(["git", "-C", self.repo, "add", "panel.vue"], check=True)
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "-m", "ui tweak"], check=True)
        res_ui = check_mod.run_check(self.repo, base="HEAD~1")
        self.assertEqual(res_ui["review_tier"], "deep", res_ui)
        self.assertIn("界面", res_ui["review_tier_reason"])

        # 4. 动了 CI 走细审
        os.makedirs(os.path.join(self.repo, ".github", "workflows"), exist_ok=True)
        with open(os.path.join(self.repo, ".github", "workflows", "test.yml"), "w", encoding="utf-8") as f:
            f.write("name: t\n")
        subprocess.run(["git", "-C", self.repo, "add", ".github/workflows/test.yml"], check=True)
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "-m", "ci tweak"], check=True)
        res_ci = check_mod.run_check(self.repo, base="HEAD~1")
        self.assertEqual(res_ci["review_tier"], "deep", res_ci)
        self.assertIn("CI/门禁", res_ci["review_tier_reason"])

    def test_review_suggest_only_rereview_base_and_facts_sent_to_reviewer(self):
        # 1. 只有建议（即使模型写了 返工）也不返工，且建议截断为 10 条，使用快审模型
        with open(os.path.join(self.repo, "calc.py"), "w", encoding="utf-8") as f:
            f.write("def add(a, b):\n    return a + b\n")
        subprocess.run(["git", "-C", self.repo, "add", "calc.py"], check=True)
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "-m", "add calc"], check=True)
        rev1 = subprocess.check_output(["git", "-C", self.repo, "rev-parse", "HEAD"], text=True).strip()
        self._write_brief("r-sug")
        with open(os.path.join(self.state, "r-sug.out.md"), "w", encoding="utf-8") as f:
            f.write("新增 add\n")
        rs = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "r-sug"],
            cwd=self.repo, env=self._env({"FAKE_REVIEW_MODE": "suggest_only_rework"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rs.returncode, 0, rs.stdout + rs.stderr)
        self.assertIn("结论：通过", rs.stdout)
        self.assertIn("另有 10 条建议", rs.stdout)
        with open(os.path.join(self.state, "r-sug.review.md"), encoding="utf-8") as f:
            rev_txt = f.read()
        self.assertTrue(rev_txt.startswith("结论：通过\n档位：快审（"))
        self.assertIn("- 建议 10\n", rev_txt)
        self.assertNotIn("- 建议 11", rev_txt)
        call1 = _read_jsonl(self.agy_rec)[-1]
        self.assertEqual(call1["argv"][call1["argv"].index("--model") + 1], "gemini-helium-high")
        self.assertEqual(call1["argv"][call1["argv"].index("--effort") + 1], "high")
        self.assertIn("def add(a, b):", call1["prompt"])

        # 2. 复审 diff 从上一轮审核时的提交（rev1）算起
        with open(os.path.join(self.repo, "calc.py"), "a", encoding="utf-8") as f:
            f.write("def sub(a, b):\n    return a - b\n")
        subprocess.run(["git", "-C", self.repo, "add", "calc.py"], check=True)
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "-m", "add sub"], check=True)
        self._write_brief("r-sug-fix1")
        with open(os.path.join(self.state, "r-sug-fix1.out.md"), "w", encoding="utf-8") as f:
            f.write("补充 sub\n")
        prev_rev_file = os.path.join(self.state, "prev.review.md")
        with open(prev_rev_file, "w", encoding="utf-8") as f:
            f.write("结论：返工\n必须改：\n- calc.py:1 补减法\n需要老板看：\n- 无\n")
        rr = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "r-sug-fix1",
             "--base", "HEAD~2", "--prev-review-rev", rev1, "--prev-review", prev_rev_file],
            cwd=self.repo, env=self._env(),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rr.returncode, 0, rr.stdout + rr.stderr)
        call2 = _read_jsonl(self.agy_rec)[-1]
        self.assertIn("返工后的复审", call2["prompt"])
        self.assertIn("calc.py:1 补减法", call2["prompt"])
        with open(os.path.join(self.state, "r-sug-fix1.check.txt"), encoding="utf-8") as f:
            chk_txt = f.read()
        self.assertIn(f"{rev1}..HEAD", chk_txt)

        # 3. 未提交、遗留分身、AI 署名均照常进正式审核；审核判返工才返工
        before_calls = len(_read_jsonl(self.agy_rec))
        head_before_wt = subprocess.check_output(["git", "-C", self.repo, "rev-parse", "HEAD"], text=True).strip()
        with open(os.path.join(self.repo, "calc.py"), "a", encoding="utf-8") as f:
            f.write("def mul(a, b):\n    return a * b\n")
        with open(os.path.join(self.repo, "dirty.txt"), "w", encoding="utf-8") as f:
            f.write("uncommitted\n")
        self._write_brief("r-uncommit")
        with open(os.path.join(self.state, "r-uncommit.out.md"), "w", encoding="utf-8") as f:
            f.write("说明写了不提交\n")
        helpers.write_rec(self.home, "a200", {
            "kind": "agy", "role": "lead", "batch": "r-uncommit", "base": head_before_wt,
        })
        ru = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "r-uncommit"],
            cwd=self.repo, env=self._env(),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(ru.returncode, 0, ru.stdout + ru.stderr)
        self.assertIn("结论：通过", ru.stdout)
        self.assertNotIn("静态拦截", ru.stdout)
        calls_after_u = _read_jsonl(self.agy_rec)
        self.assertEqual(len(calls_after_u), before_calls + 1)
        u_prompt = calls_after_u[-1]["prompt"]
        self.assertIn("未提交文件", u_prompt)
        self.assertIn("def mul(a, b):", u_prompt)
        self.assertIn("dirty.txt", u_prompt)
        with open(os.path.join(self.state, "r-uncommit.review.md"), encoding="utf-8") as f:
            self.assertTrue(f.read().startswith("结论：通过\n档位：快审（"))
        # 清理工作区，继续测遗留分身与 AI 署名
        os.remove(os.path.join(self.repo, "dirty.txt"))
        subprocess.run(["git", "-C", self.repo, "checkout", "--", "calc.py"], check=True)

        # 3b. 本批遗留分身进正式审核（同仓库别批与未登记分身不出现），判通过即通过
        for br in ("agy/own-w", "agy/other-live", "agy/other-done", "agy/unreg"):
            subprocess.run(["git", "-C", self.repo, "branch", br], check=True)
        helpers.write_rec(self.home, "a201", {"kind": "agy", "role": "lead", "batch": "r-branch"})
        helpers.write_rec(self.home, "a202", {
            "kind": "agy", "role": "worker", "parent": "a201", "batch": "r-branch-w", "branch": "agy/own-w",
        })
        helpers.write_rec(self.home, "a203", {"kind": "agy", "role": "lead", "batch": "other-live"})
        helpers.write_rec(self.home, "a204", {
            "kind": "agy", "role": "worker", "parent": "a203", "batch": "other-live-w", "branch": "agy/other-live",
        })
        helpers.write_rec(self.home, "a205", {"kind": "agy", "role": "lead", "batch": "other-done", "end": "10"})
        helpers.write_rec(self.home, "a206", {
            "kind": "agy", "role": "worker", "parent": "a205", "batch": "other-done-w", "branch": "agy/other-done", "end": "10",
        })
        self._write_brief("r-branch")
        with open(os.path.join(self.state, "r-branch.out.md"), "w", encoding="utf-8") as f:
            f.write("留有自己的分身\n")
        rb = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "r-branch"],
            cwd=self.repo, env=self._env(),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rb.returncode, 0, rb.stdout + rb.stderr)
        self.assertIn("结论：通过", rb.stdout)
        b_prompt = _read_jsonl(self.agy_rec)[-1]["prompt"]
        self.assertEqual(len(_read_jsonl(self.agy_rec)), before_calls + 2)
        self.assertIn("agy/own-w", b_prompt)
        for hidden in ("agy/other-live", "agy/other-done", "agy/unreg"):
            self.assertNotIn(hidden, b_prompt)

        # 3c. AI 署名进正式审核；审核判返工才返工
        with open(os.path.join(self.repo, "calc.py"), "a", encoding="utf-8") as f:
            f.write("def div(a, b):\n    return a / b\n")
        subprocess.run(["git", "-C", self.repo, "add", "calc.py"], check=True)
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "-m", "add div\n\nCo-Authored-By: Bot <b@x.com>"], check=True)
        self._write_brief("r-aisig")
        with open(os.path.join(self.state, "r-aisig.out.md"), "w", encoding="utf-8") as f:
            f.write("新增 div\n")
        ra = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "r-aisig"],
            cwd=self.repo, env=self._env({"FAKE_REVIEW_MODE": "rework_always"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(ra.returncode, 0, ra.stdout + ra.stderr)
        self.assertIn("结论：返工", ra.stdout)
        self.assertNotIn("静态拦截", ra.stdout)
        a_prompt = _read_jsonl(self.agy_rec)[-1]["prompt"]
        self.assertEqual(len(_read_jsonl(self.agy_rec)), before_calls + 3)
        self.assertIn("Co-Authored-By: Bot <b@x.com>", a_prompt)

    def test_check_py_worker_branches_scoped_to_rework_chain(self):
        for br in (
            "agy/orig-w", "agy/fix1-w", "agy/fix2-w", "agy/fix3-w",
            "agy/other-live", "agy/other-done", "agy/prev-batch-w", "agy/unregistered",
        ):
            subprocess.run(["git", "-C", self.repo, "branch", br], check=True)
        runs_dir = os.path.join(self.home, "runs")
        # orig -> fix1 -> fix2 -> fix3（返工链）
        helpers.write_rec(self.home, "a1", {"kind": "agy", "role": "lead", "batch": "ch"})
        helpers.write_rec(self.home, "a2", {"kind": "agy", "role": "worker", "parent": "a1", "branch": "agy/orig-w"})
        helpers.write_rec(self.home, "a3", {"kind": "agy", "role": "lead", "batch": "ch-fix1", "fix_of": "a1", "fix_round": "1"})
        helpers.write_rec(self.home, "a4", {"kind": "agy", "role": "worker", "parent": "a3", "branch": "agy/fix1-w"})
        helpers.write_rec(self.home, "a5", {"kind": "agy", "role": "lead", "batch": "ch-fix2", "fix_of": "a1", "fix_round": "2"})
        helpers.write_rec(self.home, "a6", {"kind": "agy", "role": "worker", "parent": "a5", "branch": "agy/fix2-w"})
        helpers.write_rec(self.home, "a7", {"kind": "agy", "role": "lead", "batch": "ch-fix3", "fix_of": "a1", "fix_round": "3"})
        helpers.write_rec(self.home, "a8", {"kind": "agy", "role": "worker", "parent": "a7", "branch": "agy/fix3-w"})
        # 已清理的本批分身（分支不存在）
        helpers.write_rec(self.home, "a8b", {"kind": "agy", "role": "worker", "parent": "a1", "branch": "agy/cleaned-w"})
        # 别的批次（在跑 + 已结束）与连续派批前一批（只有 next，无 fix_of）
        helpers.write_rec(self.home, "a9", {"kind": "agy", "role": "lead", "batch": "other-live"})
        helpers.write_rec(self.home, "a10", {"kind": "agy", "role": "worker", "parent": "a9", "branch": "agy/other-live"})
        helpers.write_rec(self.home, "a11", {"kind": "agy", "role": "lead", "batch": "other-done", "end": "10"})
        helpers.write_rec(self.home, "a12", {"kind": "agy", "role": "worker", "parent": "a11", "branch": "agy/other-done", "end": "10"})
        helpers.write_rec(self.home, "a13", {"kind": "agy", "role": "lead", "batch": "prev", "next": "a5"})
        helpers.write_rec(self.home, "a14", {"kind": "agy", "role": "worker", "parent": "a13", "branch": "agy/prev-batch-w"})

        res_no_parent = check_mod.run_check(self.repo, runs_dir=runs_dir)
        self.assertEqual(res_no_parent["agy_branches"], [])

        res_orig = check_mod.run_check(self.repo, parent_code="a1", runs_dir=runs_dir)
        self.assertEqual(sorted(res_orig["agy_branches"]), ["agy/orig-w"])

        res_fix2 = check_mod.run_check(self.repo, parent_code="a5", runs_dir=runs_dir)
        self.assertEqual(sorted(res_fix2["agy_branches"]), ["agy/fix1-w", "agy/fix2-w", "agy/orig-w"])

    def test_check_py_worktree_diff_and_untracked_when_no_commits(self):
        with open(os.path.join(self.repo, "app.py"), "w", encoding="utf-8") as f:
            f.write("VALUE = 1\n")
        with open(os.path.join(self.repo, "shot.png"), "wb") as f:
            f.write(b"old")
        subprocess.run(["git", "-C", self.repo, "add", "app.py", "shot.png"], check=True)
        subprocess.run(["git", "-C", self.repo, "commit", "-q", "-m", "base files"], check=True)

        # 场景 1：无新提交，有已跟踪修改 + 排除文件修改 + 未跟踪文件（含中文名）
        with open(os.path.join(self.repo, "app.py"), "w", encoding="utf-8") as f:
            f.write("VALUE = 99\n")
        with open(os.path.join(self.repo, "shot.png"), "wb") as f:
            f.write(b"new-img")
        with open(os.path.join(self.repo, "notes_new.txt"), "w", encoding="utf-8") as f:
            f.write("hello\n")
        with open(os.path.join(self.repo, "新页面.py"), "w", encoding="utf-8") as f:
            f.write("x = 1\n")

        diff_out = os.path.join(self.state, "wt.diff")
        res = check_mod.run_check(self.repo, base="HEAD", out_diff=diff_out)
        self.assertTrue(res["diff_from_worktree"])
        self.assertIn("app.py", res["diff_stat"])
        with open(diff_out, encoding="utf-8") as f:
            diff_txt = f.read()
        self.assertIn("VALUE = 99", diff_txt)
        self.assertNotIn("b/shot.png", diff_txt)
        self.assertIn("notes_new.txt", diff_txt)
        self.assertIn("新页面.py", diff_txt)
        # 未跟踪清单置于前部，避免大 diff 截断时丢失文件名
        self.assertLess(diff_txt.index("notes_new.txt"), diff_txt.index("VALUE = 99"))

        # 场景 2：无已跟踪修改，只有未跟踪文件
        subprocess.run(["git", "-C", self.repo, "checkout", "--", "app.py", "shot.png"], check=True)
        diff_out2 = os.path.join(self.state, "wt-only-ut.diff")
        res2 = check_mod.run_check(self.repo, base="HEAD", out_diff=diff_out2)
        self.assertTrue(res2["diff_from_worktree"])
        with open(diff_out2, encoding="utf-8") as f:
            diff_txt2 = f.read()
        self.assertIn("notes_new.txt", diff_txt2)
        self.assertIn("新页面.py", diff_txt2)

    def test_legacy_static_review_tier_still_visible(self):
        import status as status_mod
        now = int(time.time())
        helpers.write_rec(self.home, "a90", {
            "kind": "agy", "role": "lead", "batch": "legacy-s", "root": self.repo, "state": self.state,
            "start": str(now - 20), "run": str(now - 20), "end": str(now - 5), "rc": "0",
            "review_code": "c91", "review_tier": "static", "review_verdict": "rework",
        })
        helpers.write_rec(self.home, "c91", {
            "kind": "review", "role": "review", "parent": "a90", "batch": "legacy-s",
            "root": self.repo, "state": self.state, "start": str(now - 5), "run": str(now - 5),
            "end": str(now - 4), "rc": "0", "review_tier": "static", "review_verdict": "rework",
        })
        rows = status_mod.all_runs(home=self.home, cleanup=False)
        rec = next(r for r in rows if r.get("code") == "a90")
        self.assertEqual(rec.get("review_tier"), "static")
        self.assertEqual(rec.get("review_verdict"), "rework")
        self.assertEqual(status_mod.review_verdict_label(rec["review_verdict"], "zh"), "返工")

    def test_multi_batch_run_three_pass_and_resume_and_no_review(self):
        for name in ("m1", "m2", "m3"):
            self._write_brief(name, f"## 本批任务：连续批次 {name}\n\n完成 {name}。\n")
        r = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "m1", "m2", "m3"],
            cwd=self.repo, env=self._env({"FAKE_WORK_COMMIT": "1", "FAKE_REVIEW_MODE": "suggest_only_rework"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out_lines = r.stdout.splitlines()
        self.assertLessEqual(len(out_lines), 30, r.stdout)
        self.assertIn("连续派批结论：全部完成（3 批）", r.stdout)
        self.assertIn("另有 10 条建议", r.stdout)
        # 小毛病不返工，攒进一份改个名就能派的说明，三批说的是同样几条，只记一次
        with open(os.path.join(self.state, "minor.md"), encoding="utf-8") as f:
            small = f.read()
        self.assertTrue(small.startswith("# 统一改小毛病\n"), small)
        self.assertEqual((small.count("- 建议 1\n"), small.count("### ")), (1, 1), small)
        self.assertIn("攒了 10 条小毛病", r.stdout)

        # 三批全部续接同一会话，且 queue= 依次推进、最后清空
        work_calls = [c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"]
        self.assertEqual(len(work_calls), 3)
        self.assertNotIn("--conversation", work_calls[0]["argv"])
        for wc in work_calls[1:]:
            self.assertIn("--conversation", wc["argv"])
            self.assertEqual(wc["argv"][wc["argv"].index("--conversation") + 1], "conv-work-001")

        # 记录链与 --resume + --no-review
        for name in ("nr1", "nr2"):
            self._write_brief(name, f"## 本批任务：{name}\n\n完成。\n")
        r2 = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "nr1", "nr2", "--resume", "m3", "--no-review"],
            cwd=self.repo, env=self._env(),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertLessEqual(len(r2.stdout.splitlines()), 30, r2.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.state, "nr1.review.md")))
        self.assertFalse(os.path.exists(os.path.join(self.state, "nr2.review.md")))
        w_after = [c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"][-2:]
        for wc in w_after:
            self.assertIn("--conversation", wc["argv"])
            self.assertEqual(wc["argv"][wc["argv"].index("--conversation") + 1], "conv-work-001")

    def test_multi_batch_precheck_stops_midway_and_stop_blocks_next(self):
        # 1. 开跑前校验：缺失说明、重复名、已用名、--answer 多批，一个都不开
        self._write_brief("dup")
        with open(os.path.join(self.state, "used.json"), "w", encoding="utf-8") as f:
            f.write('{"conversation_id": "c-old"}\n')
        self._write_brief("used")
        rp = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "dup", "dup", "missing", "used", "--answer"],
            cwd=self.repo, env=self._env(), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rp.returncode, 2)
        for msg in ("--answer 只能配单批使用", "批次名重复：dup", "缺少批次说明", "missing.md", "批次名 used"):
            self.assertIn(msg, rp.stdout)
        self.assertEqual(_read_jsonl(self.agy_rec), [])
        self.assertFalse(os.path.exists(os.path.join(self.home, "runs", "a1.rec")))

        # 2. 中途停下（s2 的审核写了后面先停）：s3 不开，打印停在哪批、还剩哪几批、接着跑的命令
        self._long_ago()
        for name in ("s1", "s2", "s3"):
            self._write_brief(name, f"## 本批任务：{name}\n\n完成 {name}。\n")
        rm = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "s1", "s2", "s3"],
            cwd=self.repo, env=self._env({"FAKE_REVIEW_MODE": "halt_on:s2"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rm.returncode, 0, rm.stdout + rm.stderr)
        self.assertLessEqual(len(rm.stdout.splitlines()), 30, rm.stdout)
        self.assertIn("停在：s2（问老板）", rm.stdout)
        self.assertIn("还剩：s3", rm.stdout)
        self.assertIn("agy-run.sh s3 --resume s2", rm.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.state, "s3.json")))
        work_calls = [c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"]
        self.assertEqual(len(work_calls), 2)

        # 审核只是有话跟老板说：不停，接着跑下一批
        self._long_ago()
        for name in ("k1", "k2"):
            self._write_brief(name)
        rk = self._run_batches("k1", "k2", FAKE_REVIEW_MODE="ask_on:k1")
        self.assertIn("全部完成（2 批）", rk.stdout)
        self.assertIn(" 问老板（返工 0 轮", rk.stdout)

        # 3. agyctl stop 停掉其中一批，后面的也不再开
        self._long_ago()
        import stop as stop_mod
        for name in ("st1", "st2"):
            self._write_brief(name, f"## 本批任务：{name}\n\n完成 {name}。\n")
        before_n = len([c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"])
        proc = subprocess.Popen(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "st1", "st2"],
            cwd=self.repo, env=self._env({"FAKE_WORK_SLEEP": "300"}),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        target_code = ""
        deadline = time.time() + 120
        while time.time() < deadline:
            for fn in sorted(os.listdir(os.path.join(self.home, "runs"))):
                if fn.endswith(".rec") and fn.startswith("a"):
                    d = session.load(os.path.join(self.home, "runs", fn))
                    if d.get("batch") == "st1" and d.get("pid") and d.get("run"):
                        target_code = fn[:-4]
                        break
            if target_code:
                break
            time.sleep(0.05)
        self.assertTrue(target_code)
        # 等假 agy 真正落下一条记录，避免在 exec 前就被停掉
        rec_deadline = time.time() + 120
        while time.time() < rec_deadline:
            if len([c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"]) > before_n:
                break
            time.sleep(0.05)
        sr = stop_mod.stop_run(target_code, home=self.home, timeout=5.0, lang="zh")
        self.assertTrue(sr["ok"], sr)
        proc.communicate(timeout=120)
        time.sleep(0.3)
        self.assertFalse(os.path.exists(os.path.join(self.state, "st2.json")))
        after_n = len([c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"])
        self.assertEqual(after_n - before_n, 1)

    def test_worker_context_passed_and_disabled(self):
        # 默认 200000 传递给 agy
        self._write_brief("wc-def")
        r1 = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "wc-def", "--no-review"],
            cwd=self.repo, env=self._env(), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        c1 = [c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"][-1]
        self.assertEqual(c1["env"].get("AGY_CLI_AUTO_COMPACT_OVERRIDE"), "200000")

        # 设成 0 时清除（即使外层环境变量里有也不传）
        self._write_brief("wc-off")
        r2 = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "wc-off", "--no-review"],
            cwd=self.repo, env=self._env({"AGY_WORKER_CONTEXT": "0", "AGY_CLI_AUTO_COMPACT_OVERRIDE": "99999"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        c2 = [c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"][-1]
        self.assertNotIn("AGY_CLI_AUTO_COMPACT_OVERRIDE", c2["env"])

    def test_offline_at_the_start_sends_the_same_brief_again(self):
        """开跑时断网，agy 没跑起来：说明还没送到，网通后原样再来，不能只叫老会话「接着做」。"""
        self._write_brief("cold", "## 本批任务：开跑就断网\n\n完成。\n")
        r = self._run_batches("cold", "--no-review", "--resume", "11111111-2222-3333-4444-555555555555",
                              FAKE_WORK_MODE="cold_once", AGY_NET_CHECK_CMD="true", AGY_NET_POLL="0.1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        calls = self._calls()
        self.assertEqual(len(calls), 2)
        self.assertIn("开跑就断网", calls[1]["prompt"])
        self.assertEqual((calls[0]["prompt"], calls[0]["argv"]), (calls[1]["prompt"], calls[1]["argv"]))

    def test_net_retry_on_error_and_exhaustion_and_review(self):
        # 1. 报错断网后自动等网通、续接同一会话并做完
        self._write_brief("net-ok", "## 本批任务：断网续接\n\n完成。\n")
        probe_flag = os.path.join(self.home, "net_probe_count")
        probe_py = os.path.join(self.home, "net_probe.py")
        with open(probe_py, "w", encoding="utf-8") as pf:
            pf.write(
                f"import os, sys\np = {probe_flag!r}\n"
                "n = int(open(p).read()) if os.path.exists(p) else 0\n"
                "open(p, 'w').write(str(n + 1))\n"
                "sys.exit(0 if n >= 1 else 1)\n"
            )
        probe_cmd = f"python3 {probe_py}"
        r = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "net-ok", "--no-review"],
            cwd=self.repo,
            env=self._env({
                "FAKE_WORK_MODE": "net_once",
                "AGY_NET_CHECK_CMD": probe_cmd,
                "AGY_NET_POLL": "0.1",
            }),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        wcalls = [c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"]
        self.assertEqual(len(wcalls), 2)
        self.assertIn("--conversation", wcalls[1]["argv"])
        self.assertIn("刚才断网中断，先看 git status 和待办，接着做", wcalls[1]["prompt"])
        rec1 = session.load(os.path.join(self.home, "runs", "a1.rec"))
        self.assertEqual(rec1.get("net_retries"), "1")
        with open(probe_flag, encoding="utf-8") as pf:
            self.assertGreaterEqual(int(pf.read()), 2)

        # 2. 连续断网到上限时停下并写明断网和接着跑的命令，后续批次不开
        self._write_brief("net-lim1")
        self._write_brief("net-lim2")
        rl = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "net-lim1", "net-lim2"],
            cwd=self.repo,
            env=self._env({
                "FAKE_WORK_MODE": "net_always",
                "AGY_NET_MAX_RETRIES": "2",
                "AGY_NET_CHECK_CMD": "true",
                "AGY_NET_POLL": "0.1",
            }),
            capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(rl.returncode, 0)
        self.assertIn("断网中断（已自动接 2 次仍失败）", rl.stdout)
        self.assertIn("agy-run.sh net-lim2 --resume net-lim1", rl.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.state, "net-lim2.json")))
        lim_calls = [c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"][2:]
        self.assertEqual(len(lim_calls), 3)

        # 3. 审核断网后自动接上并通过，且「核验依据」不误算进建议数
        self._write_brief("rev-net")
        with open(os.path.join(self.state, "rev-net.out.md"), "w", encoding="utf-8") as f:
            f.write("完成\n")
        rr = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "rev-net"],
            cwd=self.repo,
            env=self._env({
                "FAKE_REVIEW_MODE": "net_once",
                "AGY_NET_CHECK_CMD": "true",
                "AGY_NET_POLL": "0.1",
            }),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rr.returncode, 0, rr.stdout + rr.stderr)
        self.assertIn("结论：通过", rr.stdout)
        rev_recs = [
            session.load(os.path.join(self.home, "runs", fn))
            for fn in sorted(os.listdir(os.path.join(self.home, "runs")))
            if fn.startswith("c") and fn.endswith(".rec")
        ]
        self.assertEqual(rev_recs[-1].get("net_retries"), "1")

        self._write_brief("rev-ev")
        with open(os.path.join(self.state, "rev-ev.out.md"), "w", encoding="utf-8") as f:
            f.write("完成\n")
        re_ev = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "rev-ev"],
            cwd=self.repo,
            env=self._env({"FAKE_REVIEW_MODE": "evidence_only"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(re_ev.returncode, 0, re_ev.stdout + re_ev.stderr)
        self.assertNotIn("另有", re_ev.stdout)
        with open(os.path.join(self.state, "rev-ev.review.md"), encoding="utf-8") as rf:
            self.assertIn("建议", rf.read())

        # 「验收核验」不误算进建议数
        self._write_brief("rev-av")
        with open(os.path.join(self.state, "rev-av.out.md"), "w", encoding="utf-8") as f:
            f.write("完成\n")
        re_av = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "rev-av"],
            cwd=self.repo,
            env=self._env({"FAKE_REVIEW_MODE": "accept_verify_only"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(re_av.returncode, 0, re_av.stdout + re_av.stderr)
        self.assertNotIn("另有", re_av.stdout)
        self.assertEqual(
            session.load(os.path.join(self.home, "runs", sorted(
                fn for fn in os.listdir(os.path.join(self.home, "runs"))
                if fn.startswith("c") and fn.endswith(".rec")
            )[-1])).get("review_suggestions"),
            "0",
        )

        # 判了返工但「必须改」和「建议」都空着，一律算问老板，不能直接放行通过
        for bname, rmode in (("rev-empty-rw", "empty_rework"), ("rev-garbled-rw", "garbled_rework")):
            self._write_brief(bname)
            with open(os.path.join(self.state, f"{bname}.out.md"), "w", encoding="utf-8") as f:
                f.write("完成\n")
            rr_empty = subprocess.run(
                ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), bname],
                cwd=self.repo,
                env=self._env({"FAKE_REVIEW_MODE": rmode}),
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(rr_empty.returncode, 0, rr_empty.stdout + rr_empty.stderr)
            self.assertIn("结论：问老板", rr_empty.stdout)
            with open(os.path.join(self.state, f"{bname}.review.md"), encoding="utf-8") as rf:
                txt = rf.read()
            self.assertTrue(txt.startswith("结论：问老板\n"), txt)
            self.assertIn("可能格式异常", txt)
            self.assertEqual(txt.count("需要老板看："), 1, txt)

    def _make_fake_ps_dir(self, resident_pids_file):
        ps_dir = os.path.join(self.home, "fake-ps-bin")
        os.makedirs(ps_dir, exist_ok=True)
        script = f"""#!/usr/bin/env python3
import os, subprocess, sys

real = subprocess.run(["/bin/ps"] + sys.argv[1:], capture_output=True, text=True)
res_file = {resident_pids_file!r}
pids = []
if os.path.exists(res_file):
    try:
        pids = [x.strip() for x in open(res_file, encoding="utf-8") if x.strip().isdigit()]
    except OSError:
        pids = []
labels = [
    "/Applications/magpie.app/Contents/MacOS/magpie mcp artifacts",
    "node /Users/test/.gemini/config/plugins/agy-fast/dist/mcp-server.mjs",
]
mapping = dict(zip(pids, labels))
out_lines = []
for ln in real.stdout.splitlines():
    parts = ln.split(None, 4)
    if len(parts) >= 5 and parts[0] in mapping:
        idx = ln.find(parts[4])
        if idx >= 0:
            ln = ln[:idx] + mapping[parts[0]]
    out_lines.append(ln)
sys.stdout.write("\\n".join(out_lines) + ("\\n" if out_lines else ""))
sys.stderr.write(real.stderr)
sys.exit(real.returncode)
"""
        helpers.write_exec(os.path.join(ps_dir, "ps"), script)
        return ps_dir

    def test_guard_returns_as_soon_as_agy_exits(self):
        runs = os.path.join(self.home, "runs")
        os.makedirs(runs, exist_ok=True)
        t0 = time.monotonic()
        rc = watch.exec_with_guard(
            os.path.join(self.home, "o.json"), runs, "a1", os.path.join(self.home, "o.log"),
            ["sh", "-c", "sleep 0.3; exit 3"], poll_sec=60,
        )
        self.assertEqual(rc, 3)
        self.assertLess(time.monotonic() - t0, 30)

    def test_stall_guard_recovers_and_does_not_false_trigger(self):
        res_file = os.path.join(self.home, "resident.pids")
        ps_dir = self._make_fake_ps_dir(res_file)
        orig_path = os.environ.get("PATH", "")

        # 1. 卡着不动超过阈值时停掉并自动接上
        self._write_brief("stall-ok")
        r = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "stall-ok", "--no-review"],
            cwd=self.repo,
            env=self._env({
                "PATH": f"{ps_dir}:{self.bin_dir}:{orig_path}",
                "FAKE_RESIDENT_PIDS_FILE": res_file,
                "FAKE_WORK_MODE": "stall_once",
                "AGY_STALL_SEC": "1.0",
                "AGY_GUARD_POLL": "0.15",
                "AGY_NET_CHECK_CMD": "true",
                "AGY_NET_POLL": "0.1",
            }),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rec = session.load(os.path.join(self.home, "runs", "a1.rec"))
        self.assertEqual(rec.get("net_retries"), "1")
        with open(os.path.join(self.state, "stall-ok.log"), encoding="utf-8") as f:
            self.assertIn("AGY_STALL:", f.read())

        # 2. 只剩两个常驻插件时，日志还说在等后台任务、或工具步骤一直没有结束标记：都停掉并接着同一会话做完
        for mode in ("bg_stale_once", "open_step_once"):
            bname = mode.replace("_", "-")
            self._write_brief(bname)
            before_stale = len([c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"])
            r_stale = subprocess.run(
                ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), bname, "--no-review"],
                cwd=self.repo,
                env=self._env({
                    "PATH": f"{ps_dir}:{self.bin_dir}:{orig_path}",
                    "FAKE_RESIDENT_PIDS_FILE": res_file,
                    "FAKE_WORK_MODE": mode,
                    "AGY_STALL_SEC": "3",
                    "AGY_GUARD_POLL": "0.15",
                    "AGY_NET_CHECK_CMD": "true",
                    "AGY_NET_POLL": "0.1",
                }),
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(r_stale.returncode, 0, f"{mode}: {r_stale.stdout}{r_stale.stderr}")
            stale_calls = [c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"][before_stale:]
            self.assertEqual(len(stale_calls), 2, mode)
            self.assertIn("--conversation", stale_calls[1]["argv"])
            with open(os.path.join(self.state, f"{bname}.log"), encoding="utf-8") as f:
                stale_log = f.read()
            self.assertIn("AGY_STALL:", stale_log, mode)
            self.assertIn("模型等待超过 3 秒无动静", stale_log, mode)

        # 3. 正在跑子命令、排队等待、等仍活着的后台任务时不会误判卡死
        for mode in ("child_cmd", "queue_wait", "bg_wait"):
            bname = f"busy-{mode}"
            self._write_brief(bname)
            before = len([c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"])
            rb = subprocess.run(
                ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), bname, "--no-review"],
                cwd=self.repo,
                env=self._env({
                    "PATH": f"{ps_dir}:{self.bin_dir}:{orig_path}",
                    "FAKE_RESIDENT_PIDS_FILE": res_file,
                    "FAKE_WORK_MODE": mode,
                    "AGY_STALL_SEC": "0.8",
                    "AGY_GUARD_POLL": "0.15",
                    "AGY_NET_CHECK_CMD": "true",
                }),
                capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(rb.returncode, 0, f"{mode}: {rb.stdout}{rb.stderr}")
            after = len([c for c in _read_jsonl(self.agy_rec) if c["role_kind"] == "work"])
            self.assertEqual(after - before, 1, f"{mode} 误触发了重启")

    def test_bg_wait_descendants_and_wait_run_idle_remind(self):
        import unittest.mock as mock
        import activity as act_mod

        # 1. 常驻插件、未知插件、插件子进程、僵尸进程、ps 失败的判定边界
        self.assertTrue(act_mod.is_resident_plugin("/Applications/magpie.app/Contents/MacOS/magpie mcp artifacts"))
        self.assertTrue(act_mod.is_resident_plugin("node /Users/k/.gemini/config/plugins/agy-fast/dist/mcp-server.mjs"))
        self.assertFalse(act_mod.is_resident_plugin("node /Users/k/.gemini/config/plugins/agy-fast/dist/mcp-server.mjs --cli check"))
        self.assertFalse(act_mod.is_resident_plugin("node /tmp/other/mcp-server.mjs"))
        self.assertFalse(act_mod.is_resident_plugin("python3 /tmp/magpie mcp artifacts"))
        self.assertFalse(act_mod.is_resident_plugin("<defunct>"))
        self.assertFalse(act_mod.is_resident_plugin(""))

        def _fake_ps(stdout, rc=0):
            return mock.Mock(returncode=rc, stdout=stdout)

        only_plugins = (
            "100 1 100 Ss agy -p task\n"
            "101 100 100 S /Applications/magpie.app/Contents/MacOS/magpie mcp artifacts\n"
            "102 100 100 S node /Users/k/.gemini/config/plugins/agy-fast/dist/mcp-server.mjs\n"
            "103 100 100 Z+ <defunct>\n"
        )
        with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps(only_plugins)):
            self.assertFalse(act_mod.has_bg_descendants(100))

        with_bg = only_plugins + "104 100 100 S sleep 300\n"
        with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps(with_bg)):
            self.assertTrue(act_mod.has_bg_descendants(100))

        with_unknown = only_plugins + "105 100 100 S node /tmp/unknown-mcp.mjs\n"
        with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps(with_unknown)):
            self.assertTrue(act_mod.has_bg_descendants(100))

        with_plugin_child = only_plugins + "106 102 100 S /bin/zsh -c go test\n"
        with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps(with_plugin_child)):
            self.assertTrue(act_mod.has_bg_descendants(100))

        with_pgid_orphan = only_plugins + "107 1 100 S sleep 300\n"
        with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps(with_pgid_orphan)):
            self.assertTrue(act_mod.has_bg_descendants(100))

        with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps("", rc=1)):
            self.assertIsNone(act_mod.has_bg_descendants(100))
        with mock.patch.object(act_mod.subprocess, "run", side_effect=OSError("no ps")):
            self.assertIsNone(act_mod.has_bg_descendants(100))

        # 1b. 真 agy 现场：steps 里残留一条未结束的转后台命令，但日志已声明 root agent idle 等后台任务
        runs_dir = os.path.join(self.home, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        st_path = os.path.join(runs_dir, "a90.steps")
        lg_path = os.path.join(self.state, "bg-open-step.log")
        now_t = time.time()
        with open(st_path, "w", encoding="utf-8") as sf:
            sf.write(json.dumps({"i": "4", "t": int(now_t) - 5, "d": "$ "}) + "\n")
        os.utime(st_path, (now_t - 5, now_t - 5))
        with open(lg_path, "w", encoding="utf-8") as lf:
            lf.write("start\nroot agent idle; waiting for 1 background task(s) to finish\n")
        os.utime(lg_path, (now_t - 1, now_t - 1))
        r_open = {"code": "a90", "kind": "agy", "pid": "100", "state": self.state, "batch": "bg-open-step"}
        open_steps = [{"i": "4", "t": int(now_t) - 5, "d": "$ "}]
        with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps(only_plugins)):
            self.assertFalse(act_mod.has_active_work(r_open, step_list=open_steps, log_file=lg_path, agy_pid=100, runs_dir=runs_dir))
        with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps(with_bg)):
            self.assertTrue(act_mod.has_active_work(r_open, step_list=open_steps, log_file=lg_path, agy_pid=100, runs_dir=runs_dir))
        r_cmd = dict(r_open, agy_pid="100")
        with mock.patch.object(act_mod, "RUNS", runs_dir):
            with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps(with_bg)):
                self.assertEqual(act_mod.command_pids([r_cmd]), set(), "只在等后台任务时照样到点提醒")
            # 1c. steps 比 log 晚超过 1s（主 agent 已醒来开新步骤）：步骤没结束不等于在忙，有命令进程才算
            os.utime(st_path, (now_t + 5, now_t + 5))
            for ps_out, busy, pids in ((only_plugins, False, set()), (with_bg, True, {104})):
                with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps(ps_out)):
                    self.assertEqual(act_mod.has_active_work(r_open, step_list=open_steps, log_file=lg_path, agy_pid=100, runs_dir=runs_dir), busy)
                    self.assertEqual(act_mod.command_pids([r_cmd]), pids)
            # 看不到进程表、老登记没写 agy_pid：分不清就按还在忙
            with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps("", rc=1)):
                self.assertTrue(act_mod.has_active_work(r_open, step_list=open_steps, log_file=lg_path, agy_pid=100, runs_dir=runs_dir))
                self.assertIsNone(act_mod.command_pids([r_cmd]))
            with mock.patch.object(act_mod.subprocess, "run", return_value=_fake_ps(with_bg)):
                self.assertIsNone(act_mod.command_pids([r_open]))

        # 2. 30 分钟提醒（wait_run）：无论后台任务已结束还是仍在跑，只要无新动静都提醒老板（返回 75）且不自动停
        for case_name, has_bg in (("stale", False), ("live", True)):
            res_file = os.path.join(self.home, f"res-{case_name}.pids")
            ps_dir = self._make_fake_ps_dir(res_file)
            code = "a91" if not has_bg else "a92"
            batch = f"wr-{case_name}"
            log_p = os.path.join(self.state, f"{batch}.log")
            with open(log_p, "w", encoding="utf-8") as lf:
                lf.write("start\nroot agent idle; waiting for 1 background task(s) to finish\n")
            fake_agy_py = (
                "import os, subprocess, time\n"
                "p1 = subprocess.Popen(['sleep', '60'])\n"
                "p2 = subprocess.Popen(['sleep', '60'])\n"
                f"open({res_file!r}, 'w').write(f'{{p1.pid}}\\n{{p2.pid}}\\n')\n"
                + ("p3 = subprocess.Popen(['sleep', '60'])\n" if has_bg else "p3 = None\n")
                + "try:\n"
                "    time.sleep(60)\n"
                "finally:\n"
                "    for p in (p1, p2, p3):\n"
                "        if p and p.poll() is None:\n"
                "            p.kill(); p.wait()\n"
            )
            proc = subprocess.Popen([sys.executable, "-c", fake_agy_py], start_new_session=True)
            def _kill_group(p=proc):
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except OSError:
                    pass
                try:
                    p.wait(timeout=3)
                except Exception:
                    pass
            self.addCleanup(_kill_group)
            deadline = time.time() + 120
            while time.time() < deadline and not os.path.exists(res_file):
                time.sleep(0.05)
            self.assertTrue(os.path.exists(res_file))
            helpers.write_rec(self.home, code, {
                "kind": "agy", "role": "lead", "batch": batch,
                "pid": str(proc.pid), "state": self.state, "root": self.repo,
                "start": str(int(time.time()) - 10), "run": str(int(time.time()) - 10),
            })
            buf = io.StringIO()
            old_path = os.environ.get("PATH", "")
            with mock.patch.dict(os.environ, {"PATH": f"{ps_dir}:{old_path}"}), \
                 mock.patch.object(act_mod, "RUNS", runs_dir), \
                 mock.patch.object(act_mod, "IDLE", 0.3), \
                 mock.patch.object(watch, "POLL", 0.05):
                rc = watch.wait_run(code, stream=buf, home=self.home, lang="en")
            self.assertEqual(rc, watch.CONFIRM, f"{case_name}: {buf.getvalue()}")
            self.assertIn("Confirmation needed", buf.getvalue())
            self.assertIsNone(proc.poll(), f"{case_name}: wait_run 不应自动停掉进程")
            _kill_group(proc)

        # 3. 断网日志时长文案按实际设置格式化
        self.assertEqual(watch.format_stall_label(360), "6 分钟")
        self.assertEqual(watch.format_stall_label(20), "20 秒")
        self.assertEqual(watch.format_stall_label(90), "1 分 30 秒")
        self.assertEqual(watch.format_stall_label(0.8), "0.8 秒")

    def test_wait_run_reminds_unless_command_progresses(self):
        """步骤一直没结束时，30 分钟提醒看命令进程有没有进展：死锁的命令、丢了结束标记的步骤都要提醒。"""
        import unittest.mock as mock
        import activity as act_mod

        runs_dir = os.path.join(self.home, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        for i, (name, cmds, cpu_step, want) in enumerate((
            ("没有命令进程", set(), 0.0, watch.CONFIRM),
            ("命令死锁", {7}, 0.0, watch.CONFIRM),
            ("命令在用 CPU", {7}, 1.0, 0),
            ("看不到进程表", None, 0.0, 0),
        )):
            with self.subTest(name):
                proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
                self.addCleanup(proc.wait)
                self.addCleanup(proc.kill)
                code = f"a{95 + i}"
                helpers.write_rec(self.home, code, {
                    "kind": "agy", "role": "lead", "batch": f"hang-{i}", "pid": str(proc.pid), "agy_pid": str(proc.pid),
                    "state": self.state, "root": self.repo, "start": str(int(time.time())), "run": str(int(time.time())),
                })
                ticks = [0]

                def _procs(_roots, proc=proc, code=code):
                    ticks[0] += 1
                    if ticks[0] == 30:  # 远超提醒时限仍没提醒：让这次正常结束
                        with open(os.path.join(runs_dir, code + ".rec"), "a", encoding="utf-8") as f:
                            f.write(f"end={int(time.time())}\nrc=0\n")
                        proc.kill()
                        proc.wait()
                    return [(7, ticks[0] * cpu_step, "node")]

                buf = io.StringIO()
                with mock.patch.object(act_mod, "RUNS", runs_dir), \
                     mock.patch.object(act_mod, "IDLE", 0.3), \
                     mock.patch.object(act_mod, "procs", side_effect=_procs), \
                     mock.patch.object(act_mod, "command_pids", return_value=cmds), \
                     mock.patch.object(watch, "POLL", 0.05):
                    rc = watch.wait_run(code, stream=buf, home=self.home, lang="en")
                self.assertEqual(rc, want, buf.getvalue())

    def test_wait_run_ignores_time_asleep(self):
        """电脑睡着的时间不算没动静：醒来重新计时，醒着满 30 分钟照样提醒。"""
        import unittest.mock as mock
        import activity as act_mod

        runs_dir = os.path.join(self.home, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        proc = subprocess.Popen(["sleep", "60"], start_new_session=True)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        helpers.write_rec(self.home, "a120", {
            "kind": "agy", "role": "lead", "batch": "lid", "pid": str(proc.pid), "agy_pid": str(proc.pid),
            "state": self.state, "root": self.repo, "start": str(int(time.time())), "run": str(int(time.time())),
        })
        real_time = time.time
        skew = [0.0]
        ticks = [0]
        woke = [0.0]

        def _sleep(_sec):
            ticks[0] += 1
            skew[0] += 7200 if ticks[0] == 3 else 50  # 第三轮合盖两小时，其余每轮过 50 秒
            if ticks[0] == 3:
                woke[0] = real_time() + skew[0]

        buf = io.StringIO()
        with mock.patch.object(act_mod, "RUNS", runs_dir), \
             mock.patch.object(act_mod, "IDLE", 1800), \
             mock.patch.object(act_mod, "procs", return_value=[(7, 0.0, "node")]), \
             mock.patch.object(act_mod, "command_pids", return_value=set()), \
             mock.patch.object(watch, "POLL", 15), \
             mock.patch.object(watch.time, "sleep", side_effect=_sleep), \
             mock.patch.object(watch.time, "time", side_effect=lambda: real_time() + skew[0]):
            rc = watch.wait_run("a120", stream=buf, home=self.home, lang="en")
        self.assertEqual(rc, watch.CONFIRM, buf.getvalue())
        self.assertGreaterEqual(real_time() + skew[0] - woke[0], 1800, "刚睡醒就提醒了")

    def test_new_code_exits_when_home_removed(self):
        gone_home = os.path.join(self.home, "deleted-home")
        r = subprocess.run(
            ["zsh", "-c", f'AGY_HOME="{gone_home}"; source "{helpers.SCRIPTS_DIR}/lib.zsh"; rmdir "$RUNS" "$AGY_HOME/locks" "$AGY_HOME"; new_code a'],
            capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(r.returncode, 0)


if __name__ == "__main__":
    unittest.main()
