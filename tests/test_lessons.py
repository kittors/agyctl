"""错题本：去重计次、有上限、过时的淘汰、同一仓库的几个工作目录共用一本。"""
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import lessons  # noqa: E402


class LessonsTest(unittest.TestCase):
    def setUp(self):
        self.home, self.repo = helpers.make_temp_dir("agy-lessons-"), helpers.make_temp_dir("agy-lessons-repo-")
        self.addCleanup(helpers.rmtree_safe, self.home)
        self.addCleanup(helpers.rmtree_safe, self.repo)
        helpers.init_repo(self.repo)
        env = mock.patch.dict(os.environ, {"AGY_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)

    def _note(self, *texts):
        path = os.path.join(self.home, "r.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write("结论：返工\n必须改：\n" + "".join(f"- [类别 1] 某处\n  - 原因：甲\n  - 教训：{t}\n" for t in texts)
                    + "需要老板看：\n- 无\n建议（不返工）：\n- 小事\n  - 教训：建议里的不算\n")
        lessons.note(self.repo, path)

    def test_same_mistake_is_counted_not_repeated(self):
        self.assertEqual(lessons.show(self.repo), "")
        self._note("新事件要补进文案测试", "无")
        self._note("改完界面要和样板并排比", "**新事件，要补进文案测试。**")
        self.assertEqual(lessons.show(self.repo), "- 新事件要补进文案测试\n- 改完界面要和样板并排比")
        with open(lessons.path_of(self.repo), encoding="utf-8") as f:
            self.assertIn(f"- 新事件要补进文案测试（2 次，最近 {time.strftime('%Y-%m-%d')}）", f.read())

    def test_book_stays_short_and_forgets(self):
        old = [(f"常犯 {i}", 3, "2026-12-20") for i in range(9)] + [("很久没犯", 9, "2026-12-01")]
        out = lessons.merge(old, [f"新的 {i}" for i in range(10)], "2026-12-25")
        self.assertEqual(len(out), lessons.MOST)
        self.assertEqual(len([x for x in out if x[0].startswith("新的")]), 8, "犯得多的占不满，新的也进得来")
        self.assertNotIn("很久没犯", [x[0] for x in out])

    def test_new_lesson_gets_in_when_the_book_is_full_of_todays(self):
        today = "2026-12-25"
        book = [(f"今天犯了两次 {i}", 2, today) for i in range(lessons.MOST)]
        for text in ("刚记的甲", "刚记的乙"):
            book = lessons.merge(book, [text], today)
        self.assertEqual(len(book), lessons.MOST)
        self.assertLessEqual({"刚记的甲", "刚记的乙"}, {x[0] for x in book})

    def test_worktrees_share_one_book_and_hand_edits_stay(self):
        tree = os.path.join(self.home, "tree")
        subprocess.run(["git", "-C", self.repo, "worktree", "add", "-q", "-b", "side", tree], check=True, capture_output=True)
        self.assertEqual(lessons.path_of(tree), lessons.path_of(self.repo))
        self._note("甲")
        with open(lessons.path_of(self.repo), "a", encoding="utf-8") as f:
            f.write("- 我自己加的一条\n")
        self._note("乙")
        self.assertIn("- 我自己加的一条", lessons.show(tree))


if __name__ == "__main__":
    unittest.main()
