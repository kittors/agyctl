"""中英文语言底座测试：键和占位符对称、auto 检测、优先级、翻译老记录、中文输出无多余英文单词。"""
import json
import os
import re
import subprocess
import sys
import time
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import i18n  # noqa: E402
import settings  # noqa: E402

AGYCTL = os.path.join(helpers.SCRIPTS_DIR, "agyctl")

# 中文模式下允许出现的英文词（命令/参数名、宿主、单位、按键、占位与设置键）
ALLOWED_ZH_WORDS = {
    "agy", "agyctl", "codex", "claude", "code", "antigravity", "token", "tokens",
    "tab", "esc", "q", "end", "pgup", "pgdn", "j", "k", "g", "r", "l", "t", "s", "a",
    "auto", "en", "zh", "gentle", "balanced", "extreme", "low", "medium", "high", "xhigh", "max", "ultra",
    "lang", "mode", "heavy", "workers", "idle", "planner", "model", "effort",
    "boss", "reviewer", "worker", "fix-rounds", "boss-context", "worker-context", "worker-budget", "self-check", "on", "off", "prio", "normal", "ask", "ask-effort",
    "boss-model", "boss-effort", "planner-model", "planner-effort",
    "reviewer-model", "reviewer-effort", "review-fast-model", "worker-model", "worker-effort",
    "worker-mode", "agy_worker_mode", "hard-model", "agy_hard_model", "normal-model", "agy_normal_model", "easy-model", "agy_easy_model",
    "smart", "single", "helium", "neon",
    "id", "group", "key", "val", "value", "msg", "message", "path", "list", "status",
    "log", "tell", "stop", "wait", "tui", "config", "set", "unset", "help",
    "stats", "star", "issue", "pr", "version", "github",
    "y", "n", "f", "h", "sh", "zsh", "py", "md", "go", "ts", "js", "json", "tsv",
    "cpu", "env", "git", "home",
    "claude-model", "claude-effort", "codex-model", "codex-effort", "agy-model", "agy-effort",
    "solo-wait", "mem-floor", "cpu-floor",
    "agy_lang", "agy_model", "agy_effort", "codex_model", "codex_effort",
    "agy_planner", "agy_claude_model", "agy_claude_effort", "agy_max_workers",
    "agy_idle", "agy_mode", "agy_heavy_max",
    "agy_boss", "agy_boss_model", "agy_boss_effort",
    "agy_planner_model", "agy_planner_effort",
    "agy_reviewer", "agy_reviewer_model", "agy_reviewer_effort", "agy_review_fast_model",
    "agy_worker", "agy_worker_model", "agy_worker_effort",
    "agy_fix_rounds", "agy_boss_context", "agy_worker_context", "agy_worker_budget", "agy_self_check", "agy_ask_effort",
    "agy_solo_wait", "agy_mem_floor", "agy_cpu_floor",
}

_WORD_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]*")


def unexpected_english_words(text, user_tokens=()):
    cleaned = text
    for tok in sorted(user_tokens, key=len, reverse=True):
        if tok:
            cleaned = cleaned.replace(tok, " ")
    bad = []
    for m in _WORD_RE.finditer(cleaned):
        w = m.group(0)
        low = w.lower().strip("._-")
        if not low:
            continue
        if low in ALLOWED_ZH_WORDS:
            continue
        # 编号（a1、c12、q1）和十六进制短 ID
        if re.fullmatch(r"[acq]\d+", low):
            continue
        if re.fullmatch(r"[0-9a-f]{6,12}", low):
            continue
        bad.append(w)
    return bad


class I18nUnitTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-i18n-home-")
        self.repo = helpers.make_temp_dir("agy-i18n-repo-")
        self.state = helpers.init_repo(self.repo)

    def tearDown(self):
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)

    def test_messages_keys_and_placeholders_match(self):
        self.assertTrue(i18n.MESSAGES)
        for key, pair in i18n.MESSAGES.items():
            self.assertIsInstance(pair, tuple, key)
            self.assertEqual(len(pair), 2, key)
            en, zh = pair
            self.assertTrue(en and isinstance(en, str), f"empty en: {key}")
            self.assertTrue(zh and isinstance(zh, str), f"empty zh: {key}")
            p_en = i18n.placeholders(en)
            p_zh = i18n.placeholders(zh)
            self.assertEqual(p_en, p_zh, f"placeholder mismatch in {key}: en={p_en} zh={p_zh}")

    def test_detect_and_resolve_lang(self):
        self.assertEqual(i18n.detect_system_lang({"LC_ALL": "zh_CN.UTF-8", "LANG": "en_US.UTF-8"}), "zh")
        self.assertEqual(i18n.detect_system_lang({"LC_ALL": "C", "LC_MESSAGES": "zh_TW.UTF-8"}), "en")
        self.assertEqual(i18n.detect_system_lang({"LC_MESSAGES": "zh_HK.UTF-8", "LANG": "en_US.UTF-8"}), "zh")
        self.assertEqual(i18n.detect_system_lang({"LANG": "zh_CN.UTF-8"}), "zh")
        self.assertEqual(i18n.detect_system_lang({"LANG": "en_US.UTF-8"}), "en")
        self.assertEqual(i18n.detect_system_lang({}), "en")

        # 全机设置 vs 环境变量 vs auto
        settings.save_file({"AGY_LANG": "zh"}, home=self.home)
        self.assertEqual(i18n.resolve_lang(env={"LANG": "en_US.UTF-8"}, home=self.home), "zh")
        self.assertEqual(i18n.resolve_lang(env={"AGY_LANG": "en", "LANG": "zh_CN.UTF-8"}, home=self.home), "en")
        self.assertEqual(i18n.resolve_lang(env={"AGY_LANG": "auto", "LANG": "en_US.UTF-8"}, home=self.home), "en")
        self.assertEqual(i18n.resolve_lang(env={"AGY_LANG": "auto", "LANG": "zh_CN.UTF-8"}, home=self.home), "zh")

    def test_lang_setting_is_machine_only(self):
        self.assertEqual(settings.SPEC_BY_KEY["AGY_LANG"]["default"], "auto")
        self.assertTrue(settings.SPEC_BY_KEY["AGY_LANG"].get("machine"))
        self.assertEqual(settings.validate("lang", "ZH")["value"], "zh")
        self.assertEqual(settings.validate("lang", "auto")["value"], "auto")
        self.assertEqual(settings.validate("lang", "en")["value"], "en")
        self.assertFalse(settings.validate("lang", "jp")["ok"])
        self.assertFalse(settings.validate("lang", "中文")["ok"])

        with open(os.path.join(self.state, "config.zsh"), "w", encoding="utf-8") as f:
            f.write("AGY_LANG=zh\n")
        res = settings.resolve_all(env={}, home=self.home, cwd=self.repo)
        by_key = {x["key"]: x for x in res["items"]}
        self.assertEqual(by_key["AGY_LANG"]["source"], "default")
        self.assertEqual(by_key["AGY_LANG"]["value"], "auto")

    def test_formatters_and_translators(self):
        # 时长
        self.assertEqual(i18n.dur(39, "zh"), "39 秒")
        self.assertEqual(i18n.dur(540, "zh"), "9 分钟")
        self.assertEqual(i18n.dur(7020, "zh"), "1 小时 57 分")
        self.assertEqual(i18n.dur(7200, "zh"), "2 小时")
        self.assertEqual(i18n.dur(39, "en"), "39s")
        self.assertEqual(i18n.dur(540, "en"), "9m")
        self.assertEqual(i18n.dur(7020, "en"), "1h 57m")

        # 执行时间（精确到秒：最高位不补零，后续位补两位）
        self.assertEqual(i18n.dur_hms(0, "zh"), "0 秒")
        self.assertEqual(i18n.dur_hms(-5, "zh"), "0 秒")
        self.assertEqual(i18n.dur_hms(39, "zh"), "39 秒")
        self.assertEqual(i18n.dur_hms(59, "zh"), "59 秒")
        self.assertEqual(i18n.dur_hms(60, "zh"), "1 分 00 秒")
        self.assertEqual(i18n.dur_hms(545, "zh"), "9 分 05 秒")
        self.assertEqual(i18n.dur_hms(3599, "zh"), "59 分 59 秒")
        self.assertEqual(i18n.dur_hms(3600, "zh"), "1 小时 00 分 00 秒")
        self.assertEqual(i18n.dur_hms(7023, "zh"), "1 小时 57 分 03 秒")
        self.assertEqual(i18n.dur_hms(7200, "zh"), "2 小时 00 分 00 秒")
        self.assertEqual(i18n.dur_hms(0, "en"), "0s")
        self.assertEqual(i18n.dur_hms(39, "en"), "39s")
        self.assertEqual(i18n.dur_hms(60, "en"), "1m 00s")
        self.assertEqual(i18n.dur_hms(545, "en"), "9m 05s")
        self.assertEqual(i18n.dur_hms(3600, "en"), "1h 00m 00s")
        self.assertEqual(i18n.dur_hms(7023, "en"), "1h 57m 03s")
        self.assertEqual(i18n.dur_hms(7200, "en"), "2h 00m 00s")

        # 窄列排布：优先保留完整秒数，连秒数都放不下才只写动作
        zh_run = ("正在跑 pnpm gen", " · 23 秒", "")
        self.assertEqual(i18n.fit_doing(zh_run, 30), "正在跑 pnpm gen · 23 秒")
        fit_mid = i18n.fit_doing(zh_run, 18)
        self.assertTrue(fit_mid.endswith(" · 23 秒"), fit_mid)
        self.assertLessEqual(i18n.display_width(fit_mid), 18)
        fit_tiny = i18n.fit_doing(zh_run, 10)
        self.assertNotIn("23 秒", fit_tiny)
        self.assertNotIn("·", fit_tiny)
        self.assertLessEqual(i18n.display_width(fit_tiny), 10)
        en_think = ("thinking", " 12s", " (last: read_file foo.py)")
        self.assertEqual(i18n.fit_doing(en_think, 40), "thinking 12s (last: read_file foo.py)")
        self.assertEqual(i18n.fit_doing(en_think, 14), "thinking 12s")
        self.assertEqual(i18n.fit_doing(en_think, 10), "thinking")

        # 用量
        self.assertEqual(i18n.tokens_fmt(342210, "zh"), "34 万")
        self.assertEqual(i18n.tokens_fmt(12345, "zh"), "1.2 万")
        self.assertEqual(i18n.tokens_fmt(8432, "zh"), "8432")
        self.assertEqual(i18n.tokens_fmt(1087292, "zh"), "109 万")
        self.assertEqual(i18n.tokens_fmt(120_000_000, "zh"), "1.2 亿")
        self.assertEqual(i18n.tokens_fmt(200_000_000, "zh"), "2 亿")
        self.assertEqual(i18n.tokens_fmt("", "zh"), "—")
        self.assertEqual(i18n.tokens_fmt("?", "zh"), "—")
        self.assertEqual(i18n.tokens_fmt(342210, "en"), "342K")
        self.assertEqual(i18n.tokens_fmt(1234, "en"), "1.2K")
        self.assertEqual(i18n.tokens_fmt(1087292, "en"), "1.1M")
        self.assertEqual(i18n.tokens_fmt(843, "en"), "843")

        # 相对时间（固定本地时间）
        base = time.mktime((2026, 12, 22, 10, 0, 0, 0, 0, -1))
        today_t = time.mktime((2026, 12, 22, 9, 7, 0, 0, 0, -1))
        yest_t = time.mktime((2026, 12, 21, 22, 19, 0, 0, 0, -1))
        old_t = time.mktime((2026, 12, 20, 15, 30, 0, 0, 0, -1))
        self.assertEqual(i18n.rel_time(today_t, base, "zh"), "09:07")
        self.assertEqual(i18n.rel_time(yest_t, base, "zh"), "昨天 22:19")
        self.assertEqual(i18n.rel_time(old_t, base, "zh"), "12-20")
        self.assertEqual(i18n.rel_time(yest_t, base, "en"), "yest 22:19")

        # 宽字符截断与对齐
        self.assertEqual(i18n.display_width("任务"), 4)
        self.assertEqual(i18n.truncate_width("中文长标题测试", 5), "中文…")
        self.assertEqual(i18n.display_width(i18n.pad_width("中文", 8)), 8)

        # 项目列表缩写
        self.assertEqual(i18n.format_projects(["a", "b", "c", "d", "e"], 2, "zh"), "a, b 等 5 个")
        self.assertEqual(i18n.format_projects(["a", "b", "c"], 2, "en"), "a, b (of 3)")

        # gate / waiting / step 翻译
        self.assertEqual(i18n.translate_gate_why("low memory headroom", "zh"), "可用内存不够")
        self.assertEqual(i18n.translate_gate_why("at cap 3", "zh"), "已达上限 3")
        self.assertEqual(i18n.translate_gate_why("2 ahead, 3 running", "zh"), "前面 2 个，3 个在跑")
        self.assertEqual(i18n.translate_waiting("quota backoff, resuming at 06:35", "zh"), "限流中，06:35 恢复")
        self.assertEqual(i18n.translate_waiting("waiting for heavy queue: memory pressure warning", "zh"), "等重活：内存紧张")
        self.assertEqual(i18n.translate_waiting("waiting for memory", "zh"), "等内存腾出来")
        self.assertEqual(
            i18n.translate_gate_why("waiting for a78's node audit-wires (exclusive, 5m)", "zh"),
            "等 a78 的 node audit-wires（独占，跑了 5 分钟）",
        )
        self.assertEqual(
            i18n.translate_gate_why("waiting for a79's python3 测试 (16m), 3 total", "zh"),
            "等 a79 的 python3 测试（跑了 16 分钟），共 3 个",
        )
        self.assertEqual(
            i18n.translate_waiting("waiting for heavy queue: waiting for a79's python3 测试 (16m), 3 total", "zh"),
            "等 a79 的 python3 测试（跑了 16 分钟），共 3 个",
        )
        self.assertEqual(
            i18n.translate_waiting("waiting for heavy queue: waiting for a79's python3 test (16m), 3 total", "en"),
            "waiting for a79's python3 test (16m), 3 total",
        )
        self.assertEqual(
            i18n.translate_gate_why("waiting for a79's heavy job (16m)", "zh"),
            "等 a79 的重活（跑了 16 分钟）",
        )
        self.assertEqual(
            i18n.waiting_candidates("waiting for heavy queue: waiting for a79's heavy job (16m)", "zh"),
            ["等 a79 的重活（跑了 16 分钟）", "等 a79 的重活", "等 a79"],
        )
        self.assertEqual(
            i18n.translate_gate_why("exclusive job; waiting for a78's node audit-wires (exclusive, 5m)", "zh"),
            "等 a78 的 node audit-wires（独占，跑了 5 分钟）",
        )
        self.assertEqual(
            i18n.translate_gate_why("at cap 1; waiting for a79's python3 测试 (16m)", "zh"),
            "已达上限 1，等 a79 的 python3 测试（跑了 16 分钟）",
        )
        self.assertEqual(
            i18n.translate_waiting("waiting for heavy queue: waiting for a78's node audit-wires (exclusive, 5m)", "zh"),
            "等 a78 的 node audit-wires（独占，跑了 5 分钟）",
        )
        self.assertEqual(
            i18n.translate_waiting("waiting for heavy queue: at cap 1; waiting for a79's python3 测试 (16m)", "zh"),
            "等 a79 的 python3 测试（跑了 16 分钟）",
        )
        # 渐进省略：先省括号时长，再省命令名，最后只剩「等 a79」
        cands = i18n.waiting_candidates("waiting for heavy queue: waiting for a79's python3 测试 (16m)", "zh")
        self.assertEqual(cands, ["等 a79 的 python3 测试（跑了 16 分钟）", "等 a79 的 python3 测试", "等 a79"])
        self.assertEqual(i18n.fit_candidates(cands, 40), "等 a79 的 python3 测试（跑了 16 分钟）")
        self.assertEqual(i18n.fit_candidates(cands, 24), "等 a79 的 python3 测试")
        self.assertEqual(i18n.fit_candidates(cands, 12), "等 a79")
        self.assertEqual(i18n.fit_candidates(cands, 6), "等 a79")
        en_cands = i18n.waiting_candidates("waiting for heavy queue: waiting for a79's python3 test (16m)", "en")
        self.assertEqual(en_cands, ["waiting for a79's python3 test (16m)", "waiting for a79's python3 test", "waiting for a79"])
        self.assertEqual(i18n.translate_gate_why("memory pressure warning (at cap 2)", "zh"), "内存紧张（已达警告上限 2）")
        self.assertEqual(i18n.translate_gate_why("light at cap 30", "zh"), "小活已达上限 30")
        self.assertIn("1-32", i18n.t("set.desc_cli.workers", "zh"))
        self.assertIn("1-32", i18n.t("set.desc_cli.heavy", "zh"))
        self.assertEqual(i18n.humanize_step("$ pytest -q tests", "zh"), "正在跑测试")
        self.assertEqual(i18n.humanize_step("$ pytest -q tests", "zh", active=False), "跑测试")
        self.assertEqual(i18n.humanize_step("$ cd /a/b && FOO=1 agy-heavy --solo sh -c 'pnpm lint --fix'", "zh"), "正在跑 pnpm lint")
        self.assertEqual(i18n.humanize_step("$ cd /a/b && FOO=1 agy-heavy --solo sh -c 'pnpm lint --fix'", "en"), "running pnpm lint")
        self.assertEqual(i18n.humanize_step("$ git -C /repo commit -m 'msg'", "zh"), "正在跑 git commit")
        self.assertEqual(i18n.humanize_step_detail({"t": 1700000000, "e": 1700000002, "s": 2, "d": "$ pnpm lint"}, "zh").strip().split(" ", 1)[1], "跑 pnpm lint（2 秒）")
        self.assertEqual(i18n.humanize_step_detail({"t": 1700000000, "e": 1700000002, "s": 2, "d": "$ pnpm lint"}, "en").strip().split(" ", 1)[1], "ran pnpm lint (2s)")
        self.assertEqual(i18n.humanize_step_detail({"t": 1700000000, "e": 1700000001, "d": "read_file /tmp/LoginRouteView.tsx"}, "zh").strip().split(" ", 1)[1], "读 LoginRouteView.tsx")
        self.assertEqual(i18n.humanize_step_detail({"t": 1700000000, "e": 1700000001, "d": "edit_file /tmp/routes.tsx"}, "zh").strip().split(" ", 1)[1], "改 routes.tsx")
        self.assertEqual(i18n.humanize_step_detail({"t": 1700000000, "d": "$ pnpm lint"}, "zh").strip().split(" ", 1)[1], "正在跑 pnpm lint（进行中）")
        self.assertEqual(i18n.humanize_step("edit_file /tmp/store.go", "zh"), "正在改 store.go")
        self.assertEqual(i18n.humanize_step("read_file /tmp/app.py", "zh"), "正在读 app.py")
        self.assertEqual(i18n.humanize_step("batch_search foo", "zh"), "正在查代码")
        # agyctl config 说明包含可直接输入的参数值
        self.assertIn("auto、zh、en", i18n.t("set.desc_cli.lang", "zh"))
        self.assertIn("gentle", i18n.t("set.desc_cli.mode", "zh"))
        self.assertIn("balanced", i18n.t("set.desc_cli.mode", "zh"))
        self.assertIn("extreme", i18n.t("set.desc_cli.mode", "zh"))
        self.assertIn("codex", i18n.t("set.desc_cli.planner", "zh"))
        self.assertIn("claude", i18n.t("set.desc_cli.planner", "zh"))
        self.assertIn("auto", i18n.t("set.desc_cli.workers", "zh"))
        self.assertIn("auto", i18n.t("set.desc_cli.heavy", "zh"))

    def test_doing_step_seconds_and_exceptions(self):
        from unittest import mock
        import activity
        import status
        import stop
        import watch

        runs_dir = os.path.join(self.home, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        now = 1700001000
        # 1. 步骤进行中
        r_run = {"code": "a1", "kind": "agy", "st": "running", "start": str(now - 100), "run": str(now - 100)}
        # 2. 两步之间
        r_think = {"code": "a2", "kind": "agy", "st": "running", "start": str(now - 100), "run": str(now - 100)}
        # 3. 等重活（不加秒数）
        r_heavy = {"code": "a3", "kind": "agy", "st": "running", "start": str(now - 100), "run": str(now - 100), "wait": "waiting for heavy queue: at cap 2"}
        # 4. 无起点时间（不加秒数）
        r_notime = {"code": "a4", "kind": "agy", "st": "running", "start": str(now - 100), "run": str(now - 100)}
        # 5. 刚启动 / 排队 / 出方案
        r_start = {"code": "a5", "kind": "agy", "st": "running", "start": str(now - 100), "run": str(now - 100)}
        r_queue = {"code": "a6", "kind": "agy", "st": "queued", "start": str(now - 100), "run": str(now - 100)}
        r_plan = {"code": "c1", "kind": "codex", "st": "running", "start": str(now - 100), "run": str(now - 100), "model": "gpt-6.3"}

        steps_map = {
            "a1": [{"t": now - 23, "d": "$ pnpm gen"}],
            "a2": [{"t": now - 50, "e": now - 12, "d": "read_file foo.py"}],
            "a3": [{"t": now - 23, "d": "$ pnpm gen"}],
            "a4": [{"d": "$ pnpm gen"}],
            "a5": [],
            "a6": [{"t": now - 10, "d": "$ pnpm gen"}],
        }
        with mock.patch.object(status, "steps", side_effect=lambda c: steps_map.get(c, [])), \
             mock.patch.object(activity, "steps", side_effect=lambda c: steps_map.get(c, [])), \
             mock.patch.object(activity, "waiting_for", side_effect=lambda r: r.get("wait", "")):
            self.assertEqual(status.doing(r_run, now=now, lang="zh"), "正在跑 pnpm gen · 23 秒")
            self.assertEqual(status.doing(r_run, now=now, lang="en"), "running $ pnpm gen (23s)")
            self.assertEqual(status.doing(r_think, now=now, lang="zh"), "正在想下一步 · 12 秒")
            self.assertEqual(status.doing(r_think, now=now, lang="en"), "thinking 12s (last: read_file foo.py)")
            heavy_zh = status.doing(r_heavy, now=now, lang="zh")
            self.assertTrue(heavy_zh.startswith("等重活："), heavy_zh)
            self.assertNotIn("秒", heavy_zh)
            self.assertEqual(status.doing(r_notime, now=now, lang="zh"), "正在跑 pnpm gen")
            self.assertEqual(status.doing(r_notime, now=now, lang="en"), "running $ pnpm gen")
            self.assertNotIn("秒", status.doing(r_start, now=now, lang="zh"))
            self.assertNotIn("秒", status.doing(r_queue, now=now, lang="zh"))
            self.assertNotIn("秒", status.doing(r_plan, now=now, lang="zh"))
            # 已经有「N 分钟没动静」时，表格和详情都不重复写这一步的秒数
            with mock.patch.object(status, "last_move", return_value=now - 300):
                rf_zh = status._row_fields(r_run, runs=[r_run], now=now, lang="zh")
                self.assertIn("5 分钟没动静", rf_zh["state"])
                self.assertNotIn("23 秒", rf_zh["state"])
                self.assertEqual(rf_zh["dur"], "1 分 40 秒")
                sw_zh = status.state_word(r_run, runs=[r_run], now=now, lang="zh")
                self.assertIn("5 分钟没动静", sw_zh)
                self.assertNotIn("23 秒", sw_zh)
                self.assertIn("1 分 40 秒", sw_zh)
                det_zh = status.format_detail(r_run, runs=[r_run], now=now, lang="zh")
                self.assertIn("5 分钟没动静", det_zh)
                self.assertNotIn("23 秒", det_zh)
                self.assertIn("1 分 40 秒", det_zh)
            # watch.format_confirm：执行时间精确到秒，没动静保持分钟级
            with mock.patch.object(watch, "time") as mt, mock.patch.object(activity, "live_workers", return_value=[]):
                mt.time.return_value = now
                mt.strftime = time.strftime
                mt.localtime = time.localtime
                r_w = dict(r_run, batch="watch-b")
                r_w["run"] = str(now - 7023)
                txt_zh = watch.format_confirm(r_w, [r_w], 545, [], "none", lang="zh")
                self.assertIn("1 小时 57 分 03 秒", txt_zh)
                self.assertIn("9 分钟", txt_zh)
                self.assertNotIn("9 分 05 秒", txt_zh)
                txt_en = watch.format_confirm(r_w, [r_w], 545, [], "none", lang="en")
                self.assertIn("1h 57m 03s", txt_en)
                self.assertIn("9m", txt_en)
                self.assertNotIn("9m 05s", txt_en)

        # stop.describe_target：elapsed_text 精确到秒
        sleeper = helpers.spawn_sleeper()
        self.addCleanup(helpers.kill_proc, sleeper)
        cur = int(time.time())
        helpers.write_rec(self.home, "a9", {
            "kind": "agy", "role": "lead", "batch": "stop-b", "proj": "p",
            "root": self.repo, "state": self.state, "start": str(cur - 125), "run": str(cur - 125),
            "pid": str(sleeper.pid),
        })
        info_zh = stop.describe_target("a9", home=self.home, lang="zh")
        info_en = stop.describe_target("a9", home=self.home, lang="en")
        self.assertRegex(info_zh["elapsed_text"], r"^2 分 \d{2} 秒$")
        self.assertRegex(info_en["elapsed_text"], r"^2m \d{2}s$")

    def test_step_output_translation_and_parse_row(self):
        # 1. 结果翻译逐条（中英文）
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "364 lines, 13030 bytes"}, "read", "zh"), ("364 行", "dim"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "364 lines, 13030 bytes"}, "read", "en"), ("364 lines", "dim"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "foo.py: 18 matching lines"}, "search", "zh"), ("18 处", "dim"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "foo.py: 18 matching lines"}, "search", "en"), ("18 matches", "dim"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "[tip: for broad scans, use count]"}, "search", "zh"), ("", "dim"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "const x = 1;"}, "search", "zh"), ("", "dim"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "file does not exist"}, "read", "zh"), ("✗ 文件不存在", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "file does not exist"}, "read", "en"), ("✗ not found", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "path is a directory, not a file"}, "read", "zh"), ("✗ 是目录", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "path is a directory, not a file"}, "read", "en"), ("✗ is a directory", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "invalid line range 500-600"}, "read", "zh"), ("✗ 行号超出范围", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "invalid line range 500-600"}, "read", "en"), ("✗ line out of range", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "Partial edit applied (5/6 file(s) written)"}, "edit", "zh"), ("✗ 6 个文件改了 5 个", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "Partial edit applied (5/6 file(s) written)"}, "edit", "en"), ("✗ 5/6 edited", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "invalid arguments: missing path"}, "read", "zh"), ("✗ 参数不对", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "declaring permissions: failed to parse path"}, "read", "zh"), ("✗ 参数不对", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "declaring permissions: failed to parse path"}, "read", "en"), ("✗ bad args", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "weird boom"}, "run", "zh"), ("✗ 没成功", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "x": 1, "o": "weird boom"}, "run", "en"), ("✗ failed", "failed"))
        # 命令结果：0 errors / 0 failed 绝不能当成没通过；认不准就留空
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "done with 0 errors"}, "run", "zh"), ("", "dim"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "0 failed, 12 passed"}, "run", "en"), ("12 passed", "done"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "2 errors found"}, "run", "zh"), ("", "dim"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "Command exited with code 0"}, "run", "zh"), ("通过", "done"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "Command exited with code 2"}, "run", "zh"), ("✗ 没通过", "failed"))
        # 第 0 节新增真实误判案例（中英文）与禁止露出原始输出
        s_pass = "[PASS] Stylelint 校验通过：扫描 88 文件，新增 0 errors / 0 warnings（全量 12 errors / 3 warnings）"
        s_fail = "pre-commit: 静态/AST 规范门禁未通过，已快速中止"
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": s_pass}, "run", "zh"), ("通过", "done"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": s_pass}, "run", "en"), ("passed", "done"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": s_fail}, "run", "zh"), ("✗ 没通过", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": s_fail}, "run", "en"), ("✗ failed", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "ok pkg/app 0.3s"}, "run", "zh"), ("通过", "done"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "FAIL pkg/app 0.3s"}, "run", "zh"), ("✗ 没通过", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "[ELIFECYCLE] Command failed."}, "run", "zh"), ("✗ 没通过", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "make: *** [test] Error 1"}, "run", "zh"), ("✗ 没通过", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": '× "pnpm lint" failed'}, "run", "zh"), ("✗ 没通过", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "Ran 112 tests in 14.2s OK"}, "run", "zh"), ("112 个通过", "done"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "112 passed, 0 failed"}, "run", "en"), ("112 passed", "done"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "3 failed, 10 passed"}, "run", "zh"), ("✗ 3 个没通过", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "3 failed, 10 passed"}, "run", "en"), ("✗ 3 failed", "failed"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "7 files changed, 20 insertions(+)"}, "run", "zh"), ("改了 7 个文件", "dim"))
        self.assertEqual(i18n.translate_step_output({"e": 1, "o": "7 files changed, 20 insertions(+)"}, "run", "en"), ("7 files changed", "dim"))
        for raw_noise in ("NO_INBOX", "}", "Waiting for heavy slot: 1 ahead", "$ tsc -p tsconfig.json", "候选总览图: /priv/x.png", "built 3 bundles"):
            self.assertEqual(i18n.translate_step_output({"e": 1, "o": raw_noise}, "run", "zh"), ("", "dim"), raw_noise)
            self.assertEqual(i18n.translate_step_output({"e": 1, "o": raw_noise}, "run", "en"), ("", "dim"), raw_noise)

        # 第 0.3 条：不再写「任务」
        self.assertEqual(i18n.parse_step_row({"t": 1700001000, "e": 1700001001, "d": "update_steps"}, lang="zh")["action"], "记")
        self.assertEqual(i18n.parse_step_row({"t": 1700001000, "e": 1700001001, "d": "update_steps"}, lang="zh")["target"], "待办清单")
        self.assertEqual(i18n.parse_step_row({"t": 1700001000, "e": 1700001001, "d": "update_steps"}, lang="en")["target"], "checklist")
        rc_row = i18n.parse_step_row({"t": 1700001000, "e": 1700001001, "d": "mcp_agy-fast_fast_run_checks lint (+1)"}, lang="zh")
        self.assertEqual((rc_row["action"], rc_row["action_style"], rc_row["target"]), ("跑", "violet", "lint (+1)"))
        self.assertEqual(i18n.parse_step_row({"t": 1700001000, "e": 1700001001, "d": "manage_task"}, lang="zh")["target"], "后台任务")
        self.assertEqual(i18n.parse_step_row({"t": 1700001000, "e": 1700001001, "d": "schedule"}, lang="zh")["target"], "schedule")
        self.assertEqual(i18n.parse_step_row({"t": 1700001000, "e": 1700001001, "d": "$ cat .agy/viz-2.inbox.md"}, lang="zh")["target"], "插话")
        self.assertEqual(i18n.parse_step_row({"t": 1700001000, "e": 1700001001, "d": "$ cat .agy/viz-2.inbox.md"}, lang="en")["target"], "inbox")

        # 第 0.5 条：写文件开始和结束落在同一秒时，时间列用 e - s
        t_same = int(time.mktime((2026, 12, 22, 13, 0, 19, 0, 0, -1)))
        self.assertEqual(i18n.parse_step_row({"t": t_same, "e": t_same, "s": 41, "d": "write_file a.py"}, lang="zh")["ts"], "12:59:38")
        self.assertEqual(i18n.parse_step_row({"t": t_same, "e": t_same, "s": 27, "d": "write_file b.py"}, lang="zh")["ts"], "12:59:52")
        self.assertEqual(i18n.parse_step_row({"t": t_same, "e": t_same, "s": 1, "d": "write_file c.py"}, lang="zh")["ts"], "13:00:18")
        # 若 e - s 不比记录的 t 早，仍用 t
        self.assertEqual(i18n.parse_step_row({"t": t_same - 50, "e": t_same, "s": 10, "d": "write_file d.py"}, lang="zh")["ts"], "12:59:29")

        # 第 0.4 条：命令摘要规则与幂等性
        import cmdparse
        cmd_cases = [
            ("go test -trimpath=false -p 1 -run TestX ./internal/app/", "go test TestX"),
            ("go test -p 2 -count 1 -parallel 4 -timeout 30s -tags dev ./pkg/a ./pkg/b", "go test ./pkg/a (+1)"),
            ("python3 -m unittest discover -s tests", "python3 -m unittest"),
            ("python3 -m unittest tests.test_tui -q", "python3 -m unittest tests.test_tui"),
            ("pnpm --filter @comet/web exec vitest run src/router/auth-state.test.tsx", "vitest auth-state.test.tsx"),
            ('node -e "console.log(1)"', "node -e"),
            ("for x in a b; do go test ./$x; done", "go test ./$x"),
            ("sh -c 'lint && test && build'", "lint (+2)"),
            ("ls -la /tmp/viz-2.inbox.md || echo NO_INBOX", "read-inbox"),
            ('mv "/tmp/viz-2.inbox.md" "/tmp/viz-2.inbox.md.read" && cat "/tmp/viz-2.inbox.md.read"', "read-inbox"),
        ]
        for raw_c, exp_c in cmd_cases:
            got_c, _ = cmdparse.pick_command(raw_c)
            self.assertEqual(got_c, exp_c, raw_c)
            again_c, _ = cmdparse.pick_command(got_c)
            self.assertEqual(again_c, got_c, f"not idempotent: {got_c!r} -> {again_c!r}")
        self.assertEqual(i18n.classify_step('$ node -e "console.log(1)"', "zh")[1], "node 脚本")
        self.assertEqual(i18n.classify_step('$ node -e "console.log(1)"', "en")[1], "node script")

        # 2. 旧记录与新格式分类不报错，动作颜色与耗时颜色档位准确
        now = 1700001000
        old_search = i18n.parse_step_row({"t": now - 5, "e": now - 4, "d": "mcp_agy-fast_fast_batch_search /Users/x/repo"}, now=now, lang="zh")
        self.assertEqual((old_search["action"], old_search["action_style"], old_search["target"], old_search["dur_style"]), ("查", "dim", "代码", "dim"))
        old_edit = i18n.parse_step_row({"t": now - 20, "e": now - 5, "d": "mcp_agy-fast_fast_apply_edits /Users/x/repo"}, now=now, lang="zh")
        self.assertEqual((old_edit["action"], old_edit["action_style"], old_edit["target"], old_edit["dur_style"]), ("改", "cyan", "代码", "normal"))
        new_edit = i18n.parse_step_row({"t": now - 80, "e": now - 5, "d": "mcp_agy-fast_fast_apply_edits undo.go (+2)"}, now=now, lang="zh")
        self.assertEqual((new_edit["target"], new_edit["dur_style"]), ("undo.go 等 3 个文件", "warn"))
        new_edit_en = i18n.parse_step_row({"t": now - 80, "e": now - 5, "d": "mcp_agy-fast_fast_apply_edits undo.go (+2)"}, now=now, lang="en")
        self.assertEqual(new_edit_en["target"], "undo.go (3 files)")
        new_search = i18n.parse_step_row({"t": now - 5, "e": now - 4, "d": "mcp_agy-fast_fast_batch_search handle_event (+1)"}, now=now, lang="zh")
        self.assertEqual(new_search["target"], "handle_event (+1)")
        live_run = i18n.parse_step_row({"t": now - 23, "d": "$ go test ./internal/app"}, now=now, lang="zh")
        self.assertEqual((live_run["action"], live_run["action_style"], live_run["result"], live_run["result_style"], live_run["dur_text"]), ("跑", "violet", "● 进行中", "accent", "23 秒"))
        th = i18n.thinking_step_row(now - 4, now=now, lang="zh")
        self.assertEqual(
            (th["ts"], th["ts_style"], th["action"], th["target"], th["target_style"], th["dur_text"], th["dur_style"]),
            ("●", "accent", "", "想下一步", "accent", "4 秒", "accent"),
        )
        # 4 条真实命令原文
        c1 = 'cd /repo && agy-heavy env TEST_DATABASE_URL="postgres://u:secret@h/db" FOO=1 go test ./internal/app'
        c2 = 'git status --short && git add a.go && PATH="$(go env GOROOT)/bin:$PATH" git commit -m "fix"'
        c3 = 'set -o pipefail; PATH="$(GOWORK=off go env GOROOT)/bin:$PATH" agy-heavy env SECRET=1 go test ./...'
        c4 = 'python3 -c " import csv\nprint(1)"'
        self.assertEqual(i18n.classify_step("$ " + c1, "zh")[1], "go test ./internal/app")
        self.assertEqual(i18n.classify_step("$ " + c2, "zh")[1], "git commit")
        self.assertEqual(i18n.classify_step("$ " + c3, "zh")[1], "go test ./...")
        self.assertEqual(i18n.classify_step("$ " + c4, "zh")[1], "python3 脚本")
        self.assertEqual(i18n.classify_step("$ " + c4, "en")[1], "python3 script")

    def test_cli_zh_outputs_have_no_extra_english(self):
        outside = helpers.make_temp_dir("agy-i18n-out-")
        self.addCleanup(helpers.rmtree_safe, outside)
        sleeper = helpers.spawn_sleeper()
        self.addCleanup(helpers.kill_proc, sleeper)
        now = int(time.time())
        helpers.write_rec(self.home, "a1", {
            "kind": "agy", "role": "lead", "group": "sess-aaaa1111", "host": "host1111aa",
            "batch": "login-1", "proj": "pixel", "root": self.repo, "state": self.state,
            "start": str(now - 300), "run": str(now - 240), "pid": str(sleeper.pid),
            "model": "gemini-helium-xhigh", "effort": "xhigh",
        })
        helpers.write_rec(self.home, "a2", {
            "kind": "agy", "role": "lead", "group": "sess-aaaa1111", "host": "host1111aa",
            "batch": "done-1", "proj": "agy-skill", "root": self.repo, "state": self.state,
            "start": str(now - 900), "run": str(now - 840), "end": str(now - 300),
            "rc": "0", "tokens": "342210", "model": "gemini-helium-xhigh", "effort": "xhigh",
        })
        with open(os.path.join(self.home, "runs", "a1.steps"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"i": "1", "t": now - 60, "d": "$ pytest -q tests"}) + "\n")
        with open(os.path.join(self.state, "login-1.log"), "w", encoding="utf-8") as f:
            f.write("日志输出行\n")

        user_tokens = [
            "login-1", "done-1", "pixel", "agy-skill", "host1111", "sess-aaa", "invalid", "bogus",
            "gemini-helium-xhigh", "clirelay/gpt-6.3-astra", "claude-fable-5-2",
            self.state, self.repo, self.home,
        ]
        env = helpers.clean_env(self.home, extra={"AGY_LANG": "zh"})
        for args in (
            ["help"],
            ["config"],
            ["status"],
            ["status", "a1"],
            ["status", "a2"],
            ["list"],
            ["log", "a1"],
            ["tell", "a1", "先看测试"],
            ["set", "mode", "gentle"],
            ["unset", "mode"],
            ["set", "mode", "invalid"],
            ["stop", "a2", "-y"],
            ["bogus"],
        ):
            with self.subTest(args=args):
                r = subprocess.run([AGYCTL, *args], cwd=outside, env=env, capture_output=True, text=True, timeout=120)
                toks = user_tokens + (["pytest", "tests"] if args == ["log", "a1"] else [])
                bad = [
                    w for w in unexpected_english_words(r.stdout + "\n" + r.stderr, toks)
                    if not (args == ["config"] and f"{w}…" in r.stdout and any(kw.startswith(w) for kw in ("gentle", "balanced", "extreme")))
                ]
                self.assertEqual(bad, [], f"unexpected English in zh {args!r}: {bad}\n{r.stdout}\n{r.stderr}")


if __name__ == "__main__":
    unittest.main()
