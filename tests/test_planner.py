"""出方案后端切换（codex / claude）测试：全程用假可执行文件，不调真 claude/codex。"""
import json
import os
import subprocess
import sys
import unittest
import uuid

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import session  # noqa: E402
import settings  # noqa: E402
import status  # noqa: E402


def make_fake_claude(bin_dir, record_file):
    script = f"""#!/usr/bin/env python3
import json, os, sys

args = sys.argv[1:]
prompt = sys.stdin.read()
rec = {json.dumps(record_file)}
with open(rec, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": args, "prompt": prompt, "cwd": os.getcwd(), "env": dict(os.environ)}}, ensure_ascii=False) + "\\n")

if os.environ.get("FAKE_CLAUDE_FAIL"):
    sys.stderr.write("fake claude error\\n")
    print("partial output should not overwrite plan")
    sys.exit(1)

if os.environ.get("FAKE_CLAUDE_RAW"):
    print("# 非 JSON 原始方案\\n\\n依然要保存下来\\n")
    sys.exit(0)

if "--resume" in args:
    sid = args[args.index("--resume") + 1]
    result = f"# 续接方案\\n\\nsession={{sid}}\\n"
    usage = {{"input_tokens": 10, "cache_creation_input_tokens": 5, "cache_read_input_tokens": 200, "output_tokens": 25}}
else:
    sid = args[args.index("--session-id") + 1]
    result = f"# Claude 方案\\n\\nsession={{sid}}\\n"
    usage = {{"input_tokens": 100, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 300, "output_tokens": 50}}

# 第一次请求拆成两条消息，编号相同
for mid in ("m1", "m1", "m2"):
    print(json.dumps({{"type": "assistant", "message": {{"id": mid}}}}))
print(json.dumps({{"type": "result", "result": result, "session_id": sid, "usage": usage, "total_cost_usd": 1.234, "num_turns": 6}}, ensure_ascii=False))
"""
    return helpers.write_exec(os.path.join(bin_dir, "claude"), script)


class PlannerTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-plan-home-")
        self.repo = helpers.make_temp_dir("agy-plan-repo-")
        self.bin_dir = helpers.make_temp_dir("agy-plan-bin-")
        self.state = helpers.init_repo(self.repo)
        self.claude_rec = os.path.join(self.home, "claude-calls.jsonl")
        self.codex_rec = os.path.join(self.home, "codex-calls.jsonl")
        make_fake_claude(self.bin_dir, self.claude_rec)
        helpers.make_fake_codex(self.bin_dir, self.codex_rec)

    def tearDown(self):
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)
        helpers.rmtree_safe(self.bin_dir)

    def _run_plan(self, args, extra_env=None):
        merged = {"AGY_POLL": "0.1"}
        if extra_env:
            merged.update(extra_env)
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=merged)
        return subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "codex-plan.sh"), *args],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
        )

    def _calls(self, path):
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f.read().splitlines() if line.strip()]

    def test_claude_planner_readonly_flags_plan_and_resume(self):
        settings.save_file({
            "AGY_PLANNER": "claude",
            "AGY_CLAUDE_MODEL": "claude-test-m",
            "AGY_CLAUDE_EFFORT": "high",
        }, home=self.home)
        with open(os.path.join(self.state, "design.md"), "w", encoding="utf-8") as f:
            f.write("设计一个只读方案\n")

        dirty_env = {
            "CLAUDE_CODE_SESSION_ID": "sess-parent-1234",
            "CLAUDE_CODE_CHILD_SESSION": "1",
            "CLAUDE_CODE_SIDE_CHAT": "1",
            "CLAUDE_CODE_HOST_SESSION_ID": "local_host123",
            "CLAUDE_CODE_EFFORT_LEVEL": "max",
            "CLAUDE_CODE_ENTRYPOINT": "cli",
            "CLAUDE_AGENT_SDK_VERSION": "1.0",
            "CLAUDE_EFFORT": "max",
            "CLAUDE_CODE_OAUTH_TOKEN": "fake-oauth-token",
        }
        r1 = self._run_plan(["design"], extra_env=dirty_env)
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        self.assertIn("claude 编号 c1", r1.stdout)

        calls = self._calls(self.claude_rec)
        self.assertEqual(len(calls), 1)
        child_env = calls[0]["env"]
        for k in (
            "CLAUDE_CODE_SESSION_ID",
            "CLAUDE_CODE_CHILD_SESSION",
            "CLAUDE_CODE_SIDE_CHAT",
            "CLAUDE_CODE_HOST_SESSION_ID",
            "CLAUDE_CODE_EFFORT_LEVEL",
            "CLAUDE_CODE_ENTRYPOINT",
            "CLAUDE_AGENT_SDK_VERSION",
            "CLAUDE_EFFORT",
        ):
            self.assertNotIn(k, child_env, f"内部变量未清理：{k}")
        self.assertEqual(child_env.get("CLAUDE_CODE_OAUTH_TOKEN"), "fake-oauth-token")
        argv = calls[0]["argv"]
        self.assertIn("-p", argv)
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "default")
        self.assertEqual(argv[argv.index("--model") + 1], "claude-test-m")
        self.assertEqual(argv[argv.index("--effort") + 1], "high")
        self.assertEqual(argv[argv.index("--output-format") + 1], "stream-json")
        sid = argv[argv.index("--session-id") + 1]
        uuid.UUID(sid)  # 合法 UUID
        allowed_slice = argv[argv.index("--allowedTools") + 1: argv.index("--disallowedTools")]
        denied_slice = argv[argv.index("--disallowedTools") + 1:]
        for tool in ("Read", "Grep", "Glob", "WebSearch", "WebFetch"):
            self.assertIn(tool, allowed_slice)
        self.assertFalse(any(t.startswith("Bash") for t in allowed_slice))
        for tool in ("Edit", "Write", "NotebookEdit", "Bash"):
            self.assertIn(tool, denied_slice)
        # 不带 CLAUDE.md、技能、插件、MCP 和别的工具，缓存用 5 分钟档：开头要花的 token 少一个数量级
        self.assertIn("--safe-mode", argv)
        self.assertIn("--strict-mcp-config", argv)
        self.assertEqual(argv[argv.index("--tools") + 1: argv.index("--allowedTools")], ["Read", "Grep", "Glob", "WebSearch", "WebFetch"])
        self.assertTrue(argv[argv.index("--system-prompt") + 1])
        self.assertEqual(child_env.get("FORCE_PROMPT_CACHING_5M"), "1")
        self.assertIn("只读的技术方案顾问", calls[0]["prompt"])
        self.assertIn("只能读文件和查资料，不能运行命令", calls[0]["prompt"])
        self.assertIn("设计一个只读方案", calls[0]["prompt"])
        self.assertIn("合计 token=170（缓存读 300，请求 2 次，约 $1.23）", r1.stdout)

        plan_path = os.path.join(self.state, "design.plan.md")
        with open(plan_path, encoding="utf-8") as f:
            plan_txt = f.read()
        self.assertIn("# Claude 方案", plan_txt)
        self.assertIn(sid, plan_txt)

        rec1 = session.load(os.path.join(self.home, "runs", "c1.rec"))
        self.assertEqual(rec1["planner"], "claude")
        self.assertEqual(rec1["model"], "claude-test-m")
        self.assertEqual(rec1["effort"], "high")
        self.assertEqual(rec1["conv"], sid)
        self.assertEqual(rec1["tokens"], "170")  # 不含缓存读，和 agy 一个口径
        self.assertEqual((rec1["cache_read"], rec1["cost"]), ("300", "1.23"))
        rec1_done = dict(rec1, code="c1", st="done")
        self.assertIn("170 tokens", status.state_word(rec1_done, runs=[rec1_done]))
        self.assertIn("用量：170 token · 缓存读 300 · 约 $1.23", status.format_detail(rec1_done, [rec1_done], lang="zh"))

        # 失败时不覆盖已有方案
        rf = self._run_plan(["design", "--resume"], extra_env={"FAKE_CLAUDE_FAIL": "1"})
        self.assertNotEqual(rf.returncode, 0)
        with open(plan_path, encoding="utf-8") as f:
            self.assertIn("# Claude 方案", f.read())

        # 续接沿用同一 UUID（即便环境改回 codex，日志记录的 planner=claude 仍能续接），并校验权限、用量与环境清理
        r2 = self._run_plan(["design", "--resume"], extra_env=dict(dirty_env, AGY_PLANNER="codex"))
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        self.assertIn("合计 token=40（", r2.stdout)
        call_r = self._calls(self.claude_rec)[-1]
        self.assertNotIn("CLAUDE_EFFORT", call_r["env"])
        self.assertNotIn("CLAUDE_CODE_SESSION_ID", call_r["env"])
        self.assertEqual(call_r["env"].get("CLAUDE_CODE_OAUTH_TOKEN"), "fake-oauth-token")
        self.assertEqual(call_r["argv"][call_r["argv"].index("--permission-mode") + 1], "default")
        self.assertIn("Bash", call_r["argv"][call_r["argv"].index("--disallowedTools") + 1:])
        self.assertIn("--resume", call_r["argv"])
        self.assertEqual(call_r["argv"][call_r["argv"].index("--resume") + 1], sid)
        with open(plan_path, encoding="utf-8") as f:
            self.assertIn("# 续接方案", f.read())

        # JSON 解析失败时仍保留原始输出作方案，用量记 ?
        r_raw = self._run_plan(["design", "--resume"], extra_env={"FAKE_CLAUDE_RAW": "1"})
        self.assertEqual(r_raw.returncode, 0, r_raw.stdout + r_raw.stderr)
        self.assertIn("合计 token=?", r_raw.stdout)
        with open(plan_path, encoding="utf-8") as f:
            self.assertIn("非 JSON 原始方案", f.read())

        self.assertFalse(os.path.exists(self.codex_rec))

    def test_invalid_planner_rejected(self):
        with open(os.path.join(self.state, "bad.md"), "w", encoding="utf-8") as f:
            f.write("test\n")
        r = self._run_plan(["bad"], extra_env={"AGY_PLANNER": "unknown"})
        self.assertEqual(r.returncode, 2)
        self.assertIn("boss、agy、codex 或 claude", r.stdout)

    def test_status_shows_claude_and_codex_planner_and_model(self):
        rc = {
            "code": "c1", "kind": "codex", "role": "codex", "planner": "claude",
            "batch": "d1", "proj": "demo", "st": "running", "start": "100", "run": "100",
            "model": "claude-fable-5-2", "effort": "xhigh", "conv": "uuid-1", "state": self.state,
        }
        rx = {
            "code": "c2", "kind": "codex", "role": "codex", "planner": "codex",
            "batch": "d2", "proj": "demo", "st": "running", "start": "100", "run": "100",
            "model": "clirelay/gpt-6.3-astra", "effort": "ultra", "conv": "sess-2", "state": self.state,
        }
        self.assertIn("claude planning (read-only)", status.doing(rc))
        self.assertIn("claude-fable-5-2", status.doing(rc))
        self.assertIn("codex planning (read-only)", status.doing(rx))
        self.assertIn("clirelay/gpt-6.3-astra", status.doing(rx))
        self.assertIn("c1 claude d1", status.line(rc, runs=[rc], now=110))
        self.assertIn("c2 codex d2", status.line(rx, runs=[rx], now=110))
        self.assertIn("c1 (claude)", status.format_detail(rc, [rc], now=110))
        self.assertIn("claude-fable-5-2", status.format_detail(rc, [rc], now=110))


if __name__ == "__main__":
    unittest.main()
