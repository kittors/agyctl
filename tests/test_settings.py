"""全机设置单元测试与集成测试：读写、校验、四级优先级、假 agy/codex 端到端验证。"""
import json
import os
import subprocess
import sys
import time
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import settings  # noqa: E402


def flag_value(argv, flag):
    if flag in argv:
        idx = argv.index(flag)
        if idx + 1 < len(argv):
            return argv[idx + 1]
    return None


class SettingsUnitTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-set-home-")
        self.repo = helpers.make_temp_dir("agy-set-repo-")
        self.state = helpers.init_repo(self.repo)

    def tearDown(self):
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)

    def test_save_load_ignores_unknown_and_no_exec(self):
        path = settings.settings_path(self.home)
        os.makedirs(self.home, exist_ok=True)
        marker = os.path.join(self.home, "pwned")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"# 注释\nAGY_MODEL=$(touch {marker})\nUNKNOWN_KEY=foo\nAGY_IDLE=12.5\nno-equals-line\n")
        vals = settings.load_file(self.home)
        self.assertEqual(vals, {"AGY_MODEL": f"$(touch {marker})", "AGY_IDLE": "12.5"})
        self.assertFalse(os.path.exists(marker))

    def test_atomic_save_and_unset(self):
        probes = {"agy_model": lambda: (["fake-model-a"], "")}
        r = settings.set_value("agy-model", "fake-model-a", home=self.home, probes=probes)
        self.assertTrue(r["ok"])
        self.assertIsNone(r["before"])
        self.assertEqual(r["after"], "fake-model-a")
        self.assertEqual(settings.load_file(self.home), {"AGY_MODEL": "fake-model-a"})
        # 再改一次，检查 before
        r2 = settings.set_value("AGY_MODEL", "fake-model-a", home=self.home, probes=probes)
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["before"], "fake-model-a")
        # 移除后文件清空删除
        u = settings.unset_value("agy-model", home=self.home)
        self.assertTrue(u["ok"])
        self.assertTrue(u["removed"])
        self.assertEqual(u["before"], "fake-model-a")
        self.assertFalse(os.path.exists(settings.settings_path(self.home)))
        # 再次移除保持幂等
        u2 = settings.unset_value("agy-model", home=self.home)
        self.assertTrue(u2["ok"])
        self.assertFalse(u2["removed"])

    def test_validate_rules_and_fallback_warning(self):
        probes = {
            "agy_model": lambda: (["m1", "m2"], ""),
            "agy_effort": lambda: (["low", "high", "xhigh"], ""),
            "codex_effort": lambda: (["low", "ultra"], ""),
        }
        self.assertTrue(settings.validate("agy-model", "m1", probes=probes)["ok"])
        bad_m = settings.validate("agy-model", "nope", probes=probes)
        self.assertFalse(bad_m["ok"])
        self.assertEqual(bad_m["options"], ["m1", "m2"])

        bad_e = settings.validate("agy-effort", "bad", probes=probes)
        self.assertFalse(bad_e["ok"])
        self.assertEqual(bad_e["options"], ["low", "high", "xhigh"])

        self.assertTrue(settings.validate("codex-model", "any/custom-model")["ok"])
        self.assertFalse(settings.validate("codex-model", "   ")["ok"])
        self.assertFalse(settings.validate("codex-model", "a\nb")["ok"])

        bad_ce = settings.validate("codex-effort", "bad", probes=probes)
        self.assertFalse(bad_ce["ok"])
        self.assertEqual(bad_ce["options"], ["low", "ultra"])

        for ok_w in ("auto", "AUTO", "1", "3", "8", "32"):
            self.assertTrue(settings.validate("workers", ok_w)["ok"])
        self.assertEqual(settings.validate("workers", "AUTO")["value"], "auto")
        for bad_w in ("0", "33", "1.5", "-1", "abc"):
            self.assertFalse(settings.validate("workers", bad_w)["ok"])
        self.assertEqual(settings.SPEC_BY_KEY["AGY_MAX_WORKERS"]["default"], "auto")

        for raw_m, exp_m in (("gentle", "gentle"), ("balanced", "balanced"), ("extreme", "extreme"),
                             ("EXTREME", "extreme")):
            res = settings.validate("mode", raw_m)
            self.assertTrue(res["ok"], raw_m)
            self.assertEqual(res["value"], exp_m)
        for bad_m in ("fast", "温和", "均衡", "极限", "疯狂", "123"):
            res = settings.validate("mode", bad_m)
            self.assertFalse(res["ok"], bad_m)
            self.assertIn("gentle|balanced|extreme", res["error"])
            self.assertEqual(res["options"], ["gentle", "balanced", "extreme"])

        for ok_h in ("auto", "AUTO", "1", "8", "16", "32"):
            self.assertTrue(settings.validate("heavy", ok_h)["ok"])
        self.assertEqual(settings.validate("heavy", "AUTO")["value"], "auto")
        for bad_h in ("0", "33", "1.5", "-1", "abc"):
            self.assertFalse(settings.validate("heavy", bad_h)["ok"])

        for key, oks, bads in (
            ("solo-wait", ("auto", "AUTO", "0", "60", "600"), ("-1", "601", "1.5", "abc")),
            ("mem-floor", ("auto", "10", "40", "90"), ("9", "91", "0", "abc")),
            ("cpu-floor", ("auto", "0", "10", "90"), ("-1", "91", "1.5", "abc")),
        ):
            for v in oks:
                self.assertTrue(settings.validate(key, v)["ok"], (key, v))
            for v in bads:
                self.assertFalse(settings.validate(key, v)["ok"], (key, v))
            self.assertTrue(settings.resolve_spec(key).get("machine"))

        self.assertEqual(settings.SPEC_BY_KEY["AGY_PLANNER"]["default"], "agy")
        self.assertEqual(settings.SPEC_BY_KEY["AGY_CLAUDE_MODEL"]["default"], "auto")
        self.assertEqual(settings.SPEC_BY_KEY["AGY_CLAUDE_EFFORT"]["default"], "auto")
        self.assertEqual(settings.validate("planner", "CLAUDE")["value"], "claude")
        self.assertEqual(settings.validate("planner", "codex")["value"], "codex")
        self.assertEqual(settings.validate("planner", "agy")["value"], "agy")
        self.assertEqual(settings.validate("planner", "boss")["value"], "boss")
        self.assertFalse(settings.validate("planner", "gemini")["ok"])
        self.assertTrue(settings.validate("claude-model", "claude-fable-5-2")["ok"])
        self.assertFalse(settings.validate("claude-model", "  ")["ok"])
        for ok_ce in ("low", "medium", "high", "xhigh", "max"):
            self.assertTrue(settings.validate("claude-effort", ok_ce)["ok"])
        self.assertFalse(settings.validate("claude-effort", "ultra")["ok"])

        # 新增角色与流程项校验
        self.assertEqual(settings.SPEC_BY_KEY["AGY_BOSS"]["default"], "auto")
        self.assertEqual(settings.SPEC_BY_KEY["AGY_REVIEWER"]["default"], "agy")
        self.assertEqual(settings.SPEC_BY_KEY["AGY_WORKER"]["default"], "agy")
        self.assertEqual(settings.SPEC_BY_KEY["AGY_FIX_ROUNDS"]["default"], "1")
        self.assertEqual(settings.SPEC_BY_KEY["AGY_BOSS_CONTEXT"]["default"], "150000")
        for ok_b in ("auto", "claude", "codex", "agy"):
            self.assertTrue(settings.validate("boss", ok_b)["ok"])
        self.assertFalse(settings.validate("boss", "other")["ok"])
        for ok_rv in ("boss", "agy", "codex", "claude"):
            self.assertTrue(settings.validate("reviewer", ok_rv)["ok"])
        self.assertTrue(settings.validate("worker", "agy")["ok"])
        self.assertFalse(settings.validate("worker", "claude")["ok"])
        for ok_fr in ("0", "1", "2", "3"):
            self.assertTrue(settings.validate("fix-rounds", ok_fr)["ok"])
        for bad_fr in ("-1", "4", "1.5", "abc"):
            self.assertFalse(settings.validate("fix-rounds", bad_fr)["ok"])
        for ok_bc in ("0", "150000", "200000"):
            self.assertTrue(settings.validate("boss-context", ok_bc)["ok"])
        for bad_bc in ("-1", "1.5", "abc"):
            self.assertFalse(settings.validate("boss-context", bad_bc)["ok"])
        # boss=auto 时不允许单独设 boss-model / boss-effort
        self.assertTrue(settings.validate("boss-model", "auto", home=self.home)["ok"])
        self.assertFalse(settings.validate("boss-model", "custom-m", home=self.home)["ok"])
        self.assertFalse(settings.validate("boss-effort", "high", home=self.home)["ok"])

        for ok_i in ("0.01", "1", "30", "45.5"):
            self.assertTrue(settings.validate("idle", ok_i)["ok"])
        for bad_i in ("0", "-2", "nan", "inf", "abc"):
            self.assertFalse(settings.validate("idle", bad_i)["ok"])

        self.assertFalse(settings.validate("unknown-key", "x")["ok"])

        # 探测失败时接受任意非空值并提示没法核对
        fail_probes = {
            "agy_model": lambda: (None, "离线"),
            "agy_effort": lambda: (None, "找不到 agy"),
            "codex_effort": lambda: (None, "找不到 codex"),
        }
        for key in ("agy-model", "agy-effort", "codex-effort"):
            res = settings.validate(key, "custom-val", probes=fail_probes)
            self.assertTrue(res["ok"])
            self.assertIn("Could not verify", res["warning"])

    def test_four_level_priority(self):
        # 默认：worker-model 原始值为 auto，智能协同下显示普通那一档 gemini-4-neon-high；planner/reviewer 为 gemini-4-carbon-high
        r0 = settings.resolve_all(env={}, home=self.home, cwd=self.repo, require_repo=True)
        self.assertTrue(r0["ok"])
        by_key = {x["key"]: x for x in r0["items"]}
        self.assertEqual((by_key["AGY_WORKER_MODEL"]["value"], by_key["AGY_WORKER_MODEL"]["source"]), ("auto", "default"))
        self.assertEqual(by_key["AGY_WORKER_MODEL"]["effective"], "gemini-4-neon-high")
        self.assertEqual(by_key["AGY_WORKER_EFFORT"]["effective"], "high")
        self.assertEqual(by_key["AGY_PLANNER_MODEL"]["effective"], "gemini-4-carbon-high")
        self.assertEqual(by_key["AGY_PLANNER_EFFORT"]["effective"], "high")
        self.assertEqual(by_key["AGY_REVIEWER_MODEL"]["effective"], "gemini-4-carbon-high")
        self.assertEqual(by_key["AGY_REVIEWER_EFFORT"]["effective"], "high")
        # 旧别名 agy-model 等于 worker-model
        self.assertEqual(settings.get_value("agy-model", env={}, home=self.home), "auto")
        # gate-3 三项（整机项：env > global > default，不认项目 config.zsh）
        self.assertIn("solo-wait", {x["alias"] for x in r0["items"]})
        self.assertIn("mem-floor", {x["alias"] for x in r0["items"]})
        self.assertIn("cpu-floor", {x["alias"] for x in r0["items"]})
        self.assertEqual(len(r0["items"]), 31)
        import gate
        g_home = helpers.make_temp_dir("agy-gate-prio-")
        self.addCleanup(helpers.rmtree_safe, g_home)
        g_repo = helpers.make_temp_dir("agy-gate-repo-")
        self.addCleanup(helpers.rmtree_safe, g_repo)
        g_state = helpers.init_repo(g_repo)
        with open(os.path.join(g_state, "config.zsh"), "w", encoding="utf-8") as f:
            f.write('AGY_SOLO_WAIT=120\nAGY_MEM_FLOOR=70\nAGY_CPU_FLOOR=50\n')
        # 1. 默认（项目 config.zsh 不覆盖整机三项）
        self.assertEqual(gate.current_solo_wait(home=g_home, env={}), 60.0)
        self.assertIsNone(gate.current_mem_floor(home=g_home, env={}))
        self.assertIsNone(gate.current_cpu_floor(home=g_home, env={}))
        gr0 = {x["key"]: x for x in settings.resolve_all(env={}, home=g_home, cwd=g_repo)["items"]}
        self.assertEqual((gr0["AGY_SOLO_WAIT"]["value"], gr0["AGY_SOLO_WAIT"]["source"]), ("auto", "default"))
        self.assertEqual((gr0["AGY_MEM_FLOOR"]["value"], gr0["AGY_MEM_FLOOR"]["source"]), ("auto", "default"))
        self.assertEqual((gr0["AGY_CPU_FLOOR"]["value"], gr0["AGY_CPU_FLOOR"]["source"]), ("auto", "default"))
        # 2. 全机设置覆盖默认，且不被项目 config.zsh 盖住
        settings.save_file({"AGY_SOLO_WAIT": "30", "AGY_MEM_FLOOR": "45", "AGY_CPU_FLOOR": "20"}, home=g_home)
        self.assertEqual(gate.current_solo_wait(home=g_home, env={}), 30.0)
        self.assertAlmostEqual(gate.current_mem_floor(home=g_home, env={}), 0.45)
        self.assertAlmostEqual(gate.current_cpu_floor(home=g_home, env={}), 0.20)
        gr1 = {x["key"]: x for x in settings.resolve_all(env={}, home=g_home, cwd=g_repo)["items"]}
        self.assertEqual((gr1["AGY_SOLO_WAIT"]["value"], gr1["AGY_SOLO_WAIT"]["source"]), ("30", "global"))
        self.assertEqual((gr1["AGY_MEM_FLOOR"]["value"], gr1["AGY_MEM_FLOOR"]["source"]), ("45", "global"))
        self.assertEqual((gr1["AGY_CPU_FLOOR"]["value"], gr1["AGY_CPU_FLOOR"]["source"]), ("20", "global"))
        # 3. 环境变量覆盖全机
        g_env = {"AGY_SOLO_WAIT": "15", "AGY_MEM_FLOOR": "55", "AGY_CPU_FLOOR": "25"}
        self.assertEqual(gate.current_solo_wait(home=g_home, env=g_env), 15.0)
        self.assertAlmostEqual(gate.current_mem_floor(home=g_home, env=g_env), 0.55)
        self.assertAlmostEqual(gate.current_cpu_floor(home=g_home, env=g_env), 0.25)
        gr2 = {x["key"]: x for x in settings.resolve_all(env=g_env, home=g_home, cwd=g_repo)["items"]}
        self.assertEqual((gr2["AGY_SOLO_WAIT"]["value"], gr2["AGY_SOLO_WAIT"]["source"]), ("15", "env"))
        self.assertEqual((gr2["AGY_MEM_FLOOR"]["value"], gr2["AGY_MEM_FLOOR"]["source"]), ("55", "env"))
        self.assertEqual((gr2["AGY_CPU_FLOOR"]["value"], gr2["AGY_CPU_FLOOR"]["source"]), ("25", "env"))

        # 全机覆盖默认（兼容老键 AGY_MODEL / AGY_EFFORT）
        settings.save_file({"AGY_MODEL": "global-m", "AGY_EFFORT": "low", "AGY_IDLE": "10"}, home=self.home)
        r1 = settings.resolve_all(env={}, home=self.home, cwd=self.repo, require_repo=True)
        by_key = {x["key"]: x for x in r1["items"]}
        self.assertEqual((by_key["AGY_WORKER_MODEL"]["value"], by_key["AGY_WORKER_MODEL"]["source"]), ("global-m", "global"))
        self.assertEqual((by_key["AGY_WORKER_EFFORT"]["value"], by_key["AGY_WORKER_EFFORT"]["source"]), ("low", "global"))

        # 环境变量覆盖全机
        r2 = settings.resolve_all(env={"AGY_MODEL": "env-m"}, home=self.home, cwd=self.repo, require_repo=True)
        by_key = {x["key"]: x for x in r2["items"]}
        self.assertEqual((by_key["AGY_WORKER_MODEL"]["value"], by_key["AGY_WORKER_MODEL"]["source"]), ("env-m", "env"))
        self.assertEqual((by_key["AGY_WORKER_EFFORT"]["value"], by_key["AGY_WORKER_EFFORT"]["source"]), ("low", "global"))

        # 项目 config.zsh 覆盖环境变量和全机；但 mode、heavy 是整机设置，不认项目 config.zsh
        with open(os.path.join(self.state, "config.zsh"), "w", encoding="utf-8") as f:
            f.write('AGY_MODEL="proj-m"\nAGY_MAX_WORKERS=2\nAGY_MODE="extreme"\nAGY_HEAVY_MAX=16\n')
        settings.save_file({"AGY_MODEL": "global-m", "AGY_EFFORT": "low", "AGY_IDLE": "10", "AGY_MODE": "gentle", "AGY_HEAVY_MAX": "2"}, home=self.home)
        r3 = settings.resolve_all(env={"AGY_MODEL": "env-m", "AGY_MAX_WORKERS": "5"}, home=self.home, cwd=self.repo, require_repo=True)
        by_key = {x["key"]: x for x in r3["items"]}
        self.assertEqual((by_key["AGY_WORKER_MODEL"]["value"], by_key["AGY_WORKER_MODEL"]["source"]), ("proj-m", "project"))
        self.assertEqual((by_key["AGY_MAX_WORKERS"]["value"], by_key["AGY_MAX_WORKERS"]["source"]), ("2", "project"))
        self.assertEqual((by_key["AGY_WORKER_EFFORT"]["value"], by_key["AGY_WORKER_EFFORT"]["source"]), ("low", "global"))
        self.assertEqual((by_key["AGY_MODE"]["value"], by_key["AGY_MODE"]["source"]), ("gentle", "global"))
        self.assertEqual((by_key["AGY_HEAVY_MAX"]["value"], by_key["AGY_HEAVY_MAX"]["source"]), ("2", "global"))
        # 环境变量覆盖整机全机值
        r4 = settings.resolve_all(env={"AGY_MODE": "balanced", "AGY_HEAVY_MAX": "4"}, home=self.home, cwd=self.repo, require_repo=True)
        by_key4 = {x["key"]: x for x in r4["items"]}
        self.assertEqual((by_key4["AGY_MODE"]["value"], by_key4["AGY_MODE"]["source"]), ("balanced", "env"))
        self.assertEqual((by_key4["AGY_HEAVY_MAX"]["value"], by_key4["AGY_HEAVY_MAX"]["source"]), ("4", "env"))
        # mode 只接受英文值，中文别名被拒绝
        rm_bad = settings.set_value("mode", "均衡", home=self.home)
        self.assertFalse(rm_bad["ok"])
        self.assertIn("gentle|balanced|extreme", rm_bad["error"])
        rm = settings.set_value("mode", "extreme", home=self.home)
        self.assertTrue(rm["ok"])
        self.assertEqual(rm["after"], "extreme")
        self.assertEqual(settings.load_file(self.home)["AGY_MODE"], "extreme")

        # 环境变量里有 Claude Code 自带的 CLAUDE_EFFORT=max 时，不影响全机 claude-effort 设置
        settings.set_value("planner", "claude", home=self.home)
        settings.set_value("claude-effort", "xhigh", home=self.home)
        r5 = settings.resolve_all(env={"CLAUDE_EFFORT": "max"}, home=self.home, cwd=self.repo, require_repo=True)
        by_key5 = {x["key"]: x for x in r5["items"]}
        self.assertEqual((by_key5["AGY_PLANNER_EFFORT"]["value"], by_key5["AGY_PLANNER_EFFORT"]["source"]), ("xhigh", "global"))
        self.assertEqual(settings.get_value("claude-effort", env={"CLAUDE_EFFORT": "max"}, home=self.home), "xhigh")

    def test_legacy_compat_and_switch_tool_resets_auto(self):
        # 模拟用户当前全机配置：planner=claude、claude-opus-5-6、xhigh，换代后原样保留
        settings.save_file({
            "AGY_PLANNER": "claude",
            "AGY_CLAUDE_MODEL": "claude-opus-5-6",
            "AGY_CLAUDE_EFFORT": "xhigh",
            "AGY_MODEL": "fake-model-a",
            "AGY_EFFORT": "high",
        }, home=self.home)
        res = settings.resolve_all(env={}, home=self.home, cwd=self.repo)
        roles = res["roles"]
        self.assertEqual(roles["planner"]["tool"], "claude")
        self.assertEqual(roles["planner"]["model_raw"], "claude-opus-5-6")
        self.assertEqual(roles["planner"]["model"], "claude-opus-5-6")
        self.assertEqual(roles["planner"]["effort_raw"], "xhigh")
        self.assertEqual(roles["planner"]["effort"], "xhigh")
        self.assertEqual(roles["worker"]["model_raw"], "fake-model-a")
        self.assertEqual(roles["worker"]["effort_raw"], "high")
        self.assertEqual(settings.get_value("claude-model", env={}, home=self.home), "claude-opus-5-6")
        self.assertEqual(settings.get_value("codex-model", env={}, home=self.home), "auto")
        # 环境变量覆盖旧键也能被识别，且新键在同层优先于旧键
        self.assertEqual(
            settings.resolve_role("worker", env={"AGY_MODEL": "env-old"}, home=self.home)["model_raw"],
            "env-old",
        )
        self.assertEqual(
            settings.resolve_role("worker", env={"AGY_MODEL": "env-old", "AGY_WORKER_MODEL": "env-new"}, home=self.home)["model_raw"],
            "env-new",
        )
        # 切换 planner 工具后，模型和强度自动回到 auto（含清理旧 AGY_CLAUDE_*）
        sw = settings.set_value("planner", "agy", home=self.home)
        self.assertTrue(sw["ok"])
        self.assertIn("AGY_CLAUDE_MODEL", sw["reset_keys"])
        roles2 = settings.resolve_all(env={}, home=self.home, cwd=self.repo)["roles"]
        self.assertEqual(roles2["planner"]["tool"], "agy")
        self.assertEqual(roles2["planner"]["model_raw"], "auto")
        self.assertEqual(roles2["planner"]["model"], "gemini-4-carbon-high")
        self.assertEqual(roles2["planner"]["effort_raw"], "auto")
        self.assertEqual(roles2["planner"]["effort"], "high")
        # 再切回 claude 仍是 auto（claude 默认不传模型参数，强度 auto 为 xhigh）
        sw2 = settings.set_value("planner", "claude", home=self.home)
        self.assertTrue(sw2["ok"])
        roles3 = settings.resolve_all(env={}, home=self.home, cwd=self.repo)["roles"]
        self.assertEqual(roles3["planner"]["model_raw"], "auto")
        self.assertEqual(roles3["planner"]["model"], "")
        self.assertEqual(roles3["planner"]["effort_raw"], "auto")
        self.assertEqual(roles3["planner"]["effort"], "xhigh")
        # codex 模型/强度 auto 均不传参数
        settings.set_value("planner", "codex", home=self.home)
        rcx = settings.resolve_role("planner", env={}, home=self.home)
        self.assertEqual(rcx["model"], "")
        self.assertEqual(rcx["effort"], "")

    def test_require_repo_outside_git(self):
        outside = helpers.make_temp_dir("agy-outside-")
        try:
            r = settings.resolve_all(env={}, home=self.home, cwd=outside, require_repo=True)
            self.assertFalse(r["ok"])
            self.assertIn("git repository", r["error"])
        finally:
            helpers.rmtree_safe(outside)


class SettingsIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-int-home-")
        self.repo = helpers.make_temp_dir("agy-int-repo-")
        self.bin_dir = helpers.make_temp_dir("agy-int-bin-")
        self.state = helpers.init_repo(self.repo)
        self.agy_rec = os.path.join(self.home, "agy-calls.jsonl")
        self.codex_rec = os.path.join(self.home, "codex-calls.jsonl")
        helpers.make_fake_agy(self.bin_dir, self.agy_rec)
        helpers.make_fake_codex(self.bin_dir, self.codex_rec)
        self.sleepers = []

    def tearDown(self):
        for p in self.sleepers:
            helpers.kill_proc(p)
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)
        helpers.rmtree_safe(self.bin_dir)

    def _run_agy(self, batch, extra_env=None):
        with open(os.path.join(self.state, f"{batch}.md"), "w", encoding="utf-8") as f:
            f.write("做个测试\n" + helpers.CASES)
        merged = {"AGY_POLL": "0.1"}
        if extra_env:
            merged.update(extra_env)
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=merged)
        return subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), batch, "--no-review"],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
        )

    def _last_call(self, path):
        with open(path, encoding="utf-8") as f:
            lines = [x for x in f.read().splitlines() if x.strip()]
        return json.loads(lines[-1])

    def test_global_settings_used_for_agy_model(self):
        settings.save_file({"AGY_MODEL": "fake-model-a", "AGY_EFFORT": "medium"}, home=self.home)
        r = self._run_agy("b-global")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        call = self._last_call(self.agy_rec)
        self.assertEqual(flag_value(call["argv"], "--model"), "fake-model-a")
        self.assertEqual(flag_value(call["argv"], "--effort"), "medium")

    def test_project_config_overrides_global_and_env(self):
        settings.save_file({"AGY_MODEL": "fake-model-a"}, home=self.home)
        with open(os.path.join(self.state, "config.zsh"), "w", encoding="utf-8") as f:
            f.write("AGY_MODEL=fake-model-b\n")
        r = self._run_agy("b-proj", extra_env={"AGY_MODEL": "env-model"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(flag_value(self._last_call(self.agy_rec)["argv"], "--model"), "fake-model-b")

    def test_env_overrides_global(self):
        settings.save_file({"AGY_MODEL": "fake-model-a"}, home=self.home)
        r = self._run_agy("b-env", extra_env={"AGY_MODEL": "env-model"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(flag_value(self._last_call(self.agy_rec)["argv"], "--model"), "env-model")

    def test_codex_uses_global_settings(self):
        settings.save_file({"AGY_PLANNER": "codex", "CODEX_MODEL": "custom/codex-m", "CODEX_EFFORT": "high"}, home=self.home)
        with open(os.path.join(self.state, "p1.md"), "w", encoding="utf-8") as f:
            f.write("出个方案\n")
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"AGY_POLL": "0.1"})
        r = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "codex-plan.sh"), "p1"],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        argv = self._last_call(self.codex_rec)["argv"]
        self.assertEqual(flag_value(argv, "-m"), "custom/codex-m")
        self.assertIn('model_reasoning_effort="high"', argv)

    def test_workers_global_limit_rejects_second_fork(self):
        settings.save_file({"AGY_MAX_WORKERS": "1"}, home=self.home)
        sleeper = helpers.spawn_sleeper()
        self.sleepers.append(sleeper)
        helpers.write_rec(self.home, "a1", {"kind": "agy", "role": "lead", "batch": "lead1", "pid": str(sleeper.pid), "start": str(int(time.time())), "run": str(int(time.time())), "state": self.state, "root": self.repo})
        helpers.write_rec(self.home, "a2", {"kind": "agy", "role": "worker", "parent": "a1", "name": "w1", "batch": "lead1-w1", "pid": str(sleeper.pid), "start": str(int(time.time())), "run": str(int(time.time())), "state": self.state, "root": self.repo})
        with open(os.path.join(self.state, "lead1-w2.md"), "w", encoding="utf-8") as f:
            f.write("第二块\n")
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={
            "AGY_CODE": "a1",
            "AGY_ROLE": "lead",
            "AGY_STATE_DIR": self.state,
            "AGY_BATCH": "lead1",
            "AGY_ROOT": self.repo,
        })
        r = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-fork.sh"), "start", "w2"],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
        self.assertIn("同时最多 1 个分身", r.stdout)

    def test_workers_auto_by_mode_and_fake_hardware(self):
        cases = [
            # (mem_gb, ncpu, mode, expected)
            (8, 8, "gentle", 2),
            (8, 8, "balanced", 4),
            (8, 8, "extreme", 16),
            (16, 10, "gentle", 2),
            (16, 10, "balanced", 4),
            (16, 10, "extreme", 16),
            (64, 16, "gentle", 2),
            (64, 16, "balanced", 4),
            (64, 16, "extreme", 16),
        ]
        fake = os.path.join(self.home, "hw.json")
        names = [f"w{i}" for i in range(1, 18)]
        for n in names:
            with open(os.path.join(self.state, f"lead1-{n}.md"), "w", encoding="utf-8") as f:
                f.write("分身\n")
        for mem_gb, ncpu, mode, expected in cases:
            with self.subTest(mem_gb=mem_gb, ncpu=ncpu, mode=mode):
                with open(fake, "w", encoding="utf-8") as f:
                    json.dump({"level": 1, "r": 0.9, "load": 0.1, "out_mb": 0.0, "mem_gb": mem_gb, "ncpu": ncpu}, f)
                env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={
                    "AGY_CODE": "a1",
                    "AGY_ROLE": "lead",
                    "AGY_STATE_DIR": self.state,
                    "AGY_BATCH": "lead1",
                    "AGY_ROOT": self.repo,
                    "AGY_MODE": mode,
                    "AGY_MAX_WORKERS": "auto",
                    "AGY_GATE_FAKE": fake,
                })
                # 一次申请 expected + 1 个，必然触发上限拒绝并报出精确上限
                r = subprocess.run(
                    ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-fork.sh"), "start", *names[: expected + 1]],
                    cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
                )
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertIn(f"同时最多 {expected} 个分身", r.stdout)

        # gate.py 读假信号失败时，auto 退回 3；数字则退回该数字
        with open(fake, "w", encoding="utf-8") as f:
            f.write("{bad")
        for val, exp_max in (("auto", 3), ("2", 2)):
            env_fb = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={
                "AGY_CODE": "a1",
                "AGY_ROLE": "lead",
                "AGY_STATE_DIR": self.state,
                "AGY_BATCH": "lead1",
                "AGY_ROOT": self.repo,
                "AGY_MAX_WORKERS": val,
                "AGY_GATE_FAKE": fake,
            })
            rfb = subprocess.run(
                ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-fork.sh"), "start", *names[: exp_max + 1]],
                cwd=self.repo, env=env_fb, capture_output=True, text=True, timeout=120,
            )
            self.assertEqual(rfb.returncode, 2, rfb.stdout + rfb.stderr)
            self.assertIn(f"同时最多 {exp_max} 个分身", rfb.stdout)

        # P=4 时分身上限为 0
        with open(fake, "w", encoding="utf-8") as f:
            json.dump({"level": 4, "r": 0.2, "load": 2.0, "out_mb": 10.0, "mem_gb": 64, "ncpu": 16}, f)
        env_p4 = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={
            "AGY_CODE": "a1",
            "AGY_ROLE": "lead",
            "AGY_STATE_DIR": self.state,
            "AGY_BATCH": "lead1",
            "AGY_ROOT": self.repo,
            "AGY_MODE": "extreme",
            "AGY_MAX_WORKERS": "auto",
            "AGY_GATE_FAKE": fake,
        })
        rp4 = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-fork.sh"), "start", "w1"],
            cwd=self.repo, env=env_p4, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rp4.returncode, 2, rp4.stdout + rp4.stderr)
        self.assertIn("同时最多 0 个分身", rp4.stdout)
        self.assertIn("memory pressure critical", rp4.stdout)

    def test_idle_global_triggers_watch_confirm_75(self):
        # 设成 0.01 分钟（0.6 秒），轮询 0.2 秒
        settings.save_file({"AGY_IDLE": "0.01"}, home=self.home)
        sleeper = helpers.spawn_sleeper()
        self.sleepers.append(sleeper)
        now = int(time.time())
        rec = helpers.write_rec(self.home, "a9", {
            "kind": "agy", "role": "lead", "batch": "idle1", "pid": str(sleeper.pid),
            "start": str(now - 5), "run": str(now - 5), "state": self.state, "root": self.repo,
        })
        os.utime(rec, (now - 10, now - 10))
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"AGY_POLL": "0.2"})
        r = subprocess.run(
            ["python3", "-I", os.path.join(helpers.SCRIPTS_DIR, "watch.py"), "a9"],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 75, r.stdout + r.stderr)
        self.assertIn("Confirmation needed: a9", r.stdout)

    def test_idle_global_via_agy_run_handoff(self):
        # 通过 agy-run.sh 走 hand_off -> watch.py，确认全机 AGY_IDLE 生效并在 75 退出
        settings.save_file({"AGY_IDLE": "0.01"}, home=self.home)
        with open(os.path.join(self.state, "b-idle.md"), "w", encoding="utf-8") as f:
            f.write("慢任务\n" + helpers.CASES)
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={
            "FAKE_AGY_SLEEP": "300",
            "AGY_POLL": "0.2",
        })
        r = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "b-idle"],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
        )
        # 清理脱离出去的假 agy 进程
        rec_path = os.path.join(self.home, "runs", "a1.rec")
        if os.path.exists(rec_path):
            with open(rec_path, encoding="utf-8") as f:
                for line in f:
                    if line.startswith("pid="):
                        helpers.kill_pid(line.split("=", 1)[1].strip())
        self.assertEqual(r.returncode, 75, r.stdout + r.stderr)
        self.assertIn("Confirmation needed: a1", r.stdout)

    def test_review_fast_model_resolution(self):
        # agy 默认：干活模型同系列 + high
        rf = settings.resolve_review_fast(env={}, home=self.home)
        self.assertEqual((rf["tool"], rf["model"], rf["effort"]), ("agy", "gemini-helium-high", "high"))
        # 干活模型换成别的系列（如 gemini-4-carbon-xhigh）跟着变
        rf2 = settings.resolve_review_fast(env={"AGY_WORKER_MODEL": "gemini-4-carbon-xhigh"}, home=self.home)
        self.assertEqual((rf2["model"], rf2["effort"]), ("gemini-4-carbon-high", "high"))
        # 显式指定 review-fast-model 优先
        rf3 = settings.resolve_review_fast(env={"AGY_REVIEW_FAST_MODEL": "gemini-4-hydrogen-medium"}, home=self.home)
        self.assertEqual((rf3["model"], rf3["effort"]), ("gemini-4-hydrogen-medium", "medium"))
        # 非 agy 工具：沿用审核的模型和强度，不自己降档
        rf_cl = settings.resolve_review_fast(env={"AGY_REVIEWER": "claude", "AGY_REVIEWER_MODEL": "sonnet"}, home=self.home)
        self.assertEqual((rf_cl["tool"], rf_cl["model"], rf_cl["effort"]), ("claude", "sonnet", "xhigh"))
        rf_cx = settings.resolve_review_fast(env={"AGY_REVIEWER": "codex", "AGY_REVIEWER_MODEL": "o3", "AGY_REVIEWER_EFFORT": "high"}, home=self.home)
        self.assertEqual((rf_cx["tool"], rf_cx["model"], rf_cx["effort"]), ("codex", "o3", "high"))

    def test_worker_context_default_and_validation(self):
        self.assertEqual(settings.get_value("worker-context", env={}, home=self.home), "200000")
        for good in ("0", "60000", "400000", "500000"):
            res = settings.validate("worker-context", good, home=self.home)
            self.assertTrue(res["ok"], f"{good}: {res}")
        for bad in ("-1", "500001", "600K", "abc"):
            res = settings.validate("worker-context", bad, home=self.home)
            self.assertFalse(res["ok"], f"{bad}: {res}")

    def test_worker_budget_default_and_validation(self):
        self.assertEqual(settings.get_value("worker-budget", env={}, home=self.home), "3000000")
        for good in ("0", "800000", "9000000"):
            self.assertTrue(settings.validate("worker-budget", good, home=self.home)["ok"], good)
        for bad in ("-1", "3M", ""):
            self.assertFalse(settings.validate("worker-budget", bad, home=self.home)["ok"], bad)

    def test_self_check_is_on_unless_switched_off(self):
        self.assertEqual(settings.get_value("self-check", env={}, home=self.home), "on")
        self.assertEqual(settings.get_value("self-check", env={"AGY_SELF_CHECK": "off"}, home=self.home), "off")
        for value, ok in (("on", True), ("off", True), ("yes", False), ("", False)):
            self.assertEqual(settings.validate("self-check", value, home=self.home)["ok"], ok, value)


if __name__ == "__main__":
    unittest.main()
