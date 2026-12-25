"""总清单：批次过了打勾、看得到还剩什么、原地打转会提醒、做完就封口。"""
import os
import sys
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import goal  # noqa: E402
import rework  # noqa: E402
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

    def _goal(self):
        with open(os.path.join(self.state, "goal.md"), encoding="utf-8") as f:
            return f.read()

    def test_no_goal_file_means_nothing_happens(self):
        os.remove(os.path.join(self.state, "goal.md"))
        self._batch("a", "1")
        self.assertEqual((goal.note(self.state, "a"), goal.show(self.state), goal.sealed(self.state)), ("", "", False))
        self.assertFalse(os.path.exists(os.path.join(self.state, "ledger.tsv")))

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
        self.assertIn("总进度 3/3（这批加 3 条），全部做完。到这里封口", goal.note(self.state, "a"))
        self.assertTrue(goal.sealed(self.state))
        self.assertNotIn("封口", goal.note(self.state, "a"))
        self._put("goal", "# 下一件事\n- [ ] 1. 导出\n- [ ] 2. 打印\n")
        self._batch("n", "2")
        self.assertIn("总进度 1/2", goal.note(self.state, "n"))
        self.assertIn("- [ ] 1. 导出", self._goal(), "以前那份总清单的批次不算进来")


if __name__ == "__main__":
    unittest.main()
