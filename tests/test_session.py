"""宿主识别与按会话分组测试（Claude、Codex、Antigravity、terminal）。"""
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import gate  # noqa: E402
import session  # noqa: E402
import status  # noqa: E402
import tell  # noqa: E402
import tui  # noqa: E402


class HostDetectionTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-host-home-")
        self.repo = helpers.make_temp_dir("agy-host-repo-")
        self.bin_dir = helpers.make_temp_dir("agy-host-bin-")
        self.state = helpers.init_repo(self.repo)
        self.agy_rec = os.path.join(self.home, "agy-calls.jsonl")
        self.codex_rec = os.path.join(self.home, "codex-calls.jsonl")
        helpers.make_fake_agy(self.bin_dir, self.agy_rec)
        helpers.make_fake_codex(self.bin_dir, self.codex_rec)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            helpers.kill_proc(p)
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)
        helpers.rmtree_safe(self.bin_dir)

    def _run_py(self, script, args=(), extra_env=None):
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=extra_env)
        return subprocess.run(
            ["python3", "-I", os.path.join(helpers.SCRIPTS_DIR, script), *args],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=15,
        )

    def _run_zsh(self, script, args=(), extra_env=None):
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=extra_env)
        return subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, script), *args],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=20,
        )

    def test_session_py_all_hosts_and_claude_side_chat_grouping(self):
        # 1. Claude 主会话（带应用编号）
        claude_main = "claude-main-11112222"
        r_main = self._run_py("session.py", extra_env={
            "CLAUDE_CODE_SESSION_ID": claude_main,
            "CLAUDE_CODE_HOST_SESSION_ID": "local_abcd1234efgh",
        })
        self.assertEqual(r_main.returncode, 0, r_main.stderr)
        self.assertEqual(
            r_main.stdout.strip(),
            f"{claude_main}|{claude_main}||abcd1234efgh|claude abcd1234|claude",
        )

        # 2. Claude 侧边聊天归到主会话组（通过 ~/.claude/projects 模拟）
        fake_home = helpers.make_temp_dir("agy-fake-user-home-")
        self.addCleanup(helpers.rmtree_safe, fake_home)
        proj_dir = os.path.join(fake_home, ".claude", "projects", "demo")
        os.makedirs(proj_dir, exist_ok=True)
        claude_side = "claude-side-33334444"
        with open(os.path.join(proj_dir, claude_side + ".jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"sessionId": claude_main}) + "\n")

        r_side = self._run_py("session.py", extra_env={
            "HOME": fake_home,
            "CLAUDE_CODE_SESSION_ID": claude_side,
            "CLAUDE_CODE_SIDE_CHAT": "1",
            "CLAUDE_CODE_HOST_SESSION_ID": "local_side9999xxxx",
        })
        self.assertEqual(r_side.returncode, 0, r_side.stderr)
        self.assertEqual(
            r_side.stdout.strip(),
            f"{claude_main}|{claude_side}|side|side9999xxxx|claude abcd1234|claude",
        )

        # 3. Codex 会话（不应读取 CLAUDE_CODE_HOST_SESSION_ID / SIDE_CHAT）
        codex_tid = "1a2b3c4d-5555-6666-7777-888899990000"
        r_codex = self._run_py("session.py", extra_env={
            "CODEX_THREAD_ID": codex_tid,
            "CLAUDE_CODE_HOST_SESSION_ID": "local_shouldignore",
            "CLAUDE_CODE_SIDE_CHAT": "1",
        })
        self.assertEqual(r_codex.returncode, 0, r_codex.stderr)
        self.assertEqual(
            r_codex.stdout.strip(),
            f"{codex_tid}|{codex_tid}|||codex 1a2b3c4d|codex",
        )

        # 4. Antigravity 会话
        agy_cid = "9f8e7d6c-1111-2222-3333-444455556666"
        r_agy = self._run_py("session.py", extra_env={
            "ANTIGRAVITY_CONVERSATION_ID": agy_cid,
            "ANTIGRAVITY_AGENT": "1",
        })
        self.assertEqual(r_agy.returncode, 0, r_agy.stderr)
        self.assertEqual(
            r_agy.stdout.strip(),
            f"{agy_cid}|{agy_cid}|||antigravity 9f8e7d6c|antigravity",
        )

        # 5. 都不设 → terminal
        r_term = self._run_py("session.py")
        self.assertEqual(r_term.returncode, 0, r_term.stderr)
        self.assertEqual(r_term.stdout.strip(), "terminal||||terminal|terminal")

        # 6. --label（给 heavy.sh 和 gate.py 用）
        for env_patch, want in (
            ({"CLAUDE_CODE_SESSION_ID": claude_main, "CLAUDE_CODE_HOST_SESSION_ID": "local_abcd1234efgh"}, "claude abcd1234"),
            ({"CODEX_THREAD_ID": codex_tid}, "codex 1a2b3c4d"),
            ({"ANTIGRAVITY_CONVERSATION_ID": agy_cid}, "antigravity 9f8e7d6c"),
            ({}, "terminal"),
            # AGY_GROUP 已指向 Claude 主会话时，即使存在 ANTIGRAVITY_CONVERSATION_ID 也不被误标为 antigravity
            ({"AGY_GROUP": claude_main, "ANTIGRAVITY_CONVERSATION_ID": agy_cid}, "claude abcd1234"),
        ):
            rl = self._run_py("session.py", args=["--label"], extra_env=env_patch)
            self.assertEqual(rl.returncode, 0, rl.stderr)
            self.assertEqual(rl.stdout.strip(), want, env_patch)

    def test_status_list_tui_tell_and_records_show_host(self):
        codex_tid = "1a2b3c4d-5555-6666-7777-888899990000"
        agy_cid = "9f8e7d6c-1111-2222-3333-444455556666"
        claude_main = "claude-main-11112222"
        claude_side = "claude-side-33334444"

        # 实际跑 agy-run.sh（codex 与 antigravity 各自派一批）
        with open(os.path.join(self.state, "b-codex.md"), "w", encoding="utf-8") as f:
            f.write("codex brief\n")
        r_cx = self._run_zsh("agy-run.sh", ["b-codex", "--no-review"], extra_env={"CODEX_THREAD_ID": codex_tid, "AGY_POLL": "0.1"})
        self.assertEqual(r_cx.returncode, 0, r_cx.stdout + r_cx.stderr)
        self.assertIn("组 codex 1a2b3c4d", r_cx.stdout)

        with open(os.path.join(self.state, "b-agy.md"), "w", encoding="utf-8") as f:
            f.write("agy brief\n")
        r_ag = self._run_zsh("agy-run.sh", ["b-agy", "--no-review"], extra_env={"ANTIGRAVITY_CONVERSATION_ID": agy_cid, "AGY_POLL": "0.1"})
        self.assertEqual(r_ag.returncode, 0, r_ag.stdout + r_ag.stderr)
        self.assertIn("组 antigravity 9f8e7d6c", r_ag.stdout)

        # 实际跑 codex-plan.sh（terminal 派）
        with open(os.path.join(self.state, "p-term.md"), "w", encoding="utf-8") as f:
            f.write("plan brief\n")
        r_pl = self._run_zsh("codex-plan.sh", ["p-term"], extra_env={"AGY_POLL": "0.1"})
        self.assertEqual(r_pl.returncode, 0, r_pl.stdout + r_pl.stderr)
        self.assertIn("组 terminal", r_pl.stdout)

        # 检查运行记录 client 字段（seq 全机递增：a1、a2、c3）
        self.assertEqual(session.load(os.path.join(self.home, "runs", "a1.rec"))["client"], "codex")
        self.assertEqual(session.load(os.path.join(self.home, "runs", "a2.rec"))["client"], "antigravity")
        self.assertEqual(session.load(os.path.join(self.home, "runs", "c3.rec"))["client"], "terminal")

        # 植入一条在跑记录（供 tell 测试）与 Claude 侧边聊天派的记录
        p_live = helpers.spawn_sleeper(60)
        self.procs.append(p_live)
        now = int(time.time())
        helpers.write_rec(self.home, "a9", {
            "kind": "agy", "role": "lead", "client": "claude",
            "group": claude_main, "by": claude_side, "via": "side", "host": "side9999xxxx",
            "batch": "side-batch", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 30), "run": str(now - 20), "pid": str(p_live.pid),
            "model": "fake-model-a", "effort": "xhigh",
        })
        os.makedirs(os.path.join(self.home, "sessions"), exist_ok=True)
        with open(os.path.join(self.home, "sessions", claude_main), "w", encoding="utf-8") as f:
            f.write(f"group={claude_main}\nhost=abcd1234efgh\nkind=\nclient=claude\n")
        with open(os.path.join(self.home, "sessions", claude_side), "w", encoding="utf-8") as f:
            f.write(f"group={claude_main}\nhost=side9999xxxx\nkind=side\nclient=claude\n")

        # status.sh（按各宿主查看本组）与 list 与单条详情
        rs_cx = self._run_zsh("status.sh", extra_env={"CODEX_THREAD_ID": codex_tid})
        self.assertEqual(rs_cx.returncode, 0, rs_cx.stderr)
        self.assertIn("group codex 1a2b3c4d (this session)", rs_cx.stdout)

        rs_ag = self._run_zsh("status.sh", extra_env={"ANTIGRAVITY_CONVERSATION_ID": agy_cid})
        self.assertEqual(rs_ag.returncode, 0, rs_ag.stderr)
        self.assertIn("group antigravity 9f8e7d6c (this session)", rs_ag.stdout)

        rs_term = self._run_zsh("status.sh")
        self.assertEqual(rs_term.returncode, 0, rs_term.stderr)
        self.assertIn("group terminal (this session)", rs_term.stdout)

        rl = self._run_zsh("status.sh", ["list"])
        self.assertEqual(rl.returncode, 0, rl.stderr)
        for want in ("codex 1a2b3c4d", "antigravity 9f8e7d6c", "claude abcd1234", "terminal", "started by side chat side9999 (claude)"):
            self.assertIn(want, rl.stdout)

        rd_a9 = self._run_zsh("status.sh", ["a9"])
        self.assertIn("group claude abcd1234", rd_a9.stdout)
        self.assertIn("started by side chat side9999 (claude)", rd_a9.stdout)

        # tell.sh 来源均标出宿主
        inbox = os.path.join(self.state, "side-batch.inbox.md")
        for extra_env, want in (
            ({"CODEX_THREAD_ID": codex_tid}, "from codex 1a2b3c4d"),
            ({"ANTIGRAVITY_CONVERSATION_ID": agy_cid}, "from antigravity 9f8e7d6c"),
            ({"CLAUDE_CODE_SESSION_ID": claude_main, "CLAUDE_CODE_HOST_SESSION_ID": "local_abcd1234efgh"}, "from session abcd1234 (claude)"),
            ({}, "from terminal"),
        ):
            rt = self._run_zsh("tell.sh", ["a9", "note"], extra_env=extra_env)
            self.assertEqual(rt.returncode, 0, rt.stdout + rt.stderr)
            with open(inbox, encoding="utf-8") as f:
                self.assertIn(want, f.read())

        # TUI 任务页不再按会话分组显示标题；详情页显示各宿主标签
        with mock.patch.object(session, "HOME", self.home), \
             mock.patch.object(session, "SESS", os.path.join(self.home, "sessions")), \
             mock.patch.object(status, "HOME", self.home), \
             mock.patch.object(status, "RUNS", os.path.join(self.home, "runs")):
            data = status.list_groups(home=self.home, cleanup=False)
            st = tui.new_state(runs_data=data, width=100, height=30, lang="en", only_live=False)
            grid = tui.TextGrid(30, 100)
            tui.render(st, grid)
            rendered = grid.text()
            self.assertNotIn("group claude abcd1234", rendered)
            for code, want_host in (
                ("a9", "side chat, main abcd1234"),
                ("a1", "Codex"),
                ("a2", "Antigravity"),
                ("c3", "terminal"),
            ):
                ds = dict(st)
                ds["selected_code"] = code
                ds, acts = tui.handle_event(ds, {"type": "key", "key": "ENTER"})
                ds = tui.execute_actions(ds, acts)
                dgrid = tui.TextGrid(30, 100)
                tui.render(ds, dgrid)
                self.assertIn(want_host, dgrid.text(), code)

    def test_gate_and_heavy_use_unified_host_label(self):
        codex_tid = "1a2b3c4d-5555-6666-7777-888899990000"
        agy_cid = "9f8e7d6c-1111-2222-3333-444455556666"
        # gate.py enter 记录 who（用假采样与立刻退出，避免等待）
        fake = os.path.join(self.home, "fake.json")
        with open(fake, "w", encoding="utf-8") as f:
            json.dump({"level": 1, "r": 0.9, "load": 0.1, "out_mb": 0.0}, f)
        p = helpers.spawn_sleeper(30)
        self.procs.append(p)
        rg = self._run_py("gate.py", ["enter", str(p.pid), "echo"], extra_env={
            "CODEX_THREAD_ID": codex_tid,
            "AGY_GATE_FAKE": fake,
        })
        self.assertEqual(rg.returncode, 0, rg.stderr)
        hdir = os.path.join(self.home, "heavy")
        tickets = [x for x in os.listdir(hdir) if x.startswith("r.")]
        self.assertEqual(len(tickets), 1)
        with open(os.path.join(hdir, tickets[0]), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["who"], "codex 1a2b3c4d")
        self._run_py("gate.py", ["leave", str(p.pid)])

        # heavy.sh 退回旧锁时也使用统一宿主标识
        rh = self._run_zsh("heavy.sh", ["true"], extra_env={
            "ANTIGRAVITY_CONVERSATION_ID": agy_cid,
            "AGY_GATE_FAKE": fake,
        })
        self.assertEqual(rh.returncode, 0, rh.stdout + rh.stderr)
        # 同时通过直接调用 session.caller_label 验证 heavy.sh 同款命令输出
        rl = self._run_py("session.py", ["--label"], extra_env={"ANTIGRAVITY_CONVERSATION_ID": agy_cid})
        self.assertEqual(rl.stdout.strip(), "antigravity 9f8e7d6c")


if __name__ == "__main__":
    unittest.main()
