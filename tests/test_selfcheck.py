"""交活前自查：什么时候查、查出什么、没跑成怎么办。"""
import json
import os
import subprocess
import sys
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import selfcheck  # noqa: E402


PROOF = "1. 都做完了\n| 要求 | 证据 | 结果 |\n|---|---|---|\n| 能保存 | a_test.py | 达到 |\n3. 全过\n   真实环境：起了服务，存完刷新还在\n"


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

    def _setup(self, brief="# 任务\n", report=PROOF + "6. **没做完或拿不准的地方，以及原因**\n- 无\n" + "说明" * 60, rec=(), steps=()):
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
        self.assertIn("没达到：x", self._prompt(), "有事等用户点头也照常送审，证据一样要查")

    def test_lists_named_tests_that_never_ran(self):
        self._commit("a.py", "x = 1\n")
        steps = [{"i": "1", "t": 10, "d": "$ go test", "test": 1, "tests": ["a_test.go"]}]
        self._setup(brief="# 任务\n`pkg/a_test.go`、`e2e/b.spec.ts` 要过。\n", steps=steps)
        text = self._prompt()
        self.assertIn("没见单独跑过的测试：b.spec.ts", text)
        self.assertIn(os.path.join(self.state, "b.md"), text)
        self.assertIn(self.base[:10], text)
        for held in ({"c": 75}, {"c": 0, "o": "这条命令没有执行（退出码 75）：上面是刚到的插话"}):
            self._setup(brief="# 任务\n`pkg/a_test.go` 要过。\n", steps=[*steps, {"i": "1", "e": 11, **held}])
            self.assertIn("没见单独跑过的测试：a_test.go", self._prompt(), "agy-heavy 先送插话的那次没有跑")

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

    def test_missing_proof_is_asked_for_even_when_self_check_is_off(self):
        self._commit("a.py", "x = 1\n")
        only = lambda: selfcheck.prompt(self.state, "b", "a1", self.runs, self.repo, self.base, "evidence")  # noqa: E731
        self._setup(report=PROOF + "没达到：手机没测" + "说明" * 60)
        self.assertEqual(only(), "", "证据写全了；关着自查就不挑别的")
        self._setup(report="1. 达到：都做完了\n" + "说明" * 60)
        text = only()
        self.assertTrue(text.startswith("交活前补证据"), text)
        self.assertIn("没有对照表", text)
        self.assertIn("没写「真实环境：」", text)
        self.assertEqual(self._prompt(), text, "小改动只差证据，也只补证据")

    def test_unproved_rows_and_real_run(self):
        table = "| # | 要求 | 证据 | 结果 |\n|:--|---|---|---|\n| 1 | 能**保存** | `a_test.py` | 达到 |\n| 2 | 断网能续传 | - | 达到 |\n| 3 | 权限 |  |  |\n"
        need = "# 任务\n\n## 真实环境验收\n- 起什么：make dev\n"
        no_need = "# 任务\n\n## 真实环境验收\n不需要：只改文档\n"
        out = selfcheck.unproved("# 任务\n", table + "3. 真实环境：无头浏览器打开两个窗口，数据一致\n")
        self.assertEqual(out, ["这条没写证据：断网能续传", "这条没写证据：权限"])
        skipped = PROOF.replace("起了服务，存完刷新还在", "不适用：没有账号")
        self.assertIn("照说明里的步骤真走一遍", selfcheck.unproved(need, skipped)[0])
        self.assertEqual(selfcheck.unproved(no_need, skipped), [])
        self.assertEqual(selfcheck.unproved(need, PROOF), [])
        other = "| 文件 | 行数 |\n|---|---|\n| a.py | 3 |\n真实环境：不需要登录就能打开\n"
        self.assertEqual(len(selfcheck.unproved(need, other)), 1, "别的表不算对照表")

    def test_cases_in_every_form(self):
        brief = (
            "# 任务\n### 1. 保存\n- 用例：\n  - 1.1 点保存 → 刷新还在\n  - 1.2 没权限的人 → 403\n- 先看：a.py\n  - 别的说明\n"
            "### 2. 搜索\n- 用例 2.1：输入两个字 → 有结果\n- 用例：清空 → 列表恢复\n## 用例\n1. 断网 → 提示\n\n## 文档\n- 更新说明\n"
        )
        self.assertEqual(selfcheck.cases(brief), [
            ("1.1", "点保存 → 刷新还在"), ("1.2", "没权限的人 → 403"), ("2.1", "输入两个字 → 有结果"),
            ("", "清空 → 列表恢复"), ("", "1. 断网 → 提示")])
        self.assertEqual(selfcheck.cases("# 任务\n用例由老板写，测试由你写。\n"), [])
        self.assertEqual(selfcheck.cases("## 真实环境验收用例\n1. 开两个窗口改 → 另一个马上变\n- 断网 → 提示\n## 文档\n- 甲\n"),
                         [("", "1. 开两个窗口改 → 另一个马上变"), ("", "断网 → 提示")])

    def test_every_case_needs_its_own_row(self):
        brief = "# 任务\n- 用例：\n  - 1.1 保存 → 还在\n  - 1.2 没权限 → 403\n  - 1.12 空数据 → 提示\n"
        row = "| {} | `a.py:1` | 达到 |\n"
        head, live = "| 要求 | 证据 | 结果 |\n|---|---|---|\n", "真实环境：起了服务\n"
        out = selfcheck.unproved(brief, head + row.format("1.1 保存") + row.format("1.12 空数据") + live)
        self.assertEqual(out, ["对照表里没有用例 1.2：没权限 → 403"])
        moved = [("1.2", "没权限 → 403")]
        full = head + row.format("用例 1.1") + row.format("1.12") + live
        self.assertEqual(selfcheck.unproved(brief, full, moved=moved), [], "切到后面几批的不在这里要")
        loose = "# 任务\n- 用例：甲 → 乙\n- 用例：丙 → 丁\n"
        self.assertIn("说明里有 2 条用例，对照表只有 1 行", selfcheck.unproved(loose, head + row.format("都好了") + live)[0])
        self.assertEqual(selfcheck.unproved("- 用例：不需要：只改文档\n", head + row.format("改好了") + live), [])

    def test_evidence_is_checked_against_what_really_ran(self):
        """证据写的测试要在最后一次改代码之后跑过，截图文件要真有，不看它自己怎么说。"""
        report = "| 要求 | 证据 | 结果 |\n|---|---|---|\n| 能存 | `save_test.go`，shots/a.png | 达到 |\n真实环境：起了服务\n"
        run = {"i": 1, "t": 100, "d": "$ go test", "test": 1, "tests": ["save_test.go"]}
        edit = {"i": 2, "t": 200, "d": "edit_file src/save.go (+3)"}
        check = lambda *steps: selfcheck.unproved("# 任务\n", report, steps, self.repo)  # noqa: E731
        self.assertEqual(check(run, edit), [
            "「能存」的证据对不上：测试 save_test.go 在最后一次改代码之后没见跑过",
            "「能存」的证据对不上：截图 shots/a.png 不存在"])
        os.makedirs(os.path.join(self.repo, "shots"))
        open(os.path.join(self.repo, "shots", "a.png"), "w").close()
        self.assertEqual(check(edit, dict(run, t=300)), [])
        self.assertEqual(check(run, edit, {"i": 3, "t": 300, "d": "$ make test", "test": 1}), [], "跑过整套")
        self.assertEqual(check(run, edit, {"i": 3, "t": 300, "d": "$ agy-fork wait"}), [], "分身跑的记在分身那里")

    def test_brief_gaps_skip_generated_batches(self):
        def put(name, text):
            with open(os.path.join(self.state, name + ".md"), "w", encoding="utf-8") as f:
                f.write(text)

        put("a", "# 任务\n做甲。\n")
        self.assertEqual(selfcheck.brief_gaps(self.state, "a"), ["用例", "「真实环境验收」一节", "「用户原话」一节（一字不改；要分几批做的写进 goal.md）"])
        for name in ("a-fix1", "a-cont", "a-cut2", "a-rest", "a-final-tidy", "a-final-check"):
            put(name, "接着做\n")
            self.assertEqual(selfcheck.brief_gaps(self.state, name), [], name)
        put("small", "# 统一改小毛病\n- 头像\n")
        self.assertEqual(selfcheck.brief_gaps(self.state, "small"), [])
        put("b", "# 任务\n用户原话：「查一下」\n- 用例：不需要：只查资料\n\n## 真实环境验收\n不需要：没改代码\n")
        self.assertEqual(selfcheck.brief_gaps(self.state, "b"), [])
        put("goal", "# 目标\n1. 甲\n")
        self.assertEqual(selfcheck.brief_gaps(self.state, "b"), ["「对应总清单：<序号>」（不在总清单里的写「无」）"])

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
