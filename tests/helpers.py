"""测试公共辅助：干净环境、临时 git 仓库、假 agy/codex 可执行文件、进程清理。"""
import contextlib
import io
import json
import os
import shutil
import signal
import stat
import subprocess
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(REPO_ROOT, "scripts")
SCRIPTS_BIN = os.path.join(SCRIPTS_DIR, "bin")
# 要送审的批次说明必须有这两样，不然派活前就被拦下
CASES = "\n- 用例：跑一遍 → 成功\n\n## 真实环境验收\n不需要：测试用的说明\n\n用户原话：「跑通就行」\n"


def clean_env(agy_home, path_prefix=(), extra=None):
    """返回清掉 AGY_*、CLAUDE_CODE_*、ANTIGRAVITY_* 和 CODEX_THREAD_ID 的子进程环境，防止认错组或被 agy-run.sh 拒绝。"""
    env = {}
    for k, v in os.environ.items():
        if k.startswith("AGY_") or k.startswith("CLAUDE_CODE_") or k.startswith("ANTIGRAVITY_") or k in (
            "CODEX_MODEL", "CODEX_EFFORT", "CODEX_THREAD_ID",
        ):
            continue
        env[k] = v
    env["AGY_HOME"] = agy_home
    # 不去动真实的登录：专门测登录的用例自己打开
    env["AGY_OWN_LOGIN"] = "0"
    env.pop("AGY_CLI_FORCE_FILE_TOKEN_STORAGE", None)
    env["AGY_QUOTA_CHECK"] = "off"  # 派活前不查真实额度，专门测这个的用例自己打开
    parts = [str(p) for p in path_prefix] + [SCRIPTS_BIN]
    base_path = env.get("PATH", "/usr/bin:/bin")
    env["PATH"] = os.pathsep.join(parts + [base_path])
    # 避免继承真实 git 配置里的推送拦截
    env.pop("GIT_CONFIG_COUNT", None)
    for k in list(env):
        if k.startswith("GIT_CONFIG_KEY_") or k.startswith("GIT_CONFIG_VALUE_"):
            env.pop(k, None)
    if extra:
        env.update(extra)
    return env


def run_out(func, *args):
    """跑一个会打印的函数，返回它打印的内容。"""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        func(*args)
    return buf.getvalue()


def make_temp_dir(prefix="agy-test-"):
    return tempfile.mkdtemp(prefix=prefix)


def init_repo(path):
    """创建带一次初始提交的临时 git 仓库，返回状态目录路径（.agy）。"""
    os.makedirs(path, exist_ok=True)
    subprocess.run(["git", "init", "-q", "-b", "main", path], check=True)
    subprocess.run(["git", "-C", path, "config", "user.name", "Tester"], check=True)
    subprocess.run(["git", "-C", path, "config", "user.email", "test@example.com"], check=True)
    with open(os.path.join(path, "README.md"), "w", encoding="utf-8") as f:
        f.write("test\n")
    subprocess.run(["git", "-C", path, "add", "README.md"], check=True)
    subprocess.run(["git", "-C", path, "commit", "-q", "-m", "init"], check=True)
    state = os.path.join(path, ".agy")
    os.makedirs(state, exist_ok=True)
    with open(os.path.join(state, ".gitignore"), "w", encoding="utf-8") as f:
        f.write("*\n")
    return state


def write_exec(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


def make_fake_agy(bin_dir, record_file):
    """创建假 agy：支持 --help、models 和 -p（按 stream-json 打印 init/step_update/result）。"""
    script = f"""#!/usr/bin/env python3
import json, os, sys, time

args = sys.argv[1:]
if "--help" in args or "-h" in args:
    print("Usage of agy:")
    print("  --effort  Reasoning effort for the current CLI session (none|low|medium|high|xhigh|max)")
    print("  --model   Model for the current CLI session")
    sys.exit(0)
if args and args[0] == "models":
    if os.environ.get("FAKE_AGY_MODELS_FAIL"):
        sys.exit(1)
    print("Fetching available models...")
    print("gemini-helium-xhigh\\tGemini Helium (XHigh)")
    print("fake-model-a\\tFake Model A")
    print("fake-model-b\\tFake Model B")
    sys.exit(0)

rec = {json.dumps(record_file)}
with open(rec, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": args, "cwd": os.getcwd()}}, ensure_ascii=False) + "\\n")

conv = os.environ.get("FAKE_AGY_CONV", "conv-fake-0001")
sleep_s = float(os.environ.get("FAKE_AGY_SLEEP", "0") or 0)
if sleep_s > 0:
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    time.sleep(sleep_s)
    sys.exit(0)

print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
print(json.dumps({{
    "event": "step_update",
    "step_update": {{
        "step_type": "tool",
        "step_index": 1,
        "state": "ACTIVE",
        "tool_name": "run_command",
        "tool_info": {{"name": "run_command", "parameters": {{"CommandLine": "echo hi"}}}},
    }},
}}), flush=True)
print(json.dumps({{
    "event": "step_update",
    "step_update": {{
        "step_type": "tool",
        "step_index": 1,
        "state": "DONE",
        "duration_seconds": 1,
        "tool_name": "run_command",
        "tool_info": {{"name": "run_command", "output": "hi"}},
    }},
}}), flush=True)
print(json.dumps({{
    "event": "result",
    "result": {{
        "conversation_id": conv,
        "status": "SUCCESS",
        "response": "假 agy 已完成",
        "usage": {{"total_tokens": 100, "input_tokens": 60, "output_tokens": 30, "thinking_tokens": 10, "cache_read_tokens": 0}},
    }},
}}), flush=True)
"""
    return write_exec(os.path.join(bin_dir, "agy"), script)


def make_fake_codex(bin_dir, record_file):
    """创建假 codex：支持 debug models 和 exec（打印 session id 并写方案到 -o 文件）。"""
    script = f"""#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
if len(args) >= 2 and args[0] == "debug" and args[1] == "models":
    if os.environ.get("FAKE_CODEX_MODELS_FAIL"):
        sys.exit(1)
    print(json.dumps({{"models": [{{"supported_reasoning_levels": [{{"effort": "low"}}, {{"effort": "high"}}, {{"effort": "ultra"}}]}}]}}))
    sys.exit(0)

rec = {json.dumps(record_file)}
with open(rec, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": args}}, ensure_ascii=False) + "\\n")

out_path = ""
for i, a in enumerate(args):
    if a == "-o" and i + 1 < len(args):
        out_path = args[i + 1]
print("session id: fake-codex-session-01")
if out_path:
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("# 假方案\\n\\n方案内容。\\n")
print("tokens used\\n123")
"""
    return write_exec(os.path.join(bin_dir, "codex"), script)


def spawn_sleeper(seconds=900):
    """起一个独立进程组的 sleep 进程，用于模拟在跑/排队/等重活任务。用例结束时会杀掉；
    留得久一点，免得机器忙、用例跑得慢时它先自己退出。"""
    return subprocess.Popen(["sleep", str(seconds)], start_new_session=True)


def kill_proc(proc):
    if proc is None:
        return
    try:
        pgid = os.getpgid(proc.pid)
        if pgid == proc.pid:
            os.killpg(pgid, signal.SIGKILL)
        else:
            proc.kill()
    except OSError:
        pass
    try:
        proc.wait(timeout=5)
    except Exception:
        pass


def kill_pid(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return
    try:
        if os.getpgid(pid) == pid:
            os.killpg(pid, signal.SIGKILL)
        else:
            os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def write_rec(agy_home, code, fields):
    runs = os.path.join(agy_home, "runs")
    os.makedirs(runs, exist_ok=True)
    path = os.path.join(runs, f"{code}.rec")
    with open(path, "w", encoding="utf-8") as f:
        for k, v in fields.items():
            f.write(f"{k}={v}\n")
    return path


def rmtree_safe(path):
    if path and os.path.exists(path):
        shutil.rmtree(path, ignore_errors=True)
