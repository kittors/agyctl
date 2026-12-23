"""实时并发与每分钟模型请求走势测试（跨分钟、分身重叠、进程没了没写 end、续接会话大编号与缓存）。"""
import json
import os
import sys
import unittest

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import metrics  # noqa: E402


class MetricsTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-metrics-")
        self.runs_dir = os.path.join(self.home, "runs")
        os.makedirs(self.runs_dir, exist_ok=True)
        metrics.clear_cache()

    def tearDown(self):
        metrics.clear_cache()
        helpers.rmtree_safe(self.home)

    def _write_steps(self, code, items):
        path = os.path.join(self.runs_dir, f"{code}.steps")
        with open(path, "w", encoding="utf-8") as f:
            for it in items:
                f.write(json.dumps(it, ensure_ascii=False) + "\n")

    def test_concurrency_overlap_cross_minute_and_gone(self):
        # 固定当前整分：1700000040（1700000040 // 60 = 28333334，桶 59 为 [1700000040, 1700000099]）
        base = (1700000000 // 60) * 60
        now = base + 30  # 当前分钟内第 30 秒，桶 59 = base..base+59
        runs = [
            # a1 负责人跨 3 分钟：[base-120, base+30] 仍在跑
            {"code": "a1", "kind": "agy", "role": "lead", "st": "running", "run": base - 120, "start": base - 125},
            # a2 分身在桶 58（base-60..base-1）与 a1 重叠
            {"code": "a2", "kind": "agy", "role": "worker", "parent": "a1", "st": "done", "run": base - 50, "end": base - 10},
            # a3 在桶 57（base-120..base-61）前半段跑完，a4 在后半段才启动，同一分钟内最大并发为 2（a1+a3 或 a1+a4）而非 3
            {"code": "a3", "kind": "agy", "role": "lead", "st": "done", "run": base - 110, "end": base - 95},
            {"code": "a4", "kind": "agy", "role": "lead", "st": "done", "run": base - 85, "end": base - 70},
            # a5 进程没了又没写 end：只算到最后一步（base-300），绝不算到现在
            {"code": "a5", "kind": "agy", "role": "lead", "st": "gone", "run": base - 360, "start": base - 360},
            # c1 codex 出方案不计入并发
            {"code": "c1", "kind": "codex", "role": "codex", "st": "running", "run": base - 120, "start": base - 120},
            # a6 排队中未跑不计入当前并发
            {"code": "a6", "kind": "agy", "role": "lead", "st": "queued", "start": base - 5},
        ]
        self._write_steps("a5", [{"i": "1", "t": base - 300, "d": "read_file x"}])
        res = metrics.compute_metrics(runs, now=now, runs_dir=self.runs_dir, minutes=60)
        self.assertEqual(res["cur_conc"], 1)
        self.assertEqual(res["conc_series"][59], 1)  # 仅 a1
        self.assertEqual(res["conc_series"][58], 2)  # a1 + a2 分身重叠
        self.assertEqual(res["conc_series"][57], 2)  # a1 + (a3 与 a4 不重叠)
        self.assertEqual(res["conc_series"][54], 1)  # a5 最后一步在 base-300（桶 54）
        self.assertEqual(res["conc_series"][55], 0)  # a5 未延展到现在
        self.assertEqual(res["max_conc"], 2)

    def test_requests_from_step_gaps_including_resumed_session(self):
        base = (1700000000 // 60) * 60
        now = base + 50
        runs = [
            {"code": "a1", "kind": "agy", "role": "lead", "st": "running", "run": base - 120},
            {"code": "c1", "kind": "codex", "role": "codex", "st": "running", "run": base - 120},
        ]
        # 续接会话大编号：第一步 120（不算），122（隔开 -> +1，在 base-60 桶 58），
        # 123（连续 -> 不算），125（隔开 -> +1，在 base+10 桶 59 且在近 60s 内），
        # 127（隔开 -> +1，在 base+40 桶 59 且在近 60s 内）；同时 125 的结束行晚到不影响顺序
        self._write_steps("a1", [
            {"i": "120", "t": base - 100, "d": "read_file a.py"},
            {"i": "120", "e": base - 99, "o": "10 lines, 100 bytes"},
            {"i": "122", "t": base - 50, "d": "edit_file a.py"},
            {"i": "123", "t": base - 40, "d": "read_file b.py"},
            {"i": "125", "t": base + 10, "d": "$ pytest"},
            {"i": "127", "t": base + 40, "d": "$ git status"},
            {"i": "125", "e": base + 41, "o": "OK"},
        ])
        # codex 的步骤不算
        self._write_steps("c1", [
            {"i": "1", "t": base + 5, "d": "read_file x"},
            {"i": "5", "t": base + 15, "d": "read_file y"},
        ])
        res = metrics.compute_metrics(runs, now=now, runs_dir=self.runs_dir, minutes=60)
        self.assertEqual(res["req_series"][58], 1)
        self.assertEqual(res["req_series"][59], 2)
        self.assertEqual(res["cur_req"], 2)  # base+10 与 base+40 在 [now-60, now] 内；base-50 不在
        self.assertEqual(res["max_req"], 2)
        # 缓存生效：再调用一次结果一致且直接命中
        res2 = metrics.compute_metrics(runs, now=now, runs_dir=self.runs_dir, minutes=60)
        self.assertEqual(res2["req_series"], res["req_series"])
        self.assertEqual(len(res["recent_steps"]["a1"]), 5)

    def test_sparkline_bounds(self):
        self.assertEqual(metrics.sparkline([], width=10), " " * 10)
        self.assertEqual(metrics.sparkline([0, 0, 0], width=3), "   ")
        s = metrics.sparkline([0, 1, 2, 4], width=4)
        self.assertEqual(len(s), 4)
        self.assertEqual(s[0], " ")
        self.assertEqual(s[-1], "▇")
        self.assertNotIn("█", s)


if __name__ == "__main__":
    unittest.main()
