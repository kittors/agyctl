"""统计页（stats、tui_stats）、关于页（about、tui_about）和它们的命令。"""
import json
import os
import subprocess
import sys
import time
import unittest
import urllib.parse
from unittest import mock

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import about  # noqa: E402
import stats  # noqa: E402
import tui  # noqa: E402
import tui_stats  # noqa: E402

AGYCTL = os.path.join(helpers.SCRIPTS_DIR, "agyctl")
NOON = int(time.mktime((2026, 12, 22, 12, 0, 0, 0, 0, -1)))
H = 3600


def _run(code, beg, end=None, **kw):
    r = {"code": code, "kind": "agy", "role": "lead", "start": str(beg), "run": str(beg), "model": "gemini-helium-xhigh", "proj": "pixel", "tokens": "1000", "st": "done"}
    if end:
        r["end"] = str(end)
    else:
        r["st"] = "running"
    r.update(kw)
    return r


def _state(width=118, height=30, lang="en", tab="stats", **kw):
    return tui.new_state(
        runs_data={"runs": [], "groups": [], "sessions": {}, "footer": {}},
        settings_data={"items": []}, now=NOON, width=width, height=height, lang=lang, bars_font=False, initial_tab=tab, **kw
    )


def _key(st, *keys):
    acts = []
    for k in keys:
        st, more = tui.handle_event(st, {"type": "key", "key": k})
        acts += more
    return st, acts


def _screen(st):
    g = tui.StyledGrid(st["height"], st["width"])
    tui.render(st, g)
    return g


class StatsNumbersTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-stats-")
        self.addCleanup(helpers.rmtree_safe, self.home)
        self.runs = os.path.join(self.home, "runs")
        os.makedirs(self.runs)
        stats.clear_cache()
        self.addCleanup(stats.clear_cache)

    def _write(self, name, rows):
        with open(os.path.join(self.runs, name), "w", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)

    def test_days_tasks_reviews_and_first_pass(self):
        runs = [
            _run("a1", NOON - 2 * H, NOON - H, review_verdict="pass"),
            _run("a2", NOON - 2 * H, NOON - H, review_verdict="rework", tokens="3000", proj="comet"),
            _run("a3", NOON - H, NOON - H // 2, fix_of="a2", review_verdict="pass"),
            _run("a4", NOON - H, None, tokens="0"),
            _run("a5", NOON - 2 * H, NOON - H, role="worker", tokens="500"),
            _run("a6", NOON - 26 * H, NOON - 25 * H, tokens="7000"),
            _run("c1", NOON - H, NOON - H + 60, kind="review", role="", tokens="200", cost="0.5", model="claude-opus-5-6"),
        ]
        out = stats.compute(runs, NOON)
        day = out["today"]
        self.assertEqual((day["tasks"], day["fixes"], day["live"]), (3, 1, 1))
        # 返工那一批通过不算一次过审
        self.assertEqual((day["first_pass"], day["first_total"]), (1, 2))
        self.assertEqual((day["cost"], day["reviews"]), (0.5, 1))
        self.assertAlmostEqual(day["tokens"], 5700, delta=3)
        self.assertEqual(sum(a + b for a, b in day["buckets"]), day["tokens"])
        self.assertEqual(sum(b for _, b in day["buckets"]), 200)
        self.assertEqual(day["models"][0][0], "gemini-helium-xhigh")
        self.assertEqual(dict(day["projects"])["comet"], 3000)
        self.assertEqual(day["peak"], 3)
        self.assertEqual(out["yesterday"]["tokens"], 7000)
        self.assertAlmostEqual(out["week"]["tokens"], 12700, delta=3)
        self.assertEqual(len(out["week"]["buckets"]), 7)

    def test_tokens_land_in_the_hour_they_were_used(self):
        beg = NOON - 3 * H
        self._write("a1.use", [{"t": beg + 60, "k": 100}, {"t": NOON - H + 60, "k": 300}])
        day = stats.compute([_run("a1", beg, NOON - 60, tokens="800")], NOON, self.runs)["today"]
        self.assertEqual((day["buckets"][9][0], day["buckets"][11][0]), (200, 600))

    def test_time_split_and_slowest_commands(self):
        beg = NOON - H
        self._write("a1.steps", [
            {"i": "1", "t": beg, "e": beg + 600, "s": 600, "d": "$ pnpm test"},
            {"i": "2", "t": beg + 600, "e": beg + 660, "s": 60, "d": "read_file /repo/a.ts"},
            {"i": "3", "t": beg + 700, "e": beg + 1000, "s": 300, "d": "$ pnpm test"},
        ])
        day = stats.compute([_run("a1", beg, beg + 1800, start=str(beg - 120))], NOON, self.runs)["today"]
        self.assertEqual(day["time"], {"think": 840, "run": 900, "files": 60, "wait": 120})
        self.assertEqual(day["commands"][0], ("pnpm test", 900, 2))

    def test_finished_runs_are_read_once(self):
        beg = NOON - H
        self._write("a1.steps", [{"i": "1", "t": beg, "e": beg + 60, "s": 60, "d": "$ make"}])
        runs = [_run("a1", beg, NOON - 60)]
        first = stats.compute(runs, NOON, self.runs)
        self.assertTrue(os.path.isfile(os.path.join(self.home, "stats.cache")))
        stats.clear_cache()
        with mock.patch.object(stats, "_digest", side_effect=AssertionError("不该再解析")):
            self.assertEqual(stats.compute(runs, NOON, self.runs), first)
        # 坏掉的缓存当作没有
        with open(os.path.join(self.home, "stats.cache"), "w", encoding="utf-8") as f:
            f.write("{broken")
        stats.clear_cache()
        self.assertEqual(stats.compute(runs, NOON, self.runs), first)

    def test_comparison_needs_a_full_day_before(self):
        only_today = stats.compute([_run("a1", NOON - H, NOON)], NOON)["today"]
        self.assertIsNone(only_today["prev_tokens"])
        runs = [_run("a1", NOON - H, NOON), _run("a2", NOON - 40 * H, NOON - 37 * H), _run("a3", NOON - 28 * H, NOON - 26 * H, tokens="400")]
        self.assertAlmostEqual(stats.compute(runs, NOON)["today"]["prev_tokens"], 400, delta=2)


class StatsPageTest(unittest.TestCase):
    def setUp(self):
        runs = [_run(f"a{i}", NOON - i * 5 * H, NOON - i * 5 * H + 2 * H, tokens=str(i * 1_000_000), review_verdict="pass" if i % 3 else "rework") for i in range(1, 30)]
        runs.append(_run("c1", NOON - H, NOON - H + 60, kind="review", role="", tokens="90000", cost="1.25", model="claude-opus-5-6"))
        self.data = stats.compute(runs, NOON)

    def test_switch_ranges_and_draw_every_size(self):
        for w, h in ((50, 12), (60, 18), (84, 24), (118, 30), (160, 50)):
            for lang in ("en", "zh"):
                st = _state(w, h, lang)
                st, _ = tui.handle_event(st, {"type": "stats_data", "stats": self.data})
                for want in ("today", "yesterday", "week"):
                    if want == "today":
                        st, _ = _key(st, "LEFT", "LEFT", "LEFT")
                    else:
                        st, _ = _key(st, "RIGHT")
                    with self.subTest(size=(w, h), lang=lang, range=want):
                        self.assertEqual(st["stats_range"], want)
                        g = _screen(st)
                        for ln in g.lines():
                            self.assertLessEqual(tui.display_width(ln), w)
                        self.assertIn("Tokens" if lang == "en" else "用量", g.text())
                st, _ = _key(st, "RIGHT")
                self.assertEqual(st["stats_range"], "week")

    def test_loading_and_empty(self):
        st = _state()
        self.assertIn("Reading the last 7 days", _screen(st).text())
        st, _ = tui.handle_event(st, {"type": "stats_data", "stats": stats.compute([], NOON)})
        self.assertIn("Nothing yet", _screen(st).text())

    def test_columns_never_drop_a_small_value(self):
        for top in (100, 10**7):
            cells = tui_stats.column_cells(1, 1, top, 6)
            self.assertTrue(any(ch.strip() for ch, _ in cells), cells)
        self.assertGreaterEqual(tui_stats.nice_top(1234567), 1234567)
        self.assertEqual(sum(tui_stats.split_widths([5, 0, 1000, 1], 60)), 60)
        # 有数就至少占一格
        self.assertTrue(all(n > 0 for n, v in zip(tui_stats.split_widths([5, 0, 1000, 1], 60), [5, 0, 1000, 1]) if v))


class TabsTest(unittest.TestCase):
    def test_tabs_by_key_number_and_mouse(self):
        st = _state(tab="runs")
        order = []
        for _ in range(4):
            st, _ = _key(st, "TAB")
            order.append(st["tab"])
        self.assertEqual(order, ["stats", "settings", "about", "runs"])
        for n, name in enumerate(("runs", "stats", "settings", "about"), 1):
            st, _ = _key(st, str(n))
            self.assertEqual(st["tab"], name)
        ox, _ = tui._content_frame(st["width"])
        x = _screen(st).row_text(0).index("Stats")
        self.assertGreaterEqual(x, ox)
        st, _ = tui.handle_event(st, {"type": "mouse", "x": x + 1, "y": 0, "button": "click"})
        self.assertEqual(st["tab"], "stats")


class AboutTest(unittest.TestCase):
    INFO = {"version": "v0.2.0", "system": "macOS 15.5 (arm64)", "python": "3.13.2", "agy": "1.2.3", "terminal": "iTerm2 3.5", "home": "/Users/me/.local/state/agy"}

    def test_problem_report_fills_the_form_but_not_your_folders(self):
        url = about.link("issue", self.INFO)
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(url).query))
        self.assertEqual((q["template"], q["version"]), ("bug_report.yml", "v0.2.0"))
        self.assertIn("System: macOS 15.5 (arm64)", q["environment"])
        self.assertNotIn("/Users/me", urllib.parse.unquote(url))

    def test_forms_and_guide_the_links_point_to_exist(self):
        root = os.path.join(helpers.REPO_ROOT, ".github", "ISSUE_TEMPLATE")
        with open(os.path.join(root, "bug_report.yml"), encoding="utf-8") as f:
            form = f.read()
        for field in ("version", "environment"):
            self.assertIn(f"id: {field}\n", form)
        self.assertTrue(os.path.isfile(os.path.join(root, "feature_request.yml")))
        self.assertTrue(os.path.isfile(os.path.join(helpers.REPO_ROOT, about.link("pr").rsplit("/", 1)[-1])))

    def test_version_comes_from_the_tag(self):
        repo = helpers.make_temp_dir("agy-about-")
        self.addCleanup(helpers.rmtree_safe, repo)
        helpers.init_repo(repo)
        subprocess.run(["git", "-C", repo, "tag", "v1.4.0"], check=True)
        self.assertEqual(about.version(repo), "v1.4.0")
        subprocess.run(["git", "-C", repo, "commit", "-q", "--allow-empty", "-m", "x"], check=True)
        self.assertRegex(about.version(repo), r"^v1\.4\.0\+1 \([0-9a-f]{7,}\)$")
        self.assertEqual(about.version(os.path.join(repo, "nowhere")), "unknown")

    def test_page_opens_links_and_shows_the_address_over_ssh(self):
        for w, h in ((50, 10), (80, 24), (118, 30)):
            for lang in ("en", "zh"):
                st, _ = tui.handle_event(_state(w, h, lang, tab="about"), {"type": "about_data", "about": self.INFO})
                for ln in _screen(st).lines():
                    self.assertLessEqual(tui.display_width(ln), w)
        self.assertIn("v0.2.0", _screen(st).text())
        st, acts = _key(st, "DOWN", "ENTER")
        self.assertEqual(acts, [{"type": "open_link", "name": "issue"}])
        with mock.patch.object(about.subprocess, "run", side_effect=AssertionError("远程登录时不该开浏览器")):
            self.assertFalse(about.open_url("https://x.y", {"SSH_CONNECTION": "1"}))
        st, _ = tui.handle_event(st, {"type": "link_done", "url": about.REPO_URL, "ok": False})
        self.assertIn(about.REPO_URL, _screen(st).text())


class CliTest(unittest.TestCase):
    def test_stats_star_and_version_in_a_pipe(self):
        home = helpers.make_temp_dir("agy-cli-")
        self.addCleanup(helpers.rmtree_safe, home)
        env = helpers.clean_env(home, extra={"AGY_LANG": "en", "SSH_CONNECTION": "1"})
        out = {}
        for cmd in ("stats", "star", "issue", "pr", "version", "--version"):
            r = subprocess.run([AGYCTL, cmd], env=env, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
            self.assertEqual(r.returncode, 0, f"{cmd}: {r.stderr}")
            out[cmd] = r.stdout + r.stderr
        self.assertIn("Today", out["stats"])
        self.assertIn(about.REPO_URL, out["star"])
        self.assertIn("bug_report.yml", out["issue"])
        self.assertIn("CONTRIBUTING.md", out["pr"])
        self.assertEqual(out["version"], out["--version"])


if __name__ == "__main__":
    unittest.main()
