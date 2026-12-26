"""审核备料（review_packet.py）和用 claude 审核（claude_ro.py）的测试：源码一次给够，用量分开记。"""
import json
import os
import re
import subprocess
import sys
import time
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import check  # noqa: E402
import review_packet as rp  # noqa: E402
import session  # noqa: E402
import tell  # noqa: E402


def _git(repo, *args):
    return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, check=True).stdout.strip()


class ReviewPacketTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-packet-home-")
        self.repo = helpers.make_temp_dir("agy-packet-repo-")
        self.bin_dir = helpers.make_temp_dir("agy-packet-bin-")
        self.state = helpers.init_repo(self.repo)
        self.base = _git(self.repo, "rev-parse", "HEAD")

    def tearDown(self):
        for d in (self.home, self.repo, self.bin_dir):
            helpers.rmtree_safe(d)

    def _commit(self, files):
        for path, text in files.items():
            full = os.path.join(self.repo, path)
            os.makedirs(os.path.dirname(full), exist_ok=True)
            with open(full, "w", encoding="utf-8") as f:
                f.write(text)
            _git(self.repo, "add", path)
        _git(self.repo, "commit", "-q", "-m", "work")

    def _changes(self, hints=""):
        full = os.path.join(self.state, "b.review.diff")
        res = check.run_check(self.repo, base=self.base, out_diff=full)
        with open(full, encoding="utf-8") as f:
            return rp.changes_block(self.repo, res["diff_refs"], full, hints), f.read().split("\n")

    def test_notes_sent_midway_say_who_can_change_the_scope(self):
        """派活的那一组（主会话、侧边聊天、终端）说的算数，别的会话只供参考；返工批也看得到原来那批收到的。"""
        runs, sess = os.path.join(self.home, "runs"), os.path.join(self.home, "sessions")
        for d in (runs, sess):
            os.makedirs(d, exist_ok=True)
        for path, text in ((f"{runs}/a7.rec", "group=main-0001\nhost=side-host-2\nbatch=b-fix1\n"),
                           (f"{sess}/main-0001", "group=main-0001\nhost=mainhost-9\n"), (f"{sess}/side-0002", "group=main-0001\nhost=sidehost-9\n"),
                           (f"{sess}/else-0003", "group=else-0003\nhost=elsehost-9\n"),
                           (f"{self.state}/b.md", "# b\n"), (f"{self.state}/b-fix1.md", "# 返工\n"), (f"{self.state}/c.md", "# c\n"),
                           (f"{self.state}/b.inbox.md.read", "\n## 12-26 08:09 from session mainhost (claude)\n\n门禁挪到合并线\n"
                                                             "\n## 12-26 08:10 from agyctl\n\n用量上限\n"),
                           (f"{self.state}/b-fix1.inbox.md.read", "\n## 12-26 09:57 from side chat sidehost (claude)\n\n收工\n"
                                                                  "\n## 12-26 09:58 from session elsehost (claude)\n\n少做一条\n"
                                                                  "\n## 12-26 09:59 from terminal\n\n先提交\n"),
                           (f"{self.state}/c.inbox.md.read", "\n## 12-26 10:00 from terminal\n\n别的批\n")):
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        os.utime(f"{self.state}/b.inbox.md.read", (1, 1))
        got = rp.told_block(self.state, "b-fix1", "a7", runs)
        self.assertEqual(re.findall(r"(?m)^### \S+ (\S+) ([^（]+)", got),
                         [("08:09", "派这批活的老板"), ("09:57", "派这批活的老板"), ("09:58", "其他会话"), ("09:59", "派这批活的老板")])
        self.assertIn("门禁挪到合并线", got)
        self.assertNotIn("用量上限", got)
        self.assertNotIn("别的批\n", got.split("###", 1)[1])
        self.assertIn("### 12-26 08:09 其他会话", rp.told_block(self.state, "b", "", ""), "查不到是谁派的，不当老板")
        # 脚本送到的收在 .seen；看过没改名的，按步骤记录里最后一次看的时间算
        os.rename(f"{self.state}/b.inbox.md.read", f"{self.state}/b.inbox.md.seen")
        box = f"{self.state}/b-fix1.inbox.md"
        with open(box, "w", encoding="utf-8") as f:
            f.write("\n## 12-26 10:10 from terminal\n\n看过的\n\n## 12-26 10:30 from terminal\n\n没看过的\n")
        self.assertNotIn("看过的", rp.told_block(self.state, "b-fix1", "a7", runs), "一次都没看过")
        at = int(time.mktime(time.strptime("2026-12-26 10:20", "%Y-%m-%d %H:%M")))
        with open(f"{runs}/a7.steps", "w", encoding="utf-8") as f:
            f.write(json.dumps({"i": "1", "t": at, "d": f"read_file {box}"}) + "\n"
                    + json.dumps({"i": "2", "t": at + 3600, "d": f"read_file {self.state}/c.inbox.md"}) + "\n")
        os.utime(box, (at + 600, at + 600))  # 不写死的话，结果会跟着跑测试的钟点和时区变
        got = rp.told_block(self.state, "b-fix1", "a7", runs)
        self.assertIn("门禁挪到合并线", got)
        self.assertIn("\n看过的\n", got)
        self.assertNotIn("没看过的", got)
        with open(box, encoding="utf-8") as f:
            self.assertEqual(f.read(), "\n## 12-26 10:30 from terminal\n\n没看过的\n", "没看过的留着")
        os.utime(box, (at, at))
        self.assertIn("没看过的", rp.told_block(self.state, "b-fix1", "a7", runs), "来了以后又看过")
        self.assertFalse(os.path.exists(box))
        new_year = time.mktime(time.strptime("2027-01-01 00:20", "%Y-%m-%d %H:%M"))
        self.assertEqual(tell.waited(["## 12-31 23:50 from terminal\n"], new_year), 1800, "跨年也算得对")
        os.remove(f"{self.state}/c.inbox.md.read")
        self.assertFalse(rp.told_block(self.state, "c", "a7", runs), "没插过话就不附")

    def test_batch_size_counts_code_and_tests_only(self):
        self._commit({"a.py": "x = 1\n" * 700, "tests/test_a.py": "y = 1\n" * 500, "README.md": "z\n" * 900, "package-lock.json": "{}\n" * 900})
        self.assertEqual(check.size_label(self.repo, self.base), "4，1200 行")
        self._commit({"b.py": "x = 1\n"})
        self.assertIn("5，1201 行（超过 1200 行", check.size_label(self.repo, self.base))
        self.assertEqual(check.size_label(self.repo, ""), "未知")

    def test_allot_gives_small_files_whole_and_caps_big_ones(self):
        got = rp.allot({"a": 100, "b": 5000, "c": 9000}, 6000)
        self.assertEqual(got, {"a": 100, "b": 2950, "c": 2950})
        self.assertEqual(rp.allot({"a": 10, "b": 20}, 6000), {"a": 10, "b": 20})

    def test_source_is_attached_and_the_rest_points_into_the_full_diff(self):
        self._commit({
            "docs/a.md": "说明文字\n" * 3000,
            "e2e/test_big.py": "assert 1\n" * 3000,
            "src/核心.py": "def fixed():\n    return 'the fix'\n",
            "src/huge.py": "".join(f"line_{i} = {i}\n" for i in range(12000)),
            "bun.lock": "lock\n",
        })
        txt, full = self._changes()
        listing, diffs = txt.split("## 主要源码 diff", 1)
        self.assertIn("return 'the fix'", diffs)
        self.assertNotIn("说明文字", diffs)
        self.assertNotIn("assert 1", diffs)
        self.assertIn("- src/核心.py +2 -0\n", listing)
        self.assertIn("src/huge.py +12000 -0，附了一部分", listing)
        self.assertRegex(diffs, r"这个文件还有 \d+ 行没附")
        self.assertLess(len(txt), rp.DIFF_TOTAL + 2000)
        # 标的行段就是它在完整 diff 里的位置
        for path in ("e2e/test_big.py", "src/huge.py"):
            m = re.search(re.escape(path) + r".*第 (\d+)–(\d+) 行", listing)
            a, b = int(m.group(1)), int(m.group(2))
            self.assertEqual(full[a - 1], f"diff --git a/{path} b/{path}")
            self.assertTrue(b >= len(full) - 1 or full[b].startswith("diff --git "), full[b][:80])

    def test_named_files_and_logic_come_before_styles(self):
        files = [
            {"path": p, "lines": [p], "add": n, "del": 0}
            for p, n in (("ui/theme.css", 900), ("src/big.ts", 500), ("src/named.ts", 3), ("src/index.ts", 5))
        ]
        got = [f["path"] for f, _, _ in rp.pick_source(files, "改 named.ts，入口在 index.ts")]
        self.assertEqual(got, ["src/named.ts", "src/big.ts", "src/index.ts", "ui/theme.css"])

    def test_uncommitted_work_lists_untracked_files(self):
        with open(os.path.join(self.repo, "new_module.py"), "w", encoding="utf-8") as f:
            f.write("x = 1\n")
        tracked = _git(self.repo, "ls-files").splitlines()[0]
        with open(os.path.join(self.repo, tracked), "a", encoding="utf-8") as f:
            f.write("改了一行\n")
        full = os.path.join(self.state, "b.review.diff")
        head = _git(self.repo, "rev-parse", "HEAD")
        res = check.run_check(self.repo, base=head, out_diff=full)
        txt = rp.changes_block(self.repo, res["diff_refs"], full, "")
        self.assertIn("new_module.py", txt)
        self.assertIn(tracked, txt)

    def test_review_with_claude_is_lean_and_records_usage(self):
        rec_file = os.path.join(self.home, "claude.jsonl")
        helpers.write_exec(os.path.join(self.bin_dir, "claude"), f"""#!/usr/bin/env python3
import json, os, sys
args = sys.argv[1:]
with open({json.dumps(rec_file)}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": args, "prompt": sys.stdin.read(), "cache": os.environ.get("FORCE_PROMPT_CACHING_5M")}}) + "\\n")
if os.environ.get("FAKE_CLAUDE_FAIL"):
    print(json.dumps({{"type": "result", "is_error": True, "result": "API Error: 429 rate limit"}}))
    sys.exit(1)
print(json.dumps({{"type": "assistant", "message": {{"id": "m1"}}}}))
print(json.dumps({{
    "type": "result", "result": "结论：通过\\n必须改：\\n- 无\\n", "session_id": args[args.index("--session-id") + 1],
    "total_cost_usd": 0.618, "num_turns": 4,
    "usage": {{"input_tokens": 10, "cache_creation_input_tokens": 30000, "cache_read_input_tokens": 90000, "output_tokens": 5000}},
}}, ensure_ascii=False))
""")
        self._commit({"src/app.py": "print('new code')\n", "tests/test_app.py": "assert 'only listed'\n"})
        with open(os.path.join(self.state, "cl.md"), "w", encoding="utf-8") as f:
            f.write("## 本批任务\n做一件事\n")
        with open(os.path.join(self.state, "cl.out.md"), "w", encoding="utf-8") as f:
            f.write("做完了\n")

        def review(extra=None):
            env = helpers.clean_env(self.home, path_prefix=(self.bin_dir,), extra={
                "AGY_REVIEWER": "claude", "AGY_REVIEWER_MODEL": "claude-test-m", "AGY_REVIEWER_EFFORT": "xhigh", **(extra or {}),
            })
            return subprocess.run(
                ["zsh", os.path.join(helpers.SCRIPTS_DIR, "review.sh"), "cl", "--base", self.base],
                cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
            )

        r = review()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("结论：通过 token=35010（缓存读 90000，请求 1 次，约 $0.62） exit=0", r.stdout)
        with open(rec_file, encoding="utf-8") as f:
            call = json.loads(f.readline())
        argv = call["argv"]
        self.assertEqual(argv[argv.index("--effort") + 1], "xhigh", "改动小走快审时也不降强度")
        self.assertIn("--safe-mode", argv)
        self.assertEqual(argv[argv.index("--tools") + 1: argv.index("--allowedTools")], ["Read", "Grep", "Glob"])
        self.assertEqual(call["cache"], "1")
        self.assertTrue(call["prompt"].startswith("你是只读的独立审核员"))
        self.assertIn("+print('new code')", call["prompt"])
        self.assertNotIn("only listed", call["prompt"])
        self.assertIn("tests/test_app.py +1 -0，第 ", call["prompt"])
        rec = session.load(os.path.join(self.home, "runs", "c1.rec"))
        self.assertEqual((rec["tokens"], rec["cache_read"], rec["cost"]), ("35010", "90000", "0.62"))
        self.assertEqual(rec["review_verdict"], "pass")
        self.assertTrue(os.path.exists(os.path.join(self.home, "runs", "c1.beat")), "审核中途要有心跳，否则状态会显示没动静")

        # 出错时不当成通过，原因看得到
        r2 = review({"FAKE_CLAUDE_FAIL": "1"})
        self.assertNotEqual(r2.returncode, 0)
        with open(os.path.join(self.state, "cl.review.md"), encoding="utf-8") as f:
            txt = f.read()
        self.assertTrue(txt.startswith("结论：问老板"), txt)
        self.assertIn("限流", txt)


if __name__ == "__main__":
    unittest.main()
