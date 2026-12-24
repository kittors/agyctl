"""只读查询脚本 ask.sh 与 q 编号在 status/agyctl/tui/settings 中的完整单测。"""
import json
import os
import subprocess
import sys
import time
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import activity  # noqa: E402
import metrics  # noqa: E402
import session  # noqa: E402
import settings  # noqa: E402
import status  # noqa: E402
import stop  # noqa: E402
import tui  # noqa: E402
import watch  # noqa: E402

ASK_SH = os.path.join(helpers.SCRIPTS_DIR, "ask.sh")
AGYCTL = os.path.join(helpers.SCRIPTS_DIR, "agyctl")


def _make_fake_agy_ask(bin_dir, rec_file):
    """假 agy：记录每次调用参数、并发窗口、支持长输出、追问增量 token、改仓库、出错、限流。"""
    script = f"""#!/usr/bin/env python3
import fcntl, json, os, sys, time

args = sys.argv[1:]
if "--help" in args or "-h" in args:
    print("Usage of agy:")
    print("  --effort  Reasoning effort (none|low|medium|high|xhigh|max)")
    print("  --model   Model")
    sys.exit(0)
if args and args[0] == "models":
    print("gemini-helium-xhigh\\tGemini Helium (XHigh)")
    print("gemini-helium-high\\tGemini Helium (High)")
    sys.exit(0)

prompt = args[args.index("-p") + 1] if "-p" in args and args.index("-p") + 1 < len(args) else ""
conv_in = args[args.index("--conversation") + 1] if "--conversation" in args and args.index("--conversation") + 1 < len(args) else ""
rec = {json.dumps(rec_file)}
active_file = rec + ".active"
max_file = rec + ".max_active"
lock_file = rec + ".lock"

def update_active(delta):
    with open(lock_file, "a+", encoding="utf-8") as lf:
        fcntl.flock(lf.fileno(), fcntl.LOCK_EX)
        cur = 0
        if os.path.exists(active_file):
            try:
                cur = int(open(active_file, encoding="utf-8").read().strip() or "0")
            except ValueError:
                cur = 0
        cur = max(0, cur + delta)
        with open(active_file, "w", encoding="utf-8") as af:
            af.write(str(cur))
        prev_max = 0
        if os.path.exists(max_file):
            try:
                prev_max = int(open(max_file, encoding="utf-8").read().strip() or "0")
            except ValueError:
                prev_max = 0
        if cur > prev_max:
            with open(max_file, "w", encoding="utf-8") as mf:
                mf.write(str(cur))
        fcntl.flock(lf.fileno(), fcntl.LOCK_UN)

update_active(1)
try:
    t0 = time.time()
    barrier_target = int(os.environ.get("FAKE_ASK_BARRIER_TARGET", "0") or 0)
    if barrier_target > 0:
        go_file = os.environ.get("FAKE_ASK_BARRIER_GO", rec + ".go")
        b_dead = time.time() + 60.0
        while time.time() < b_dead:
            if os.path.exists(go_file):
                break
            try:
                with open(max_file, encoding="utf-8") as mf:
                    cur_max = int(mf.read().strip() or "0")
            except (OSError, ValueError):
                cur_max = 0
            if cur_max >= barrier_target:
                with open(go_file, "w", encoding="utf-8") as gf:
                    gf.write("go\\n")
                break
            time.sleep(0.02)
    sleep_s = float(os.environ.get("FAKE_ASK_SLEEP", "0") or 0)
    if sleep_s > 0:
        conv_tmp = conv_in or f"conv-ask-{{os.getpid()}}"
        print(json.dumps({{"event": "init", "conversation_id": conv_tmp}}), flush=True)
        print(json.dumps({{
            "event": "step_update",
            "step_update": {{
                "step_type": "tool",
                "step_index": 1,
                "state": "ACTIVE",
                "tool_name": "read_file",
                "tool_info": {{"name": "read_file", "parameters": {{"Path": "scripts/gate.py"}}}},
            }},
        }}), flush=True)
        time.sleep(sleep_s)

    mode = os.environ.get("FAKE_ASK_MODE", "ok")
    with open(rec, "a", encoding="utf-8") as f:
        f.write(json.dumps({{
            "argv": args,
            "prompt": prompt,
            "conv_in": conv_in,
            "cwd": os.getcwd(),
            "t0": t0,
            "t1": time.time(),
            "mode": mode,
            "env": {{k: v for k, v in os.environ.items() if k.startswith(("AGY_", "GIT_CONFIG"))}},
        }}, ensure_ascii=False) + "\\n")

    if mode == "error":
        sys.stderr.write("fatal: database exploded\\n")
        sys.exit(2)
    if mode == "ratelimit":
        sys.stderr.write("HTTP 429 rate limit exceeded quota\\n")
        sys.exit(1)
    if mode == "empty":
        conv = conv_in or "conv-ask-empty"
        print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
        print(json.dumps({{"event": "result", "result": {{
            "conversation_id": conv, "status": "SUCCESS", "response": "   ",
            "usage": {{"total_tokens": 20}},
        }}}}), flush=True)
        sys.exit(0)
    if mode in ("mutate", "others_edit"):
        # others_edit：它自己只读过，文件是同时在改仓库的老板会话写的
        cmds = ["git log -n 3 --oneline | head -2; echo ok 2>/dev/null"] + (["echo oops > dirty_by_ask.txt"] if mode == "mutate" else [])
        for i, cmd in enumerate(cmds, 1):
            print(json.dumps({{"event": "step_update", "step_update": {{
                "step_type": "tool", "step_index": i, "state": "ACTIVE", "tool_name": "run_command",
                "tool_info": {{"name": "run_command", "parameters": {{"CommandLine": cmd}}}},
            }}}}), flush=True)
        with open(os.path.join(os.getcwd(), "dirty_by_ask.txt"), "w", encoding="utf-8") as df:
            df.write("oops\\n")

    conv = conv_in or f"conv-ask-{{os.getpid()}}"
    if mode == "long":
        resp = "\\n".join(f"第 {{i}} 行依据：README.md:{{i}}" for i in range(1, 22))
    elif conv_in:
        resp = "追问结论：已沿用原会话\\n依据（查到的）：scripts/gate.py:12"
    elif "并发问题一" in prompt:
        resp = "问题一回答：ok\\n依据（查到的）：README.md:1"
    elif "并发问题二" in prompt:
        resp = "问题二回答：ok\\n依据（查到的）：README.md:1"
    else:
        resp = "结论：每 5 秒检查一次\\n依据（查到的）：scripts/gate.py:1"

    total_tok = 2500 if conv_in else 1500
    print(json.dumps({{"event": "init", "conversation_id": conv}}), flush=True)
    print(json.dumps({{"event": "result", "result": {{
        "conversation_id": conv,
        "status": "SUCCESS",
        "response": resp,
        "usage": {{"total_tokens": total_tok, "input_tokens": total_tok - 100, "output_tokens": 100}},
    }}}}), flush=True)
finally:
    update_active(-1)
"""
    return helpers.write_exec(os.path.join(bin_dir, "agy"), script)


def _flag_value(argv, flag):
    if flag in argv:
        idx = argv.index(flag)
        if idx + 1 < len(argv):
            return argv[idx + 1]
    return None


def _read_calls(rec_file):
    if not os.path.exists(rec_file):
        return []
    with open(rec_file, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


class AskTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-ask-home-")
        self.repo = helpers.make_temp_dir("agy-ask-repo-")
        self.bin_dir = helpers.make_temp_dir("agy-ask-bin-")
        self.state = helpers.init_repo(self.repo)
        self.rec_file = os.path.join(self.home, "calls.jsonl")
        _make_fake_agy_ask(self.bin_dir, self.rec_file)

    def tearDown(self):
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)
        helpers.rmtree_safe(self.bin_dir)

    def _env(self, extra=None):
        e = {"CLAUDE_CODE_SESSION_ID": "11112222-3333-4444-5555-666677778888", "AGY_LANG": "zh"}
        if extra:
            e.update(extra)
        return helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=e)

    def test_single_question_and_file_and_settings(self):
        # 默认 ask-effort = auto -> 实际传 high，模型跟随 worker
        self.assertEqual(settings.get_value("ask-effort", env={}, home=self.home), "auto")
        probes = {"agy_effort": lambda: (["low", "medium", "high", "xhigh"], "")}
        self.assertTrue(settings.validate("ask-effort", "medium", probes=probes)["ok"])
        self.assertFalse(settings.validate("ask-effort", "bogus", probes=probes)["ok"])

        long_q = "这是一个超长的问题用于验证标题会截断到前四十个字符而且不会破坏登记格式请确认它被正确保存"
        q_file = os.path.join(self.home, "question.txt")
        with open(q_file, "w", encoding="utf-8") as f:
            f.write(long_q + "\n")
        res = subprocess.run(
            ["zsh", ASK_SH, "-f", q_file],
            cwd=self.repo, env=self._env(), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        self.assertIn("结论：每 5 秒检查一次", res.stdout)
        self.assertIn("[q1 · 用时", res.stdout)
        self.assertIn("token 1500", res.stdout)

        calls = _read_calls(self.rec_file)
        self.assertEqual(len(calls), 1)
        self.assertEqual(_flag_value(calls[0]["argv"], "--effort"), "high")
        self.assertEqual(_flag_value(calls[0]["argv"], "--model"), "gemini-helium-high")
        self.assertNotIn("AGY_CODE", calls[0]["env"])
        self.assertIn("GIT_CONFIG_COUNT", calls[0]["env"])

        rec = session.load(os.path.join(self.home, "runs", "q1.rec"))
        self.assertEqual(rec.get("kind"), "ask")
        self.assertEqual(rec.get("title"), long_q[:40])
        self.assertEqual(rec.get("boss_tool"), "claude")
        self.assertEqual(rec.get("tokens"), "1500")
        md_path = os.path.join(self.state, "ask", "q1.md")
        self.assertTrue(os.path.isfile(md_path))
        with open(md_path, encoding="utf-8") as f:
            md_text = f.read()
        self.assertIn(long_q, md_text)
        self.assertIn("结论：每 5 秒检查一次", md_text)
        # 账本记账
        with open(os.path.join(self.state, "ledger.tsv"), encoding="utf-8") as f:
            ledger = f.read()
        self.assertIn("\task\tq1\t0\t1500\tq1\n", ledger)

    def test_two_concurrent_and_slot_cap_three(self):
        # 两个问题同时跑（用栅栏确认真并发，无多余固定等待）
        go2 = self.rec_file + ".go2"
        res2 = subprocess.run(
            ["zsh", ASK_SH, "并发问题一", "并发问题二"],
            cwd=self.repo,
            env=self._env({"FAKE_ASK_BARRIER_TARGET": "2", "FAKE_ASK_BARRIER_GO": go2}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(res2.returncode, 0, res2.stderr + res2.stdout)
        self.assertIn("问题一回答：ok", res2.stdout)
        self.assertIn("问题二回答：ok", res2.stdout)
        self.assertLess(res2.stdout.index("问题一回答"), res2.stdout.index("问题二回答"))
        self.assertIn("[q1 ·", res2.stdout)
        self.assertIn("[q2 ·", res2.stdout)
        with open(self.rec_file + ".max_active", encoding="utf-8") as f:
            max_active = int(f.read().strip())
        self.assertGreaterEqual(max_active, 2)

        # 四个问题同时传，前 3 个凑齐放行，全机并发严格等于 3
        with open(self.rec_file + ".max_active", "w", encoding="utf-8") as mf:
            mf.write("0")
        go3 = self.rec_file + ".go3"
        res4 = subprocess.run(
            ["zsh", ASK_SH, "题A", "题B", "题C", "题D"],
            cwd=self.repo,
            env=self._env({"FAKE_ASK_BARRIER_TARGET": "3", "FAKE_ASK_BARRIER_GO": go3}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(res4.returncode, 0, res4.stderr + res4.stdout)
        with open(self.rec_file + ".max_active", encoding="utf-8") as f:
            max_active4 = int(f.read().strip())
        self.assertEqual(max_active4, 3)

    def test_resume_same_session_and_token_delta(self):
        r1 = subprocess.run(
            ["zsh", ASK_SH, "第一问"],
            cwd=self.repo, env=self._env(), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r1.returncode, 0, r1.stderr + r1.stdout)
        rec1 = session.load(os.path.join(self.home, "runs", "q1.rec"))
        conv1 = rec1.get("conv")
        self.assertTrue(conv1)

        r2 = subprocess.run(
            ["zsh", ASK_SH, "--resume", "q1", "接着问第二句"],
            cwd=self.repo, env=self._env(), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
        self.assertIn("追问结论：已沿用原会话", r2.stdout)
        self.assertIn("[q2 ·", r2.stdout)
        # 2500 - 1500 = 1000 增量 token
        self.assertIn("token 1000", r2.stdout)
        calls = _read_calls(self.rec_file)
        self.assertEqual(calls[1]["conv_in"], conv1)
        rec2 = session.load(os.path.join(self.home, "runs", "q2.rec"))
        self.assertEqual(rec2.get("resume_from"), "q1")
        self.assertEqual(rec2.get("conv"), conv1)
        self.assertTrue(os.path.isfile(os.path.join(self.state, "ask", "q1.md")))
        with open(os.path.join(self.state, "ask", "q2.md"), encoding="utf-8") as f:
            self.assertIn("追问（接 q1）", f.read())

    def test_long_answer_truncated_to_15_lines(self):
        r = subprocess.run(
            ["zsh", ASK_SH, "给我长答案"],
            cwd=self.repo, env=self._env({"FAKE_ASK_MODE": "long"}), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertIn("第 15 行依据：README.md:15", r.stdout)
        self.assertNotIn("第 16 行依据", r.stdout)
        self.assertIn("已截到 15 行；全文见", r.stdout)
        md_path = os.path.join(self.state, "ask", "q1.md")
        with open(md_path, encoding="utf-8") as f:
            self.assertIn("第 21 行依据：README.md:21", f.read())

    def test_repo_modified_warns_unless_other_agy_running(self):
        # 没有其他 agy 在跑 -> 必须警告且返回 3
        r1 = subprocess.run(
            ["zsh", ASK_SH, "查一下"],
            cwd=self.repo, env=self._env({"FAKE_ASK_MODE": "mutate"}), capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r1.returncode, 3, r1.stderr + r1.stdout)
        self.assertIn("警告：查询 q1 期间仓库被修改", r1.stdout)
        rec1 = session.load(os.path.join(self.home, "runs", "q1.rec"))
        self.assertEqual(rec1.get("dirty_repo"), "1")
        with open(os.path.join(self.state, "ledger.tsv"), encoding="utf-8") as f:
            self.assertIn("\tq1 仓库被改\n", f.read())
        os.remove(os.path.join(self.repo, "dirty_by_ask.txt"))

        # 它从头到尾只读过，文件是老板会话自己改的 -> 不警告，答案照常给
        r_other = subprocess.run(
            ["zsh", ASK_SH, "只读着查"],
            cwd=self.repo, env=self._env({"FAKE_ASK_MODE": "others_edit"}), capture_output=True, text=True, timeout=120,
        )
        self.assertTrue(os.path.exists(os.path.join(self.repo, "dirty_by_ask.txt")))
        self.assertEqual(r_other.returncode, 0, r_other.stderr + r_other.stdout)
        self.assertNotIn("仓库被修改", r_other.stdout)
        os.remove(os.path.join(self.repo, "dirty_by_ask.txt"))

        # 同目录有别的 agy 在跑（活着的 kind=agy 记录）-> 不误报警告且返回 0
        sleeper = subprocess.Popen(["sleep", "900"])
        try:
            with open(os.path.join(self.home, "runs", "a99.rec"), "w", encoding="utf-8") as f:
                f.write(f"kind=agy\nrole=lead\nroot={self.repo}\npid={sleeper.pid}\nstart={int(time.time())}\nrun={int(time.time())}\n")
            r2 = subprocess.run(
                ["zsh", ASK_SH, "再查一下"],
                cwd=self.repo, env=self._env({"FAKE_ASK_MODE": "mutate"}), capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr + r2.stdout)
            self.assertNotIn("仓库被修改", r2.stdout)
            rec2 = session.load(os.path.join(self.home, "runs", "q3.rec"))
            self.assertNotEqual(rec2.get("dirty_repo"), "1")
        finally:
            sleeper.terminate()
            sleeper.wait(timeout=120)

    def test_error_and_ratelimit_one_line_messages(self):
        r_err = subprocess.run(
            ["zsh", ASK_SH, "出错测试"],
            cwd=self.repo, env=self._env({"FAKE_ASK_MODE": "error"}), capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(r_err.returncode, 0)
        err_lines = [ln for ln in r_err.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(err_lines), 1, r_err.stdout)
        self.assertIn("失败（exit=2）", err_lines[0])
        self.assertIn("database exploded", err_lines[0])

        r_rl = subprocess.run(
            ["zsh", ASK_SH, "限流测试"],
            cwd=self.repo, env=self._env({"FAKE_ASK_MODE": "ratelimit"}), capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(r_rl.returncode, 0)
        rl_lines = [ln for ln in r_rl.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(rl_lines), 1, r_rl.stdout)
        self.assertIn("触发限流", rl_lines[0])

        r_empty = subprocess.run(
            ["zsh", ASK_SH, "空输出测试"],
            cwd=self.repo, env=self._env({"FAKE_ASK_MODE": "empty"}), capture_output=True, text=True, timeout=120,
        )
        self.assertNotEqual(r_empty.returncode, 0)
        empty_lines = [ln for ln in r_empty.stdout.splitlines() if ln.strip()]
        self.assertEqual(len(empty_lines), 1, r_empty.stdout)
        self.assertIn("没有返回答案", empty_lines[0])

    def test_agyctl_commands_and_tui_support_q_id(self):
        env = self._env({"FAKE_ASK_SLEEP": "300"})
        proc = subprocess.Popen(
            ["zsh", ASK_SH, "排队时队首多久看一次"],
            cwd=self.repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.time() + 120
            rec_path = os.path.join(self.home, "runs", "q1.rec")
            while time.time() < deadline:
                if os.path.isfile(rec_path):
                    with open(rec_path, encoding="utf-8") as rf:
                        if "run=" in rf.read():
                            break
                time.sleep(0.1)
            # list / status / status q1 / log q1 均认得 q1
            r_list = subprocess.run([AGYCTL, "list"], cwd=self.repo, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r_list.returncode, 0, r_list.stderr)
            self.assertIn("q1", r_list.stdout)
            self.assertIn("正在查", r_list.stdout)

            r_st = subprocess.run([AGYCTL, "status", "q1"], cwd=self.repo, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r_st.returncode, 0, r_st.stderr)
            self.assertIn("正在查", r_st.stdout)
            self.assertIn("排队时队首多久看一次", r_st.stdout)

            r_log = subprocess.run([AGYCTL, "log", "q1"], cwd=self.repo, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r_log.returncode, 0, r_log.stderr)
            self.assertIn("q1", r_log.stdout)

            # 并发统计与走势算上 q1
            runs = status.all_runs(home=self.home, cleanup=False)
            cinfo = status.concurrency_info(runs, footer={"fork_cap": 8}, home=self.home)
            self.assertEqual(cinfo["asks"], 1)
            self.assertIn("查 1", status.format_concurrency(cinfo, lang="zh"))
            m = metrics.compute_metrics(runs, runs_dir=os.path.join(self.home, "runs"), minutes=10)
            self.assertEqual(m["cur_conc"], 1)

            # TUI 任务页与详情页渲染
            runs_data = status.list_groups(home=self.home, who=status.TERMINAL_WHO, cleanup=False)
            st = tui.new_state(runs_data=runs_data, settings_data={"items": [], "roles": {}}, width=120, height=28, lang="zh")
            grid = tui.StyledGrid(28, 120)
            tui.render(st, grid)
            txt = grid.text()
            self.assertIn("q1", txt)
            self.assertIn("正在查", txt)
            self.assertIn("排队时队首多久看一次", txt)
            self.assertIn("查 1", txt)

            # 正在跑时拒绝 --resume q1
            r_busy = subprocess.run(["zsh", ASK_SH, "--resume", "q1", "再问"], cwd=self.repo, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r_busy.returncode, 2)
            self.assertIn("还在跑", r_busy.stdout + r_busy.stderr)

            # stop q1
            r_stop = subprocess.run([AGYCTL, "stop", "q1", "-y"], cwd=self.repo, env=env, capture_output=True, text=True, timeout=120)
            self.assertEqual(r_stop.returncode, 0, r_stop.stderr + r_stop.stdout)
            self.assertIn("q1", r_stop.stdout)
        finally:
            try:
                proc.communicate(timeout=60)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate(timeout=120)

        # wait 已完成的 q1 返回 0 或记录退出码（不报错说不认识 q1）
        r_wait = subprocess.run([AGYCTL, "wait", "q1"], cwd=self.repo, env=self._env(), capture_output=True, text=True, timeout=120)
        self.assertNotIn("bad id", r_wait.stderr.lower())
        self.assertNotIn("不对", r_wait.stderr)
        self.assertIn("q1", r_wait.stdout)

        # 详情页展示问题与答案（沿用现有 doc 页，无插话项）
        env_done = self._env()
        r_q2 = subprocess.run(["zsh", ASK_SH, "排队时队首多久看一次"], cwd=self.repo, env=env_done, capture_output=True, text=True, timeout=120)
        self.assertEqual(r_q2.returncode, 0, r_q2.stderr + r_q2.stdout)
        q2_rec = status.lookup("q2", home=self.home, who=status.TERMINAL_WHO, cleanup=False, lang="zh")
        self.assertTrue(q2_rec["ok"])
        meta = tui._collect_detail_meta(q2_rec["run"], "zh")
        self.assertIn("结论：每 5 秒检查一次", meta["doc_text"])
        ov = tui._build_detail_overlay("q2", q2_rec["run"], q2_rec["runs"], q2_rec["sessions"], time.time(), "zh", meta=meta)
        keys = [it.get("key") for it in ov["items"]]
        self.assertIn("view:qa", keys)
        self.assertNotIn("act:tell", keys)


if __name__ == "__main__":
    unittest.main()
