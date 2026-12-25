"""每一批用哪个模型：难度分档、单批点名、单一模式、返工升档。"""
import os
import sys
import time
import unittest
from unittest import mock

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import settings  # noqa: E402
import tier  # noqa: E402

NEON, HELIUM = "gemini-4-neon", "gemini-helium"


class TierTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-tier-home-")
        self.state = helpers.make_temp_dir("agy-tier-state-")
        self.addCleanup(helpers.rmtree_safe, self.home)
        self.addCleanup(helpers.rmtree_safe, self.state)
        self.left = {}
        for p in (mock.patch.object(tier, "_quota", lambda: self.left), mock.patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)
        os.environ.pop("AGY_QUOTA_CHECK", None)

    def _brief(self, name, head=""):
        with open(os.path.join(self.state, name + ".md"), "w", encoding="utf-8") as f:
            f.write(f"# {name}\n{head}\n\n## 要做什么\n难度：难\n干活模型：neon xhigh\n")

    def _pick(self, batch, step="", parent="", **env):
        info = settings.resolve_role("worker", env=env, home=self.home)
        return tier.pick(self.state, batch, info, step, parent)[:3]

    def test_difficulty_picks_model_and_effort(self):
        for head, want in (
            ("难度：难", (NEON + "-high", "high", "hard")),
            ("> **难度**：普通（两个页面）", (NEON + "-high", "high", "normal")),
            ("- 难度: 简单，只改文案", (HELIUM + "-high", "high", "easy")),
            ("Difficulty: easy", (HELIUM + "-high", "high", "easy")),
            ("", (NEON + "-high", "high", "normal")),  # 升级前写的说明没有这一行；正文里提到的不算
            ("难度：<难｜普通｜简单>", (NEON + "-high", "high", "normal")),
        ):
            with self.subTest(head=head):
                self._brief("a", head)
                self.assertEqual(self._pick("a"), want)

    def test_tiers_can_be_changed(self):
        self._brief("a", "难度：简单")
        self.assertEqual(self._pick("a", AGY_EASY_MODEL="gemini-4-neon-medium"), (NEON + "-medium", "medium", "easy"))
        self._brief("a", "难度：普通")
        self.assertEqual(self._pick("a", AGY_WORKER_MODE="smart", AGY_WORKER_EFFORT="medium"), (NEON + "-medium", "medium", "normal"))

    def test_single_modes_ignore_difficulty(self):
        self._brief("a", "难度：难")
        self.assertEqual(self._pick("a", AGY_WORKER_MODE="helium"), (HELIUM + "-xhigh", "xhigh", ""))
        self.assertEqual(self._pick("a", AGY_WORKER_MODE="neon"), (NEON + "-high", "high", ""))
        self.assertEqual(self._pick("a", AGY_WORKER_MODE="helium", AGY_WORKER_EFFORT="medium"), (HELIUM + "-medium", "medium", ""))
        # 升级前就指定过干活模型的，照旧全用它
        self.assertEqual(self._pick("a", AGY_WORKER_MODEL="gemini-4-carbon-high"), ("gemini-4-carbon-high", "high", ""))

    def test_named_model_wins_in_every_mode(self):
        self._brief("a", "难度：简单\n干活模型：neon medium（这批只核对字段）")
        for mode in settings.WORKER_MODES:
            with self.subTest(mode=mode):
                self.assertEqual(self._pick("a", AGY_WORKER_MODE=mode), (NEON + "-medium", "medium", "named"))
        self._brief("a", "干活模型：helium")
        self.assertEqual(self._pick("a"), (HELIUM + "-xhigh", "xhigh", "named"))

    def test_rework_follows_the_batch_and_moves_up(self):
        self._brief("a", "难度：简单")
        for name in ("a-fix1", "a-cut1", "a-rest"):
            self._brief(name)
        self.assertEqual(self._pick("a", "fix")[2], "normal")
        self.assertEqual(self._pick("a", "replan")[2], "hard")
        self.assertEqual(self._pick("a-cut1")[2], "easy")
        self.assertEqual(self._pick("a-rest")[2], "hard")
        self._brief("b", "难度：难")
        self._brief("b-fix1")
        self.assertEqual(self._pick("b-fix1", "fix")[2], "hard")

    def test_fork_without_a_rating_follows_its_lead(self):
        rec = os.path.join(self.home, "a1.rec")
        with open(rec, "w", encoding="utf-8") as f:
            f.write(f"model={NEON}-xhigh\neffort=xhigh\ntier=hard\n")
        self._brief("a-w1")
        self.assertEqual(self._pick("a-w1", parent=rec), (NEON + "-xhigh", "xhigh", "hard"))
        self._brief("a-w1", "难度：简单")
        self.assertEqual(self._pick("a-w1", parent=rec)[2], "easy")

    def test_what_counts_as_low_quota(self):
        now, day = 1_000_000, 86400
        for left, low in (
            ({}, False),  # 查不到当作不紧
            ({"gemini-weekly": (0.68, now + 2.6 * day), "gemini-5h": (0.66, now + 9000)}, False),
            ({"gemini-weekly": (0.6, now + 6 * day)}, False),  # 用得快，但还剩一大半
            ({"gemini-weekly": (0.3, now + 1 * day)}, False),  # 剩得少，但马上重置
            ({"gemini-weekly": (0.3, now + 3 * day)}, True),
            ({"gemini-5h": (0.19, now + 600)}, True),
            ({"3p-weekly": (0.0, now + 3 * day)}, False),
        ):
            with self.subTest(left=left):
                self.assertEqual(bool(tier.tight(left, now)), low)

    def test_low_quota_only_moves_new_batches_without_screens(self):
        self.left = {"gemini-5h": (0.1, time.time() + 3600)}
        saver = (HELIUM + "-xhigh", "xhigh")
        self._brief("a", "难度：难")
        self.assertEqual(self._pick("a"), (*saver, "hard"))
        for name, step in (("a", "fix"), ("a", "replan"), ("a-rest", ""), ("a-fix2", "")):
            self._brief(name, "难度：难")
            self.assertEqual(self._pick(name, step)[0], NEON + "-high", (name, step))
        self.assertEqual(self._pick("a", AGY_WORKER_MODE="neon")[0], NEON + "-high")
        for body, want in (("- 目录：shots/a/", NEON + "-high"), ("- 不需要：没动界面", saver[0])):
            with open(os.path.join(self.state, "ui.md"), "w", encoding="utf-8") as f:
                f.write(f"# ui\n难度：普通\n\n## 截图（有界面改动才写）\n{body}\n\n## 文档\n")
            self.assertEqual(self._pick("ui")[0], want)
        self._brief("n", "干活模型：neon high")
        self.assertEqual(self._pick("n")[2], "named")
        with mock.patch.dict(os.environ, {"AGY_QUOTA_CHECK": "off"}):
            self.assertEqual(self._pick("a")[0], NEON + "-high")

    def test_choosing_a_worker_model_turns_smart_mode_off(self):
        ok = {"agy_model": lambda: (["gemini-4-carbon-high"], "")}
        settings.set_value("worker-mode", "smart", home=self.home, env={})
        settings.set_value("worker-model", "gemini-4-carbon-high", home=self.home, env={}, probes=ok)
        info = settings.resolve_role("worker", env={}, home=self.home)
        self.assertEqual((info["mode"], info["model"]), ("single", "gemini-4-carbon-high"))

    def test_settings_show_the_mode_really_in_use(self):
        for env, want in (({}, "smart"), ({"AGY_WORKER_MODEL": "gemini-4-carbon-high"}, "single"), ({"AGY_WORKER_MODE": "neon"}, "neon")):
            items = {x["alias"]: x for x in settings.resolve_all(env=env, home=self.home, cwd=self.state)["items"]}
            self.assertEqual(items["worker-mode"]["value"], want)

    def test_lookups_and_fast_reviews_use_the_easy_tier(self):
        smart = settings._cheap_worker(settings.resolve_role("worker", env={}, home=self.home))
        self.assertEqual((smart["model"], smart["effort"]), (HELIUM + "-high", "high"))
        only = settings._cheap_worker(settings.resolve_role("worker", env={"AGY_WORKER_MODE": "neon"}, home=self.home))
        self.assertEqual(only["model"], NEON + "-high")


if __name__ == "__main__":
    unittest.main()
