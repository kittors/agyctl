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

    def test_carry_goes_after_title_and_clears_when_next_passes(self):
        self._briefs("a-1")
        with open(os.path.join(self.state, "a-2.md"), "w", encoding="utf-8") as f:
            f.write("# 做第二批\n\n## 本批任务\n做乙。\n")
        rev = self._review("a-1", "- [1] 甲没做（a.py:1）", "  - 改法：补上", "- [4] 乙没测")
        self._ledger(("agy", "a-1-fix1", "0"))
        self.assertEqual(rework.next_step(self.state, 1, 1, "a-1", rev).splitlines()[0], "stop")
        how, note = rework.settle(self.state, "a-1", "a-2", rev).split("\n")
        self.assertEqual(how, "carry")
        self.assertIn("还有 2 处没过，已写进 a-2", note)
        rework.settle(self.state, "a-1", "a-2", rev)
        text = self._text("a-2.md")
        self.assertEqual(text.count("## 先补上一批没改好的（a-1）"), 1, "再带一次也不重复写")
        self.assertTrue(text.startswith("# 做第二批\n\n## 先补上一批"), text)
        self.assertIn("- [1] 甲没做（a.py:1）\n  - 改法：补上\n- [4] 乙没测\n\n## 本批任务\n做乙。", text)
        self.assertIn("审核：" + rev + "\n带进：a-2\n", self._text("leftover.md"))
        self.assertEqual(self._text("leftover.md").count("带进："), 1)
        self.assertEqual(rework.passed(self.state, "a-2"), "")
        self.assertFalse(os.path.exists(os.path.join(self.state, "leftover.md")))
        self.assertEqual(rework.settle(self.state, "a-1", "a-2", self._review("a-1")), "stop", "没写要改什么，由老板看")

    def test_too_many_or_severe_go_to_a_batch_of_their_own(self):
        """带进下一批的量有限：超过 3 处、丢数据、越权、改坏原来的功能，或者没有下一批，都单独排一批清理。"""
        few, many = ["- [1] 甲没做"], [f"- [类别1][验收 {i}] 第 {i} 处" for i in range(1, 5)]
        for i, (nxt, must) in enumerate((
            ("z", many), ("", few), ("z", ["- [类别2][验收 1] 别人看得到"]), ("z", ["- **[3]** 草稿丢了"]),
            ("z", ["- [类别1 改坏][验收 1] 原来能拖，现在不能"]),
        )):
            b = f"b-{i}"
            self._briefs(b, "z")
            rev = self._review(b, *must)
            rework.next_step(self.state, 1, 0, b, rev)
            how, note = rework.settle(self.state, b, nxt, rev).split("\n")
            self.assertEqual(how, f"rest {b}-rest", must)
            self.assertIn(must[0], self._text(b + "-rest.md"))
            self.assertIn(f"单独排了 {b}-rest", note)
            self.assertTrue(rework.derived(self.state, b + "-rest"))
            rework.passed(self.state, b + "-rest")
        self.assertFalse(os.path.exists(os.path.join(self.state, "leftover.md")), "清理批过了就划掉")
        self.assertNotIn("先补上一批", self._text("z.md"))

    def test_cleanup_runs_once_then_moves_on_or_closes(self):
        self._briefs("a", "a-rest", "z")
        minor = self._review("a-rest", "- [1] 小功能还差一步")
        rework.next_step(self.state, 1, 0, "a-rest", minor)
        self.assertTrue(rework.settle(self.state, "a-rest", "z", minor).startswith("leave\n"))
        self.assertIn("## a-rest（", self._text("leftover.md"))
        bad = self._review("a-rest", "- [类别3] 还是会丢数据")
        self.assertEqual(rework.settle(self.state, "a-rest", "z", bad), "stop", "丢数据的不能记下来就往后走")
        for name in ("c", "d"):
            self._briefs(name)
            rework.next_step(self.state, 1, 0, name, self._review(name, "- [1] 没做"))
        self.assertEqual(rework.settle(self.state, "a-rest", "z", minor), "stop", "遗留攒多了先清")

    def test_blocked_batches_and_must_flag(self):
        path = os.path.join(self.state, "a.ask.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("要不要删？\n\n**挡住：b-2、b-3，c**\n")
        self.assertEqual(helpers.run_out(rework.main, ["blocked", path]).split(), ["b-2", "b-3", "c"])
        self.assertEqual(rework.main(["must", self._review("a", "- 甲没做")]), 0)
        self.assertEqual(rework.main(["must", self._review("a")]), 1)

    def test_carried_but_still_broken_stays_for_the_end(self):
        """带过一次还没好：留在遗留里，不再往后带，也不拖着后面的批返工。"""
        self._briefs("a-1", "a-2", "a-3")
        rev = self._review("a-1", "- 甲没做", "- 乙没测")
        rework.next_step(self.state, 1, 0, "a-1", rev)
        rework.settle(self.state, "a-1", "a-2", rev)
        with open(os.path.join(self.state, "a-2.review.md"), "w", encoding="utf-8") as f:
            f.write("结论：通过\n必须改：\n- 无\n需要老板看：\n- 遗留没补好：乙还缺断网的用例\n")
        self.assertIn("还有 1 批没修好（a-1）", rework.passed(self.state, "a-2"))
        left = self._text("leftover.md")
        self.assertIn("- 遗留没补好：乙还缺断网的用例", left)
        self.assertNotIn("甲没做", left)
        self.assertNotIn("带进：", left)
        self.assertIn("还有 1 批没修好（a-1）", rework.passed(self.state, "a-3"), "别的批过了不影响它")

    def test_minor_list_is_a_ready_brief_without_repeats(self):
        self._briefs("a-1", "a-1-fix1", "b-1")
        path = os.path.join(self.state, "r.md")

        def review(*items):
            with open(path, "w", encoding="utf-8") as f:
                f.write("结论：通过\n必须改：\n- 无\n建议（不返工）：\n" + "\n".join(items) + "\n核对过：都看了\n")
            return path

        rework.minor(self.state, "a-1", review("- 无"))
        self.assertFalse(os.path.exists(os.path.join(self.state, "minor.md")))
        rework.minor(self.state, "a-1", review("- 头像大 4 像素（a.tsx:3）", "  位置：右上角"))
        rework.minor(self.state, "a-1-fix1", review("- 头像大 4 像素（a.tsx:3）", "- 悬停色偏暗"))
        rework.minor(self.state, "b-1", review("- 间距不齐"))
        text = self._text("minor.md")
        self.assertTrue(text.startswith("# 统一改小毛病\n"), text)
        self.assertIn("### a-1\n- 头像大 4 像素（a.tsx:3）\n  位置：右上角\n- 悬停色偏暗\n\n### b-1\n- 间距不齐\n", text)
        self.assertNotIn("核对过", text)
        self.assertIn("攒了 3 条小毛病", rework.passed(self.state, "b-1"))
        # 用户看不见的留到下一版，看得见的交付前改
        rework.minor(self.state, "b-1", review("- [看不见] 函数可以拆小", "  位置：a.ts:9", "- [看得见] 图标偏一点", "  位置：左上角"))
        self.assertIn("- [看得见] 图标偏一点\n  位置：左上角", self._text("minor.md"))
        self.assertNotIn("拆小", self._text("minor.md"))
        self.assertIn("- [看不见] 函数可以拆小\n  位置：a.ts:9\n", self._text("next.md"))
        self.assertNotIn("图标", self._text("next.md"))
        # 收尾批新提的都留到下一版，不再攒起来又排一批
        self._briefs("b-1-final-tidy", "b-1-final-tidy-fix1")
        before = self._text("minor.md")
        for name in ("b-1-final-tidy", "b-1-final-tidy-fix1", "b-1-final-tidy2"):
            rework.minor(self.state, name, review("- [看得见] 新看到的一处", "- [看不见] 又一个函数"))
        self.assertEqual(self._text("minor.md"), before)
        self.assertEqual(self._text("next.md").count("- [看得见] 新看到的一处"), 1)
        self.assertIn("改名成 <名>-final-tidy.md 派一批", rework.passed(self.state, "b-1"))
        rework._write(os.path.join(self.state, "minor.md"), before + "- 又一处\n" * rework.TIDY_MAX)
        self.assertIn("每批最多 30 条，一次连着派", rework.passed(self.state, "b-1"))
        with open(os.path.join(self.state, "goal.md"), "w", encoding="utf-8") as f:
            f.write("# 目标\n- [ ] 1. 甲\n")
        self.assertEqual(rework.passed(self.state, "b-1"), "", "有总清单的脚本自己收尾，不叫老板派")

    def test_whole_check_gets_one_fix_and_no_cleanup_batch(self):
        """总验收最多两轮：用一遍，改一次再验；还差的照实说，不再另排清理批。"""
        name = "a-final-check"
        self._briefs(name, name + "-fix1")
        rev = self._review(name, "- [类别 1] 按钮偏了")
        self.assertEqual(rework.next_step(self.state, 3, 4, name, rev), "fix")
        rework.log(self.state, "agy", name + "-fix1", "0", "1", "a2")
        self.assertTrue(rework.next_step(self.state, 3, 4, name, rev).startswith("stop"))
        self.assertTrue(rework.settle(self.state, name, "", rev).startswith("leave"))
        self.assertTrue(rework.settle(self.state, name, "", self._review(name, "- [类别 3] 草稿丢了")).startswith("stop"))
        self.assertEqual(rework.next_step(self.state, 0, 4, "b-final-check", rev), "stop", "用户关了自动返工的不改")

    def test_source_is_the_latest_run_of_the_same_work(self):
        """返工、续做、清理、切出来的接着同一批活里最近那次；分身、另一件事、收尾和总验收都不算。"""
        self._briefs("a", "a-fix1", "a-rest", "a-cut2", "a-cut2-fix1", "a-web", "ab", "a-final-tidy", "a-final-tidy-fix1", "b", "b-rest")
        for i, name in enumerate(("a", "a-fix1", "a-cut2", "a-web", "ab", "a-final-tidy"), 1):
            rework.log(self.state, "agy", name, "0", "10", f"a{i} conv 续接")
            rework.log(self.state, "review", name, "0", "10", f"c{i} claude")
        for name, want in (("a", ""), ("a-rest", "a3"), ("a-cut2-fix1", "a3"), ("a-cont", "a3"), ("a-fix2", "a3"), ("a-web", ""), ("ab", ""),
                           ("a-final-tidy", ""), ("a-final-check", ""), ("a-final-tidy-fix1", "a6"), ("b-rest", "")):
            self.assertEqual(rework.source(self.state, name), want, name)

    def test_cuts_are_listed_in_order_and_never_cut_again(self):
        self._briefs("a", "a-cut10", "a-cut2", "a-cut3", "a-cut2-cut2", "a-cutter", "ab-cut2", "a-cont")
        with open(os.path.join(self.state, "a-cut3.json"), "w", encoding="utf-8") as f:
            f.write("{}")
        self.assertEqual(rework.cuts(self.state, "a"), ["a-cut2", "a-cut10"], "跑过的不再排")
        self.assertEqual(rework.cuts(self.state, "a-cont"), ["a-cut2", "a-cut10"], "断网续做的接着排")
        self.assertEqual(rework.cuts(self.state, "a", fresh=False), ["a-cut2", "a-cut3", "a-cut10"])
        self.assertEqual(rework.cuts(self.state, "a-cut2"), [])


if __name__ == "__main__":
    unittest.main()
