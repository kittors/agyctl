"""交活前自查：什么时候查、查出什么、没跑成怎么办。"""
import json
import os
import subprocess
import sys
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import selfcheck  # noqa: E402


class SelfCheckTest(unittest.TestCase):
    def setUp(self):
        self.repo = helpers.make_temp_dir("agy-sc-repo-")
        self.runs = helpers.make_temp_dir("agy-sc-runs-")
        self.state = helpers.init_repo(self.repo)
        self.addCleanup(helpers.rmtree_safe, self.repo)
        self.addCleanup(helpers.rmtree_safe, self.runs)
        self.base = self._git("rev-parse", "HEAD")

    def _git(self, *args):
        return subprocess.run(["git", "-C", self.repo, *args], capture_output=True, text=True, check=True).stdout.strip()

    def _commit(self, name, text):
        path = os.path.join(self.repo, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        self._git("add", name)
        self._git("commit", "-qm", "feat: x")

    def _setup(self, brief="# 任务\n", report="1. 达到：都做完了\n6. **没做完或拿不准的地方，以及原因**\n- 无\n" + "说明" * 60, rec=(), steps=()):
        with open(os.path.join(self.state, "b.md"), "w", encoding="utf-8") as f:
            f.write(brief)
        with open(os.path.join(self.state, "b.json"), "w", encoding="utf-8") as f:
            json.dump({"conversation_id": "conv-1", "last_response": report}, f)
        with open(os.path.join(self.runs, "a1.rec"), "w", encoding="utf-8") as f:
            f.write("\n".join(["kind=agy", "conv=conv-1", *rec]) + "\n")
        with open(os.path.join(self.runs, "a1.steps"), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(s, ensure_ascii=False) + "\n" for s in steps)

    def _prompt(self):
        return selfcheck.prompt(self.state, "b", "a1", self.runs, self.repo, self.base)

    def test_small_clean_change_goes_straight_to_review(self):
        self._commit("a.py", "x = 1\n")
        self._setup()
        self.assertEqual(self._prompt(), "")

    def test_skips_when_nothing_to_check_or_not_finished(self):
        self._setup(report="没达到：什么都没改" + "说明" * 60)
        self.assertEqual(self._prompt(), "")  # 没有改动，只是调查
        self._commit("a.py", "x = 1\n")
        self.assertIn("没达到：什么都没改", self._prompt())
        for line in ("over_budget=3000001", "stopped=1", "conv="):
            self._setup(report="没达到：x" + "说明" * 60, rec=[line])
            self.assertEqual(self._prompt(), "", line)
        self._setup(report="没达到：x" + "说明" * 60)
        with open(os.path.join(self.state, "b.ask.md"), "w", encoding="utf-8") as f:
            f.write("用哪种？\n")
        self.assertEqual(self._prompt(), "")  # 在等回答

    def test_lists_named_tests_that_never_ran(self):
        self._commit("a.py", "x = 1\n")
        steps = [{"i": "1", "t": 10, "d": "$ go test", "test": 1, "tests": ["a_test.go"]}]
        self._setup(brief="# 任务\n`pkg/a_test.go`、`e2e/b.spec.ts` 要过。\n", steps=steps)
        text = self._prompt()
        self.assertIn("没见单独跑过的测试：b.spec.ts", text)
        self.assertIn(os.path.join(self.state, "b.md"), text)
        self.assertIn(self.base[:10], text)

    def test_code_edited_after_last_test(self):
        test = {"i": "1", "t": 100, "d": "$ go test", "test": 1}
        edit = {"i": "2", "t": 200, "d": "mcp_x_fast_apply_edits core.go (+2)"}
        self.assertEqual(len(selfcheck.stale([test, edit])), 1)
        self.assertEqual(selfcheck.stale([test, {**edit, "t": 50}]), [])
        self.assertEqual(selfcheck.stale([test, {**edit, "d": "write_file /r/.agy/shots/a.go"}]), [])
        self.assertEqual(selfcheck.stale([test, {**edit, "d": "edit_file /r/docs/a.md"}]), [])
        self.assertEqual(selfcheck.stale([edit]), [])  # 整批没跑过测试，多半是没有测试可跑

    def test_reported_gaps_ignore_clean_results(self):
        report = (
            "- 达到：3 passed, 0 failed\n- 没达到：E2E 65/66\n- 没有跳过任何测试\n- 基线存量问题未重跑\n"
            "- node --test：pass 7，fail 0，skipped: 0（0 fail）\n- 另一组 pass 3，fail 10\n"
        )
        self.assertEqual(
            [x.split("：", 1)[1] for x in selfcheck.gaps(report)],
            ["没达到：E2E 65/66", "基线存量问题未重跑", "另一组 pass 3，fail 10"],
        )

    def test_report_heading_is_not_a_gap(self):
        """固定格式第 6 项的小标题里就有「没做完」，每份汇报都有；标题后面写的内容照样算。"""
        with open(os.path.join(helpers.REPO_ROOT, "references", "agy-rules.md"), encoding="utf-8") as f:
            self.assertIn("6. " + selfcheck.GAP_TITLE, f.read())
        self.assertEqual(selfcheck.gaps("6. **没做完或拿不准的地方及原因**：\n- 无"), [])
        self.assertEqual(len(selfcheck.gaps("6. 没做完或拿不准的地方：手机宽度没测")), 1)

    def test_failed_suite_may_run_again(self):
        """整套没过的要让它查清原因再跑一遍，不能一边列出缺口一边不让重跑。"""
        self._commit("a.py", "x = 1\n")
        self._setup(report="没达到：整套全过，剩 3 个失败，原因是机器忙\n" + "说明" * 60)
        text = self._prompt()
        self.assertIn("- 汇报里写着：没达到：整套全过", text)
        self.assertIn("已经通过的整套不再跑，没通过的改好后再跑一遍", text)

    def test_deleted_assertion_and_signature_are_reported(self):
        self._commit("tests/test_a.py", "def test_a():\n    assert run() == 1\n")
        self.base = self._git("rev-parse", "HEAD")
        self._commit("tests/test_a.py", "def test_a():\n    run()\n")
        self._git("commit", "-q", "--amend", "-m", "fix: x\n\nCo-Authored-By: Bot <b@x>")
        self._setup()
        text = self._prompt()
        self.assertIn("删掉了测试断言：tests/test_a.py assert run() == 1", text)
        self.assertIn("提交信息里有 AI 署名", text)

    def test_merge_keeps_finished_result(self):
        first, now = os.path.join(self.runs, "f.json"), os.path.join(self.runs, "n.json")

        def put(path, text, tokens):
            with open(path, "w", encoding="utf-8") as f:
                json.dump({"conversation_id": "c", "last_response": text, "usage": {"total_tokens": tokens}}, f)

        def out():
            with open(now, encoding="utf-8") as f:
                return json.load(f)

        full = "1. 达到：做完了。" * 30
        put(first, full, 1000)
        put(now, "出错了", 1300)
        self.assertEqual(selfcheck.merge(first, now, 1), 300)
        self.assertEqual((out()["last_response"], out()["usage"]["total_tokens"]), (full, 1300))
        put(now, "改了两处小问题，其余不变。" + "补充" * 40, 1500)
        self.assertEqual(selfcheck.merge(first, now, 0), 500)
        self.assertTrue(out()["last_response"].startswith("改了两处小问题") and full in out()["last_response"])
        put(now, "新" + full, 1600)
        self.assertEqual(selfcheck.merge(first, now, 0), 600)
        self.assertEqual(out()["last_response"], "新" + full)


if __name__ == "__main__":
    unittest.main()
