"""gate.py 单元测试与进程级场景测试（全程用 AGY_GATE_FAKE，不压机器）。"""
import json
import os
import signal
import subprocess
import sys
import threading
import time
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import gate  # noqa: E402
import settings  # noqa: E402
import status  # noqa: E402

GATE_PY = os.path.join(helpers.SCRIPTS_DIR, "gate.py")

SAMPLE_VM_STAT = """Mach Virtual Memory Statistics: (page size of 16384 bytes)
Pages free:                                     4747.
Pages active:                                 218653.
Pages inactive:                               217350.
Pages speculative:                               286.
Pages throttled:                                   0.
Pages wired down:                             218216.
Pages occupied by compressor:                 337812.
Pageouts:                                    1331437.
Swapouts:                                    4103554.
"""


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


class GatePureTest(unittest.TestCase):
    def test_only_network_errors_are_retried(self):
        d = helpers.make_temp_dir("agy-gate-net-")
        self.addCleanup(helpers.rmtree_safe, d)
        log = os.path.join(d, "b.log")
        start = "start 2026-12-24 09:35:53 code=a1 model=m effort=high worker_context=0 timeout=0s resume=无\n"
        auto = "warning: --mode auto is not available for this account; continuing in the default mode.\n"
        wrong = 'error: invalid model selection (--model "m-high" --effort "high"): --effort is not supported for model "m-high"\n'
        for tail, is_net in (
            ("unknown model: m\n", False),  # 启动行里的 timeout=0s 不算断网
            ("dial tcp: i/o timeout\n", True),
            ("connection reset by peer\n--- net retry 1 ---\nunknown model: m\n", False),
            ("connection reset by peer\n--- self check ---\ncannot open the session\n", False),
            (auto + wrong, True),  # 开跑时断网，模型列表没取到
            (wrong, False),  # 真填错了模型
            (auto + "root agent idle\n", False),
        ):
            with open(log, "w", encoding="utf-8") as f:
                f.write(start + tail)
            self.assertEqual(gate.net_note(log)["is_net"], is_net, tail)

    def test_caps_table(self):
        cases = [
            # (ncpu, mem_gb, mode, heavy, forks)
            (8, 8, "gentle", 1, 2),
            (8, 8, "balanced", 2, 4),
            (8, 8, "extreme", 5, 16),
            (10, 16, "gentle", 2, 2),
            (10, 16, "balanced", 5, 4),
            (10, 16, "extreme", 10, 16),
            (16, 64, "gentle", 4, 2),
            (16, 64, "balanced", 8, 4),
            (16, 64, "extreme", 16, 16),
        ]
        for ncpu, mem_gb, mode, exp_heavy, exp_forks in cases:
            with self.subTest(ncpu=ncpu, mem_gb=mem_gb, mode=mode):
                c = gate.caps(mode, ncpu, mem_gb)
                self.assertEqual(c, {"heavy": exp_heavy, "forks": exp_forks})

    def test_parse_vm_stat(self):
        parsed = gate.parse_vm_stat(SAMPLE_VM_STAT)
        self.assertEqual(parsed["page_size"], 16384)
        uncomp = 4747 + 218653 + 217350 + 286
        denom = uncomp + 337812
        self.assertAlmostEqual(parsed["r"], uncomp / denom, places=6)
        self.assertEqual(parsed["out_pages"], 1331437 + 4103554)

        empty = gate.parse_vm_stat("Mach Virtual Memory Statistics: (page size of 4096 bytes)\n")
        self.assertEqual(empty["page_size"], 4096)
        self.assertIsNone(empty["r"])
        self.assertEqual(empty["out_pages"], 0)

    def test_swap_rate(self):
        rate0, st0 = gate.sample_swap_rate(None, 100.0, 1000, 16384)
        self.assertIsNone(rate0)
        # 2 秒换出 256 页（每页 16KB = 4MB），速率 = 2.0 MB/s
        rate1, st1 = gate.sample_swap_rate(st0, 102.0, 1256, 16384)
        self.assertAlmostEqual(rate1, 2.0, places=6)
        # dt < 0.5 沿用旧值且不推进基准
        rate2, st2 = gate.sample_swap_rate(st1, 102.2, 2000, 16384)
        self.assertAlmostEqual(rate2, 2.0, places=6)
        self.assertEqual(st2, st1)
        # 计数器回绕或间隔过长重置为 None
        rate_wrap, _ = gate.sample_swap_rate(st1, 105.0, 100, 16384)
        self.assertIsNone(rate_wrap)
        rate_stale, _ = gate.sample_swap_rate(st1, 300.0, 1300, 16384)
        self.assertIsNone(rate_stale)

    def test_decide_boundaries_all_modes(self):
        for mode, T in gate.MODES.items():
            ok_sig = {"level": 1, "r": T["r"], "load": T["load"], "cpu_idle": T["cpu_idle"], "mem_gb": 16.0}
            floor_run = T["floor"]
            cap_big = max(5, floor_run + 1)
            # 恰好卡在阈值上全部放行（无预留内存、达到保底数且 cpu_idle 正好等于门槛）
            self.assertEqual(
                gate.decide(T, ok_sig, T["swap"], floor_run, False, False, 0, 0, cap_big),
                (True, ""),
                mode,
            )
            # 逐项越界
            checks = [
                ("r", {"level": 1, "r": T["r"] - 0.001, "load": T["load"], "cpu_idle": T["cpu_idle"], "mem_gb": 16.0}, T["swap"], 0, floor_run, cap_big, "low memory headroom"),
                ("reserved_mem", {"level": 1, "r": T["r"] + 0.05, "load": T["load"], "cpu_idle": T["cpu_idle"], "mem_gb": 16.0}, T["swap"], 1024 ** 3, floor_run, cap_big, "low memory headroom"),
                ("cpu_idle", {"level": 1, "r": T["r"], "load": 0.0, "cpu_idle": T["cpu_idle"] - 0.001, "mem_gb": 16.0}, T["swap"], 0, floor_run, cap_big, "CPU busy"),
                ("load_fallback", {"level": 1, "r": T["r"], "load": T["load"] + 0.001, "mem_gb": 16.0}, T["swap"], 0, floor_run, cap_big, "CPU busy"),
                ("swap_high", ok_sig, T["swap"] + 0.01, 0, floor_run, cap_big, "swapping"),
                ("swap_none", ok_sig, None, 0, floor_run, cap_big, "swapping"),
                ("cap", ok_sig, 0.0, 0, 3, 3, "at cap 3"),
            ]
            if mode == "gentle":
                checks.append(("level2", {"level": 2, "r": 0.9, "load": 0.1, "cpu_idle": 0.9, "mem_gb": 16.0}, 0.0, 0, 1, 3, "memory pressure warning"))
            else:
                wcap = T["warn_cap"]
                w_ok = {"level": 2, "r": T["warn_r"], "load": T["warn_load"], "cpu_idle": T["cpu_idle"], "mem_gb": 16.0}
                self.assertEqual(
                    gate.decide(T, w_ok, T["warn_swap"], wcap - 1, False, False, 0, 0, wcap + 1),
                    (True, ""),
                    f"{mode} warn ok",
                )
                checks.extend([
                    ("level2_cap", w_ok, T["warn_swap"], 0, wcap, wcap + 2, f"memory pressure warning (at cap {wcap})"),
                    ("level2_r", {"level": 2, "r": T["warn_r"] - 0.001, "load": T["warn_load"], "cpu_idle": T["cpu_idle"], "mem_gb": 16.0}, T["warn_swap"], 0, 1, wcap + 2, "low memory headroom"),
                    ("level2_reserved_mem", {"level": 2, "r": T["warn_r"] + 0.05, "load": T["warn_load"], "cpu_idle": T["cpu_idle"], "mem_gb": 16.0}, T["warn_swap"], 1024 ** 3, 1, wcap + 2, "low memory headroom"),
                    ("level2_swap", w_ok, T["warn_swap"] + 0.01, 0, 1, wcap + 2, "swapping"),
                    ("level2_user_cap", w_ok, T["warn_swap"], 0, 1, 1, "at cap 1"),
                ])
                if wcap > floor_run:
                    checks.append(("level2_cpu_idle", {"level": 2, "r": T["warn_r"], "load": 0.0, "cpu_idle": T["cpu_idle"] - 0.001, "mem_gb": 16.0}, T["warn_swap"], 0, floor_run, wcap + 2, "CPU busy"))
                    checks.append(("level2_load_fallback", {"level": 2, "r": T["warn_r"], "load": T["warn_load"] + 0.001, "mem_gb": 16.0}, T["warn_swap"], 0, floor_run, wcap + 2, "CPU busy"))
            for label, sig, rate, res_b, running, cap, want_sub in checks:
                with self.subTest(mode=mode, check=label):
                    allowed, why = gate.decide(T, sig, rate, running, False, False, res_b, 0, cap)
                    self.assertFalse(allowed)
                    self.assertIn(want_sub, why)

    def test_decide_new_rules_cpu_idle_and_solo_timeout(self):
        self.assertEqual(gate.DEFAULT_POLL, 2.0)
        self.assertEqual(gate.FAST_POLL, 0.5)
        self.assertEqual(gate.FAST_POLL_RANK, 5)
        self.assertEqual(gate.DEFAULT_EST_MEM_BYTES, 500 * 1024 * 1024)
        self.assertEqual(gate.MEM_RESERVE_SEC, 20.0)
        self.assertEqual(gate.DEFAULT_SOLO_STARVE_SEC, 60.0)
        self.assertNotIn("cool", gate.MODES["gentle"])
        self.assertNotIn("cool", gate.MODES["balanced"])
        self.assertNotIn("cool", gate.MODES["extreme"])
        self.assertEqual(gate.MODES["extreme"]["warn_cap"], 5)

        for mode, floor, thr in (("gentle", 1, 0.40), ("balanced", 2, 0.25), ("extreme", 3, 0.10)):
            T = gate.MODES[mode]
            with self.subTest(mode=mode):
                if floor > 1:
                    self.assertTrue(gate.decide(T, {"level": 1, "r": 0.9, "load": 9.9, "cpu_idle": 0.0}, 0.0, floor - 1, False, False, 0, 0, 8)[0])
                    self.assertTrue(gate.decide(T, {"level": 1, "r": 0.9, "load": 9.9}, 0.0, floor - 1, False, False, 0, 0, 8)[0])
                self.assertTrue(gate.decide(T, {"level": 1, "r": 0.9, "load": 9.9, "cpu_idle": thr}, 0.0, floor, False, False, 0, 0, 8)[0])
                ok_low, why_low = gate.decide(T, {"level": 1, "r": 0.9, "load": 0.0, "cpu_idle": thr - 0.001}, 0.0, floor, False, False, 0, 0, 8)
                self.assertFalse(ok_low)
                self.assertIn("CPU busy", why_low)
                self.assertTrue(gate.decide(T, {"level": 1, "r": 0.9, "load": T["load"]}, 0.0, floor, False, False, 0, 0, 8)[0])
                self.assertFalse(gate.decide(T, {"level": 1, "r": 0.9, "load": T["load"] + 0.01}, 0.0, floor, False, False, 0, 0, 8)[0])
                self.assertFalse(gate.decide(T, {"level": 1, "r": 0.9, "load": 0.1, "cpu_idle": 0.9}, 0.0, 1, False, True, 0, 59.9, 8)[0])
                self.assertTrue(gate.decide(T, {"level": 1, "r": 0.9, "load": 0.1, "cpu_idle": 0.9}, 0.0, 1, False, True, 0, 60.0, 8)[0])
                self.assertFalse(gate.decide(T, {"level": 1, "r": 0.9, "load": 0.1, "cpu_idle": 0.9}, 0.0, 1, True, False, 0, 0, 8, solo_elapsed=59.9)[0])
                self.assertTrue(gate.decide(T, {"level": 1, "r": 0.9, "load": 0.1, "cpu_idle": 0.9}, 0.0, 1, True, False, 0, 0, 8, solo_elapsed=60.0)[0])
                self.assertFalse(gate.decide(T, {"level": 1, "r": T["r"] - 0.01, "load": 0.0, "cpu_idle": 1.0}, 0.0, 1, False, True, 0, 60.0, 8)[0])
                self.assertFalse(gate.decide(T, {"level": 1, "r": 0.9, "load": 0.0, "cpu_idle": 1.0}, T["swap"] + 0.1, 1, False, True, 0, 60.0, 8)[0])
                self.assertFalse(gate.decide(T, {"level": 4, "r": 0.9, "load": 0.0, "cpu_idle": 1.0}, 0.0, 0, False, False, 0, 999, 8)[0])
                self.assertFalse(gate.decide(T, {"level": 4, "r": 0.9, "load": 0.0, "cpu_idle": 1.0}, 0.0, 1, False, False, 0, 999, 8, light=True)[0])

    def test_sample_cpu_idle_state_machine(self):
        idle0, st0 = gate.sample_cpu_idle(None, 100.0, (100, 50, 200, 0))
        self.assertIsNone(idle0)
        # 不到 1 秒沿用上次且不推进基准
        idle_short, st_short = gate.sample_cpu_idle(st0, 100.8, (110, 60, 220, 0))
        self.assertIsNone(idle_short)
        self.assertEqual(st_short, st0)
        # 2 秒：delta=(20, 10, 70, 0)，total=100，idle=0.70
        idle1, st1 = gate.sample_cpu_idle(st0, 102.0, (120, 60, 270, 0))
        self.assertAlmostEqual(idle1, 0.70, places=6)
        # 不到 1 秒沿用上次已知值 0.70
        idle_hold, st_hold = gate.sample_cpu_idle(st1, 102.5, (200, 60, 270, 0))
        self.assertAlmostEqual(idle_hold, 0.70, places=6)
        self.assertEqual(st_hold, st1)
        # 超过 120 秒作废
        idle_stale, _ = gate.sample_cpu_idle(st1, 223.0, (200, 100, 400, 0))
        self.assertIsNone(idle_stale)
        # 计数回绕重置
        idle_wrap, _ = gate.sample_cpu_idle(st1, 105.0, (10, 60, 270, 0))
        self.assertIsNone(idle_wrap)
        if sys.platform == "darwin":
            ticks = gate.read_cpu_ticks()
            self.assertIsNotNone(ticks)
            self.assertEqual(len(ticks), 4)

    def test_decide_matrix_modes_pressures_kinds(self):
        # 表格测试：三档 × 压力 1、2、4 × 大活、小活、独占（均假设已有 1 个重活在跑，冷却已过，上限足够）
        self.assertEqual(gate.MODES["extreme"]["load"], 2.5)
        self.assertEqual(gate.MODES["extreme"]["warn_cap"], 5)

        matrix = [
            # (mode, level, kind, r, load, rate, expected_ok, expected_sub)
            ("gentle", 1, "heavy", 0.66, 0.60, 1.0, True, ""),
            ("gentle", 1, "light", 0.30, 1.20, 1.0, True, ""),
            ("gentle", 1, "solo", 0.90, 0.10, 0.0, False, "exclusive"),
            ("gentle", 2, "heavy", 0.90, 0.10, 0.0, False, "memory pressure warning"),
            ("gentle", 2, "light", 0.30, 1.20, 1.0, True, ""),
            ("gentle", 2, "solo", 0.90, 0.10, 0.0, False, "exclusive"),
            ("gentle", 4, "heavy", 0.90, 0.10, 0.0, False, "critical"),
            ("gentle", 4, "light", 0.90, 0.10, 0.0, False, "critical"),
            ("gentle", 4, "solo", 0.90, 0.10, 0.0, False, "critical"),
            ("balanced", 1, "heavy", 0.50, 1.20, 3.0, True, ""),
            ("balanced", 1, "light", 0.30, 2.00, 3.0, True, ""),
            ("balanced", 1, "solo", 0.90, 0.10, 0.0, False, "exclusive"),
            ("balanced", 2, "heavy", 0.50, 1.20, 1.0, True, ""),
            ("balanced", 2, "light", 0.30, 2.00, 3.0, True, ""),
            ("balanced", 2, "solo", 0.90, 0.10, 0.0, False, "exclusive"),
            ("balanced", 4, "heavy", 0.90, 0.10, 0.0, False, "critical"),
            ("balanced", 4, "light", 0.90, 0.10, 0.0, False, "critical"),
            ("balanced", 4, "solo", 0.90, 0.10, 0.0, False, "critical"),
            ("extreme", 1, "heavy", 0.40, 2.50, 10.0, True, ""),
            ("extreme", 1, "light", 0.30, 3.00, 10.0, True, ""),
            ("extreme", 1, "solo", 0.90, 0.10, 0.0, False, "exclusive"),
            ("extreme", 2, "heavy", 0.40, 2.50, 1.0, True, ""),
            ("extreme", 2, "light", 0.30, 3.00, 10.0, True, ""),
            ("extreme", 2, "solo", 0.90, 0.10, 0.0, False, "exclusive"),
            ("extreme", 4, "heavy", 0.90, 0.10, 0.0, False, "critical"),
            ("extreme", 4, "light", 0.90, 0.10, 0.0, False, "critical"),
            ("extreme", 4, "solo", 0.90, 0.10, 0.0, False, "critical"),
        ]
        for mode, level, kind, r_val, load_val, rate, exp_ok, exp_sub in matrix:
            with self.subTest(mode=mode, level=level, kind=kind):
                T = gate.MODES[mode]
                sig = {"level": level, "r": r_val, "load": load_val, "ncpu": 10}
                ok, why = gate.decide(
                    T, sig, rate, 1, False, kind == "solo", 0, 0.0, 5,
                    light=(kind == "light"), light_running=0, light_cap=30,
                )
                self.assertEqual(ok, exp_ok, f"{mode}/{level}/{kind}: {why}")
                if exp_sub:
                    self.assertIn(exp_sub, why)

        # 小活边界：不再看处理器，只看换出与 3 倍核数上限，以及独占在跑时仍放行
        T_bal = gate.MODES["balanced"]
        self.assertEqual(
            gate.decide(T_bal, {"level": 2, "r": 0.2, "load": 9.9, "cpu_idle": 0.0}, 0.0, 1, True, False, 0.0, 0.0, 1, light=True, light_running=0, light_cap=30)[0],
            True,
        )
        self.assertEqual(
            gate.decide(T_bal, {"level": 2, "r": 0.2, "load": 0.5}, 3.01, 1, True, False, 0.0, 0.0, 1, light=True, light_running=0, light_cap=30)[0],
            False,
        )
        self.assertEqual(
            gate.decide(T_bal, {"level": 2, "r": 0.2, "load": 0.5}, 0.0, 1, True, False, 0.0, 0.0, 1, light=True, light_running=30, light_cap=30),
            (False, "light at cap 30"),
        )
        self.assertEqual(
            gate.decide(T_bal, {"level": 2, "r": 0.2, "load": 0.5}, 0.0, 1, True, False, 0.0, 0.0, 1, light=True, light_running=29, light_cap=30),
            (True, ""),
        )

    def test_decide_monotonicity_pressure_and_modes(self):
        # 真机信号复现：r=0.50、load=1.66、swap=0.2，极限档在压力 1 和 2 都应放第 2、3 个重活
        ext = gate.MODES["extreme"]
        real_sig_p1 = {"level": 1, "r": 0.50, "load": 1.66, "ncpu": 10}
        real_sig_p2 = {"level": 2, "r": 0.50, "load": 1.66, "ncpu": 10}
        for running in (1, 2):
            self.assertTrue(gate.decide(ext, real_sig_p1, 0.2, running, False, False, 0, 0.0, 5)[0])
            self.assertTrue(gate.decide(ext, real_sig_p2, 0.2, running, False, False, 0, 0.0, 5)[0])

        r_vals = (0.35, 0.40, 0.49, 0.50, 0.60, 0.66, 0.80)
        load_vals = (0.5, 0.6, 1.0, 1.2, 2.0, 2.5, 3.0, 3.5)
        rates = (0.0, 0.2, 1.0, 2.0, 3.0, 5.0, 10.0, 12.0)
        for running in (0, 1, 2, 3):
            for r_val in r_vals:
                for load_val in load_vals:
                    for rate in rates:
                        for light in (False, True):
                            # 同一档里，警告级放行的，正常级必须也放行
                            for mode in ("gentle", "balanced", "extreme"):
                                T = gate.MODES[mode]
                                ok_p2, _ = gate.decide(T, {"level": 2, "r": r_val, "load": load_val, "ncpu": 10}, rate, running, False, False, 0, 0.0, 5, light=light, light_running=0, light_cap=30)
                                if ok_p2:
                                    ok_p1, why_p1 = gate.decide(T, {"level": 1, "r": r_val, "load": load_val, "ncpu": 10}, rate, running, False, False, 0, 0.0, 5, light=light, light_running=0, light_cap=30)
                                    self.assertTrue(ok_p1, f"{mode} p2 ok but p1 denied: r={r_val} load={load_val} rate={rate} run={running} light={light} ({why_p1})")
                            # 同信号下：gentle <= balanced <= extreme
                            for level in (1, 2):
                                sig = {"level": level, "r": r_val, "load": load_val, "ncpu": 10}
                                ok_g = gate.decide(gate.MODES["gentle"], sig, rate, running, False, False, 0, 0.0, 5, light=light, light_running=0, light_cap=30)[0]
                                ok_b = gate.decide(gate.MODES["balanced"], sig, rate, running, False, False, 0, 0.0, 5, light=light, light_running=0, light_cap=30)[0]
                                ok_e = gate.decide(gate.MODES["extreme"], sig, rate, running, False, False, 0, 0.0, 5, light=light, light_running=0, light_cap=30)[0]
                                if ok_g:
                                    self.assertTrue(ok_b, f"gentle ok but balanced denied: lv={level} r={r_val} load={load_val} rate={rate} run={running} light={light}")
                                if ok_b:
                                    self.assertTrue(ok_e, f"balanced ok but extreme denied: lv={level} r={r_val} load={load_val} rate={rate} run={running} light={light}")

    def test_decide_fallback_p4_none_and_solo(self):
        T = gate.MODES["balanced"]
        # P=4 谁都不放（包括 running=0 和 solo）
        for running, solo in ((0, False), (0, True), (1, False)):
            ok, why = gate.decide(T, {"level": 4, "r": 0.9, "load": 0.0}, 0.0, running, False, solo, 0, 9999, 5)
            self.assertFalse(ok)
            self.assertIn("critical", why)

        # s=None 按单槽保底
        self.assertTrue(gate.decide(T, None, None, 0, False, False, 0, 0, 3)[0])
        self.assertFalse(gate.decide(T, None, None, 1, False, False, 0, 0, 3)[0])

        # running=0 保底：P=2 且在换页才等，最多 10 分钟
        p2 = {"level": 2, "r": 0.4, "load": 2.0}
        self.assertFalse(gate.decide(T, p2, 3.1, 0, False, False, 0, 0, 3)[0])
        self.assertFalse(gate.decide(T, p2, None, 0, False, False, 0, 0, 3)[0])
        self.assertTrue(gate.decide(T, p2, 3.0, 0, False, False, 0, 0, 3)[0])
        self.assertTrue(gate.decide(T, p2, 9.0, 0, False, False, 0, 600, 3)[0])

        # solo：空机放行，有在跑就等，solo 在跑时别人等
        ok_sig = {"level": 1, "r": 0.9, "load": 0.1}
        self.assertTrue(gate.decide(T, ok_sig, 0.0, 0, False, True, 0, 0, 3)[0])
        self.assertFalse(gate.decide(T, ok_sig, 0.0, 1, False, True, 0, 0, 3)[0])
        self.assertFalse(gate.decide(T, ok_sig, 0.0, 1, True, False, 0, 0, 3)[0])

    def test_decide_mem_reservation_and_estimate(self):
        tmp = helpers.make_temp_dir("agy-est-")
        self.addCleanup(helpers.rmtree_safe, tmp)
        # 无历史按 500 MB；有历史取峰值
        self.assertEqual(gate.estimate_mem_bytes(tmp, ["python3", "big.py"], home=tmp), 500 * 1024 * 1024)
        gate.record_cost(tmp, ["python3", "big.py"], {"mem": 600 * 1024 * 1024, "cpu": 1.0, "wall": 2.0}, home=tmp, now=10)
        gate.record_cost(tmp, ["python3", "big.py"], {"mem": 2 * 1024 ** 3, "cpu": 1.0, "wall": 2.0}, home=tmp, now=11)
        gate.record_cost(tmp, ["python3", "big.py"], {"mem": 400 * 1024 * 1024, "cpu": 1.0, "wall": 2.0}, home=tmp, now=12)
        self.assertEqual(gate.estimate_mem_bytes(tmp, ["python3", "big.py"], home=tmp), 2 * 1024 ** 3)
        # 旧票据无 est 按 500 MB
        self.assertEqual(gate._ticket_est_bytes({"data": {}}), 500 * 1024 * 1024)
        # 16GB 下 r=0.51（balanced 线 0.50），预留 2GB 后 eff_r=0.385 应被拦；预留 0 后放行
        T = gate.MODES["balanced"]
        sig = {"level": 1, "r": 0.51, "load": 0.1, "cpu_idle": 0.8, "mem_gb": 16.0}
        self.assertFalse(gate.decide(T, sig, 0.0, 1, False, False, 2 * 1024 ** 3, 0, 5)[0])
        self.assertTrue(gate.decide(T, sig, 0.0, 1, False, False, 0, 0, 5)[0])
        # 警告级也扣除预留
        sig_w = {"level": 2, "r": 0.51, "load": 0.1, "cpu_idle": 0.8, "mem_gb": 16.0}
        self.assertFalse(gate.decide(T, sig_w, 0.0, 1, False, False, 2 * 1024 ** 3, 0, 5)[0])
        self.assertTrue(gate.decide(T, sig_w, 0.0, 1, False, False, 0, 0, 5)[0])

    def test_normalize_mode_aliases(self):
        self.assertEqual(gate.normalize_mode("gentle"), "gentle")
        self.assertEqual(gate.normalize_mode("balanced"), "balanced")
        self.assertEqual(gate.normalize_mode("EXTREME"), "extreme")
        for bad in ("温和", "均衡", "极限", "unknown"):
            self.assertIsNone(gate.normalize_mode(bad), bad)

    def test_clean_cmd_and_always_heavy(self):
        # 环境变量赋值必须被去掉，口令不留进 cost_key
        cleaned = gate.clean_cmd_text(["FOO=secret123", "TOKEN=abc", "python3", "-m", "unittest"])
        self.assertEqual(cleaned, "python3 -m unittest")
        self.assertNotIn("secret123", cleaned)
        self.assertNotIn("abc", cleaned)

        cleaned_env = gate.clean_cmd_text(["env", "-i", "-u", "OLD", "API_KEY=s3cr3t", "node", "app.js", "--env=prod"])
        self.assertEqual(cleaned_env, "node app.js --env=prod")
        self.assertNotIn("s3cr3t", cleaned_env)

        cleaned_sh = gate.clean_cmd_text(["sh", "-c", "cd /a && SECRET=xyz echo hi && PASS=p1 cat"])
        self.assertNotIn("xyz", cleaned_sh)
        self.assertNotIn("p1", cleaned_sh)
        self.assertIn("echo hi", cleaned_sh)
        self.assertIn("cat", cleaned_sh)

        # 7 个工具永远算重活（含 nested shell）
        for tool in ("go", "mygo", "cargo", "swift", "xcodebuild", "make", "docker"):
            self.assertTrue(gate.is_always_heavy([tool, "test"]), tool)
            self.assertTrue(gate.is_always_heavy(["sh", "-c", f"cd sub && FOO=1 {tool} build"]), tool)
        self.assertFalse(gate.is_always_heavy(["python3", "-m", "unittest"]))
        self.assertFalse(gate.is_always_heavy(["python3", "-c", "print('go cargo make')"]))

    def test_parse_time_output_and_cost_store(self):
        sample_time = (
            "        0.20 real         0.02 user         0.01 sys\n"
            "            13467648  maximum resident set size\n"
            "             6848968  peak memory footprint\n"
        )
        parsed = gate.parse_time_output(sample_time)
        self.assertEqual(parsed, {"mem": 13467648, "cpu": 0.03, "wall": 0.20})
        # 内存紧时常驻内存只剩零头，两个数取大的
        self.assertEqual(gate.parse_time_output(sample_time.replace(" 6848968 ", " 906848968 "))["mem"], 906848968)
        self.assertIsNone(gate.parse_time_output("no stats here"))

        tmp = helpers.make_temp_dir("agy-cost-")
        self.addCleanup(helpers.rmtree_safe, tmp)
        # 坏 cost.json 当没有
        hdir = gate.heavy_dir(tmp)
        os.makedirs(hdir, exist_ok=True)
        with open(gate.cost_path(tmp), "w", encoding="utf-8") as f:
            f.write("{broken json")
        self.assertEqual(gate.load_cost(tmp), {})
        self.assertFalse(gate.is_light_job("/repo", ["python3", "t.py"], home=tmp))

        # 正常记录 12 次只留最近 10 次
        for i in range(12):
            mem = 38 * 1024 * 1024 if i != 0 else 450 * 1024 * 1024
            gate.record_cost("/repo", ["python3", "t.py"], {"mem": mem, "cpu": 0.3, "wall": 1.0}, home=tmp, now=100 + i)
        data = gate.load_cost(tmp)
        key = gate.cost_key("/repo", ["python3", "t.py"])
        self.assertEqual(len(data[key]["runs"]), 10)
        # 第 0 次的 450MB 已被挤出，现在 10 次全达标
        self.assertTrue(gate.is_light_job("/repo", ["python3", "t.py"], home=tmp))

        # 任一次 >= 400MB 或 cpu/wall >= 1.5 就不是小活
        gate.record_cost("/repo", ["python3", "t.py"], {"mem": 400 * 1024 * 1024, "cpu": 0.3, "wall": 1.0}, home=tmp, now=200)
        self.assertFalse(gate.is_light_job("/repo", ["python3", "t.py"], home=tmp))
        gate.record_cost("/repo", ["python3", "cpu.py"], {"mem": 10 * 1024 * 1024, "cpu": 1.5, "wall": 1.0}, home=tmp, now=201)
        self.assertFalse(gate.is_light_job("/repo", ["python3", "cpu.py"], home=tmp))
        # 黑名单即使记录极小也不是小活
        gate.record_cost("/repo", ["go", "test"], {"mem": 1024, "cpu": 0.01, "wall": 0.1}, home=tmp, now=202)
        self.assertFalse(gate.is_light_job("/repo", ["go", "test"], home=tmp))
        # solo 永远不算小活
        self.assertFalse(gate.is_light_job("/repo", ["python3", "t.py"], solo=True, home=tmp))

        # 超过 500 条时淘汰最旧的
        for idx in range(505):
            gate.record_cost("/repo", ["echo", f"c{idx}"], {"mem": 1024, "cpu": 0.01, "wall": 0.1}, home=tmp, now=1000 + idx)
        data500 = gate.load_cost(tmp)
        self.assertEqual(len(data500), 500)
        self.assertNotIn(gate.cost_key("/repo", ["echo", "c0"]), data500)
        self.assertIn(gate.cost_key("/repo", ["echo", "c504"]), data500)


class GateProcessTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-gate-home-")
        self.fake = os.path.join(self.home, "fake.json")
        self.procs = []
        write_json(self.fake, {"level": 1, "r": 0.85, "load": 0.1, "out_mb": 0.0, "cap": 2, "cooldown": 0})

    def tearDown(self):
        for p in self.procs:
            helpers.kill_proc(p)
        helpers.rmtree_safe(self.home)

    def _spawn_owner(self):
        p = helpers.spawn_sleeper()
        self.procs.append(p)
        return p

    def _env(self, extra=None):
        merged = {"AGY_GATE_FAKE": self.fake, "AGY_GATE_POLL": "0.05"}
        if extra:
            merged.update(extra)
        return helpers.clean_env(self.home, extra=merged)

    def _enter(self, owner_pid, desc="job", solo=False, extra_env=None):
        cmd = ["python3", "-I", GATE_PY, "enter", str(owner_pid)]
        if solo:
            cmd.append("--solo")
        cmd.append(desc)
        return subprocess.Popen(cmd, env=self._env(extra_env), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

    def _leave(self, owner_pid):
        subprocess.run(["python3", "-I", GATE_PY, "leave", str(owner_pid)], env=self._env(), check=True)

    def _waiting(self, owner_pid, why):
        """等它写明在等这件事。机器忙时进程起得慢，固定睡一小会儿会读空。"""
        deadline = time.time() + 120
        while time.time() < deadline:
            tk = gate.ticket(owner_pid, home=self.home)
            if tk and why in str(tk.get("why")):
                return tk
            time.sleep(0.05)
        self.fail(f"没等到「{why}」：{tk}")

    def _arrived(self, owner_pid, done):
        """等它排上队（或者已经轮到、跑完了）。"""
        deadline = time.time() + 120
        while time.time() < deadline and gate.ticket(owner_pid, home=self.home) is None and not done():
            time.sleep(0.02)

    def test_scenario_1_concurrency_cap_and_fifo_order(self):
        owners = [self._spawn_owner() for _ in range(3)]
        order = []
        active = [0]
        peak = [0]
        lock = threading.Lock()
        both = threading.Event()
        errors = []

        def worker(idx, pid):
            t = self._enter(pid, f"job-{idx}")
            self.procs.append(t)
            out, err = t.communicate(timeout=120)
            if t.returncode != 0:
                errors.append((idx, t.returncode, out, err))
                return
            with lock:
                active[0] += 1
                peak[0] = max(peak[0], active[0])
                order.append(idx)
                if active[0] == 2:
                    both.set()
            both.wait(60)  # 头两个互相等到，再多留一会儿看第三个会不会越过上限
            time.sleep(0.3)
            with lock:
                active[0] -= 1
            self._leave(pid)

        threads = []
        for idx, ow in enumerate(owners):
            th = threading.Thread(target=worker, args=(idx, ow.pid))
            th.start()
            threads.append(th)
            self._arrived(ow.pid, lambda i=idx: i in order)  # 保证到达顺序 0, 1, 2
        for th in threads:
            th.join(timeout=120)
        self.assertEqual(errors, [])
        self.assertEqual(peak[0], 2)
        self.assertEqual(order, [0, 1, 2])
        self.assertIsNone(gate.ticket(owners[0].pid, home=self.home))

    def test_scenario_2_pressure_4_blocks_then_releases(self):
        write_json(self.fake, {"level": 4, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cap": 2, "cooldown": 0})
        ow = self._spawn_owner()
        p = self._enter(ow.pid, "blocked")
        self.procs.append(p)
        tk = self._waiting(ow.pid, "critical")
        self.assertIsNone(p.poll(), "P=4 时不应放行")
        self.assertEqual(tk["state"], "w")

        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cap": 2, "cooldown": 0})
        out, err = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 0, out + err)
        self.assertEqual(gate.ticket(ow.pid, home=self.home)["state"], "r")
        self._leave(ow.pid)
        self.assertIsNone(gate.ticket(ow.pid, home=self.home))

    def test_scenario_3_dead_run_ticket_cleaned(self):
        dead = subprocess.Popen(["true"])
        dead.wait()
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        dead_ticket = os.path.join(hdir, f"r.00000000000000000001.{dead.pid}")
        write_json(dead_ticket, {"who": "ghost", "cmd": "dead", "solo": True, "why": ""})

        ow = self._spawn_owner()
        p = self._enter(ow.pid, "live")
        out, err = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 0, out + err)
        self.assertFalse(os.path.exists(dead_ticket))
        self._leave(ow.pid)

    def test_scenario_4_old_heavy_lock_counts_as_one(self):
        holder = self._spawn_owner()
        hl = os.path.join(self.home, "heavy.lock")
        os.makedirs(hl, exist_ok=True)
        with open(os.path.join(hl, "pid"), "w", encoding="utf-8") as f:
            f.write(str(holder.pid))
        with open(os.path.join(hl, "who"), "w", encoding="utf-8") as f:
            f.write("old-job")

        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cap": 1, "cooldown": 0})
        ow = self._spawn_owner()
        p = self._enter(ow.pid, "new-job")
        self.procs.append(p)
        self._waiting(ow.pid, "at cap 1")
        self.assertIsNone(p.poll(), "旧锁占 1 个且上限 1 时应等待")

        helpers.kill_proc(holder)
        out, err = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 0, out + err)
        self.assertTrue(os.path.isdir(hl), "新 gate 不能删除旧 heavy.lock")
        self._leave(ow.pid)

    def test_scenario_5_bad_fake_json_fails_and_cleans_ticket(self):
        with open(self.fake, "w", encoding="utf-8") as f:
            f.write("{bad json")
        ow = self._spawn_owner()
        p = self._enter(ow.pid, "bad-json")
        out, err = p.communicate(timeout=120)
        self.assertNotEqual(p.returncode, 0)
        self.assertLess(p.returncode, 128)
        self.assertIsNone(gate.ticket(ow.pid, home=self.home))

    def test_scenario_6_term_while_waiting_cleans_ticket(self):
        write_json(self.fake, {"level": 4, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cap": 2, "cooldown": 0})
        ow = self._spawn_owner()
        p = self._enter(ow.pid, "wait-term")
        self.procs.append(p)
        deadline = time.time() + 120
        while time.time() < deadline and gate.ticket(ow.pid, home=self.home) is None:
            time.sleep(0.02)
        self.assertIsNotNone(gate.ticket(ow.pid, home=self.home))
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=120)
        self.assertEqual(p.returncode, 143)
        self.assertIsNone(gate.ticket(ow.pid, home=self.home))

    def test_scenario_7_solo_excludes_both_ways(self):
        ow1 = self._spawn_owner()
        ow2 = self._spawn_owner()
        ow3 = self._spawn_owner()

        # 普通任务在跑时，solo 必须等
        p1 = self._enter(ow1.pid, "normal-1")
        p1.communicate(timeout=120)
        self.assertEqual(p1.returncode, 0)
        p2 = self._enter(ow2.pid, "solo-2", solo=True)
        self.procs.append(p2)
        deadline = time.time() + 120
        tk2 = None
        while time.time() < deadline:
            tk2 = gate.ticket(ow2.pid, home=self.home)
            if tk2 and tk2.get("why") not in ("", "queued"):
                break
            time.sleep(0.05)
        self.assertIsNone(p2.poll())
        self.assertIsNotNone(tk2)
        self.assertIn("exclusive", tk2["why"])
        self._leave(ow1.pid)
        p2.communicate(timeout=120)
        self.assertEqual(p2.returncode, 0)

        # solo 在跑时，普通任务必须等
        p3 = self._enter(ow3.pid, "normal-3")
        self.procs.append(p3)
        deadline = time.time() + 120
        tk3 = None
        while time.time() < deadline:
            tk3 = gate.ticket(ow3.pid, home=self.home)
            if tk3 and tk3.get("why") not in ("", "queued"):
                break
            time.sleep(0.05)
        self.assertIsNone(p3.poll())
        self.assertIsNotNone(tk3)
        self.assertIn("exclusive", tk3["why"])
        self._leave(ow2.pid)
        p3.communicate(timeout=120)
        self.assertEqual(p3.returncode, 0)
        self._leave(ow3.pid)

    def test_scenario_8_snapshot_counts_running_and_queued(self):
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        owners = [self._spawn_owner() for _ in range(3)]
        write_json(os.path.join(hdir, f"r.00000000000000000001.{owners[0].pid}"), {"who": "a1", "cmd": "c1", "solo": False, "why": ""})
        write_json(os.path.join(hdir, f"r.00000000000000000002.{owners[1].pid}"), {"who": "a2", "cmd": "c2", "solo": False, "why": ""})
        write_json(os.path.join(hdir, f"w.00000000000000000003.{owners[2].pid}"), {"who": "a3", "cmd": "c3", "solo": False, "why": "已到上限 2"})
        snap = gate.snapshot(home=self.home, env=self._env())
        self.assertEqual(snap["running"], 2)
        self.assertEqual(snap["queued"], 1)
        self.assertEqual(snap["heavy"], "2 running · 1 queued")
        self.assertEqual(snap["mode"], "balanced")
        self.assertEqual(snap["cap"], 2)

    def test_blocker_why_started_at_and_stuck_for_who(self):
        now = time.time()
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        # _cmd_display 复用 cmdparse.clean_command 并按 24 宽截断；认不出时兜底为 heavy job
        self.assertEqual(gate._cmd_display("cd /a/b && FOO=1 agy-heavy --solo sh -c 'node /x/y/audit-wires.js --flag'"), "node audit-wires.js")
        self.assertEqual(gate._cmd_display("python3 测试"), "python3 测试")
        self.assertEqual(gate._cmd_display("sleep 45"), "")
        self.assertEqual(gate._cmd_display("python3 very_long_script_name_for_width_check.py"), "python3 very_long_scrip…")
        self.assertEqual(gate._cmd_display("python3 测试一下这个超长的中文命令名"), "python3 测试一下这个超…")
        self.assertFalse(hasattr(gate, "short_cmd_label"))

        # 独占在跑 5 分钟
        r_solo = {"name": "r.1.10", "path": os.path.join(hdir, "r.1.10"), "ns": 1, "pid": "10",
                  "data": {"who": "a78", "cmd": "node audit-wires", "solo": True, "started_at": now - 300}}
        self.assertEqual(gate._blocker_summary([r_solo], now), "waiting for a78's node audit-wires (exclusive, 5m)")

        # 认不出命令时（如 sleep 45）不留空
        r_sleep = {"name": "r.1.14", "path": os.path.join(hdir, "r.1.14"), "ns": 1, "pid": "14",
                   "data": {"who": "a79", "cmd": "sleep 45", "solo": False, "started_at": now - 960}}
        self.assertEqual(gate._blocker_summary([r_sleep], now), "waiting for a79's heavy job (16m)")

        # 多个在跑，取最久的一个 + 3 total
        r_old = {"name": "r.1.11", "path": os.path.join(hdir, "r.1.11"), "ns": 1, "pid": "11",
                 "data": {"who": "a79", "cmd": "python3 测试", "solo": False, "started_at": now - 960}}
        r_new = {"name": "r.2.12", "path": os.path.join(hdir, "r.2.12"), "ns": 2, "pid": "12",
                 "data": {"who": "a80", "cmd": "npm build", "solo": False, "started_at": now - 60}}
        r_mid = {"name": "r.3.13", "path": os.path.join(hdir, "r.3.13"), "ns": 3, "pid": "13",
                 "data": {"who": "a81", "cmd": "tsc", "solo": False, "started_at": now - 180}}
        self.assertEqual(gate._blocker_summary([r_new, r_old, r_mid], now), "waiting for a79's python3 测试 (16m), 3 total")

        # 真进程放行写入 started_at，被判卡住后 stuck_for_who 可查到
        ow = self._spawn_owner()
        p = self._enter(ow.pid, "python3 test_slow.py")
        self.assertEqual(p.wait(timeout=120), 0)
        tk = gate.ticket(ow.pid, home=self.home)
        self.assertIsNotNone(tk.get("started_at"))
        self.assertIsNone(gate.stuck_for_who(tk.get("who"), home=self.home))
        # 写入卡住状态到 .cpu
        gate._atomic_write_json(gate._cpu_state_path(hdir), {
            tk["name"]: {"base_t": now - 240, "base_cpu": 0.1, "procs": [ow.pid], "stuck": True, "stuck_since": now - 240},
        })
        st_info = gate.stuck_for_who(tk.get("who"), home=self.home, now=now)
        self.assertIsNotNone(st_info)
        self.assertEqual(st_info["cmd"], "python3 test_slow.py")
        self.assertGreaterEqual(st_info["idle_sec"], 239)
        # snapshot 不把卡住的计入活跃重活
        snap = gate.snapshot(home=self.home, env=self._env())
        self.assertEqual(snap["running"], 0)
        self.assertEqual(snap["stuck_count"], 1)
        self._leave(ow.pid)

    def test_idle_swap_none_retries_in_one_second(self):
        from unittest import mock

        # 真进程：默认 AGY_GATE_POLL=5.0 下，先读不出换页速度（out_mb=None），0.25s 后恢复 0.0 -> 应在等满一轮（5s）之前放行
        holder = self._spawn_owner()
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        write_json(os.path.join(hdir, f"r.00000000000000000001.{holder.pid}"), {"who": "a1", "cmd": "busy", "solo": False, "light": False, "why": ""})
        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "out_mb": None, "cap": 3, "cooldown": 0})
        ow = self._spawn_owner()
        t0 = time.monotonic()
        p = self._enter(ow.pid, "after-idle", extra_env={"AGY_GATE_POLL": "60"})
        self.procs.append(p)
        time.sleep(0.25)
        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cap": 3, "cooldown": 0})
        out, err = p.communicate(timeout=120)
        dt = time.monotonic() - t0
        self.assertEqual(p.returncode, 0, out + err)
        self.assertLess(dt, 45, f"空闲后第一条等太久：{dt:.2f}s")
        self._leave(ow.pid)

        # 同时覆盖真实 .swap 过期（>120s）采样路径，poll=60 下也应在等满一轮之前完成第 2 次采样并放行
        write_json(os.path.join(hdir, ".swap"), {"t": time.time() - 300, "pages": 100, "page_size": 16384, "rate": 0.0})
        ow2 = self._spawn_owner()
        fake_sig = {"level": 1, "r": 0.9, "load": 0.1, "out_pages": 200, "page_size": 16384, "ncpu": 10, "mem_gb": 16.0, "cooldown": 0, "cap": 3}
        t1 = time.monotonic()
        with mock.patch.object(gate, "sample", return_value=fake_sig):
            rc = gate.enter(ow2.pid, cmd_desc="after-stale-swap", home=self.home, env=self._env({"AGY_GATE_POLL": "60", "AGY_GATE_FAKE": ""}))
        dt2 = time.monotonic() - t1
        self.assertEqual(rc, 0)
        self.assertLess(dt2, 45, f".swap 过期后等太久：{dt2:.2f}s")
        self._leave(ow2.pid)
        self._leave(holder.pid)

    def test_enter_clears_stale_ticket_for_same_pid_and_rereads_settings(self):
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        ow1 = self._spawn_owner()
        ow2 = self._spawn_owner()
        # 第一张正常运行票
        p1 = self._enter(ow1.pid, "first")
        p1.communicate(timeout=120)
        self.assertEqual(p1.returncode, 0)
        # 预置同 pid 旧票，enter 开头应清掉旧票再建新票
        stale_w = os.path.join(hdir, f"w.00000000000000000001.{ow2.pid}")
        write_json(stale_w, {"who": "old", "cmd": "stale", "solo": False, "why": "stale"})
        # 设为无 fake cap，并通过全机 settings 把 AGY_HEAVY_MAX 设为 1
        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cooldown": 0})
        with open(settings.settings_path(self.home), "w", encoding="utf-8") as f:
            f.write("AGY_HEAVY_MAX=1\nAGY_MODE=gentle\n")
        p2 = self._enter(ow2.pid, "second")
        self.procs.append(p2)
        deadline = time.time() + 120
        tk2 = None
        while time.time() < deadline:
            tk2 = gate.ticket(ow2.pid, home=self.home)
            if not os.path.exists(stale_w) and tk2 and tk2.get("why") not in ("", "queued", "stale"):
                break
            time.sleep(0.05)
        self.assertFalse(os.path.exists(stale_w))
        self.assertIsNone(p2.poll())
        self.assertIsNotNone(tk2)
        self.assertIn("at cap 1", tk2["why"])
        # 运行中途改写设置文件到 2，排队中的应放行
        with open(settings.settings_path(self.home), "w", encoding="utf-8") as f:
            f.write("AGY_HEAVY_MAX=2\nAGY_MODE=balanced\n")
        p2.communicate(timeout=120)
        self.assertEqual(p2.returncode, 0)
        self._leave(ow1.pid)
        self._leave(ow2.pid)

    def test_stuck_heavy_yields_to_solo_without_killing_and_recovers(self):
        # 一个不动的重活占着名额，独占任务过了判定时间能跑，原进程未被结束
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        stuck_ow = self._spawn_owner()
        solo_ow = self._spawn_owner()

        p1 = self._enter(stuck_ow.pid, "stuck-job")
        self.assertEqual(p1.wait(timeout=120), 0)

        short_env = {"AGY_GATE_STUCK_SEC": "0.6", "AGY_GATE_STUCK_CPU": "1.0"}
        p2 = self._enter(solo_ow.pid, "solo-job", solo=True, extra_env=short_env)
        self.procs.append(p2)
        out, err = p2.communicate(timeout=120)
        self.assertEqual(p2.returncode, 0, out + err)
        # 不动的进程没有被结束
        self.assertIsNone(stuck_ow.poll(), "可能卡住的重活不能被结束")
        # .cpu 已标记该票卡住，且不会重复计入
        cpu_st = gate.read_cpu_states(self.home)
        tk1 = gate.ticket(stuck_ow.pid, home=self.home)
        self.assertIsNotNone(tk1)
        self.assertTrue(cpu_st[tk1["name"]]["stuck"])

        # 模拟进程树有增减或 CPU 增加 >= 1s，自动恢复占位
        res_grow = gate.update_cpu_stuck(
            hdir, [(tk1["name"], tk1["pid"])], time.time() + 1.0,
            env=self._env(short_env),
            proc_trees={tk1["pid"]: (5.0, [int(tk1["pid"])])},
        )
        self.assertFalse(res_grow[tk1["name"]]["stuck"])
        self.assertIsNone(res_grow[tk1["name"]]["stuck_since"])

        # 再次长时间不动但多了子进程 -> 重置基准，不算卡住
        res_kid = gate.update_cpu_stuck(
            hdir, [(tk1["name"], tk1["pid"])], time.time() + 500.0,
            env=self._env(short_env),
            proc_trees={tk1["pid"]: (5.1, [int(tk1["pid"]), int(tk1["pid"]) + 100000])},
        )
        self.assertFalse(res_kid[tk1["name"]]["stuck"])

        # 旧 heavy.lock 卡死同样让位，且不删除旧锁目录
        hl = os.path.join(self.home, "heavy.lock")
        os.makedirs(hl, exist_ok=True)
        old_ow = self._spawn_owner()
        with open(os.path.join(hl, "pid"), "w", encoding="utf-8") as f:
            f.write(str(old_ow.pid))
        with open(os.path.join(hl, "who"), "w", encoding="utf-8") as f:
            f.write("old-stuck")
        self._leave(stuck_ow.pid)
        self._leave(solo_ow.pid)
        solo_ow2 = self._spawn_owner()
        p3 = self._enter(solo_ow2.pid, "solo-after-old-stuck", solo=True, extra_env=short_env)
        self.procs.append(p3)
        out3, err3 = p3.communicate(timeout=120)
        self.assertEqual(p3.returncode, 0, out3 + err3)
        self.assertIsNone(old_ow.poll())
        self.assertTrue(os.path.isdir(hl))
        self._leave(solo_ow2.pid)

    def test_light_bypasses_warning_and_solo_and_runs_20_concurrently(self):
        # 压力 2 且有独占任务在跑，有记录的小活立刻放行，20 个小活能同时在跑，且不刷新 .last
        write_json(self.fake, {"level": 2, "r": 0.4, "load": 0.5, "out_mb": 0.0, "ncpu": 10, "cap": 1, "cooldown": 999})
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        last_path = os.path.join(hdir, ".last")
        with open(last_path, "w", encoding="utf-8") as f:
            f.write("")
        old_mtime = time.time() - 500
        os.utime(last_path, (old_mtime, old_mtime))

        # 预置一条没有 light 字段的旧独占运行票（验证新旧票混用）
        solo_ow = self._spawn_owner()
        write_json(os.path.join(hdir, f"r.00000000000000000001.{solo_ow.pid}"), {"who": "a1", "cmd": "old-solo", "solo": True, "why": ""})

        # 写入小活历史记录
        gate.record_cost(self.home, ["python3", "mini.py"], {"mem": 30 * 1024 * 1024, "cpu": 0.1, "wall": 0.5}, home=self.home)

        owners = [self._spawn_owner() for _ in range(20)]
        procs = []
        for ow in owners:
            p = subprocess.Popen(
                ["python3", "-I", GATE_PY, "enter", str(ow.pid), "--root", self.home, "--", "python3", "mini.py"],
                env=self._env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.procs.append(p)
            procs.append(p)
        for p in procs:
            out, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, out + err)

        snap = gate.snapshot(home=self.home, env=self._env())
        self.assertEqual(snap["running"], 1)  # 仅独占重活
        self.assertEqual(snap["light_running"], 20)
        # 小活放行不得刷新重活冷却时间 .last
        self.assertAlmostEqual(os.path.getmtime(last_path), old_mtime, delta=0.5)

        for ow in owners:
            self._leave(ow.pid)
        self._leave(solo_ow.pid)

    def test_solo_wait_does_not_block_and_demotes_after_timeout(self):
        # 先放 1 条普通重活（sleep 20），再提交 1 条 --solo，再提交 3 条普通的：
        # 3 条普通的不用等独占；独占等满超时后自动降级（solo=False, was_solo=True）并打印提醒。
        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "cpu_idle": 0.8, "out_mb": 0.0, "cap": 5, "cooldown": 0})
        starve_env = {"AGY_GATE_SOLO_STARVE_SEC": "1.5"}
        ow_run = self._spawn_owner()
        ow_solo = self._spawn_owner()
        ow_normals = [self._spawn_owner() for _ in range(3)]

        p_run = self._enter(ow_run.pid, "sleep 20", extra_env=starve_env)
        self.assertEqual(p_run.wait(timeout=120), 0)

        # 这一条等待上限放长：机器忙的时候，放行 3 条普通重活可能就要几秒
        ow_head = self._spawn_owner()
        p_head = self._enter(ow_head.pid, "solo-head", solo=True, extra_env={"AGY_GATE_SOLO_STARVE_SEC": "60"})
        self.procs.append(p_head)
        deadline = time.time() + 120
        while time.time() < deadline and gate.ticket(ow_head.pid, home=self.home) is None:
            time.sleep(0.05)
        self.assertEqual(gate.ticket(ow_head.pid, home=self.home)["state"], "w")

        # 3 条普通重活立刻放行，不用等排头的独占
        for idx, ow_n in enumerate(ow_normals):
            pn = self._enter(ow_n.pid, f"normal-{idx}", extra_env=starve_env)
            self.procs.append(pn)
            outn, errn = pn.communicate(timeout=120)
            self.assertEqual(pn.returncode, 0, outn + errn)
        self.assertIsNone(p_head.poll(), "超时前独占应还在等")
        p_head.kill()
        p_head.communicate(timeout=120)
        self._leave(ow_head.pid)

        # 等满 1.5s，独占自动降级并放行，票据 solo=False, was_solo=True，并打印说明
        p_solo = self._enter(ow_solo.pid, "solo-demoted", solo=True, extra_env=starve_env)
        self.procs.append(p_solo)
        out_s, err_s = p_solo.communicate(timeout=120)
        self.assertEqual(p_solo.returncode, 0, out_s + err_s)
        self.assertIn("没等到安静，和别的任务一起跑，计时结果可能偏慢", out_s)
        tk_s = gate.ticket(ow_solo.pid, home=self.home)
        self.assertIsNotNone(tk_s)
        self.assertEqual(tk_s["state"], "r")
        self.assertFalse(tk_s["solo"])
        self.assertTrue(tk_s.get("was_solo"))

        for ow_n in ow_normals:
            self._leave(ow_n.pid)
        self._leave(ow_solo.pid)
        self._leave(ow_run.pid)

        # 在跑的独占开跑满 starve_sec 后不再拦别人
        ow_s2 = self._spawn_owner()
        ow_after = self._spawn_owner()
        p_s2 = self._enter(ow_s2.pid, "solo-running", solo=True, extra_env=starve_env)
        self.assertEqual(p_s2.wait(timeout=120), 0)
        p_after = self._enter(ow_after.pid, "after-solo-timeout", extra_env=starve_env)
        self.procs.append(p_after)
        out_a, err_a = p_after.communicate(timeout=120)
        self.assertEqual(p_after.returncode, 0, out_a + err_a)
        self._leave(ow_after.pid)
        self._leave(ow_s2.pid)

    def test_legacy_tickets_without_new_fields_mix_cleanly(self):
        # 换代兼容：旧 w、r 票没有 light / queued_at / started_at / was_solo 字段也能混用
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "cpu_idle": 0.8, "out_mb": 0.0, "cap": 3, "cooldown": 0})
        old_r = self._spawn_owner()
        old_w = self._spawn_owner()
        new_ow = self._spawn_owner()
        r_path = os.path.join(hdir, f"r.00000000000000000001.{old_r.pid}")
        w_path = os.path.join(hdir, f"w.00000000000000000002.{old_w.pid}")
        write_json(r_path, {"who": "old1", "cmd": "legacy-run", "solo": False, "why": ""})
        write_json(w_path, {"who": "old2", "cmd": "legacy-wait", "solo": True, "why": "queued"})
        snap = gate.snapshot(home=self.home, env=self._env())
        self.assertEqual(snap["running"], 1)
        self.assertEqual(snap["queued"], 1)
        # 新普通重活可越过旧独占排队票直接放行
        p_new = self._enter(new_ow.pid, "new-normal")
        out_n, err_n = p_new.communicate(timeout=120)
        self.assertEqual(p_new.returncode, 0, out_n + err_n)
        self._leave(new_ow.pid)
        self._leave(old_w.pid)
        self._leave(old_r.pid)

    def test_only_head_samples_vm_stat(self):
        from unittest import mock

        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        ow_head = self._spawn_owner()
        ow_tail = self._spawn_owner()
        # 预置一个更早的普通排队票，让 ow_tail 不是队首
        write_json(os.path.join(hdir, f"w.00000000000000000001.{ow_head.pid}"), {"who": "a1", "cmd": "head", "solo": False, "light": False, "why": "queued"})
        with mock.patch.object(gate, "sample", side_effect=AssertionError("non-head must not sample")):
            def _stop_soon():
                time.sleep(0.25)
                helpers.kill_proc(ow_tail)
            th = threading.Thread(target=_stop_soon)
            th.start()
            rc = gate.enter(ow_tail.pid, cmd_desc="tail-job", home=self.home, env=self._env({"AGY_GATE_POLL": "0.1"}))
            th.join()
        self.assertEqual(rc, 1)
        self._leave(ow_head.pid)

    def test_mem_reservation_blocks_until_20s_and_priority_queue(self):
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        # r=0.51（balanced 门槛 0.50），mem_gb=16，历史峰值 2GB 开跑后 20 秒内下一条被拦
        write_json(self.fake, {"level": 1, "r": 0.51, "load": 0.1, "cpu_idle": 0.8, "out_mb": 0.0, "mem_gb": 16.0, "cap": 3})
        ow_big = self._spawn_owner()
        ow_next = self._spawn_owner()
        rc_big = gate.enter(ow_big.pid, cmd_desc="big-build", home=self.home, env=self._env(), est_bytes=2 * 1024 ** 3)
        self.assertEqual(rc_big, 0)
        tk_big = gate.ticket(ow_big.pid, home=self.home)
        self.assertEqual(tk_big["est"], 2 * 1024 ** 3)

        p_next = self._enter(ow_next.pid, "after-big")
        self.procs.append(p_next)
        deadline = time.time() + 120
        while time.time() < deadline:
            tk_n = gate.ticket(ow_next.pid, home=self.home)
            if tk_n and tk_n.get("why") not in ("", "queued"):
                break
            time.sleep(0.05)
        self.assertIsNone(p_next.poll())
        self.assertIn("low memory headroom", gate.ticket(ow_next.pid, home=self.home)["why"])

        # 把大活的 started_at 拨回 21 秒前（过 20 秒预留窗）后立刻放行
        big_data = dict(tk_big)
        big_data["started_at"] = time.time() - 21.0
        for k in ("state", "name", "path", "pid"):
            big_data.pop(k, None)
        write_json(tk_big["path"], big_data)
        out_n, err_n = p_next.communicate(timeout=120)
        self.assertEqual(p_next.returncode, 0, out_n + err_n)
        self._leave(ow_next.pid)
        self._leave(ow_big.pid)

        # 优先级测试：排 4 条普通的，再来 1 条 prio=high 的，优先的下一个放行；分身继承 parent 且后写算数
        helpers.write_rec(self.home, "a1", {"kind": "agy", "batch": "b1"})
        helpers.write_rec(self.home, "a5", {"kind": "agy", "batch": "b5", "prio": "high"})
        helpers.write_rec(self.home, "a6", {"kind": "agy", "batch": "b6", "parent": "a5"})
        self.assertEqual(gate.read_prio("a1", home=self.home), "normal")
        self.assertEqual(gate.read_prio("a5", home=self.home), "high")
        self.assertEqual(gate.read_prio("a6", home=self.home), "high")
        with open(os.path.join(self.home, "runs", "a6.rec"), "a", encoding="utf-8") as f:
            f.write("prio=normal\n")
        self.assertEqual(gate.read_prio("a6", home=self.home), "normal")
        self.assertEqual(gate.read_prio("missing999", home=self.home), "normal")
        # 旧版登记的返工批只有 fix_of；自己写了的按自己的；状态里也看得到
        me = {"kind": "agy", "pid": os.getpid(), "start": int(time.time())}
        helpers.write_rec(self.home, "a7", {**me, "batch": "b5-fix1", "fix_of": "a5"})
        helpers.write_rec(self.home, "a8", {**me, "batch": "b5-rest", "from": "a7"})
        helpers.write_rec(self.home, "a9", {**me, "batch": "b5-cut2", "from": "a8", "prio": "normal"})
        self.assertEqual([gate.read_prio(c, home=self.home) for c in ("a7", "a8", "a9")], ["high", "high", "normal"])
        shown = {r["code"]: r.get("prio") for r in status.all_runs(home=self.home, cleanup=False)}
        self.assertEqual([shown[c] for c in ("a7", "a8", "a9")], ["high", "high", "normal"])

        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "cpu_idle": 0.8, "out_mb": 0.0, "cap": 1})
        ow_hold = self._spawn_owner()
        self.assertEqual(gate.enter(ow_hold.pid, cmd_desc="hold", who="a1", home=self.home, env=self._env()), 0)
        normals = [self._spawn_owner() for _ in range(4)]
        p_norms = []
        for idx, ow in enumerate(normals, start=1):
            helpers.write_rec(self.home, f"a1{idx}", {"kind": "agy", "batch": f"n{idx}"})
            pn = subprocess.Popen(
                ["python3", "-I", GATE_PY, "enter", str(ow.pid), f"norm-{idx}"],
                env=self._env({"AGY_CODE": f"a1{idx}"}), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.procs.append(pn)
            p_norms.append(pn)
            self._arrived(ow.pid, lambda p=pn: p.poll() is not None)  # 排上队再起下一个，先后才固定
        ow_hi = self._spawn_owner()
        p_hi = subprocess.Popen(
            ["python3", "-I", GATE_PY, "enter", str(ow_hi.pid), "high-job"],
            env=self._env({"AGY_CODE": "a5"}), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.procs.append(p_hi)
        deadline = time.time() + 120
        while time.time() < deadline and gate.ticket(ow_hi.pid, home=self.home) is None:
            time.sleep(0.05)

        # 释放占位 -> a5（prio=high）必须先于 4 条普通重活放行
        self._leave(ow_hold.pid)
        out_hi, err_hi = p_hi.communicate(timeout=120)
        self.assertEqual(p_hi.returncode, 0, out_hi + err_hi)
        for pn in p_norms:
            self.assertIsNone(pn.poll(), "普通任务不应先于 prio=high 放行")

        # 排队中途把第 4 条（a14）改成 prio=high -> 释放 a5 后应立刻轮到 a14
        with open(os.path.join(self.home, "runs", "a14.rec"), "a", encoding="utf-8") as f:
            f.write("prio=high\n")
        time.sleep(0.1)
        self._leave(ow_hi.pid)
        out_14, err_14 = p_norms[3].communicate(timeout=120)
        self.assertEqual(p_norms[3].returncode, 0, out_14 + err_14)
        for pn in p_norms[:3]:
            self.assertIsNone(pn.poll(), "排队中途升级 prio=high 的任务应优先放行")
        self._leave(normals[3].pid)
        for idx in range(3):
            self.assertEqual(p_norms[idx].wait(timeout=120), 0)
            self._leave(normals[idx].pid)

    def test_threshold_settings_live_reload(self):
        with open(settings.settings_path(self.home), "w", encoding="utf-8") as f:
            f.write("AGY_MODE=extreme\nAGY_SOLO_WAIT=90\nAGY_MEM_FLOOR=55\nAGY_CPU_FLOOR=35\n")
        env_clean = helpers.clean_env(self.home)
        self.assertEqual(gate.current_solo_wait(home=self.home, env=env_clean), 90.0)
        T = gate.effective_thresholds("extreme", home=self.home, env=env_clean)
        self.assertAlmostEqual(T["r"], 0.55)
        self.assertAlmostEqual(T["warn_r"], 0.55)
        self.assertAlmostEqual(T["cpu_idle"], 0.35)
        # 测试环境变量 AGY_GATE_SOLO_STARVE_SEC 优先
        self.assertEqual(gate.current_solo_wait(home=self.home, env=dict(env_clean, AGY_GATE_SOLO_STARVE_SEC="2.5")), 2.5)

    def test_update_cpu_stuck_tree_ps_failure_and_throttle(self):
        from unittest import mock

        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        entries = [("r.1.100", "100")]
        t0 = 1000.0
        # 初次采样：含子孙进程
        st0 = gate.update_cpu_stuck(hdir, entries, t0, proc_trees={"100": (1.0, [100, 101, 102])})
        self.assertFalse(st0["r.1.100"]["stuck"])
        # 179s 后 CPU 增加 0.99s -> 未满 180s
        st1 = gate.update_cpu_stuck(hdir, entries, t0 + 179.0, proc_trees={"100": (1.99, [100, 101, 102])})
        self.assertFalse(st1["r.1.100"]["stuck"])
        # 180s 后 CPU 增加 0.99s -> 判定卡住，stuck_since = t0
        st2 = gate.update_cpu_stuck(hdir, entries, t0 + 180.0, proc_trees={"100": (1.99, [100, 101, 102])})
        self.assertTrue(st2["r.1.100"]["stuck"])
        self.assertEqual(st2["r.1.100"]["stuck_since"], t0)
        # 240s 后 CPU 增加到 2.00s（+1.0s）-> 恢复
        st3 = gate.update_cpu_stuck(hdir, entries, t0 + 240.0, proc_trees={"100": (2.00, [100, 101, 102])})
        self.assertFalse(st3["r.1.100"]["stuck"])
        self.assertIsNone(st3["r.1.100"]["stuck_since"])
        # 节流窗口内不重复调 ps
        cpu_path = gate._cpu_state_path(hdir)
        os.utime(cpu_path, (time.time(), time.time()))
        with mock.patch.object(gate, "_snapshot_proc_trees", side_effect=AssertionError("should not call ps")):
            st_thr = gate.update_cpu_stuck(hdir, entries, time.time() + 0.1, min_interval=2.0)
        self.assertIn("r.1.100", st_thr)
        # ps 失败不误判卡住，保留原状态
        with mock.patch.object(gate, "_snapshot_proc_trees", return_value=None):
            st_fail = gate.update_cpu_stuck(hdir, entries, t0 + 999.0)
        self.assertFalse(st_fail["r.1.100"]["stuck"])
        # 清空 entries 时删除 .cpu
        self.assertEqual(gate.update_cpu_stuck(hdir, [], t0 + 1000.0), {})
        self.assertFalse(os.path.exists(cpu_path))

    def test_memory_of_running_job_counts_compressed_pages(self):
        """内存按真实占用算：ps 的 rss 在内存紧时只剩零头，会把重活看成轻活。"""
        from unittest import mock

        code = "import sys, time; x = bytearray(b'1') * (96 << 20); del x; print('ok', flush=True); time.sleep(900)"
        p = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(p.stdout.close)
        self.procs.append(p)
        self.assertEqual(p.stdout.readline(), "ok\n")
        mem = gate._snapshot_proc_trees([p.pid])[str(p.pid)][2]
        self.assertGreater(mem, 90 << 20)  # 已经释放了，用过的峰值也要算
        self.assertLess(mem, 400 << 20)
        self.assertEqual(gate._peak_footprint([99999999]), 0)  # 刚退出的跳过
        with mock.patch.object(gate.ctypes, "CDLL", side_effect=OSError):
            self.assertIsNone(gate._peak_footprint([p.pid]))  # 读不到就当重活

    def test_running_job_that_turns_out_light_is_tracked(self):
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        mb = 1024 * 1024

        def feed(samples):
            gate.update_cpu_stuck(hdir, [], 0.0)
            return [
                gate._is_entry_lite(gate.update_cpu_stuck(hdir, [("r.1.7", "7")], 1000.0 + t, proc_trees={"7": (cpu, procs, rss * mb)}), "r.1.7")
                for t, cpu, procs, rss in samples
            ]

        # 单线程脚本：满 30 秒才算轻；内存一涨马上收回，之后也不再算
        self.assertEqual(feed([(0, 5, [7], 90), (15, 20, [7], 90), (30, 35, [7], 90), (40, 45, [7], 420), (75, 80, [7], 90)]),
                         [False, False, True, False, False])
        # 用满几个核、内存大、不停起新进程：都照占名额
        self.assertEqual(feed([(0, 0, [7], 90), (30, 90, [7], 90)]), [False, False])
        self.assertEqual(feed([(0, 0, [7], 500), (30, 20, [7], 500)]), [False, False])
        self.assertEqual(feed([(0, 0, [7], 90), (30, 1, [7, 8, 9, 10, 11], 90)]), [False, False])
        # 轻了以后突然用满多核，不等窗口走完就收回
        self.assertEqual(feed([(0, 0, [7], 90), (30, 10, [7], 90), (40, 70, [7], 90)]), [False, True, False])

    def test_light_running_job_frees_its_slot_under_memory_warning(self):
        from unittest import mock

        write_json(self.fake, {"level": 2, "r": 0.9, "load": 0.1, "cpu_idle": 0.9, "out_mb": 0.0, "cap": 5, "cooldown": 0})
        env = {**self._env({"AGY_GATE_LITE_SEC": "0.3", "AGY_GATE_STUCK_SEC": "1", "AGY_GATE_STUCK_CPU": "0.01"})}

        def enter_third(rss_mb):
            running = [self._spawn_owner(), self._spawn_owner()]
            for i, p in enumerate(running):
                gate._atomic_write_json(
                    os.path.join(gate.heavy_dir(self.home), f"r.{i + 1}.{p.pid}"),
                    {"who": f"a{i}", "cmd": "node long.js", "queued_at": 1.0, "started_at": 1.0, "est": 0},
                )
            owner, cpu, box = self._spawn_owner(), [0.0], []

            def trees(roots):
                cpu[0] += 0.05
                return {str(p): (cpu[0], [int(p)], rss_mb * 1024 * 1024) for p in roots}

            with mock.patch.object(gate, "_snapshot_proc_trees", side_effect=trees):
                t = threading.Thread(target=lambda: box.append(gate.enter(owner.pid, "x", home=self.home, env=env)))
                t.start()
                t.join(timeout=120 if rss_mb < 400 else 4)  # 会放行的等到放行，不放行的看 4 秒
                got = list(box)
                helpers.kill_proc(owner)
                t.join(timeout=120)
            for p in running:
                gate.leave(p.pid, home=self.home)
                helpers.kill_proc(p)
            return got

        os.makedirs(gate.heavy_dir(self.home), exist_ok=True)
        self.assertEqual(enter_third(500), [])  # 内存警告时两个名额都占着，第三个等
        self.assertEqual(enter_third(90), [0])  # 在跑的两个其实很轻，放行


HEAVY_SH = os.path.join(helpers.SCRIPTS_DIR, "heavy.sh")


class HeavyShellIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-heavy-home-")
        self.fake = os.path.join(self.home, "fake.json")
        self.procs = []
        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cap": 2, "cooldown": 0})

    def tearDown(self):
        for p in self.procs:
            helpers.kill_proc(p)
        helpers.rmtree_safe(self.home)

    def _env(self, extra=None):
        merged = {"AGY_GATE_FAKE": self.fake, "AGY_GATE_POLL": "0.05"}
        if extra:
            merged.update(extra)
        return helpers.clean_env(self.home, extra=merged)

    def _arrived(self, proc, log, mark):
        """等这条重活排上队（或者已经开跑）。机器忙时固定睡一小会儿不够，先后顺序会乱。"""
        deadline = time.time() + 120
        while time.time() < deadline and proc.poll() is None and gate.ticket(proc.pid, home=self.home) is None:
            if os.path.exists(log):
                with open(log, encoding="utf-8") as f:
                    if mark in f.read().splitlines():
                        break
            time.sleep(0.02)

    @staticmethod
    def _together(log, idx, n):
        """开跑后等到一共有 n 条开跑过（最多 60 秒）再多留 1 秒：并发数不靠睡眠时长碰运气，越过上限的也看得见。"""
        return (
            f'echo "S {idx}" >> {log}; i=0; '
            f'while [ $(grep -c ^S {log}) -lt {n} ] && [ $i -lt 600 ]; do sleep 0.1; i=$((i+1)); done; '
            f'sleep 1; echo "E {idx}" >> {log}'
        )

    def _run_heavy(self, args, extra_env=None, timeout=120):
        return subprocess.run(
            ["zsh", HEAVY_SH, *args],
            env=self._env(extra_env),
            capture_output=True, text=True, timeout=timeout,
        )

    def test_help_does_not_queue(self):
        """只看用法时马上返回：内存再紧也不排队（排队等久了，干活会话的缓存会失效）。"""
        write_json(self.fake, {"level": 4, "r": 0.05, "load": 0.9, "out_mb": 900.0, "cap": 1, "cooldown": 0})
        r = subprocess.run(["zsh", HEAVY_SH, "--help"], env=self._env(), capture_output=True, text=True, timeout=120)
        self.assertEqual((r.returncode, r.stdout[:3]), (0, "用法："), r.stdout + r.stderr)

    def test_heavy_three_jobs_cap_two_fifo(self):
        log = os.path.join(self.home, "events.log")
        procs = []
        for idx in range(3):
            cmd = self._together(log, idx, 2)
            p = subprocess.Popen(
                ["zsh", HEAVY_SH, "sh", "-c", cmd],
                env=self._env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.procs.append(p)
            procs.append(p)
            self._arrived(p, log, f"S {idx}")
        for p in procs:
            out, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, out + err)
        starts = []
        active = 0
        peak = 0
        with open(log, encoding="utf-8") as f:
            for line in f.read().splitlines():
                ev, idx = line.split()
                if ev == "S":
                    starts.append(int(idx))
                    active += 1
                    peak = max(peak, active)
                else:
                    active -= 1
        self.assertEqual(starts, [0, 1, 2])
        self.assertLessEqual(peak, 2)
        self.assertEqual(peak, 2)
        self.assertEqual(gate.snapshot(home=self.home, env=self._env())["running"], 0)
        self.assertEqual(gate.snapshot(home=self.home, env=self._env())["queued"], 0)

    def test_heavy_bad_json_falls_back_to_old_lock(self):
        with open(self.fake, "w", encoding="utf-8") as f:
            f.write("{broken")
        r = self._run_heavy(["sh", "-c", "echo fallback-ok"])
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("fallback-ok", r.stdout)
        self.assertFalse(os.path.exists(os.path.join(self.home, "heavy.lock")))

    def _notes(self, name, text=None):
        path = os.path.join(self.home, name)
        if text is None:
            if not os.path.exists(path):
                return None
            with open(path, encoding="utf-8") as f:
                return f.read()
        with open(path, "a", encoding="utf-8") as f:
            f.write(text)

    def test_heavy_hands_over_unread_notes_first(self):
        """没看过的插话先送到面前，命令不跑；同一段只拦一次，不算进耗时，别的批的、套在里面的不拦。"""
        env = {"AGY_STATE_DIR": self.home, "AGY_BATCH": "b-1"}
        ran = os.path.join(self.home, "ran")
        cmd = ["sh", "-c", f"echo x >> {ran}; exit 3"]
        self._notes("b-1.inbox.md", "\n## 12-26 12:30 from terminal\n\n整套检查不用跑\n")
        r = self._run_heavy(cmd, {**env, "AGY_BATCH": "b-1-web"})
        self.assertEqual((r.returncode, r.stderr), (3, ""), "分身的批次名是自己的，不拿主批的插话拦它")
        self.assertEqual(self._run_heavy(cmd, {**env, "AGY_HEAVY_HELD": "1"}).returncode, 3)
        self.assertEqual(self._run_heavy(cmd).returncode, 3)
        costs = os.path.join(gate.heavy_dir(self.home), "cost.json")
        before = self._notes(costs)
        r = self._run_heavy(cmd, env)
        self.assertEqual((r.returncode, r.stdout), (75, ""))
        self.assertIn("整套检查不用跑", r.stderr)
        self.assertTrue(r.stderr.splitlines()[-1].startswith("这条命令没有执行"), "只看最后几行也知道没跑、去哪看原文")
        self.assertIn("b-1.inbox.md.seen", r.stderr.splitlines()[-1])
        self.assertEqual(len(self._notes("ran")), 6, "没有执行")
        self.assertEqual(self._notes(costs), before)
        self.assertIsNone(self._notes("b-1.inbox.md"))
        r = self._run_heavy(cmd, env)
        self.assertEqual((r.returncode, r.stderr), (3, ""), "同一段不拦第二次")
        self._notes("b-1.inbox.md", "\n## 12-26 12:44 from terminal\n\n死线提前\n")
        r = self._run_heavy(cmd, env)
        self.assertEqual(r.returncode, 75)
        self.assertNotIn("整套检查不用跑", r.stderr, "只给新的")
        self.assertEqual(self._notes("b-1.inbox.md.seen").count("## 12-26"), 2, "都留着给审核看")
        self.assertEqual([n for n in os.listdir(self.home) if n.startswith("b-1.")], ["b-1.inbox.md.seen"])

    def test_heavy_leaves_notes_alone_when_nobody_sees_stderr(self):
        """外层脚本把输出收进日志或丢掉时，打印了也没人看到：照常跑，插话原样留给下一次直接跑的。"""
        env = {"AGY_STATE_DIR": self.home, "AGY_BATCH": "b-1"}
        box = os.path.join(self.home, "b-1.inbox.md")
        text = "\n## 12-26 17:56 from terminal\n\n先提交\n"
        self._notes("b-1.inbox.md", text)
        log = os.path.join(self.home, "check.log")
        for path in (log, os.devnull):
            with open(path, "w", encoding="utf-8") as err:
                r = subprocess.run(["zsh", HEAVY_SH, "sh", "-c", "echo 跑了; exit 3"], env=self._env(env), stdout=subprocess.PIPE, stderr=err, text=True, timeout=120)
            self.assertEqual((r.returncode, r.stdout), (3, "跑了\n"), path)
            self.assertEqual(self._notes("b-1.inbox.md"), text, path)
            self.assertFalse(os.path.exists(box + ".seen"), path)
        self.assertEqual(self._notes("check.log"), "", "也不提醒")
        master, slave = os.openpty()  # agy 跑命令接的是终端
        try:
            r = subprocess.run(["zsh", HEAVY_SH, "echo", "跑了"], env=self._env(env), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=slave, text=True, timeout=120)
            shown = os.read(master, 65536).decode("utf-8")
        finally:
            os.close(slave)
            os.close(master)
        self.assertEqual((r.returncode, r.stdout), (75, ""))
        self.assertIn("先提交", shown)
        self.assertEqual(self._notes("b-1.inbox.md.seen"), text)

    def test_heavy_notes_that_come_while_queued_or_running(self):
        env = {"AGY_STATE_DIR": self.home, "AGY_BATCH": "b-1"}
        box = os.path.join(self.home, "b-1.inbox.md")
        r = self._run_heavy(["sh", "-c", f"echo 新的 > {box}; exit 4"], env)
        self.assertEqual(r.returncode, 4, "跑的时候来的只提醒，退出码不变")
        self.assertIn(f"来了新插话，接着做之前先看：{box}", r.stderr)
        self.assertTrue(os.path.exists(box), "还没给它看过，不能算送到")
        os.remove(box)
        write_json(self.fake, {"level": 4, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cap": 2, "cooldown": 0})
        p = subprocess.Popen(["zsh", HEAVY_SH, "echo", "跑了"], env=self._env(env), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.procs.append(p)
        deadline = time.time() + 120
        while time.time() < deadline and gate.ticket(p.pid, home=self.home) is None:
            time.sleep(0.05)
        self._notes("b-1.inbox.md", "不用跑了\n")
        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cap": 2, "cooldown": 0})
        out, err = p.communicate(timeout=120)
        self.assertEqual((p.returncode, "跑了" in out, "不用跑了" in err), (75, False, True), out + err)
        self.assertIsNone(gate.ticket(p.pid, home=self.home), "名额要还回去")

    def test_heavy_exit_code_passthrough_and_ticket_cleanup(self):
        r = self._run_heavy(["sh", "-c", "exit 7"])
        self.assertEqual(r.returncode, 7, r.stdout + r.stderr)
        hdir = gate.heavy_dir(self.home)
        leftovers = [n for n in os.listdir(hdir) if n.startswith(("w.", "r."))] if os.path.isdir(hdir) else []
        self.assertEqual(leftovers, [])

    def test_heavy_term_while_waiting_cleans_ticket_and_writes_wait_mem(self):
        write_json(self.fake, {"level": 4, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cap": 2, "cooldown": 0})
        rec = helpers.write_rec(self.home, "a1", {"kind": "agy", "batch": "t1"})
        p = subprocess.Popen(
            ["zsh", HEAVY_SH, "echo", "never"],
            env=self._env({"AGY_CODE": "a1"}),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.procs.append(p)
        deadline = time.time() + 120
        while time.time() < deadline:
            if gate.ticket(p.pid, home=self.home) is not None:
                break
            time.sleep(0.05)
        self.assertIsNotNone(gate.ticket(p.pid, home=self.home))
        with open(rec, encoding="utf-8") as f:
            self.assertIn(f"wait=mem:{p.pid}", f.read())
        p.send_signal(signal.SIGTERM)
        p.communicate(timeout=120)
        self.assertIsNone(gate.ticket(p.pid, home=self.home))

    def test_heavy_old_lock_counts_as_one_until_exit(self):
        holder = helpers.spawn_sleeper()
        self.procs.append(holder)
        hl = os.path.join(self.home, "heavy.lock")
        os.makedirs(hl, exist_ok=True)
        with open(os.path.join(hl, "pid"), "w", encoding="utf-8") as f:
            f.write(str(holder.pid))
        with open(os.path.join(hl, "who"), "w", encoding="utf-8") as f:
            f.write("legacy-job")
        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "out_mb": 0.0, "cap": 1, "cooldown": 0})
        p = subprocess.Popen(
            ["zsh", HEAVY_SH, "sh", "-c", "echo after-old"],
            env=self._env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.procs.append(p)
        time.sleep(1.0)
        self.assertIsNone(p.poll(), "旧锁占用时上限 1 必须等待")
        helpers.kill_proc(holder)
        out, err = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 0, out + err)
        self.assertIn("after-old", out)

    def test_heavy_solo_and_nested(self):
        log = os.path.join(self.home, "solo.log")
        # 正常任务在跑时，--solo 必须等
        p1 = subprocess.Popen(
            ["zsh", HEAVY_SH, "sh", "-c", f'echo "S1" >> {log}; sleep 0.5; echo "E1" >> {log}'],
            env=self._env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.procs.append(p1)
        self._arrived(p1, log, "S1")
        p2 = subprocess.Popen(
            ["zsh", HEAVY_SH, "--solo", "sh", "-c", f'echo "S2" >> {log}; sleep 0.4; echo "E2" >> {log}'],
            env=self._env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.procs.append(p2)
        self._arrived(p2, log, "S2")
        # --solo 排队期间，嵌套 AGY_HEAVY_HELD=1 应直通；并且另起一个普通 heavy 要排在 --solo 后或前面
        rn = self._run_heavy(["echo", "nested-ok"], extra_env={"AGY_HEAVY_HELD": "1"})
        self.assertEqual(rn.returncode, 0, rn.stdout + rn.stderr)
        self.assertIn("nested-ok", rn.stdout)

        p1.communicate(timeout=120)
        p2.communicate(timeout=120)
        with open(log, encoding="utf-8") as f:
            events = f.read().splitlines()
        self.assertEqual(events, ["S1", "E1", "S2", "E2"])

        r_empty = self._run_heavy(["--solo"])
        self.assertEqual(r_empty.returncode, 2)

    def test_heavy_e2e_five_concurrent(self):
        # 上限 5，同时提交 8 条：要出现 5 条同时在跑，全程不超过 5 条
        write_json(self.fake, {"level": 1, "r": 0.9, "load": 0.1, "cpu_idle": 0.8, "out_mb": 0.0, "cap": 5, "cooldown": 0})
        log = os.path.join(self.home, "cap5.log")
        procs = []
        for idx in range(8):
            cmd = self._together(log, idx, 5)
            p = subprocess.Popen(
                ["zsh", HEAVY_SH, "sh", "-c", cmd],
                env=self._env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            self.procs.append(p)
            procs.append(p)
        for p in procs:
            out, err = p.communicate(timeout=120)
            self.assertEqual(p.returncode, 0, out + err)
        active = 0
        peak = 0
        with open(log, encoding="utf-8") as f:
            for line in f.read().splitlines():
                ev, _idx = line.split()
                if ev == "S":
                    active += 1
                    peak = max(peak, active)
                else:
                    active -= 1
        self.assertEqual(peak, 5)

    def test_heavy_pty_stdin_closed_and_pipe_preserved(self):
        import pty
        import select

        # 伪终端里 heavy.sh cat 应立刻读到 EOF 结束
        master, slave = pty.openpty()
        try:
            p = subprocess.Popen(
                ["zsh", HEAVY_SH, "cat"],
                stdin=slave, stdout=slave, stderr=slave,
                env=self._env(), close_fds=True,
            )
            os.close(slave)
            slave = -1
            deadline = time.time() + 120
            while p.poll() is None and time.time() < deadline:
                rlist, _, _ = select.select([master], [], [], 0.1)
                if rlist:
                    try:
                        os.read(master, 4096)
                    except OSError:
                        break
            if p.poll() is None:
                p.kill()
                p.wait()
                self.fail("伪终端里 heavy.sh cat 阻塞未退出")
            self.assertEqual(p.returncode, 0)
        finally:
            if slave >= 0:
                os.close(slave)
            os.close(master)

        # 管道输入照样传进去
        rp = subprocess.run(
            ["zsh", HEAVY_SH, "cat"],
            input="hi\n", env=self._env(),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rp.returncode, 0, rp.stderr)
        self.assertEqual(rp.stdout, "hi\n")

    def test_heavy_records_cost_strips_secrets_handles_corrupt_and_exit_codes(self):
        # cost.json 写坏后照常跑
        hdir = gate.heavy_dir(self.home)
        os.makedirs(hdir, exist_ok=True)
        with open(gate.cost_path(self.home), "w", encoding="utf-8") as f:
            f.write("{corrupt")

        # 带环境变量口令执行，验证退出码 0 且口令不写进 cost.json
        r_ok = self._run_heavy(["sh", "-c", "SECRET_TOKEN=topsecret123 echo ok"], extra_env={"AGY_ROOT": self.home})
        self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
        self.assertIn("ok", r_ok.stdout)
        with open(gate.cost_path(self.home), encoding="utf-8") as f:
            raw_cost = f.read()
        self.assertNotIn("topsecret123", raw_cost)
        self.assertTrue(gate.is_light_job(self.home, ["sh", "-c", "echo ok"], home=self.home))

        # 退出码 7、127、143 原样透传
        r7 = self._run_heavy(["sh", "-c", "exit 7"], extra_env={"AGY_ROOT": self.home})
        self.assertEqual(r7.returncode, 7)
        r127 = self._run_heavy(["definitely_missing_cmd_98765"], extra_env={"AGY_ROOT": self.home})
        self.assertEqual(r127.returncode, 127)
        r143 = self._run_heavy(["sh", "-c", "kill -TERM $$"], extra_env={"AGY_ROOT": self.home})
        self.assertEqual(r143.returncode, 143)
        # 127 和 143 不应污染 cost.json
        cost_data = gate.load_cost(self.home)
        self.assertNotIn(gate.cost_key(self.home, ["definitely_missing_cmd_98765"]), cost_data)
        self.assertNotIn(gate.cost_key(self.home, ["sh", "-c", "kill -TERM $$"]), cost_data)

        # 有记录的小活在压力 2 + 独占任务在跑时也能立刻通过 heavy.sh 放行
        write_json(self.fake, {"level": 2, "r": 0.4, "load": 0.5, "out_mb": 0.0, "ncpu": 10, "cap": 1, "cooldown": 999})
        solo_ow = helpers.spawn_sleeper()
        self.procs.append(solo_ow)
        write_json(os.path.join(hdir, f"r.00000000000000000001.{solo_ow.pid}"), {"who": "a1", "cmd": "solo", "solo": True, "why": ""})
        r_fast = self._run_heavy(["sh", "-c", "echo ok"], extra_env={"AGY_ROOT": self.home})
        self.assertEqual(r_fast.returncode, 0, r_fast.stdout + r_fast.stderr)
        self.assertIn("ok", r_fast.stdout)


class QuotaUnitTest(unittest.TestCase):
    def test_parse_and_classify_agy_error(self):
        # 限流三类：RESOURCE_EXHAUSTED、429 / 8、usage limit
        quota_logs = [
            'AGY_ERROR: {"short_error":"boom","status":"RESOURCE_EXHAUSTED","error_code":8,"code_kind":"grpc","retryable":true}\n',
            'AGY_ERROR: {"short_error":"too many requests","status":"HTTP","error_code":429,"code_kind":"http","retryable":true}\n',
            'AGY_ERROR: {"short_error":"5-hour usage limit reached","status":"ERROR","error_code":3,"code_kind":"grpc","retryable":true}\n',
            'AGY_ERROR: {"short_error":"Model rate limited","status":"ERROR","error_code":3}\n',
            'AGY_ERROR: {"short_error":"exhausted your capacity","status":"ERROR","error_code":3}\n',
        ]
        for text in quota_logs:
            with self.subTest(text=text):
                err = gate.parse_agy_error(text)
                self.assertIsNotNone(err)
                self.assertTrue(gate.is_quota_error(err))

        # 真实 UNKNOWN 不算限流
        unknown_log = 'AGY_ERROR: {"short_error":"invalid UTF-8","status":"UNKNOWN","error_code":2,"code_kind":"grpc","retryable":false}\n'
        self.assertFalse(gate.is_quota_error(gate.parse_agy_error(unknown_log)))

        # 日志普通内容出现 429、Rate limited. 不算限流
        noisy_log = "429  if len(items) > 0:\nRate limited. (this is code output)\nRESOURCE_EXHAUSTED in diff\n"
        self.assertIsNone(gate.parse_agy_error(noisy_log))

        # 多条 AGY_ERROR 只认最后一条
        multi_log = quota_logs[0] + unknown_log
        self.assertFalse(gate.is_quota_error(gate.parse_agy_error(multi_log)))

    def test_parse_reset_delay_and_usage_json(self):
        self.assertEqual(gate.parse_reset_delay({"quotaResetDelay": "120s"}), 150)
        self.assertEqual(gate.parse_reset_delay({"short_error": "Quota exhausted, reset in 2m30s"}), 180)
        self.assertEqual(gate.parse_reset_delay({"short_error": "try again in 1 hour, 5 minutes"}), 3930)
        self.assertEqual(gate.parse_reset_delay({"quotaResetDelay": "99999s"}), gate.MAX_BACKOFF)
        self.assertIsNone(gate.parse_reset_delay({"short_error": "Model rate limited"}))

        now = gate._parse_iso_utc("2026-12-21T16:00:00Z")
        usage_payload = json.dumps({
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {
                            "name": "Gemini Models",
                            "buckets": [
                                {"id": "gemini-weekly", "remaining_fraction": 0.8, "reset_time": "2026-12-27T02:36:15Z"},
                                {"id": "gemini-5h", "remaining_fraction": 0.0, "reset_time": "2026-12-21T17:00:00Z"},
                            ],
                        },
                        {
                            "name": "Claude and GPT models",
                            "buckets": [
                                {"id": "3p-weekly", "remaining_fraction": 0.0, "reset_time": "2026-12-22T08:55:58Z"},
                                {"id": "3p-5h", "disabled": True, "remaining_fraction": 0.0, "reset_time": "2026-12-21T18:00:00Z"},
                            ],
                        },
                    ]
                },
            }
        })
        # gemini 模型只看 Gemini Models 组：1 小时 + 30 秒缓冲
        self.assertEqual(gate.parse_usage_reset(usage_payload, model="gemini-helium-xhigh", now=now), 3630)
        # 3p 模型命中 weekly 0%（超过 6 小时封顶）
        self.assertEqual(gate.parse_usage_reset(usage_payload, model="claude-opus-5-5", now=now), gate.MAX_BACKOFF)
        # Gemini 还有余量时不误命中 3p 桶
        usage_ok = json.dumps({
            "command": {
                "name": "usage",
                "data": {
                    "groups": [
                        {"name": "Gemini Models", "buckets": [{"remaining_fraction": 0.5, "reset_time": "2026-12-21T17:00:00Z"}]},
                        {"name": "Claude and GPT models", "buckets": [{"remaining_fraction": 0.0, "reset_time": "2026-12-22T08:55:58Z"}]},
                    ]
                },
            }
        })
        self.assertIsNone(gate.parse_usage_reset(usage_ok, model="gemini-helium-xhigh", now=now))
        self.assertIsNone(gate.parse_usage_reset("{bad json", now=now))

    def test_backoff_progression_and_reset(self):
        t0 = 1000.0
        n1, w1 = gate.backoff_seconds(None, t0)
        self.assertEqual((n1, w1), (1, 120))
        prev = {"at": t0, "until": t0 + w1, "n": n1}
        n2, w2 = gate.backoff_seconds(prev, t0 + 300)
        self.assertEqual((n2, w2), (2, 240))
        # 第 5 次封顶 30 分钟
        prev4 = {"at": t0, "until": t0 + 960, "n": 4}
        self.assertEqual(gate.backoff_seconds(prev4, t0 + 60), (5, 1800))
        self.assertEqual(gate.backoff_seconds({"at": t0, "n": 5}, t0 + 60), (6, 1800))
        # 超过 60 分钟重置为 1
        self.assertEqual(gate.backoff_seconds({"at": t0, "n": 4}, t0 + 3601), (1, 120))
        # 解析到恢复时长时优先用之（封顶 6 小时）
        self.assertEqual(gate.backoff_seconds(None, t0, parsed_delay=600), (1, 600))
        self.assertEqual(gate.backoff_seconds(None, t0, parsed_delay=99999), (1, gate.MAX_BACKOFF))


class QuotaIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-quota-home-")
        self.repo = helpers.make_temp_dir("agy-quota-repo-")
        self.bin_dir = helpers.make_temp_dir("agy-quota-bin-")
        self.state = helpers.init_repo(self.repo)
        self.procs = []

    def tearDown(self):
        for p in self.procs:
            helpers.kill_proc(p)
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)
        helpers.rmtree_safe(self.bin_dir)

    def _write_fake_quota_agy(self):
        script = """#!/usr/bin/env python3
import datetime, json, os, sys
args = sys.argv[1:]
if len(args) >= 1 and args[0] == "usage":
    if os.environ.get("FAKE_USAGE_FAIL"):
        sys.exit(1)
    reset_iso = os.environ.get("FAKE_USAGE_RESET", "")
    if not reset_iso:
        reset_iso = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(minutes=45)).strftime("%Y-%m-%dT%H:%M:%SZ")
    print(json.dumps({
        "command": {
            "name": "usage",
            "data": {
                "groups": [
                    {
                        "name": "Gemini Models",
                        "buckets": [{"id": "gemini-5h", "remaining_fraction": 0.0, "reset_time": reset_iso}],
                    }
                ]
            },
        }
    }))
    sys.exit(0)
mode = os.environ.get("FAKE_MODE", "ok")
if mode == "quota":
    err = os.environ.get("FAKE_ERR_JSON") or json.dumps({
        "short_error": "Model rate limited",
        "status": "RESOURCE_EXHAUSTED",
        "error_code": 8,
        "code_kind": "grpc",
        "retryable": True,
    })
    sys.stderr.write("some noise 429\\n")
    sys.stderr.write("AGY_ERROR: " + err + "\\n")
    sys.stderr.flush()
    sys.exit(3)
if mode == "unknown":
    sys.stderr.write(b"bad\\xffbytes\\n".decode("latin1"))
    sys.stderr.write('AGY_ERROR: {"short_error":"invalid UTF-8","status":"UNKNOWN","error_code":2}\\n')
    sys.stderr.flush()
    sys.exit(3)
conv = "conv-quota-ok"
print(json.dumps({"event": "init", "conversation_id": conv}), flush=True)
print(json.dumps({
    "event": "result",
    "result": {
        "conversation_id": conv,
        "status": "SUCCESS",
        "response": "已完成",
        "usage": {"total_tokens": 50, "input_tokens": 30, "output_tokens": 20, "thinking_tokens": 0, "cache_read_tokens": 0},
    },
}), flush=True)
"""
        helpers.write_exec(os.path.join(self.bin_dir, "agy"), script)

    def _run_batch(self, batch, extra_env=None):
        with open(os.path.join(self.state, f"{batch}.md"), "w", encoding="utf-8") as f:
            f.write("做限流测试\n" + helpers.CASES)
        merged = {"AGY_POLL": "0.1", "AGY_GATE_POLL": "0.1"}
        if extra_env:
            merged.update(extra_env)
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=merged)
        return subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), batch],
            cwd=self.repo, env=env, capture_output=True, text=True, timeout=120,
        )

    def test_scenario_9_forks_respect_quota_wait_and_half(self):
        fake = os.path.join(self.home, "hw.json")
        write_json(fake, {"level": 1, "r": 0.9, "load": 0.1, "out_mb": 0.0, "ncpu": 16, "mem_gb": 64})
        now = time.time()
        # 退避中：上限为 0
        write_json(gate.quota_path(self.home), {"at": now, "until": now + 300, "n": 1, "what": "RESOURCE_EXHAUSTED/8"})
        n_wait, why_wait = gate.forks("auto", home=self.home, env={"AGY_GATE_FAKE": fake, "AGY_MODE": "extreme"}, now=now)
        self.assertEqual(n_wait, 0)
        self.assertIn("quota backoff", why_wait)
        # 刚恢复 30 分钟内：上限减半（extreme 自动上限 16 -> 8）
        n_half, why_half = gate.forks("auto", home=self.home, env={"AGY_GATE_FAKE": fake, "AGY_MODE": "extreme"}, now=now + 400)
        self.assertEqual(n_half, 8)
        self.assertIn("halved", why_half)
        # 过期超过 30 分钟：恢复 16
        n_ok, _ = gate.forks("auto", home=self.home, env={"AGY_GATE_FAKE": fake, "AGY_MODE": "extreme"}, now=now + 2200)
        self.assertEqual(n_ok, 16)

    def test_scenario_10_quota_error_creates_marker_and_uses_usage_probe(self):
        self._write_fake_quota_agy()
        r = self._run_batch("q1", extra_env={"FAKE_MODE": "quota"})
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("这是限流不是出错", r.stdout)
        self.assertIn("现在 --resume q1 会自动等到点再开始", r.stdout)
        q = gate.read_quota(self.home)
        self.assertIsNotNone(q)
        self.assertEqual(q["what"], "RESOURCE_EXHAUSTED/8")
        # 假 agy usage --json 报 45 分钟后重置，应 > 40 分钟
        self.assertGreater(q["until"] - q["at"], 40 * 60)
        with open(os.path.join(self.home, "runs", "a1.rec"), encoding="utf-8") as f:
            self.assertIn("err=RESOURCE_EXHAUSTED/8", f.read())

        # agy usage --json 失败时回退 2 分钟递增（保留 q.at、把 until 调到过去，累加到 n=2 -> 4 分钟）
        q_past = gate.read_quota(self.home)
        gate._atomic_write_json(gate.quota_path(self.home), {"at": time.time(), "until": time.time() - 10, "n": 1, "what": "RESOURCE_EXHAUSTED/8"})
        r2 = self._run_batch("q2-fb", extra_env={"FAKE_MODE": "quota", "FAKE_USAGE_FAIL": "1"})
        self.assertEqual(r2.returncode, 3, r2.stdout + r2.stderr)
        q2 = gate.read_quota(self.home)
        self.assertEqual(q2["n"], 2)
        self.assertEqual(int(q2["until"] - q2["at"]), 240)
        self.assertIsNotNone(q_past)

        # 真实 UNKNOWN 错误不写限流标记，但仍记录 err=UNKNOWN/2
        gate.clear_quota(self.home)
        ru = self._run_batch("q-unk", extra_env={"FAKE_MODE": "unknown"})
        self.assertEqual(ru.returncode, 3, ru.stdout + ru.stderr)
        self.assertNotIn("这是限流不是出错", ru.stdout)
        self.assertIsNone(gate.read_quota(self.home))
        with open(os.path.join(self.home, "runs", "a3.rec"), encoding="utf-8") as f:
            rec_txt = f.read()
        self.assertIn("err=UNKNOWN/2", rec_txt)

    def test_quota_wait_before_dir_lock_and_clears_on_zero(self):
        import activity  # noqa: E402
        from unittest import mock

        self._write_fake_quota_agy()
        now = time.time()
        until = int(now + 6.0)
        write_json(gate.quota_path(self.home), {"at": int(now), "until": until, "n": 1, "what": "RESOURCE_EXHAUSTED/8"})
        with open(os.path.join(self.state, "qw1.md"), "w", encoding="utf-8") as f:
            f.write("限流等待测试\n" + helpers.CASES)
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"AGY_POLL": "0.1", "AGY_GATE_POLL": "0.1", "FAKE_MODE": "ok"})
        p = subprocess.Popen(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-run.sh"), "qw1"],
            cwd=self.repo, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        self.procs.append(p)
        deadline = time.time() + 120
        rec_path = os.path.join(self.home, "runs", "a1.rec")
        saw_wait = False
        while time.time() < deadline:
            if os.path.exists(rec_path):
                with open(rec_path, encoding="utf-8") as f:
                    txt = f.read()
                if "wait=quota:" in txt:
                    saw_wait = True
                    # 此时应还没拿目录锁，且 waiting_for 识别为「限流退避中，HH:MM 再开始」
                    locks_dir = os.path.join(self.home, "locks")
                    root_locks = [x for x in os.listdir(locks_dir) if x.startswith("root-")] if os.path.isdir(locks_dir) else []
                    self.assertEqual(root_locks, [])
                    import session
                    rdict = session.load(rec_path)
                    with mock.patch.object(activity, "RUNS", os.path.join(self.home, "runs")):
                        wf = activity.waiting_for(rdict)
                    self.assertIn("quota backoff, resuming at ", wf)
                    break
            time.sleep(0.05)
        self.assertTrue(saw_wait, "未看到 wait=quota: 状态")
        out, err = p.communicate(timeout=120)
        self.assertEqual(p.returncode, 0, out + err)
        # 成功后限流标记应被删掉
        self.assertIsNone(gate.read_quota(self.home))


if __name__ == "__main__":
    unittest.main()
