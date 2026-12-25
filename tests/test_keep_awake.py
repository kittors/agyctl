"""派活自动防睡眠（caffeinate -i -w <pid>）测试：全程使用假 caffeinate、假 agy、假 codex。"""
import json
import os
import subprocess
import sys
import time
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import session  # noqa: E402


def make_fake_caffeinate(bin_dir, log_file, pid_file=None):
    pid_snippet = ""
    if pid_file:
        pid_snippet = f"""
with open({json.dumps(pid_file)}, "a", encoding="utf-8") as pf:
    pf.write(str(os.getpid()) + "\\n")
"""
    script = f"""#!/usr/bin/env python3
import json, os, sys, time

args = sys.argv[1:]
with open({json.dumps(log_file)}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"pid": os.getpid(), "argv": args}}, ensure_ascii=False) + "\\n")
{pid_snippet}
# 模拟真实 caffeinate -w <pid>：等目标进程退出即退出
if "-w" in args:
    idx = args.index("-w")
    if idx + 1 < len(args):
        target = int(args[idx + 1])
        while True:
            try:
                os.kill(target, 0)
            except OSError:
                break
            time.sleep(0.05)
"""
    return helpers.write_exec(os.path.join(bin_dir, "caffeinate"), script)


def _read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _wait_gone(pid, timeout=120.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if not session.alive(pid):
            return True
        time.sleep(0.05)
    return not session.alive(pid)


class KeepAwakeTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-awake-home-")
        self.repo = helpers.make_temp_dir("agy-awake-repo-")
        self.bin_dir = helpers.make_temp_dir("agy-awake-bin-")
        self.state = helpers.init_repo(self.repo)
        self.agy_rec = os.path.join(self.home, "agy-calls.jsonl")
        self.codex_rec = os.path.join(self.home, "codex-calls.jsonl")
        self.caf_log = os.path.join(self.home, "caf-calls.jsonl")
        helpers.make_fake_agy(self.bin_dir, self.agy_rec)
        helpers.make_fake_codex(self.bin_dir, self.codex_rec)
        make_fake_caffeinate(self.bin_dir, self.caf_log)

    def tearDown(self):
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)
        helpers.rmtree_safe(self.bin_dir)

    def _run_zsh(self, script, args, extra_env=None):
        merged = {"AGY_POLL": "0.1"}
        if extra_env:
            merged.update(extra_env)
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=merged)
        return subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, script), *args],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
        )

    def _wait_caf_count(self, n, timeout=120.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if len(_read_jsonl(self.caf_log)) >= n:
                return _read_jsonl(self.caf_log)
            time.sleep(0.05)
        return _read_jsonl(self.caf_log)

    def test_agy_run_lead_and_worker_and_codex_plan_call_caffeinate(self):
        # 1. agy-run.sh 负责人
        with open(os.path.join(self.state, "lead1.md"), "w", encoding="utf-8") as f:
            f.write("lead brief\n")
        r1 = self._run_zsh("agy-run.sh", ["lead1", "--no-review"], extra_env={"FAKE_AGY_SLEEP": "0.3"})
        self.assertEqual(r1.returncode, 0, r1.stdout + r1.stderr)
        rec1 = session.load(os.path.join(self.home, "runs", "a1.rec"))
        calls = self._wait_caf_count(1)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["argv"], ["-i", "-w", rec1["pid"]])
        self.assertTrue(_wait_gone(calls[0]["pid"]), "caffeinate left running after lead exit")

        # 2. agy-run.sh 分身
        with open(os.path.join(self.state, "wk1.md"), "w", encoding="utf-8") as f:
            f.write("worker brief\n")
        r2 = self._run_zsh("agy-run.sh", ["wk1"], extra_env={
            "AGY_ROLE": "worker", "AGY_PARENT": "a1", "FAKE_AGY_SLEEP": "0.3",
        })
        self.assertEqual(r2.returncode, 0, r2.stdout + r2.stderr)
        rec2 = session.load(os.path.join(self.home, "runs", "a2.rec"))
        calls = self._wait_caf_count(2)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["argv"], ["-i", "-w", rec2["pid"]])
        self.assertTrue(_wait_gone(calls[1]["pid"]), "caffeinate left running after worker exit")

        # 3. codex-plan.sh
        with open(os.path.join(self.state, "plan1.md"), "w", encoding="utf-8") as f:
            f.write("plan brief\n")
        r3 = self._run_zsh("codex-plan.sh", ["plan1"])
        self.assertEqual(r3.returncode, 0, r3.stdout + r3.stderr)
        rec3 = session.load(os.path.join(self.home, "runs", "c3.rec"))
        calls = self._wait_caf_count(3)
        self.assertEqual(len(calls), 3)
        self.assertEqual(calls[2]["argv"], ["-i", "-w", rec3["pid"]])
        self.assertTrue(_wait_gone(calls[2]["pid"]), "caffeinate left running after codex exit")

    def test_missing_caffeinate_skips_without_error(self):
        # 构造没有 caffeinate 的精简 PATH（只软链所需工具，排除 caffeinate）
        no_caf_bin = helpers.make_temp_dir("agy-nocaf-bin-")
        self.addCleanup(helpers.rmtree_safe, no_caf_bin)
        for name in ("agy", "codex"):
            os.symlink(os.path.join(self.bin_dir, name), os.path.join(no_caf_bin, name))
        for name in (
            "zsh", "sh", "bash", "python3", "git", "shasum", "date", "grep",
            "sed", "awk", "cat", "mkdir", "rm", "mv", "cp", "chmod", "rmdir",
            "sleep", "tail", "head", "find", "tr", "cut", "wc", "env", "basename",
            "dirname", "ls", "kill", "uname", "mktemp",
        ):
            for base in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"):
                cand = os.path.join(base, name)
                if os.path.exists(cand) and not os.path.exists(os.path.join(no_caf_bin, name)):
                    os.symlink(cand, os.path.join(no_caf_bin, name))
                    break

        with open(os.path.join(self.state, "nocaf.md"), "w", encoding="utf-8") as f:
            f.write("no caffeinate brief\n" + helpers.CASES)
        env = helpers.clean_env(self.home, extra={"AGY_POLL": "0.1", "PATH": no_caf_bin})
        r = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "nocaf"],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.caf_log))


if __name__ == "__main__":
    unittest.main()
