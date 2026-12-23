"""一批活的返工账：批次名归到原来那一批、数返工轮数、到上限自动收口。"""
import os
import sys
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import rework  # noqa: E402


class ReworkTest(unittest.TestCase):
    def setUp(self):
        self.state = helpers.make_temp_dir("agy-rework-")
        self.addCleanup(helpers.rmtree_safe, self.state)

    def _briefs(self, *names):
        for name in names:
            with open(os.path.join(self.state, name + ".md"), "w", encoding="utf-8") as f:
                f.write("# 说明\n")

    def _ledger(self, *rows):
        with open(os.path.join(self.state, "ledger.tsv"), "a", encoding="utf-8") as f:
            for kind, name, rc in rows:
                f.write(f"12-22 10:00\t{kind}\t{name}\t{rc}\t100\ta1 conv\n")

    def _rounds(self, batch):
        return rework.history(self.state, batch)[0]

    def _review(self, name, *must):
        path = os.path.join(self.state, name + ".review.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("结论：返工\n档位：细审\n必须改：\n" + "\n".join(must or ("- 无",)) + "\n需要老板看：\n- 看一眼配色\n建议（不返工）：\n- 无\n")
        return path

    def _text(self, name):
        with open(os.path.join(self.state, name), encoding="utf-8") as f:
            return f.read()

    def test_batch_names_map_to_original_batch_and_round(self):
        self._briefs("smooth-1", "smooth-1-fix1", "smooth-1-fix3", "login-fix")
        for batch, orig, rnd in (
            ("smooth-1", "smooth-1", ""),
            ("smooth-2b", "smooth-2b", ""),
            ("smooth-1-fix1", "smooth-1", "smooth-1-fix1"),
            ("smooth-1-fix1-093015", "smooth-1", "smooth-1-fix1-093015"),
            ("smooth-1-fix3-fix1", "smooth-1", "smooth-1-fix3-fix1"),
            ("smooth-1-fix3-cont", "smooth-1", "smooth-1-fix3"),  # 断网后续做，并到原来那轮
            ("smooth-1-cont", "smooth-1", ""),
            ("login-fix", "login-fix", ""),  # 没有 login 这一批，名字本来就叫这个
            ("rd-4-encoder", "rd-4-encoder", ""),  # 分身
        ):
            with self.subTest(batch):
                self.assertEqual(rework.batch_of(self.state, batch), orig)
                self.assertEqual(rework.round_of(self.state, batch), rnd)

    def test_counts_finished_rounds_per_batch(self):
        self._briefs("a-1", "a-2", "a-2-fix1", "a-2-fix2")
        self._ledger(
            ("agy", "a-1", "0"), ("agy", "a-1-fix1", "0"), ("review", "a-1-fix1", "0"),
            ("agy", "a-1-fix1", "0"),       # 回答提问后同一批又跑一次，还是一轮
            ("agy", "a-2-fix1", "3"),       # 断网中断不算，续做跑成了才算
            ("agy", "a-2-fix1-cont", "0"),
            ("agy", "a-2-fix2-fix1", "0"),  # 返工批自己又返工，算在 a-2 头上
            ("rework", "a", "stop"),        # 旧版按整件需求停下的记录，不再起作用
        )
        self.assertEqual(self._rounds("a-1"), 1)
        self.assertEqual(self._rounds("a-2"), 2)
        self.assertEqual(self._rounds("a-2-fix2"), 2)
        self.assertEqual(self._rounds("a-3"), 0)

    def test_limit_closes_one_batch_without_asking_user(self):
        self._briefs("a-1", "a-2")
        self._ledger(("agy", "a-1-fix1", "0"), ("agy", "a-1-fix2", "0"))
        self.assertEqual(rework.stop(self.state, 3, "a-1"), "")
        self.assertEqual(rework.check(self.state, 3, ["a-1-fix3"]), "")

        self._ledger(("agy", "a-1-fix3", "0"))
        for msg in (rework.stop(self.state, 3, "a-1"), rework.check(self.state, 3, ["a-1-fix4"])):
            self.assertIn("a-1 返工 3 轮还没过", msg)
            self.assertIn("不用问用户", msg)
            self.assertIn(os.path.join(self.state, "leftover.md"), msg)
        # 同一件需求的其他批照常派、照常返工
        self.assertEqual(rework.check(self.state, 3, ["a-2"]), "")
        self.assertEqual(rework.check(self.state, 3, ["a-2-fix1"]), "")
        self.assertEqual(rework.stop(self.state, 3, "a-2"), "")

    def test_user_asked_to_keep_going_restarts_count(self):
        self._briefs("a-1")
        self._ledger(("agy", "a-1-fix1", "0"))
        self.assertEqual(rework.more(self.state, 2, ["a-1-fix2"]), "")
        self.assertEqual(self._rounds("a-1"), 1, "没到上限，不用重新数")
        self._ledger(("agy", "a-1-fix2", "0"))
        self.assertEqual(rework.more(self.state, 2, ["a-1-fix3"]), "")
        self.assertEqual(self._rounds("a-1"), 0)
        self.assertEqual(rework.check(self.state, 2, ["a-1-fix3"]), "")

    def test_next_step_fixes_then_replans_then_closes(self):
        self._briefs("a-1", "a-1-fix1", "a-1-fix2")
        rev = self._review("a-1", "- [类别1] 甲没做（a.py:1）", "  - 原因：漏了分支", "- [类别3] 乙没测")
        step = lambda per=2, total=4: rework.next_step(self.state, per, total, "a-1", rev)  # noqa: E731
        self.assertEqual(step(), "fix")
        self.assertEqual(step(per=0), "stop", "关了自动返工就直接交给老板")
        self._ledger(("agy", "a-1-fix1", "0"))
        self.assertEqual(step(), "fix")
        self._ledger(("agy", "a-1-fix2", "0"))
        self.assertEqual(step(), "replan")
        self.assertEqual(step(total=2).splitlines()[0], "stop", "到上限就不换方案了")

        # 换过方案还不过：收口，没修好的只记每条第一行，老板还能自己再派一次
        rework.brief(self.state, "a-1", "a-1-fix3", "replan", rev)
        self._ledger(("agy", "a-1-fix3", "0"))
        head, text = step().split("\n", 1)
        self.assertEqual(head, "stop")
        self.assertIn("a-1 返工 3 轮还没过", text)
        self.assertIn("a-1-fix4.md 再派一次", text)
        left = self._text("leftover.md")
        self.assertEqual(left.count("## a-1（"), 1, "同一批只留最新一份")
        self.assertIn("- [类别1] 甲没做（a.py:1）\n- [类别3] 乙没测\n审核：" + rev, left)
        self.assertNotIn("原因", left)
        # 用户专门要求接着改：从头再来，也能再换一次方案
        self._ledger(("agy", "a-1-fix4", "0"))
        self.assertIn("别再返工这一批", rework.check(self.state, 4, ["a-1-fix5"]))
        rework.more(self.state, 4, ["a-1-fix5"])
        self.assertEqual(step(), "fix")

    def test_passed_clears_only_this_batch(self):
        self._briefs("a-1", "a-1-fix1", "b-1")
        self.assertEqual(rework.passed(self.state, "a-1"), "")
        for b in ("a-1", "b-1"):
            rework.next_step(self.state, 2, 0, b, self._review(b, f"- {b} 没好"))
        note = rework.passed(self.state, "a-1-fix1")
        self.assertIn("还有 1 批没修好（b-1）", note)
        self.assertNotIn("a-1", self._text("leftover.md"))
        self.assertEqual(rework.passed(self.state, "b-1"), "")
        self.assertFalse(os.path.exists(os.path.join(self.state, "leftover.md")))

    def test_must_fix_keeps_indented_reasons(self):
        rev = self._review("x", "- 甲（a.py:1）", "  - 改法：", "    建议改成按宽度算", "  - 验证：跑测试")
        self.assertEqual(rework.must_fix(rev), ["- 甲（a.py:1）", "  - 改法：", "    建议改成按宽度算", "  - 验证：跑测试"])
        self.assertEqual(rework.must_fix(self._review("y")), [])
        self.assertEqual(rework.must_fix(os.path.join(self.state, "没有.md")), [])

    def test_briefs_tell_why_and_what_to_do_differently(self):
        self._briefs("a-1")
        rev = self._review("a-1", "- 甲（a.py:1）", "  - 原因：漏了分支")
        self._ledger(("agy", "a-1", "0"))
        rework.brief(self.state, "a-1", "a-1-fix1", "fix", rev)
        first = self._text("a-1-fix1.md")
        self.assertIn("返工第 1 轮（a-1）", first)
        self.assertIn("- 甲（a.py:1）\n  - 原因：漏了分支", first)
        self.assertIn(os.path.join(self.state, "a-1.review.diff"), first)
        self.assertNotIn("上一轮照审核意见改过", first)
        self._ledger(("agy", "a-1-fix1", "0"))
        rework.brief(self.state, "a-1", "a-1-fix2", "fix", rev)
        self.assertIn("上一轮照审核意见改过还是没好", self._text("a-1-fix2.md"))

        self._ledger(("agy", "a-1-fix2", "0"))
        self.assertEqual(rework.plan_brief(self.state, "a-1-fix2", rev), "a-1-replan")
        self.assertEqual(rework.plan_brief(self.state, "a-1", rev), "a-1-replan2", "上次的方案留着")
        plan = self._text("a-1-replan.md")
        self.assertIn("- a-1：说明 " + os.path.join(self.state, "a-1.md"), plan)
        self.assertIn("- a-1-fix2：说明 ", plan)
        self.assertIn("  - 原因：漏了分支", plan)
        rework.brief(self.state, "a-1", "a-1-fix3", "replan", rev, "/st/a-1-replan.plan.md")
        third = self._text("a-1-fix3.md")
        self.assertIn("返工第 3 轮，换个做法（a-1）", third)
        self.assertIn("照它做：/st/a-1-replan.plan.md", third)
        self.assertEqual(rework.history(self.state, "a-1"), (2, True))


if __name__ == "__main__":
    unittest.main()
