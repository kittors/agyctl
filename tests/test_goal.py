"""总清单：批次过了打勾、看得到还剩什么、原地打转会提醒、做完就封口。"""
import os
import sys
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import goal  # noqa: E402
import rework  # noqa: E402
import selfcheck  # noqa: E402
import status  # noqa: E402


class GoalTest(unittest.TestCase):
    def setUp(self):
        self.state = helpers.make_temp_dir("agy-goal-")
        self.addCleanup(helpers.rmtree_safe, self.state)
        self._put("goal", "# 做完登录\n\n- [ ] 1. 能登录\n2. 能退出\n* [ ] 3. 忘记密码\n")

    def _put(self, name, text):
        with open(os.path.join(self.state, name + ".md"), "w", encoding="utf-8") as f:
            f.write(text)

    def _batch(self, name, nos):
        self._put(name, f"# {name}\n\n对应总清单：{nos}\n")

    def _text(self, name):
        with open(os.path.join(self.state, name + ".md"), encoding="utf-8") as f:
            return f.read()

    def _goal(self):
        with open(os.path.join(self.state, "goal.md"), encoding="utf-8") as f:
            return f.read()

    def test_no_goal_file_means_nothing_happens(self):
        os.remove(os.path.join(self.state, "goal.md"))
        self._batch("a", "1")
        self.assertEqual((goal.note(self.state, "a"), goal.show(self.state), goal.sealed(self.state)), ("", "", False))
        self.assertFalse(os.path.exists(os.path.join(self.state, "ledger.tsv")))

    def _done(self, *names):
        for n in names:
            self._put(n, f"# {n}\n")
            with open(os.path.join(self.state, n + ".json"), "w", encoding="utf-8") as f:
                f.write("{}")

    def test_fourth_batch_needs_a_list(self):
        self._put("d", "# 第四批\n")
        self._done("a", "b", "b-fix1", "b-cut2", "b-rest", "c")
        self.assertEqual(goal.unlisted(self.state, ["d"]), "", "有清单的不拦")
        self._put("goal", "# 只有标题\n")
        self.assertIn("一共 4 批", goal.unlisted(self.state, ["d"]))
        for name in ("c-fix1", "c-cont", "c-rest"):
            self._put(name, "# 接着做\n")
            self.assertEqual(goal.unlisted(self.state, [name]), "", f"{name} 是同一批接着做")
        self._put("x-final-tidy", rework._MINOR_HEAD)
        self.assertEqual(goal.unlisted(self.state, ["x-final-tidy"]), "", "收尾批不拦")

    def test_small_jobs_and_old_jobs_do_not_need_a_list(self):
        os.remove(os.path.join(self.state, "goal.md"))
        self._put("d", "# 新活\n")
        self._done("a", "b")
        self.assertEqual(goal.unlisted(self.state, ["d"]), "", "第三批还让派")
        self._done("b-ui", "b-api")
        for n in ("b-ui", "b-api"):
            with open(os.path.join(self.state, n + ".run.txt"), "w", encoding="utf-8") as f:
                f.write("")
        self.assertEqual(goal.unlisted(self.state, ["d"]), "", "分身是一批拆开的，不另算")
        self._done("c", "e", "f")
        self.assertTrue(goal.unlisted(self.state, ["d"]))
        for n in ("a", "b", "c"):
            os.utime(os.path.join(self.state, n + ".json"), (1, 1))
        self.assertEqual(goal.unlisted(self.state, ["d"]), "", "以前的活留下的不算")
        for n in ("e", "f"):
            os.remove(os.path.join(self.state, n + ".json"))
        self._put("g", "# 又一批\n")
        self.assertIn("一共 4 批", goal.unlisted(self.state, ["d", "e", "f", "g"]), "一次派四批也要")

    def test_notes_written_by_hand_are_not_batches(self):
        """老板在 leftover.md 里手写的备忘不算没修好的批，但收尾照样带上，没处理的也不能说可以交付。"""
        self._put("leftover", rework._LEFT_HEAD + "\n## M3-PM-01（pm-lane-1，2026-12-25）\n- 甲\n\n## 老板记下的（2026-12-24）\n- 乙\n\n"
                  "## b（12-25 10:00，返工 1 轮）\n- 丙\n审核：x\n\n## c（12-25 11:00，带进 d 补过一次还没好）\n- 丁\n审核：y\n")
        self.assertEqual(rework.left_names(self.state), ["b", "c"])
        self.assertIn("老板自己记的 2 段还没处理", goal._closing(self.state, "a"))
        todo = goal._pending(self.state, "z-final-tidy")
        for x in "甲乙丙丁":
            self.assertIn(f"- {x}", todo)
        self.assertEqual(self._text("leftover").count("带进：z-final-tidy"), 4)
        self._put("z-final-tidy", "# 收尾\n")
        rework.passed(self.state, "z-final-tidy")
        self.assertFalse(os.path.exists(os.path.join(self.state, "leftover.md")), "收尾过了一起划掉")

    def test_targets_forms(self):
        self.assertEqual(goal.targets("- **对应总清单**：1、3（部分）, 12\n"), {"1": True, "3": False, "12": True})
        self.assertEqual(goal.targets("对应总清单：无\n"), {})
        self.assertIsNone(goal.targets("# 任务\n"))

    def test_ticks_only_when_the_whole_batch_is_done(self):
        """切出去的、清理的、返工没好的、等用户点头的都结束了，才算这一批做完。"""
        self._batch("a", "1、2（部分）")
        self._put("a-cut2", "# 第二段\n")
        self.assertIn("总进度 0/3（这批加 0 条）", goal.note(self.state, "a"))
        rework._write(os.path.join(self.state, "leftover.md"), "# 遗留\n\n## a（12-25 10:00，返工 1 轮）\n- 甲\n")
        self.assertIn("总进度 0/3", goal.note(self.state, "a-cut2"))
        os.remove(os.path.join(self.state, "leftover.md"))
        self._put("a.ask", "要不要删？\n")
        self.assertIn("总进度 0/3", goal.note(self.state, "a-cut2"))
        os.remove(os.path.join(self.state, "a.ask.md"))
        self.assertEqual(goal.note(self.state, "a-fix1"), "总进度 1/3（这批加 1 条），还剩 2 条：2 能退出；3 忘记密码")
        self.assertEqual(self._goal(), "# 做完登录\n\n- [x] 1. 能登录\n2. 能退出\n* [ ] 3. 忘记密码\n")

    def test_three_batches_without_progress_say_change_course_once(self):
        self._batch("p", "3（部分）")
        for name in ("a", "a-cut2", "b", "c", "d"):
            self._batch(name, "无")
        out = [goal.note(self.state, n) for n in ("a", "a-cut2", "b")]
        self.assertFalse(any(x.startswith("stuck") for x in out), "切出来的和原来那批算一批")
        self.assertFalse(goal.note(self.state, "p").startswith("stuck"), "做了一部分也算往前")
        self.assertFalse(goal.note(self.state, "c").startswith("stuck"))
        self.assertFalse(goal.note(self.state, "d").startswith("stuck"))
        self._batch("e", "无")
        self.assertTrue(goal.note(self.state, "e").startswith("stuck\n总进度 0/3"))
        self._batch("f", "无")
        self.assertFalse(goal.note(self.state, "f").startswith("stuck"), "提醒过一次就重新数")

    def test_status_shows_what_is_left_and_who_stopped_a_run(self):
        repo = helpers.make_temp_dir("agy-goal-repo-")
        self.addCleanup(helpers.rmtree_safe, repo)
        state = helpers.init_repo(repo)
        self.assertNotIn("总进度", status.format_project(cwd=repo, lang="zh"))
        with open(os.path.join(state, "goal.md"), "w", encoding="utf-8") as f:
            f.write("# 目标\n- [x] 1. 甲\n- [ ] 2. 乙\n")
        self.assertIn("总进度：1/2，还剩：2 乙", status.format_project(cwd=repo, lang="zh"))
        self.assertIn("Checklist: 1/2 done, next: 2 乙", status.format_project(cwd=repo, lang="en"))
        r = {"code": "a1", "st": "done", "rc": "130", "stopped": "1", "stopped_by": "session 1234abcd (claude)"}
        self.assertIn("已停掉（session 1234abcd (claude) 停的）", status.state_word(r, lang="zh"))
        self.assertIn("stopped by session 1234abcd (claude)", status.state_word(r, lang="en"))

    def test_all_done_seals_and_new_goal_starts_over(self):
        self._batch("a", "1、2、3")
        self.assertIn("总进度 3/3（这批加 3 条），全部做完。清单到这里封口", goal.note(self.state, "a"))
        self.assertTrue(goal.sealed(self.state))
        self.assertNotIn("封口", goal.note(self.state, "a"))
        self._put("goal", "# 下一件事\n- [ ] 1. 导出\n- [ ] 2. 打印\n")
        self._batch("n", "2")
        self.assertIn("总进度 1/2", goal.note(self.state, "n"))
        self.assertIn("- [ ] 1. 导出", self._goal(), "以前那份总清单的批次不算进来")

    WHOLE = ("# 做完登录\n\n## 用户原话（一字不改）\n- 「我要能登录，1 秒内进去」→ 1、2\n- 「忘了密码也能找回来」→ 3\n"
             "- 「你忙吗」→ 不用做：闲聊\n\n## 清单\n- [ ] 1. 能登录\n- [ ] 2. 登录不超过 1 秒\n- [ ] 3. 找回密码\n\n"
             "## 总验收\n### 起什么\n- 用例：\n  - 1.1 点登录 → 进去\n  - 2. 点忘记密码 → 收到邮件\n")

    def _ran(self, name):
        """当成这一批跑完、过审了：记账、看要不要收尾。"""
        with open(os.path.join(self.state, name + ".json"), "w", encoding="utf-8") as f:
            f.write("{}")
        rework.passed(self.state, name)
        goal.note(self.state, name)
        return goal.wrap(self.state, name)

    def test_every_sentence_must_match_the_list_before_work_starts(self):
        self._put("goal", self.WHOLE)
        self.assertEqual(goal.items(self.state), [("1", False, "能登录"), ("2", False, "登录不超过 1 秒"), ("3", False, "找回密码")])
        self.assertEqual(goal.gaps(self.state), [])
        self._put("goal", self.WHOLE.replace("→ 3", "").replace("→ 1、2", "→ 1、7").replace("- 「你忙吗」", "- 你忙吗").split("## 总验收")[0])
        out = "\n".join(goal.gaps(self.state))
        for x in ("「忘了密码也能找回来」没写对应清单哪几条", "写的第 7 条清单里没有", "没写成 - 「原话」→ 1、2：- 你忙吗", "「总验收」一节"):
            self.assertIn(x, out)
        self._put("goal", self.WHOLE.replace("[ ] 1", "[x] 1").replace("## 清单", "- 「还要能换头像」\n\n## 清单"))
        self.assertIn("「还要能换头像」没写对应清单哪几条", "".join(goal.gaps(self.state)), "做到一半补的原话也要对上")
        self._put("goal", "# 旧的\n- [x] 1. 甲\n- [ ] 2. 乙\n")
        self.assertEqual(goal.gaps(self.state), [], "升级前就做到一半的不拦")

    def test_batch_gets_the_words_it_has_to_meet(self):
        self._put("goal", self.WHOLE)
        self._batch("a", "1")
        self._put("a-cut2", "# 第二段\n")
        self.assertEqual(goal.said(self.state, "a"), "- 「我要能登录，1 秒内进去」")
        self.assertEqual(goal.said(self.state, "a-cut2"), "- 「我要能登录，1 秒内进去」")
        os.remove(os.path.join(self.state, "goal.md"))
        self.assertEqual(goal.said(self.state, "a"), "")
        self._put("job", "# 活\n\n## 用户原话\n- 「要快」\n\n## 别的\n- 甲\n")
        self._put("job-2", "# 编排拆出来的\n")
        self.assertEqual(goal.said(self.state, "job-2"), "- 「要快」", "编排拆批前的说明里有")
        self.assertEqual(goal.said(self.state, "job"), "", "说明里已经有，不重复")
        self._put("one", "# 活\n用户原话：「要快」\n")
        self.assertEqual(goal.told(self.state, "one"), "「要快」")
        self._put("no", "# 活\n- 改门禁。用户原话：「可以」\n")
        self.assertEqual(goal.told(self.state, "no"), "", "例外里引的一句不算")

    def test_wraps_up_with_a_tidy_batch_then_a_whole_check(self):
        self._put("goal", self.WHOLE)
        self._batch("a", "1、2")
        self._batch("b", "3")
        self.assertEqual(self._ran("a"), ("", ""), "还有没做的，不收尾")
        self._put("minor", rework._MINOR_HEAD + "\n### a\n- 按钮偏了\n")
        rework._write(os.path.join(self.state, "leftover.md"), "# 遗留\n\n## b（12-25 10:00，返工 1 轮）\n- 邮件没发出去\n审核：x\n")
        goal.note(self.state, "b")
        name, text = goal.wrap(self.state, "b")
        self.assertEqual(name, "b-final-tidy")
        self.assertEqual(goal.open_items(self.state), ["3"], "遗留没补好就不打勾")
        tidy = self._text(name)
        self.assertIn("- 邮件没发出去", tidy)
        self.assertIn("- 按钮偏了", tidy)
        self.assertFalse(os.path.exists(os.path.join(self.state, "minor.md")))
        self.assertEqual(goal.wrap(self.state, "b")[0], "b-final-tidy", "写好还没跑的接着用")
        name, _ = self._ran("b-final-tidy")
        self.assertEqual(name, "b-final-check")
        self.assertEqual(goal.open_items(self.state), [], "遗留补好了，补上打勾")
        brief = self._text(name)
        self.assertEqual([n for n, _ in selfcheck.cases(brief)], ["0.1", "0.2", "1.1", ""])
        self.assertNotIn("你忙吗", brief)
        self.assertTrue(selfcheck.needs_live(brief))
        self.assertEqual(selfcheck.brief_gaps(self.state, name), [])
        self._put(name + ".out", "- 没测：真机推送，没有真机，装一次看看\n")
        done, text = self._ran(name)
        self.assertEqual(done, "")
        self.assertIn("总验收过了，可以交付", text)
        self.assertIn("没测 1 条：真机推送", text)
        self._batch("z", "无")
        self.assertEqual(self._ran("z"), ("", ""), "验收过了，再派杂活不重来")
        self.assertEqual(goal.wrap(self.state)[0], "z-final-check", "老板自己要的照做")
        self._put("goal", self._goal().replace("\n## 总验收", "- [ ] 4. 能换头像\n\n## 总验收"))
        self._batch("c", "4")
        self.assertEqual(self._ran("c")[0], "c-final-check", "又加了要求，做完再验一次")

    def test_what_is_still_missing_is_told_as_it_is(self):
        self._put("goal", self.WHOLE)
        self._batch("a", "1、2")
        self._batch("b", "3")
        self._ran("a")
        self.assertEqual(self._ran("b")[0], "b-final-check")
        self._put("minor", rework._MINOR_HEAD + "\n### b-final-check\n- 按钮偏了\n")
        self._put("leftover", "# 遗留\n\n## b-final-check（12-25 10:00，返工 1 轮）\n- 甲\n审核：x\n")
        goal.note(self.state, "b-final-check")
        text = goal.wrap(self.state, "b-final-check")[1]
        self.assertIn("还差：b-final-check 还有没改好的", text)
        self.assertIn("还有 1 条小毛病", text)
        self.assertNotIn("可以交付", text)

    def test_tidies_only_once_even_if_the_boss_adds_a_batch_after_it(self):
        """收尾没过、老板又派一批补的：剩下的写进总验收开头，不再排第二批收尾。"""
        self._put("goal", self.WHOLE)
        self._batch("a", "1、2")
        self._batch("b", "3")
        self._ran("a")
        self._put("minor", rework._MINOR_HEAD + "\n### a\n- 按钮偏了\n")
        self.assertEqual(self._ran("b")[0], "b-final-tidy")
        goal.note(self.state, "b-final-tidy")  # 收尾改坏了东西，停下来交给老板
        self._batch("c", "无")
        self._put("minor", rework._MINOR_HEAD + "\n### c\n- 图标偏了\n")
        name, _ = self._ran("c")
        self.assertRegex(name, r"-final-check$")
        self.assertIn("- 图标偏了", self._text(name))
        rework._write(os.path.join(self.state, "next.md"), "### b-final-tidy\n- [看得见] 间距不齐\n- [看不见] 函数能拆\n")
        self.assertIn("可以交付。收尾时又看到 1 条看得见的小毛病，没改", self._ran(name)[1], "没改的照实说")

    def test_many_flaws_are_tidied_in_several_batches(self):
        """超过 30 条就分几批：每批最多 30 条，同一个文件的在一批，一条不丢，全部改完才做总验收，仍算一轮。"""
        self._put("goal", self.WHOLE)
        self._batch("a", "1、2")
        self._batch("b", "3")
        self._ran("a")
        ones = [f"- [看得见] 第 {i} 处（src/f{i % 12}.tsx:{i + 1}）\n  - 改法：第 {i} 种" for i in range(50)]
        self._put("minor", rework._MINOR_HEAD + "\n### a\n" + "\n".join(ones[:25]) + "\n\n### b\n先说一句\n" + "\n".join(ones[25:]) + "\n- 没写文件的\n")
        self._put("leftover", rework._LEFT_HEAD + "\n## 甲（老板记的）\n" + "- 旧账\n" * 20 + "\n## 乙（老板记的）\n" + "- 新账\n" * 15)
        name, text = self._ran("b")
        self.assertEqual(name, "b-final-tidy")
        self.assertIn("（b-final-tidy，后面还有 3 批），再做总验收", text)
        self.assertFalse(os.path.exists(os.path.join(self.state, "minor.md")))
        lots = [name, "b-final-tidy2", "b-final-tidy3", "b-final-tidy4"]
        briefs = [self._text(n) for n in lots]
        self.assertLessEqual(max(map(goal._count, briefs)), rework.TIDY_MAX)
        self.assertGreater(min(map(goal._count, briefs)), 10, "不留只有几条的小尾巴")
        whole = "\n".join(briefs)
        for x in (*ones, "先说一句", "- 没写文件的"):
            self.assertEqual(whole.count(x + "\n"), 1, x)
        for i in range(12):
            self.assertEqual(sum(f"/f{i}.tsx:" in x for x in briefs), 1, "同一个文件的放一批")
        self.assertIn("# 交付前收尾：做完登录（2/4）", briefs[1])
        left = self._text("leftover")
        self.assertIn("带进：b-final-tidy\n", left)
        self.assertIn("带进：b-final-tidy2\n", left, "遗留也分开，各记各的去处")
        self.assertEqual(self._ran(lots[0])[0], lots[1])
        self.assertNotIn("甲", self._text("leftover"))
        # 中途停下、老板又派了一批：先把写好的几批跑完，新攒的写进总验收开头
        self._batch("c", "无")
        self._put("minor", rework._MINOR_HEAD + "\n### c\n- 图标偏了\n")
        self.assertEqual(self._ran("c")[0], lots[1])
        self.assertEqual(self._ran(lots[1])[0], lots[2])
        name, text = self._ran(lots[2])
        self.assertEqual(name, lots[3])
        self.assertNotIn("后面还有", text)
        name, _ = self._ran(lots[3])
        self.assertEqual(name, "b-final-check")
        self.assertIn("- 图标偏了", self._text(name))

    def test_small_tail_is_spread_out(self):
        flaws = "### a\n" + "\n".join(f"- 第 {i} 处（f{i // 4}.ts:1）" for i in range(60))
        self.assertEqual([goal._count(x) for _, x in goal._split([], flaws)], [20, 20, 20], "不切成 28、28、4")
        same = "### a\n" + "\n".join(f"- 第 {i} 处（f.ts:{i}）" for i in range(31))
        self.assertEqual([goal._count(x) for _, x in goal._split([], same)], [30, 1], "一个文件就超了，只好拆开")

    def test_line_that_merges_elsewhere_leaves_the_whole_check_to_the_merge(self):
        """写了「合到」：收尾照做一次，不排总验收，结论写明还没验、去哪验、还差什么。"""
        self._put("goal", self.WHOLE.replace("\n", "\n\n合到：`work/M1-live`\n", 1))
        self.assertEqual(goal.into(self.state), "work/M1-live")
        self._batch("a", "1、2")
        self._batch("b", "3")
        self._ran("a")
        self._put("minor", rework._MINOR_HEAD + "\n### a\n- 按钮偏了\n")
        name, text = self._ran("b")
        self.assertEqual(name, "b-final-tidy")
        self.assertIn("总验收等合到 work/M1-live 后统一做", text)
        name, text = self._ran("b-final-tidy")
        self.assertEqual(name, "")
        self.assertIn("还没总验收，等合到 work/M1-live 后统一做", text)
        self.assertNotIn("可以交付", text)
        self._put("goal", self._goal().replace("\n## 总验收", "- [ ] 4. 能换头像\n\n## 总验收"))
        self._batch("c", "4")
        self._put("minor", rework._MINOR_HEAD + "\n### c\n- 图标偏了\n")
        name, text = self._ran("c")
        self.assertEqual(name, "", "又加了条目，做完也不再收尾第二次")
        self.assertIn("还有 1 条小毛病", text)
        self.assertIn("总验收等合到 work/M1-live 后统一做", text)
        self.assertRegex(goal.wrap(self.state)[0], r"-final-check$", "老板自己要总验收的照做")

    def test_merge_line_is_only_read_from_the_head_and_when_filled_in(self):
        for line, want in (("合到：<分支；没有就删掉这行>", ""), ("- **合到：** main", "main"), ("", "")):
            self._put("goal", self.WHOLE.replace("\n", f"\n\n{line}\n", 1))
            self.assertEqual(goal.into(self.state), want, line)
        self._put("goal", self.WHOLE + "- 合到：main 以后再看\n")
        self.assertEqual(goal.into(self.state), "", "总验收里提到的不算")
        whole = self.WHOLE[:self.WHOLE.index("## 总验收")]
        self._put("goal", whole)
        self.assertTrue(any("总验收" in x for x in goal.gaps(self.state)))
        self._put("goal", whole.replace("\n", "\n\n合到：main\n", 1))
        self.assertEqual(goal.gaps(self.state), [], "合并那边才写总验收")

    def test_single_batch_goal_is_not_checked_twice(self):
        self._put("goal", self.WHOLE)
        self._batch("a", "1、2、3")
        name, text = self._ran("a")
        self.assertEqual(name, "")
        self.assertIn("可以交付", text)


if __name__ == "__main__":
    unittest.main()
