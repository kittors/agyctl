"""agyctl TUI 全量测试：纯函数交互、极端排版矩阵、中文无多余英文、300 条记录、pty 双方向键编码与彩色截图。"""
import codecs
import fcntl
import json
import os
import pty
import re
import select
import struct
import subprocess
import sys
import termios
import time
import unittest
from unittest import mock

from tests import helpers
from tests import shot_html
from tests import test_i18n

sys.path.insert(0, helpers.SCRIPTS_DIR)
import activity  # noqa: E402
import i18n  # noqa: E402
import session  # noqa: E402
import settings  # noqa: E402
import status  # noqa: E402
import tui  # noqa: E402

AGYCTL = os.path.join(helpers.SCRIPTS_DIR, "agyctl")

# 固定本地时间：2026-12-22 09:20:00
WAIT = 120  # 等画面出现的上限（秒）：正常一两秒就到，只在机器很忙或真出错时才等这么久
BASE_NOW = time.mktime((2026, 12, 22, 9, 20, 0, 0, 0, -1))


def _ts(y, m, d, hh, mm):
    return int(time.mktime((y, m, d, hh, mm, 0, 0, 0, -1)))


def make_realistic_data(now=BASE_NOW, n_history=38, include_extreme=False):
    sessions = {
        "7c1e9a20-0000-0000-0000-000000000001": {"group": "7c1e9a20-0000-0000-0000-000000000001", "host": "7c1e9a20", "kind": "", "client": "claude"},
        "2f8b4c61-0000-0000-0000-000000000002": {"group": "7c1e9a20-0000-0000-0000-000000000001", "host": "2f8b4c61", "kind": "side", "client": "claude"},
        "9f8e7d6c-0000-0000-0000-000000000003": {"group": "9f8e7d6c-0000-0000-0000-000000000003", "host": "9f8e7d6c", "kind": "", "client": "codex"},
    }
    runs = [
        {
            "code": "a62", "kind": "agy", "role": "lead", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001", "by": "2f8b4c61-0000-0000-0000-000000000002", "via": "side",
            "batch": "登录页改版", "proj": "pixel/bots-m1", "st": "running",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(int(now - 720)), "run": str(int(now - 720)), "last": int(now - 10),
        },
        {
            "code": "a63", "kind": "agy", "role": "worker", "parent": "a62", "name": "backend", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": "login-backend", "proj": "pixel/bots-m1", "st": "running",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(int(now - 480)), "run": str(int(now - 480)), "last": int(now - 5),
        },
        {
            "code": "a64", "kind": "agy", "role": "worker", "parent": "a62", "name": "ui", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": "login-ui", "proj": "pixel/bots-m1", "st": "running",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(int(now - 450)), "run": str(int(now - 450)), "last": int(now - 8),
        },
        {
            "code": "a65", "kind": "agy", "role": "lead", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": "文档整理", "proj": "site", "st": "queued",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(int(now - 20)), "last": int(now - 20),
        },
        {
            "code": "c46", "kind": "codex", "role": "codex", "client": "codex",
            "group": "9f8e7d6c-0000-0000-0000-000000000003",
            "batch": "concurrency", "proj": "pixel", "st": "running",
            "model": "clirelay/gpt-6.3-astra", "effort": "ultra",
            "start": str(int(now - 180)), "run": str(int(now - 180)), "last": int(now - 3),
        },
        {
            "code": "a61", "kind": "agy", "role": "lead", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": "multi-1", "proj": "agy-skill", "st": "done", "rc": "0", "tokens": "342210",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(_ts(2026, 12, 22, 8, 58)), "run": str(_ts(2026, 12, 22, 8, 58)),
            "end": str(_ts(2026, 12, 22, 9, 7)), "last": _ts(2026, 12, 22, 9, 7),
        },
        {
            "code": "a59", "kind": "agy", "role": "lead", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": "en-1", "proj": "agy-skill", "st": "done", "rc": "137", "stopped": "1", "tokens": "",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(_ts(2026, 12, 22, 6, 46)), "run": str(_ts(2026, 12, 22, 6, 46)),
            "end": str(_ts(2026, 12, 22, 8, 43)), "last": _ts(2026, 12, 22, 8, 43),
        },
        {
            "code": "a58", "kind": "agy", "role": "lead", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": "bad-build", "proj": "pixel", "st": "done", "rc": "1", "tokens": "8432",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(_ts(2026, 12, 22, 8, 10)), "run": str(_ts(2026, 12, 22, 8, 10)),
            "end": str(_ts(2026, 12, 22, 8, 12)), "last": _ts(2026, 12, 22, 8, 12),
        },
        {
            "code": "a26", "kind": "agy", "role": "lead", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": "bots-edit-1", "proj": "pixel/bots-m1", "st": "done", "rc": "0", "tokens": "1087292",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(_ts(2026, 12, 21, 21, 41)), "run": str(_ts(2026, 12, 21, 21, 41)),
            "end": str(_ts(2026, 12, 21, 22, 19)), "last": _ts(2026, 12, 21, 22, 19),
        },
        {
            "code": "a27", "kind": "agy", "role": "worker", "parent": "a26", "name": "backend", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": "bots-edit-1-backend", "proj": "pixel/bots-m1", "st": "done", "rc": "0", "tokens": "431638",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(_ts(2026, 12, 21, 21, 45)), "run": str(_ts(2026, 12, 21, 21, 45)),
            "end": str(_ts(2026, 12, 21, 21, 59)), "last": _ts(2026, 12, 21, 21, 59),
        },
        {
            "code": "a28", "kind": "agy", "role": "worker", "parent": "a26", "name": "ui", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": "bots-edit-1-ui", "proj": "pixel/bots-m1", "st": "done", "rc": "0", "tokens": "516541",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(_ts(2026, 12, 21, 21, 45)), "run": str(_ts(2026, 12, 21, 21, 45)),
            "end": str(_ts(2026, 12, 21, 21, 58)), "last": _ts(2026, 12, 21, 21, 58),
        },
    ]

    if include_extreme:
        long_zh = "超长中文任务名称测试截断对齐不要出现半个汉字并且带组合字符与控制码和标点符号收尾" * 2
        runs.append({
            "code": "a12345", "kind": "agy", "role": "lead", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": f"🚀🔥 \x1b[31m{long_zh[:60]}\x1b[0m\te\u0301", "proj": "very/long/nested/project/path/name",
            "st": "done", "rc": "0", "tokens": "120000000",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(_ts(2026, 12, 15, 0, 0)), "run": str(_ts(2026, 12, 15, 0, 0)),
            "end": str(_ts(2026, 12, 20, 3, 45)), "last": _ts(2026, 12, 20, 3, 45),
        })
        runs.append({
            "code": "a12346", "kind": "agy", "role": "lead", "client": "claude",
            "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": "需要回答的问题", "proj": "site", "st": "done", "rc": "0", "ask": "1", "tokens": "12345",
            "model": "gemini-helium-xhigh", "effort": "xhigh",
            "start": str(_ts(2026, 12, 20, 10, 0)), "run": str(_ts(2026, 12, 20, 10, 0)),
            "end": str(_ts(2026, 12, 20, 10, 16)), "last": _ts(2026, 12, 20, 10, 16),
        })

    for i in range(n_history):
        end_t = _ts(2026, 12, 21, 20, 0) - i * 1800
        start_t = end_t - (180 + (i % 9) * 120)
        is_cx = (i % 7 == 0)
        code = f"{'c' if is_cx else 'a'}{100 + i}"
        runs.append({
            "code": code, "kind": "codex" if is_cx else "agy", "role": "codex" if is_cx else "lead",
            "client": "claude", "group": "7c1e9a20-0000-0000-0000-000000000001",
            "batch": f"历史批次-{i}" if i % 2 == 0 else f"release-fix-{i}",
            "proj": ("agy-skill", "pixel", "site", "mygo")[i % 4],
            "st": "done", "rc": "0" if i % 11 != 0 else "1",
            "tokens": str(12000 + i * 25000),
            "model": "gemini-helium-xhigh" if not is_cx else "clirelay/gpt-6.3-astra",
            "effort": "xhigh",
            "start": str(start_t), "run": str(start_t), "end": str(end_t), "last": end_t,
        })

    # 一条超过 7 天的老记录（不应出现在最近完成里）
    runs.append({
        "code": "a999", "kind": "agy", "role": "lead", "client": "claude",
        "group": "7c1e9a20-0000-0000-0000-000000000001",
        "batch": "ancient-job", "proj": "old", "st": "done", "rc": "0", "tokens": "5000",
        "start": str(int(now - 9 * 86400)), "run": str(int(now - 9 * 86400)),
        "end": str(int(now - 8 * 86400)), "last": int(now - 8 * 86400),
    })

    groups = status._grouped(runs, sessions)
    runs_data = {
        "now": now,
        "sessions": sessions,
        "runs": runs,
        "groups": groups,
        "footer": {
            "heavy": "2 running · 1 queued",
            "running": 2,
            "queued": 1,
            "cap": 3,
            "fork_cap": 4,
            "mode": "balanced",
            "mode_label": "balanced",
            "pressure": "2",
            "quota": None,
            "old_lock": "",
        },
    }
    settings_data = {
        "ok": True,
        "root": "/fake/repo",
        "state": "/fake/repo/.agy",
        "warning": "",
        "items": [
            {
                "alias": s["alias"],
                "key": s["key"],
                "value": (
                    "zh" if s["key"] == "AGY_LANG"
                    else ("gemini-helium-xhigh" if s["key"] == "AGY_WORKER_MODEL" else s["default"])
                ),
                "source": (
                    "global" if s["key"] in ("AGY_LANG", "AGY_MODE")
                    else ("project" if s["key"] == "AGY_WORKER_EFFORT" else ("env" if s["key"] == "AGY_PLANNER_MODEL" else "default"))
                ),
                "default": s["default"],
                "machine": bool(s.get("machine")),
                "desc": s["desc"],
            }
            for s in settings.SPECS
        ],
        "boss_last": {},
    }
    return now, runs_data, settings_data


SAMPLE_REPORT_MD = """# 群聊编辑改版汇报

本次完成 **群聊编辑** 的后端与界面改动，相关接口见 [设计文档](https://example.com/design) 与 `internal/store/store.go`。

## 主要改动

- 后端新增群聊标题与成员编辑接口，并补充参数校验和错误处理逻辑，确保长文本与边界输入稳定工作。
- 界面支持行内修改和快捷键保存，保持中文和英文的排版对齐与清爽留白，避免遮挡。

## 验证结果

| 模块 | 用例数 | 结果 |
| --- | --- | --- |
| store | 24 | 通过 |
| handler | 18 | 通过 |
| frontend | 12 | 通过 |

```bash
go test ./internal/store/... ./internal/app/...
```

所有检查已通过，可以提交验收。
"""


def sample_detail_meta(lang="zh"):
    return {
        "doc_path": "/fake/repo/.agy/bots-edit-1.out.md",
        "doc_text": SAMPLE_REPORT_MD,
        "doc_preview": "群聊编辑的后端和界面都做完了，接口和前端交互已验证。",
        "brief_path": "/fake/repo/.agy/bots-edit-1.md",
        "ask_path": "",
        "inbox_path": "",
        "has_log": True,
        "log_path": "/fake/repo/.agy/bots-edit-1.log",
        "latest_step": "正在跑测试" if lang == "zh" else "running tests",
    }


def feed(state, *events):
    all_actions = []
    for ev in events:
        state, acts = tui.handle_event(state, ev)
        all_actions.extend(acts)
    return state, all_actions


def key_ev(k):
    return {"type": "key", "key": k}


class VT:
    """完整 VT100/ANSI 终端模拟器（来自 ui1_vt.py），用于核对 pty 真实字节流与画面函数逐行一致。"""

    def __init__(self, R, C):
        self.R, self.C = R, C
        self.g = [[" "] * C for _ in range(R)]
        self.y = self.x = 0
        self.top, self.bot = 0, R - 1
        self.buf = ""
        self.last = " "
        self.unk = set()
        self.sv = (0, 0)

    def blank(self, y, a, b):
        for i in range(max(a, 0), min(b, self.C)):
            self.g[y][i] = " "

    def put(self, ch):
        w = tui.char_width(ch)
        if w == 0:
            return
        if self.x + w > self.C:
            self.x = 0
            self.nl()
        if self.g[self.y][self.x] == "" and self.x > 0:
            self.g[self.y][self.x - 1] = " "
        self.g[self.y][self.x] = ch
        if w == 2 and self.x + 1 < self.C:
            self.g[self.y][self.x + 1] = ""
        nx = self.x + w
        if nx < self.C and self.g[self.y][nx] == "":
            self.g[self.y][nx] = " "
        self.x = nx
        self.last = ch

    def nl(self):
        if self.y == self.bot:
            self.scroll(1)
        elif self.y < self.R - 1:
            self.y += 1

    def scroll(self, n):
        for _ in range(abs(n)):
            if n > 0:
                self.g.pop(self.top)
                self.g.insert(self.bot, [" "] * self.C)
            else:
                self.g.pop(self.bot)
                self.g.insert(self.top, [" "] * self.C)

    def feed(self, t):
        self.buf += t
        i = 0
        b = self.buf
        while i < len(b):
            c = b[i]
            if c == "\x1b":
                if i + 1 >= len(b):
                    break
                n = b[i + 1]
                if n == "[":
                    m = re.compile(r"\x1b\[([0-9;?>=!]*)([ -/]*)([@-~])").match(b, i)
                    if not m:
                        break
                    self.csi(m.group(1), m.group(3))
                    i = m.end()
                    continue
                if n == "]":
                    m = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)").match(b, i)
                    if not m:
                        break
                    i = m.end()
                    continue
                if n in "()*+":
                    if i + 2 >= len(b):
                        break
                    i += 3
                    continue
                if n == "7":
                    self.sv = (self.y, self.x)
                elif n == "8":
                    self.y, self.x = self.sv
                elif n == "M":
                    if self.y == self.top:
                        self.scroll(-1)
                    else:
                        self.y -= 1
                i += 2
                continue
            if c == "\r":
                self.x = 0
            elif c == "\n":
                self.nl()
            elif c == "\b":
                self.x = max(0, self.x - 1)
            elif c == "\t":
                self.x = min(self.C - 1, (self.x // 8 + 1) * 8)
            elif c >= " ":
                self.put(c)
            i += 1
        self.buf = b[i:]

    def csi(self, p, f):
        if p.startswith("?") or f in "mhlntcq":
            return
        a = [int(v) if v.isdigit() else 0 for v in p.split(";")] if p else [0]
        n = a[0] or 1
        if f in "Hf":
            self.y = min(self.R - 1, (a[0] or 1) - 1)
            self.x = min(self.C - 1, ((a[1] if len(a) > 1 else 1) or 1) - 1)
        elif f in ("G", "`"):
            self.x = min(self.C - 1, n - 1)
        elif f == "d":
            self.y = min(self.R - 1, n - 1)
        elif f == "A":
            self.y = max(0, self.y - n)
        elif f == "B":
            self.y = min(self.R - 1, self.y + n)
        elif f == "C":
            self.x = min(self.C - 1, self.x + n)
        elif f == "D":
            self.x = max(0, self.x - n)
        elif f == "J":
            m = a[0]
            if m == 0:
                self.blank(self.y, self.x, self.C)
                for y in range(self.y + 1, self.R):
                    self.blank(y, 0, self.C)
            elif m == 1:
                self.blank(self.y, 0, self.x + 1)
                for y in range(self.y):
                    self.blank(y, 0, self.C)
            else:
                for y in range(self.R):
                    self.blank(y, 0, self.C)
        elif f == "K":
            self.blank(self.y, *((self.x, self.C) if a[0] == 0 else (0, self.x + 1) if a[0] == 1 else (0, self.C)))
        elif f == "X":
            self.blank(self.y, self.x, self.x + n)
        elif f == "b":
            for _ in range(n):
                self.put(self.last)
        elif f == "@":
            r = self.g[self.y]
            r[self.x : self.x] = [" "] * n
            del r[self.C :]
        elif f == "P":
            r = self.g[self.y]
            del r[self.x : self.x + n]
            r += [" "] * (self.C - len(r))
        elif f == "L":
            for _ in range(n):
                self.g.pop(self.bot)
                self.g.insert(self.y, [" "] * self.C)
        elif f == "M":
            for _ in range(n):
                self.g.pop(self.y)
                self.g.insert(self.bot, [" "] * self.C)
        elif f == "S":
            self.scroll(n)
        elif f == "T":
            self.scroll(-n)
        elif f == "r":
            self.top = (a[0] or 1) - 1
            self.bot = ((a[1] if len(a) > 1 else 0) or self.R) - 1
            self.y = self.x = 0
        else:
            self.unk.add(f)

    def lines(self):
        return ["".join(r).rstrip() for r in self.g]

    def text(self):
        return "\n".join(self.lines())


def assert_grid_invariants(testcase, grid, h, w, label):
    testcase.assertEqual(grid.size(), (h, w), label)
    for y in range(h):
        testcase.assertEqual(grid.row_width(y), w, f"{label} row {y} width mismatch: {grid.row_text(y)!r}")
        row = grid.cells[y]
        for x, (ch, st) in enumerate(row):
            testcase.assertNotIn(st, ("bar", "selected", "tab_active"), f"{label} legacy reverse style used")
            if ch == "":
                testcase.assertGreater(x, 0, f"{label} orphan cont cell at ({y},{x})")
                testcase.assertEqual(tui.char_width(row[x - 1][0]), 2, f"{label} invalid cont cell at ({y},{x})")
            elif tui.char_width(ch) == 2:
                testcase.assertLess(x + 1, w, f"{label} wide char overflows right edge at ({y},{x})")
                testcase.assertEqual(row[x + 1][0], "", f"{label} missing cont cell at ({y},{x})")


class TuiLogicTest(unittest.TestCase):
    def setUp(self):
        self.tmp_home = helpers.make_temp_dir("agy-tui-logic-")
        self.patchers = [
            mock.patch.object(activity, "RUNS", os.path.join(self.tmp_home, "runs")),
            mock.patch.object(status, "HOME", self.tmp_home),
            mock.patch.object(status, "RUNS", os.path.join(self.tmp_home, "runs")),
            mock.patch.object(session, "HOME", self.tmp_home),
        ]
        for p in self.patchers:
            p.start()
        self.now, self.rd, self.sd = make_realistic_data()
        self.state = tui.new_state(runs_data=self.rd, settings_data=self.sd, now=self.now, width=100, height=20, lang="zh", only_live=False)

    def tearDown(self):
        for p in self.patchers:
            p.stop()
        helpers.rmtree_safe(self.tmp_home)

    def test_default_only_live_and_toggle_a_and_finish_in_detail(self):
        # 默认只显示在跑的（无「正在跑」「最近完成」小标题，无用量/结束时间列）
        st = tui.new_state(runs_data=self.rd, settings_data=self.sd, now=self.now, width=100, height=24, lang="zh")
        self.assertTrue(st["only_live"])
        rows = st["rows"]
        self.assertFalse(any(r["kind"] == "section" for r in rows))
        codes = [r["code"] for r in rows if r["selectable"]]
        self.assertIn("a62", codes)
        self.assertIn("a63", codes)
        self.assertIn("c46", codes)
        self.assertNotIn("a26", codes)
        self.assertNotIn("a61", codes)
        g = tui.StyledGrid(24, 100)
        tui.render(st, g)
        txt = g.text()
        self.assertNotIn("正在跑\n", txt)
        self.assertNotIn("最近完成", txt)
        self.assertNotIn("万", txt)
        self.assertNotIn("昨天", txt)

        # 空闲（无在跑任务，但有历史）显示「现在没有在跑的任务。」和引导行
        idle_runs = [r for r in self.rd["runs"] if r["st"] not in status.LIVE]
        idle_rd = dict(self.rd, runs=idle_runs, groups=status._grouped(idle_runs, self.rd["sessions"]))
        st_idle = tui.new_state(runs_data=idle_rd, settings_data=self.sd, now=self.now, width=100, height=24, lang="zh")
        gi = tui.StyledGrid(24, 100)
        tui.render(st_idle, gi)
        self.assertIn("现在没有在跑的任务。", gi.text())
        self.assertIn("就能派活", gi.text())

        # 按 a 临时展开最近 7 天做完的，再按 a 收起
        st_all, _ = feed(st, key_ev("a"))
        self.assertFalse(st_all["only_live"])
        self.assertIn("a26", [r["code"] for r in st_all["rows"] if r["selectable"]])
        self.assertTrue(any(r["kind"] == "section" for r in st_all["rows"]))
        st_back, _ = feed(st_all, key_ev("a"))
        self.assertTrue(st_back["only_live"])
        self.assertNotIn("a26", [r["code"] for r in st_back["rows"] if r["selectable"]])

        # 开着详情页时任务刚好做完：详情页留着变成做完的样子；Esc 回列表后它不在了，选中项落到相邻一行
        live_codes = [r["code"] for r in st["rows"] if r["selectable"]]
        self.assertGreaterEqual(len(live_codes), 3)
        # 选没有在跑分身的任务（或将它和分身一并标为已完成）
        watch_code = "a65"
        w_idx = live_codes.index(watch_code)
        expected_neighbor = live_codes[w_idx - 1] if w_idx > 0 else live_codes[w_idx + 1]
        s_det, _ = feed(dict(st, selected_code=watch_code), {"type": "detail_data", "code": watch_code, "meta": {"has_log": True, "latest_step": "正在跑测试"}})
        self.assertEqual(s_det["overlay"]["type"], "detail")
        fin_runs = [
            dict(r, st="done", rc="0", end=str(int(self.now)), tokens="12345") if r["code"] == watch_code else r
            for r in self.rd["runs"]
        ]
        fin_rd = dict(self.rd, runs=fin_runs, groups=status._grouped(fin_runs, self.rd["sessions"]))
        s_fin, acts = feed(s_det, {"type": "data", "runs_data": fin_rd, "now": self.now + 2})
        self.assertEqual(s_fin["overlay"]["type"], "detail")
        self.assertEqual(s_fin["overlay"]["code"], watch_code)
        self.assertTrue(any(a["type"] == "open_detail" and a.get("refresh_in_place") and a["code"] == watch_code for a in acts))
        s_fin, _ = feed(s_fin, {"type": "detail_data", "code": watch_code, "refresh_in_place": True, "meta": sample_detail_meta("zh")})
        self.assertEqual(s_fin["overlay"]["type"], "detail")
        self.assertEqual(s_fin["overlay"]["run"]["st"], "done")
        # Esc 返回列表后，该任务消失且选中相邻行
        s_ret, _ = feed(s_fin, key_ev("ESC"))
        self.assertIsNone(s_ret["overlay"])
        ret_codes = [r["code"] for r in s_ret["rows"] if r["selectable"]]
        self.assertNotIn(watch_code, ret_codes)
        self.assertIn(s_ret["selected_code"], (expected_neighbor, live_codes[w_idx + 1] if w_idx + 1 < len(live_codes) else expected_neighbor))

    def test_msg_clears_on_key_and_3s_and_no_all_shown_outside_tasks(self):
        st = tui.new_state(runs_data=self.rd, settings_data=self.sd, now=self.now, width=100, height=24, lang="zh")
        s, _ = feed(st, key_ev("a"))
        self.assertIn("已显示近 7 天做完的任务。", s["message"])
        # 标题在任务页显示「含近 7 天已完成」
        g_tasks = tui.StyledGrid(24, 100)
        tui.render(s, g_tasks)
        self.assertIn("含近 7 天已完成", g_tasks.row_text(0))
        # 按下一个键（Tab）立刻清掉提示，且设置页标题不含「含近 7 天已完成」
        s_tab, _ = feed(s, key_ev("TAB"))
        self.assertEqual(s_tab["message"], "")
        g_set = tui.StyledGrid(24, 100)
        tui.render(s_tab, g_set)
        self.assertNotIn("含近 7 天已完成", g_set.row_text(0))
        # 3 秒超时自动消失（不按键）
        s2, _ = feed(st, key_ev("a"))
        self.assertTrue(s2["message"])
        s2, _ = feed(s2, {"type": "tick", "now": self.now + 2.5})
        self.assertTrue(s2["message"])
        s2, _ = feed(s2, {"type": "tick", "now": self.now + 3.1})
        self.assertEqual(s2["message"], "")

    def test_detail_attrs_wrap_whole_item_and_unified_accent_selection(self):
        st80 = tui.new_state(runs_data=self.rd, settings_data=self.sd, now=self.now, width=80, height=24, lang="zh", only_live=False)
        # 选中项名称均使用 accent_bold
        g_runs = tui.StyledGrid(24, 80)
        tui.render(st80, g_runs)
        start_y, _ = tui._runs_list_area(24, 80, len(st80["rows"]), bool(tui._selected_row(st80)))
        sel_y = start_y + tui._selected_row_index(st80) - st80["scroll"]
        sel_row_styles = [st for ch, st in g_runs.cells[sel_y] if ch != " "]
        self.assertIn("accent", sel_row_styles)
        # 详情页 80 列：「项目、会话、模型」放不下时整项换到下一行，不截成「模型 ge…」
        s_det, _ = feed(dict(st80, selected_code="a62"), {"type": "detail_data", "code": "a62", "meta": {"has_log": True, "latest_step": "正在跑测试"}})
        g_det = tui.StyledGrid(24, 80)
        tui.render(s_det, g_det)
        det_txt = g_det.text()
        self.assertIn("模型 gemini-helium-xhigh", det_txt)
        self.assertNotIn("模型 ge…", det_txt)
        # 停掉确认文案（带分身与无分身）
        s_stop_f, _ = feed(s_det, {"type": "stop_info", "result": {"ok": True, "code": "a62", "run": self.rd["runs"][0], "workers": [self.rd["runs"][1], self.rd["runs"][2]]}})
        gs1 = tui.StyledGrid(24, 80)
        tui.render(s_stop_f, gs1)
        self.assertIn("和它的 2 个分身？已经做的不白费，之后可以接着做。", gs1.text())
        s_stop_n, _ = feed(s_det, {"type": "stop_info", "result": {"ok": True, "code": "a65", "run": self.rd["runs"][3], "workers": []}})
        gs2 = tui.StyledGrid(24, 80)
        tui.render(s_stop_n, gs2)
        self.assertIn("停掉 a65「", gs2.text())
        self.assertNotIn("和它的", gs2.text())
        self.assertIn("已经做的不白费，之后可以接着做。", gs2.text())

    def test_no_group_header_and_section_order_and_7d_filter(self):
        rows = self.state["rows"]
        kinds = [r["kind"] for r in rows]
        self.assertNotIn("group", kinds)
        self.assertEqual(rows[0]["kind"], "section")
        self.assertEqual(rows[0]["title"], "正在跑")
        codes = [r["code"] for r in rows if r["selectable"]]
        # 超过 7 天的 a999 不可见
        self.assertNotIn("a999", codes)
        # 完成的负责人 a26 的分身 a27/a28 收成 +2 分身
        self.assertIn("a26", codes)
        self.assertNotIn("a27", codes)
        self.assertNotIn("a28", codes)
        a26_row = next(r for r in rows if r.get("code") == "a26")
        self.assertEqual(a26_row["fork_count"], 2)
        # 返工换方案时挂在负责人下面的编排不算分身
        plan = {"code": "c99", "kind": "codex", "parent": "a26", "batch": "x-replan", "st": "done"}
        with_plan = tui.build_rows(dict(self.rd, runs=[*self.rd["runs"], plan]), only_live=False)
        self.assertEqual(next(r for r in with_plan if r.get("code") == "a26")["fork_count"], 2)
        # 在跑的分身 a63/a64 紧跟在负责人 a62 下面
        self.assertIn("a63", codes)
        self.assertIn("a64", codes)
        self.assertLess(codes.index("a62"), codes.index("a63"))
        self.assertLess(codes.index("a63"), codes.index("a64"))
        self.assertLess(codes.index("a64"), codes.index("a61"))

    def test_page_left_right_bounds_and_up_down_cross_page(self):
        _, vh = tui._runs_list_area(
            self.state["height"], self.state["width"], len(self.state["rows"]), bool(tui._selected_row(self.state))
        )
        # 到头往左停住
        s, _ = feed(self.state, key_ev("LEFT"))
        self.assertEqual(s["scroll"], 0)
        # 往右翻整页
        s, _ = feed(s, key_ev("RIGHT"))
        self.assertEqual(s["scroll"], vh)
        # 连续往右到尾停住
        for _ in range(20):
            s, _ = feed(s, key_ev("RIGHT"))
        max_s = max(0, len(s["rows"]) - vh)
        self.assertEqual(s["scroll"], max_s)
        # 首页按 Esc 不退出
        s_esc, acts = feed(self.state, key_ev("ESC"))
        self.assertFalse(s_esc["quit"])
        self.assertEqual(acts, [])
        # ↑↓ 逐行跨页移动
        s2 = dict(self.state)
        first_code = s2["selected_code"]
        for _ in range(vh + 1):
            s2, _ = feed(s2, key_ev("DOWN"))
        self.assertGreater(s2["scroll"], 0)
        self.assertNotEqual(s2["selected_code"], first_code)
        for _ in range(vh + 1):
            s2, _ = feed(s2, key_ev("UP"))
        self.assertEqual(s2["selected_code"], first_code)
        self.assertEqual(s2["scroll"], 0)

    def test_refresh_keeps_selection_and_fallback(self):
        s, _ = feed(self.state, key_ev("DOWN"), key_ev("DOWN"))
        target = s["selected_code"]
        # 重排数据顺序，仍应跟住同一个编号
        rev_runs = list(reversed(self.rd["runs"]))
        new_rd = dict(self.rd, runs=rev_runs, groups=status._grouped(rev_runs, self.rd["sessions"]))
        s, _ = feed(s, {"type": "data", "runs_data": new_rd, "now": self.now + 2})
        self.assertEqual(s["selected_code"], target)
        # 原任务消失后，回退最近可选行
        trimmed = [r for r in self.rd["runs"] if r["code"] != target]
        trimmed_rd = dict(self.rd, runs=trimmed, groups=status._grouped(trimmed, self.rd["sessions"]))
        s, _ = feed(s, {"type": "data", "runs_data": trimmed_rd, "now": self.now + 4})
        self.assertIsNotNone(s["selected_code"])
        self.assertNotEqual(s["selected_code"], target)

    def test_styles_put_spans_and_spark_symbols(self):
        import curses
        # 走势块字符全部安全且按 1 列宽算
        for ch in "▁▂▃▄▅▆▇":
            self.assertIn(ch, tui._SAFE_SYMBOLS)
            self.assertEqual(tui.char_width(ch), 1)
            self.assertEqual(tui.display_width(ch), 1)

        # 多段样式绘制及中文双宽安全截断
        g = tui.StyledGrid(2, 12)
        tui._put_spans(g, 0, 0, 12, [("正在跑 ", "dim"), ("go test", "violet")])
        self.assertEqual(g.row_text(0), "正在跑 go t…")
        self.assertEqual(g.cell(0, 0)[1], "dim")
        self.assertEqual(g.cell(0, 7)[1], "violet")
        self.assertEqual(tui.display_width(g.row_text(0)), 12)
        g2 = tui.StyledGrid(1, 6)
        tui._put_spans(g2, 0, 0, 6, [("改 ", "dim"), ("中文名", "cyan")])
        self.assertEqual(g2.row_text(0), "改 中…")
        self.assertEqual(tui.display_width(g2.row_text(0)), 6)
        g3 = tui.StyledGrid(1, 5)
        tui._put_spans(g3, 0, 0, 5, [("改 ", "dim"), ("中文名", "cyan")])
        self.assertEqual(g3.row_text(0).rstrip(), "改 …")

        # 256 深色 / 256 浅色 / 8 色 / NO_COLOR 属性检查
        pairs_seen = {}
        def fake_init_pair(idx, fg, bg):
            pairs_seen[idx] = (fg, bg)

        with mock.patch.object(curses, "has_colors", return_value=True), \
             mock.patch.object(curses, "start_color"), \
             mock.patch.object(curses, "use_default_colors"), \
             mock.patch.object(curses, "can_change_color", return_value=True), \
             mock.patch.object(curses, "init_color") as m_init_color, \
             mock.patch.object(curses, "init_pair", side_effect=fake_init_pair), \
             mock.patch.object(curses, "color_pair", side_effect=lambda i: i * 100), \
             mock.patch.object(curses, "COLORS", 256, create=True):
            pairs_seen.clear()
            sd = tui.CursesScreen(object(), env={"TERM": "xterm-256color"})
            self.assertEqual((pairs_seen[6][0], pairs_seen[7][0], pairs_seen[8][0]), (80, 141, 236))
            self.assertEqual((pairs_seen[9][0], pairs_seen[10][0], pairs_seen[11][0], pairs_seen[12][0]), (253, 231, 67, 73))
            self.assertEqual(sd.attrs["done"], 200)
            self.assertEqual(sd.changed_colors, [67, 73, 236, 253])
            self.assertEqual(m_init_color.call_count, 4)
            for k in ("cyan", "cyan_bold", "violet", "line", "white", "bar_conc", "bar_req"):
                self.assertIn(k, sd.attrs)
            pairs_seen.clear()
            m_init_color.reset_mock()
            sl = tui.CursesScreen(object(), env={"TERM": "xterm-256color", "COLORFGBG": "0;15"})
            self.assertEqual((pairs_seen[6][0], pairs_seen[7][0], pairs_seen[8][0]), (30, 97, 252))
            self.assertEqual(sl.changed_colors, [68, 73])
            self.assertEqual(m_init_color.call_count, 2)

        # can_change_color 为假时不调 init_color、不记 changed_colors
        with mock.patch.object(curses, "has_colors", return_value=True), \
             mock.patch.object(curses, "start_color"), \
             mock.patch.object(curses, "use_default_colors"), \
             mock.patch.object(curses, "can_change_color", return_value=False), \
             mock.patch.object(curses, "init_color") as m_no_chg, \
             mock.patch.object(curses, "init_pair", side_effect=fake_init_pair), \
             mock.patch.object(curses, "color_pair", side_effect=lambda i: i * 100), \
             mock.patch.object(curses, "COLORS", 256, create=True):
            s_nc = tui.CursesScreen(object(), env={"TERM": "xterm-256color"})
            self.assertEqual(s_nc.changed_colors, [])
            m_no_chg.assert_not_called()

        # run_tui 退出路径（正常、Ctrl-C、抛异常）均写出 OSC 104；没改过色就不写
        import io
        for mode in ("normal", "ctrlc", "boom", "unchanged"):
            fake_out = io.StringIO()
            def _fake_wrap(fn, tab, changed):
                if mode != "unchanged":
                    changed[:] = [67, 73, 236, 253]
                if mode == "ctrlc":
                    raise KeyboardInterrupt()
                if mode == "boom":
                    raise RuntimeError("boom")
                return 0
            with mock.patch.dict(os.environ, {"TERM": "xterm-256color"}), \
                 mock.patch.object(curses, "wrapper", side_effect=_fake_wrap), \
                 mock.patch.object(sys, "stdout", fake_out):
                if mode == "boom":
                    with self.assertRaises(RuntimeError):
                        tui.run_tui()
                else:
                    self.assertEqual(tui.run_tui(), 0)
            if mode == "unchanged":
                self.assertEqual(fake_out.getvalue(), "")
            else:
                self.assertEqual(fake_out.getvalue(), "\x1b]104;67;73;236;253\x07")

        with mock.patch.object(curses, "has_colors", return_value=True), \
             mock.patch.object(curses, "start_color"), \
             mock.patch.object(curses, "use_default_colors"), \
             mock.patch.object(curses, "init_pair", side_effect=fake_init_pair), \
             mock.patch.object(curses, "color_pair", side_effect=lambda i: i * 100), \
             mock.patch.object(curses, "COLORS", 8, create=True):
            pairs_seen.clear()
            s8 = tui.CursesScreen(object(), env={"TERM": "xterm"})
            self.assertEqual((pairs_seen[6][0], pairs_seen[7][0]), (curses.COLOR_CYAN, curses.COLOR_MAGENTA))
            self.assertEqual(s8.attrs["line"], curses.A_DIM)

        sn = tui.CursesScreen(object(), env={"TERM": "xterm-256color", "NO_COLOR": "1"})
        self.assertFalse(sn.has_color)
        self.assertEqual(sn.attrs["cyan"], curses.A_BOLD)
        self.assertEqual(sn.attrs["violet"], curses.A_BOLD)
        self.assertEqual(sn.attrs["line"], curses.A_DIM)

    def test_clock_and_data_monotonic_no_actions(self):
        # 任务页、详情页、日志页上的 clock 事件均只更新 now，绝不产生副作用动作
        s = dict(self.state, now=1000.0)
        s, acts = feed(s, {"type": "clock", "now": 1001.2})
        self.assertEqual(acts, [])
        self.assertEqual(s["now"], 1001.2)
        # clock 不允许倒退
        s, acts = feed(s, {"type": "clock", "now": 999.0})
        self.assertEqual(acts, [])
        self.assertEqual(s["now"], 1001.2)
        # 详情页（运行中）收到 clock 也不触发 open_detail / refresh
        det, _ = feed(dict(s, selected_code="a62"), {"type": "detail_data", "code": "a62", "meta": {"has_log": True}})
        det, acts = feed(det, {"type": "clock", "now": 1002.0})
        self.assertEqual(acts, [])
        self.assertEqual(det["now"], 1002.0)
        # 日志页（运行中未暂停）收到 clock 也不触发 poll_log
        log_st = dict(s, overlay={"type": "log", "code": "a62", "paused": False, "done": False, "lines": [], "scroll": 0, "follow_bottom": True, "is_markdown": False})
        log_st, acts = feed(log_st, {"type": "clock", "now": 1003.0})
        self.assertEqual(acts, [])
        self.assertEqual(log_st["now"], 1003.0)
        # data 事件带回更旧的时间戳不能让界面时间倒退；带回更新的时间戳正常前进
        s, _ = feed(s, {"type": "data", "runs_data": self.rd, "now": 1000.5})
        self.assertEqual(s["now"], 1001.2)
        s, _ = feed(s, {"type": "data", "runs_data": self.rd, "now": 1004.0})
        self.assertEqual(s["now"], 1004.0)

    def test_runs_layout_matrix_zh_and_en(self):
        now = 1700001000
        runs = [
            {"code": "a1", "kind": "agy", "role": "lead", "group": "sess-1", "batch": "alpha-batch-long", "proj": "Comet/comet-backend", "st": "running", "start": now - 1500, "run": now - 1500, "last": now - 1},
            {"code": "a2", "kind": "agy", "role": "lead", "group": "sess-1", "batch": "beta-batch", "proj": "pixel/bots-m1", "st": "running", "start": now - 600, "run": now - 600, "last": now - 2},
            {"code": "a3", "kind": "agy", "role": "lead", "group": "sess-1", "batch": "gamma-batch", "proj": "agy/agy-skill", "st": "running", "start": now - 400, "run": now - 400, "last": now - 3},
            {"code": "a4", "kind": "agy", "role": "lead", "group": "sess-1", "batch": "done-batch", "proj": "demo", "st": "done", "rc": "0", "tokens": "12000", "start": now - 900, "run": now - 900, "end": now - 300, "last": now - 300},
        ]
        recent_steps = {
            "a1": [
                {"i": "1", "t": now - 80, "e": now - 79, "s": 1, "d": "read_file /repo/middleware.go", "o": "186 lines, 4200 bytes"},
                {"i": "2", "t": now - 60, "e": now - 46, "s": 14, "d": "mcp_agy-fast_fast_apply_edits undo.go (+2)", "o": "ok"},
                {"i": "3", "t": now - 30, "e": now - 23, "s": 7, "d": "$ go test ./internal/app", "o": "PASS"},
                {"i": "4", "t": now - 12, "d": "$ pnpm typecheck"},
            ],
            "a2": [
                {"i": "1", "t": now - 10, "e": now - 8, "s": 2, "d": "edit_file /repo/routes.tsx", "o": "ok"},
            ],
            "a4": [
                {"i": "1", "t": now - 400, "e": now - 398, "s": 2, "d": "read_file /repo/done.py", "o": "50 lines, 900 bytes"},
            ],
        }
        m = {
            "now": now, "minutes": 60, "cur_conc": 3, "cur_req": 11,
            "conc_series": [i % 4 + 1 for i in range(60)],
            "req_series": [i % 15 for i in range(60)],
            "max_conc": 4, "max_req": 14, "recent_steps": recent_steps,
        }
        rd = {
            "now": now, "runs": runs, "groups": status._grouped(runs, {}), "sessions": {},
            "footer": {"heavy": "idle", "pressure": "2", "running": 1, "queued": 0, "cap": 5, "fork_cap": 8},
            "metrics": m, "recent_steps": recent_steps,
        }
        sd = {"items": []}
        for lang in ("zh", "en"):
            for cols in (50, 64, 80, 100, 120):
                for rows_n in (10, 17, 18, 24, 28):
                    for use_font in (False, True):
                        with self.subTest(lang=lang, size=f"{cols}x{rows_n}", bars_font=use_font):
                            st = tui.new_state(runs_data=rd, settings_data=sd, now=now, width=cols, height=rows_n, lang=lang, bars_font=use_font)
                            g = tui.StyledGrid(rows_n, cols)
                            tui.render(st, g)
                            lines = g.lines()
                            self.assertEqual(len(lines), rows_n)
                            for y, ln in enumerate(lines):
                                self.assertEqual(tui.display_width(ln), cols, f"{lang} {cols}x{rows_n} row {y}: {ln!r}")
                                # 检查双宽字符占位配对完整（绝不出现孤立占位或切半中文）
                                row_cells = g.cells[y]
                                for x, (ch, _) in enumerate(row_cells):
                                    if ch == "":
                                        self.assertGreater(x, 0)
                                        self.assertEqual(tui.char_width(row_cells[x - 1][0]), 2)
                                    elif tui.char_width(ch) == 2:
                                        self.assertLess(x + 1, cols)
                                        self.assertEqual(row_cells[x + 1][0], "")
                            txt = g.text()
                            if rows_n < 18:
                                self.assertNotIn("最近动作" if lang == "zh" else " recent", txt)
                            elif cols >= 100:
                                self.assertIn("近 1 小时最高" if lang == "zh" else "1h peak", txt)
                            elif cols >= 64:
                                if use_font:
                                    self.assertTrue(any(0xF5000 <= ord(ch) <= 0xF500E for ch in lines[2]), lines[2])
                                else:
                                    self.assertTrue(any(ch in "▁▂▃▄▅▆▇" for ch in lines[2]), lines[2])
                            else:
                                self.assertFalse(any(ch in "▁▂▃▄▅▆▇" for ch in lines[2]), lines[2])
                                self.assertFalse(any(0xF5000 <= ord(ch) <= 0xF500E for ch in lines[2]), lines[2])

    def test_runs_colors_recent_actions_and_bottom_hint(self):
        now = 1700001000
        runs = [
            {"code": "a1", "kind": "agy", "role": "lead", "group": "sess-1", "batch": "cmd-batch", "proj": "Comet/comet-backend", "st": "running", "start": now - 100, "run": now - 100, "last": now - 1},
            {"code": "a2", "kind": "agy", "role": "lead", "group": "sess-1", "batch": "edit-batch", "proj": "pixel/bots-m1", "st": "running", "start": now - 90, "run": now - 90, "last": now - 1},
            {"code": "a3", "kind": "agy", "role": "lead", "group": "sess-1", "batch": "wait-batch", "proj": "agy/agy-skill", "st": "running", "start": now - 80, "run": now - 80, "last": now - 1},
            {"code": "a4", "kind": "agy", "role": "lead", "group": "sess-1", "batch": "done-batch", "proj": "demo", "st": "done", "rc": "0", "tokens": "12000", "start": now - 900, "run": now - 900, "end": now - 300, "last": now - 300},
        ]
        recent_steps = {
            "a1": [{"i": "1", "t": now - 23, "d": "$ pnpm typecheck"}],
            "a2": [{"i": "1", "t": now - 12, "d": "edit_file /repo/app.py"}],
            "a3": [],
            "a4": [{"i": "1", "t": now - 400, "e": now - 398, "s": 2, "d": "read_file /repo/final.py", "o": "42 lines, 800 bytes"}],
        }
        m = {
            "now": now, "minutes": 60, "cur_conc": 3, "cur_req": 5,
            "conc_series": [1] * 60, "req_series": [2] * 60, "max_conc": 1, "max_req": 2,
            "recent_steps": recent_steps,
        }
        rd = {
            "now": now, "runs": runs, "groups": status._grouped(runs, {}), "sessions": {},
            "footer": {"heavy": "idle", "pressure": "1", "running": 0, "queued": 0, "cap": 5, "fork_cap": 8},
            "metrics": m, "recent_steps": recent_steps,
        }
        with mock.patch.object(activity, "waiting_for", side_effect=lambda r: "waiting for memory" if r["code"] == "a3" else ""):
            st = tui.new_state(runs_data=rd, settings_data={"items": []}, now=now, width=120, height=28, lang="zh")
            g = tui.StyledGrid(28, 120)
            tui.render(st, g)

            def row_of(marker):
                for y in range(28):
                    if marker in g.row_text(y):
                        return y
                raise AssertionError(f"marker not found: {marker}\n{g.text()}")

            def col_of(row_txt, sub):
                return tui.display_width(row_txt[:row_txt.index(sub)])

            # 任务行高亮：命令 violet、改文件 cyan、「· 23 秒」dim、等待 warn
            y1 = row_of("pnpm typecheck")
            t1 = g.row_text(y1)
            r1 = g.cells[y1]
            self.assertEqual(r1[col_of(t1, "pnpm")][1], "violet")
            self.assertEqual(r1[col_of(t1, "23")][1], "dim")
            y2 = row_of("app.py")
            t2 = g.row_text(y2)
            r2 = g.cells[y2]
            self.assertEqual(r2[col_of(t2, "app.py")][1], "cyan")
            y3 = row_of("等内存腾出来")
            t3 = g.row_text(y3)
            r3 = g.cells[y3]
            self.assertEqual(r3[col_of(t3, "等内存")][1], "warn")
            # 项目名上限放宽到 26：Comet/comet-backend（19 列）完整显示
            self.assertIn("Comet/comet-backend", t1)
            # 底栏键名 normal、说明 dim
            bot_txt = g.row_text(27)
            self.assertEqual(g.cells[27][col_of(bot_txt, "↑")][1], "normal")
            self.assertEqual(g.cells[27][col_of(bot_txt, "选择")][1], "dim")
            # 选中任务切换后「最近动作」跟着换
            self.assertIn("a1 最近动作", g.text())
            st2, _ = feed(st, key_ev("DOWN"))
            g2 = tui.StyledGrid(28, 120)
            tui.render(st2, g2)
            self.assertIn("a2 最近动作", g2.text())
            self.assertIn("app.py", g2.text())
            # 按 a 展开已完成，选到 a4 后显示最后几步且不追加想下一步
            st3, _ = feed(st, key_ev("a"))
            while st3["selected_code"] != "a4":
                st3, _ = feed(st3, key_ev("DOWN"))
            g3 = tui.StyledGrid(28, 120)
            tui.render(st3, g3)
            self.assertIn("a4 最近动作", g3.text())
            self.assertIn("final.py", g3.text())
            self.assertIn("42 行", g3.text())
            self.assertNotIn("想下一步", "\n".join(g3.lines()[13:26]))

    def test_list_priority_and_narrow_project_and_action_width(self):
        now = 1700001000
        # 20 个任务：28 行屏幕按 a 后，列表行数优先（13 行），「最近动作」保底标题+5 步（共 7 行）
        runs = [
            {"code": f"a{i}", "kind": "agy", "role": "lead", "group": "sess-1", "batch": f"batch-{i}", "proj": "agy/agy-skill", "st": "running", "start": now - 100 - i, "run": now - 100 - i, "last": now - 1}
            for i in range(1, 21)
        ]
        recent_steps = {
            "a1": [{"i": str(j), "t": now - 60 + j, "e": now - 59 + j, "s": 1, "d": f"read_file /r/f{j}.py", "o": "10 lines, 100 bytes"} for j in range(1, 13)],
        }
        rd = {
            "now": now, "runs": runs, "groups": status._grouped(runs, {}), "sessions": {},
            "footer": {"heavy": "idle", "pressure": "1", "running": 0, "queued": 0, "cap": 5, "fork_cap": 8},
            "recent_steps": recent_steps,
        }
        geo28 = tui._runs_geometry(28, 120, n_rows=20, has_sel=True)
        self.assertEqual(geo28["panel_steps_h"], 5)
        self.assertEqual(geo28["list_h"], 13)
        # 60 列：动作列优先、不变成「正… · 15 秒」
        st60 = tui.new_state(runs_data=dict(rd, runs=[runs[0]], recent_steps={"a1": [{"i": "1", "t": now - 15, "d": "$ pnpm lint"}]}), settings_data={"items": []}, now=now, width=60, height=24, lang="zh")
        g60 = tui.StyledGrid(24, 60)
        tui.render(st60, g60)
        row_a1 = [ln for ln in g60.lines() if "● a1" in ln][0]
        self.assertIn("正在跑 pnpm lint · 15 秒", row_a1)
        self.assertNotIn("正…", row_a1)
        # 80 列：项目名只写最后一段（agy/agy-skill -> agy-skill）
        st80 = tui.new_state(runs_data=dict(rd, runs=[runs[0]], recent_steps={"a1": [{"i": "1", "t": now - 15, "d": "$ pnpm lint"}]}), settings_data={"items": []}, now=now, width=80, height=24, lang="zh")
        g80 = tui.StyledGrid(24, 80)
        tui.render(st80, g80)
        row_a1_80 = [ln for ln in g80.lines() if "● a1" in ln][0]
        self.assertIn("agy-skill", row_a1_80)
        self.assertNotIn("agy/agy-skill", row_a1_80)

    def test_long_duration_widths_50_80_120_with_all_toggle(self):
        now = 1700000000
        runs = [
            {"code": "a1", "kind": "agy", "role": "lead", "group": "sess-1", "batch": "long-running-batch", "proj": "demo-project", "st": "running", "start": now - 7023, "run": now - 7023, "last": now - 1},
            {"code": "a2", "kind": "agy", "role": "worker", "parent": "a1", "name": "worker-one", "group": "sess-1", "batch": "long-running-batch", "proj": "demo-project", "st": "running", "start": now - 7023, "run": now - 7023, "last": now - 1},
            {"code": "a3", "kind": "agy", "role": "lead", "group": "sess-1", "batch": "done-long-batch", "proj": "demo-project", "st": "done", "rc": "0", "tokens": "342210", "start": now - 9000, "run": now - 9000, "end": now - 1977, "last": now - 1977},
        ]
        rd = {"now": now, "runs": runs, "groups": status._grouped(runs, {}), "sessions": {}, "footer": {"heavy": "idle", "pressure": "1", "running": 2, "queued": 0, "cap": 3, "fork_cap": 4}}
        sd = {"items": []}
        target = "1 小时 57 分 03 秒"
        steps_map = {
            "a1": [{"t": now - 23, "d": "$ pnpm gen"}],
            "a2": [{"t": now - 50, "e": now - 12, "d": "read_file foo.py"}],
        }
        with mock.patch.object(status, "steps", side_effect=lambda c: steps_map.get(c, [])), \
             mock.patch.object(activity, "waiting_for", return_value=""):
            for only_live in (True, False):
                for cols in (50, 80, 120):
                    with self.subTest(view="tasks", only_live=only_live, cols=cols):
                        st = tui.new_state(runs_data=rd, settings_data=sd, now=now, width=cols, height=24, lang="zh")
                        if not only_live:
                            st, _ = feed(st, key_ev("a"))
                        g = tui.StyledGrid(24, cols)
                        tui.render(st, g)
                        lines = g.lines()
                        for ln in lines:
                            self.assertEqual(tui.display_width(ln), cols, ln)
                        a1_lines = [ln for ln in lines if re.search(r"●\s+a1\b", ln)]
                        a2_lines = [ln for ln in lines if re.search(r"└\s+a2\b", ln)]
                        self.assertEqual(len(a1_lines), 1)
                        self.assertEqual(len(a2_lines), 1)
                        # 时长完整且与左侧列之间至少保留 2 列空白（不重叠、不粘连）
                        self.assertIn(f"  {target}", a1_lines[0])
                        self.assertIn(f"  {target}", a2_lines[0])
                        if cols >= 80:
                            self.assertIn(" · 23 秒", a1_lines[0])
                            self.assertIn(" · 12 秒", a2_lines[0])
                        if not only_live:
                            a3_lines = [ln for ln in lines if re.search(r"✓\s+a3\b", ln)]
                            self.assertEqual(len(a3_lines), 1)
                            self.assertIn(f"  {target}", a3_lines[0])
            # 详情页（摘要 + 分身表）同样完整且不溢出
            for cols in (50, 80, 120):
                with self.subTest(view="detail", cols=cols):
                    st = tui.new_state(runs_data=rd, settings_data=sd, now=now, width=cols, height=24, lang="zh")
                    st, _ = feed(st, {"type": "detail_data", "code": "a1", "meta": {"has_log": True, "latest_step": "正在跑 pnpm gen"}})
                    g = tui.StyledGrid(24, cols)
                    tui.render(st, g)
                    lines = g.lines()
                    for ln in lines:
                        self.assertEqual(tui.display_width(ln), cols, ln)
                    self.assertIn(f"已经 {target}", lines[2])
                    self.assertIn(" · 23 秒", lines[2])
                    fork_lines = [ln for ln in lines if "a2" in ln]
                    self.assertEqual(len(fork_lines), 1)
                    self.assertIn(f"  {target}", fork_lines[0])
                    if cols >= 80:
                        self.assertIn(" · 12 秒", fork_lines[0])
                    else:
                        # 50 列下分身状态放不下完整秒数时只写动作，不出现残缺秒数
                        self.assertNotIn("·", fork_lines[0])
                        self.assertNotIn("12 秒", fork_lines[0])

    def test_log_view_all_steps_colors_and_extra_filter(self):
        now = 1700001000
        steps = []
        for i in range(1, 36):
            st = {"i": str(i), "t": now - 100 + i, "e": now - 99 + i, "s": 1, "d": f"read_file /repo/f{i}.py", "o": "10 lines, 100 bytes"}
            if i == 10:
                st = {"i": "10", "t": now - 90, "e": now - 88, "s": 2, "d": "read_file /repo/missing.py", "o": "file does not exist", "x": 1}
            steps.append(st)
        st = tui.new_state(runs_data=self.rd, settings_data=self.sd, now=now, width=100, height=24, lang="zh")
        st, _ = feed(st, {
            "type": "log_data", "code": "a62", "steps": steps,
            "extra_lines": ["Error: socket closed"], "done": False, "replace": True,
        })
        # 默认追底，看得到「其他输出」和真报错；按 UP 暂停
        g_bot = tui.StyledGrid(24, 100)
        tui.render(st, g_bot)
        self.assertIn("共 35 步，1 步没成功", g_bot.row_text(0))
        self.assertIn("自动追最新", g_bot.row_text(0))
        self.assertIn("其他输出", g_bot.text())
        self.assertIn("Error: socket closed", g_bot.text())
        st_up, _ = feed(st, key_ev("UP"))
        self.assertTrue(st_up["overlay"]["paused"])
        self.assertFalse(st_up["overlay"]["follow_bottom"])
        g_p = tui.StyledGrid(24, 100)
        tui.render(st_up, g_p)
        self.assertIn("已暂停", g_p.row_text(0))
        # 按 g 能一直翻到第一步（f1.py），且第 10 步只有结果列红，整行不红
        st_top, _ = feed(st_up, key_ev("g"))
        g_top = tui.StyledGrid(24, 100)
        tui.render(st_top, g_top)
        self.assertIn("f1.py", g_top.text())
        fail_row_y = next(y for y in range(24) if "missing.py" in g_top.row_text(y))
        fail_txt = g_top.row_text(fail_row_y)
        self.assertEqual(g_top.cells[fail_row_y][tui.display_width(fail_txt[:fail_txt.index("missing.py")])][1], "normal")
        self.assertEqual(g_top.cells[fail_row_y][tui.display_width(fail_txt[:fail_txt.index("文件不存在")])][1], "failed")
        # 按 End 恢复追最新
        st_end, _ = feed(st_top, key_ev("END"))
        self.assertFalse(st_end["overlay"]["paused"])
        self.assertTrue(st_end["overlay"]["follow_bottom"])
        # 80 列放不下标题右统计时先省掉前半
        st80 = dict(st_end, width=80)
        g80 = tui.StyledGrid(24, 80)
        tui.render(st80, g80)
        self.assertIn("自动追最新", g80.row_text(0))
        self.assertLessEqual(tui.display_width(g80.row_text(0)), 80)

    def test_waiting_candidates_progressive_widths(self):
        now = 1700001000
        wait_raw = "waiting for heavy queue: waiting for a1's pnpm typecheck (2m)"
        runs = [
            {
                "code": "a2", "kind": "agy", "role": "lead", "group": "sess-1",
                "batch": "wait-demo", "proj": "agy/agy-skill", "st": "running",
                "start": now - 120, "run": now - 120, "last": now - 1,
            },
        ]
        rd = {
            "now": now, "runs": runs, "groups": status._grouped(runs, {}), "sessions": {},
            "footer": {"heavy": "busy", "pressure": "1", "running": 1, "queued": 1, "cap": 5, "fork_cap": 8},
        }
        with mock.patch.object(activity, "waiting_for", return_value=wait_raw):
            for lang in ("zh", "en"):
                cands = i18n.waiting_candidates(wait_raw, lang)
                self.assertTrue(cands)
                self.assertEqual(cands[-1], ("等 a1" if lang == "zh" else "waiting for a1"))
                for cols in (60, 80, 120):
                    with self.subTest(lang=lang, cols=cols):
                        st = tui.new_state(runs_data=rd, settings_data={"items": []}, now=now, width=cols, height=24, lang=lang)
                        g = tui.StyledGrid(24, cols)
                        tui.render(st, g)
                        assert_grid_invariants(self, g, 24, cols, f"wait-{lang}@{cols}")
                        row_line = [ln for ln in g.lines() if "◌ a2" in ln][0]
                        self.assertIn(("等 a1" if lang == "zh" else "waiting for a1"), row_line)
                        # 不截出半句（只能精确命中候选文案之一，不出现省略号截断）
                        matched = [c for c in cands if c in row_line]
                        self.assertTrue(matched, f"no exact candidate in {row_line!r}; cands={cands}")
                        if cols == 120:
                            self.assertIn(cands[0], row_line)

    def test_markdown_spans_and_wrap_no_loss_no_bleed(self):
        # 1) wrap_spans: 中英文混排 + 粗体 + 代码 + 链接 + 中文标点不落行首，逐字不丢、样式不串
        rich = [
            ("前文说明，", "normal"),
            ("加粗内容", "bold"),
            ("以及", "normal"),
            ("pkg/mod/file.py", "cyan"),
            ("和", "normal"),
            ("链接文字", "accent"),
            ("，结尾标点。EnglishWord stays intact!", "normal"),
        ]
        wrapped = tui.wrap_spans(rich, 18)
        self.assertGreaterEqual(len(wrapped), 3)
        orig_chars = [(ch, st) for txt, st in rich for ch in txt if ch != " "]
        got_chars = [(ch, st) for line in wrapped for txt, st in line for ch in txt if ch != " "]
        self.assertEqual(got_chars, orig_chars)
        for line in wrapped:
            self.assertLessEqual(tui._spans_width(line), 18)
            plain = "".join(t for t, _ in line)
            if plain:
                self.assertNotIn(plain[0], tui._NO_LINE_START, f"punct at line start: {plain!r}")

        # 2) format_markdown_spans 全元素样式验证
        md = (
            "# 标题一\n\n"
            "这是 **粗体** 和 `code_var` 与 [文档](https://example.com/a)。\n\n"
            "- **`make check-fast`（最后几行）**：\n"
            "- 第一项包含很长的说明文字用于测试折行之后的续行对齐效果\n"
            "2. 有序列表项\n\n"
            "> 引用文本在这里\n\n"
            "---\n\n"
            "```go\n"
            "func veryLongFunctionNameThatMustWrapAcrossLines(argOne string, argTwo int) error { return nil }\n"
            "```\n\n"
            "| 列一 | 列二 |\n"
            "| --- | --- |\n"
            "| 值A | 值B |\n"
        )
        rows = tui.format_markdown_spans(md, 36)

        def _row_plain(sp):
            return "".join(t for t, _ in sp)

        def _style_of(sp, target):
            pos = 0
            plain = _row_plain(sp)
            idx = plain.index(target)
            for t, st in sp:
                if pos <= idx < pos + len(t):
                    return st
                pos += len(t)
            raise AssertionError(f"{target!r} not in {plain!r}")

        # 标题蓝粗
        h_row = next(r for r in rows if "标题一" in _row_plain(r))
        self.assertEqual(_style_of(h_row, "标"), "accent_bold")
        # 粗体 / 行内代码（无反引号） / 链接（无 URL、蓝色文字）
        p_row = next(r for r in rows if "粗体" in _row_plain(r))
        joined = "\n".join(_row_plain(r) for r in rows)
        self.assertNotIn("`", joined)
        self.assertNotIn("https://example.com", joined)
        self.assertNotIn("**", joined)
        self.assertEqual(_style_of(p_row, "粗"), "bold")
        code_row = next(r for r in rows if "code_var" in _row_plain(r))
        self.assertEqual(_style_of(code_row, "c"), "cyan")
        nested_row = next(r for r in rows if "make check-fast" in _row_plain(r))
        self.assertEqual(_style_of(nested_row, "m"), "cyan")
        self.assertEqual(_style_of(nested_row, "最"), "bold")
        link_row = next(r for r in rows if "文档" in _row_plain(r))
        self.assertEqual(_style_of(link_row, "文"), "accent")
        # 列表符号/序号蓝色，续行对齐
        ul_idx = next(i for i, r in enumerate(rows) if _row_plain(r).startswith("• 第一项"))
        self.assertEqual(_style_of(rows[ul_idx], "•"), "accent")
        self.assertTrue(_row_plain(rows[ul_idx + 1]).startswith("  "))
        ol_row = next(r for r in rows if _row_plain(r).startswith("2. "))
        self.assertEqual(_style_of(ol_row, "2"), "accent")
        # 引用左边 line 色竖线、文字 dim
        q_row = next(r for r in rows if "引用文本" in _row_plain(r))
        self.assertTrue(_row_plain(q_row).startswith("│ "))
        self.assertEqual(_style_of(q_row, "│"), "line")
        self.assertEqual(_style_of(q_row, "引"), "dim")
        # --- 画成整行 line 色 ─
        hr_row = next(r for r in rows if _row_plain(r) == "─" * 36)
        self.assertEqual(_style_of(hr_row, "─"), "line")
        # 代码块每行（含折行）都带 line 色竖线 + cyan 内容
        code_rows = [r for r in rows if any(k in _row_plain(r) for k in ("func", "veryLongFunction", "rossLines", "return nil"))]
        self.assertEqual(len(code_rows), 4)
        for cr in code_rows:
            self.assertTrue(_row_plain(cr).startswith("│ "), cr)
            self.assertEqual(_style_of(cr, "│"), "line")
            self.assertTrue(any(st == "cyan" and t.strip() for t, st in cr), cr)
        # 表格表头加粗 + line 色竖线/分隔线
        th_row = next(r for r in rows if "列一" in _row_plain(r))
        self.assertEqual(_style_of(th_row, "列"), "bold")
        self.assertEqual(_style_of(th_row, "│"), "line")
        tsep_row = next(r for r in rows if "─┼─" in _row_plain(r))
        self.assertEqual(_style_of(tsep_row, "┼"), "line")

    def test_detail_header_colors_summary_and_recent_actions(self):
        now = 1700001000
        cases = [
            ("running", "0", "", "accent"),
            ("done", "0", "", "done"),
            ("failed", "1", "", "failed"),
            ("stopped", "0", "1", "dim"),
            ("ask", "0", "", "warn"),
        ]
        for label, rc, stopped, exp_style in cases:
            with self.subTest(status=label):
                r = {
                    "code": "a9", "kind": "agy", "role": "lead", "group": "sess-1",
                    "batch": "det-color", "proj": "agy/agy-skill",
                    "st": ("running" if label == "running" else ("done" if label in ("done", "stopped", "ask") else "failed")),
                    "rc": rc, "tokens": "1200", "start": now - 40, "run": now - 40,
                    "end": ("" if label == "running" else str(now - 5)),
                    "last": now - 5, "model": "gemini-helium-xhigh",
                }
                if stopped:
                    r["stopped"] = True
                if label == "ask":
                    r["ask"] = "1"
                rd = {
                    "now": now, "runs": [r], "groups": status._grouped([r], {}), "sessions": {},
                    "footer": {"heavy": "idle", "pressure": "1", "running": 1, "queued": 0, "cap": 5, "fork_cap": 8},
                }
                steps = [
                    {"i": "1", "t": now - 30, "e": now - 28, "s": 2, "d": "read_file /repo/a.py", "o": "10 lines, 80 bytes"},
                    {"i": "2", "t": now - 20, "e": now - 18, "s": 2, "d": "read_file /repo/missing.py", "o": "file does not exist", "x": 1},
                ]
                st = tui.new_state(runs_data=rd, settings_data={"items": []}, now=now, width=100, height=28, lang="zh")
                st, _ = feed(st, {"type": "detail_data", "code": "a9", "meta": {"has_log": True, "steps": steps, "model": "gemini-helium-xhigh"}})
                g = tui.StyledGrid(28, 100)
                tui.render(st, g)
                # 顶部 row 1 分隔线
                ox, cw = tui._content_frame(100)
                self.assertTrue(all(ch == "─" and st_ == "line" for ch, st_ in g.cells[1][ox : ox + cw]))
                # 摘要行图标与状态词上色
                self.assertEqual(g.cells[2][ox][1], exp_style)
                self.assertEqual(g.cells[2][ox + 2][1], exp_style)
                # 属性行名称灰、值 normal
                attr_txt = g.row_text(3)
                if "项目 " in attr_txt:
                    px = tui.display_width(attr_txt[:attr_txt.index("项目 ")])
                    self.assertEqual(g.cells[3][px][1], "dim")
                    vx = tui.display_width(attr_txt[:attr_txt.index("agy/agy-skill")])
                    self.assertEqual(g.cells[3][vx][1], "normal")
                # view:log 摘要与日志页共用 count_steps_and_fails
                expected_sum = i18n.step_summary_text(steps, "zh")
                self.assertEqual(expected_sum, "共 2 步，1 步没成功")
                self.assertIn(expected_sum, g.text())
                # 下方「最近动作」不可选中；在跑时末步已结束会显示「想下一步」读秒
                self.assertIn("a9 最近动作", g.text())
                if label == "running":
                    self.assertIn("想下一步", g.text())
                    self.assertIn("18 秒", g.text())
                # 没有失败步时不写「没成功」
                ok_steps = [steps[0]]
                st_ok, _ = feed(st, {"type": "detail_data", "code": "a9", "meta": {"has_log": True, "steps": ok_steps}, "refresh_in_place": True})
                g_ok = tui.StyledGrid(28, 100)
                tui.render(st_ok, g_ok)
                self.assertIn("共 1 步", g_ok.text())
                self.assertNotIn("步没成功", g_ok.text())
                # 高度不够（剩余 <5 行）时不显示「最近动作」
                g_short = tui.StyledGrid(12, 100)
                tui.render(dict(st, height=12), g_short)
                self.assertNotIn("最近动作", g_short.text())
                # 按 ↓ 只能落在清单项上，不能选中最近动作
                sel_keys = []
                cur = st
                for _ in range(5):
                    sel_keys.append(cur["overlay"]["selected_key"])
                    cur, _ = feed(cur, key_ev("DOWN"))
                self.assertTrue(all(k.startswith(("view:", "fork:", "act:")) for k in sel_keys), sel_keys)

    def test_other_pages_unified_chrome(self):
        base = tui.new_state(runs_data=self.rd, settings_data=self.sd, now=self.now, width=100, height=24, lang="zh")
        set_st = tui.new_state(runs_data=self.rd, settings_data=self.sd, now=self.now, width=100, height=24, lang="zh", initial_tab="settings")
        mode_item = next(x for x in self.sd["items"] if x["alias"] == "mode")
        opt_st, _ = feed(set_st, {"type": "setting_options", "item": mode_item, "options": ["gentle", "balanced", "extreme"], "warning": ""})
        workers_item = next(x for x in self.sd["items"] if x["alias"] == "workers")
        inp_st, _ = feed(set_st, {"type": "setting_input", "item": workers_item})
        hlp_st, _ = feed(base, key_ev("?"))
        stop_st, _ = feed(dict(base, selected_code="a62"), {"type": "stop_info", "result": {"ok": True, "code": "a62", "run": self.rd["runs"][0], "workers": [self.rd["runs"][1]]}})
        for name, st in (("settings", set_st), ("setting_select", opt_st), ("setting_input", inp_st), ("help", hlp_st), ("stop_confirm", stop_st)):
            with self.subTest(page=name):
                g = tui.StyledGrid(24, 100)
                tui.render(st, g)
                ox, cw = tui._content_frame(100)
                for x in range(ox, ox + cw):
                    self.assertEqual(g.cells[1][x], ("─", "line"), f"{name} row 1 col {x}")
                if name != "setting_input":
                    bottom = g.cells[23]
                    self.assertTrue(any(st_ == "normal" and ch != " " for ch, st_ in bottom), f"{name} bottom missing normal key")
                    self.assertTrue(any(st_ == "dim" and ch != " " for ch, st_ in bottom), f"{name} bottom missing dim label")

    def test_viz2_layout_matrix_zh_en(self):
        now, rd, sd = make_realistic_data(n_history=20, include_extreme=True)
        steps = [
            {"i": str(i), "t": now - 120 + i * 2, "e": now - 119 + i * 2, "s": 1, "d": f"read_file /repo/src/中文模块_{i}.py", "o": "42 lines, 900 bytes"}
            for i in range(1, 20)
        ] + [
            {"i": "20", "t": now - 30, "e": now - 25, "s": 5, "d": "$ go test ./internal/app", "o": "FAIL: TestAlpha"},
        ]
        for lang in ("zh", "en"):
            sd_lang = dict(sd, items=[(dict(x, value=lang) if x["key"] == "AGY_LANG" else x) for x in sd["items"]])
            base = tui.new_state(runs_data=dict(rd, recent_steps={"a62": steps}), settings_data=sd_lang, now=now, width=100, height=28, lang=lang)
            det, _ = feed(dict(base, selected_code="a26"), {"type": "detail_data", "code": "a26", "meta": dict(sample_detail_meta(lang), steps=steps)})
            log_st, _ = feed(base, {"type": "log_data", "code": "a62", "steps": steps, "extra_lines": ["Error: broken pipe"], "done": False, "replace": True})
            doc_st, _ = feed(det, key_ev("ENTER"))
            for name, st in (("tasks", base), ("detail", det), ("log", log_st), ("doc", doc_st)):
                for w in (50, 80, 120):
                    for h in (10, 18, 24, 28):
                        with self.subTest(lang=lang, page=name, size=f"{w}x{h}"):
                            g = tui.StyledGrid(h, w)
                            tui.render(dict(st, width=w, height=h), g)
                            assert_grid_invariants(self, g, h, w, f"{lang}/{name}@{w}x{h}")

    def test_detail_list_drilldown_stack_and_markdown(self):
        # 打开完成负责人 a26 的详情页：默认选中「汇报」
        s, acts = feed(dict(self.state, selected_code="a26"), key_ev("ENTER"))
        self.assertEqual(acts, [{"type": "open_detail", "code": "a26"}])
        meta = sample_detail_meta("zh")
        s, _ = feed(s, {"type": "detail_data", "code": "a26", "meta": meta})
        ov = s["overlay"]
        self.assertEqual(ov["type"], "detail")
        self.assertEqual(ov["selected_key"], "view:report")
        # 回车进入汇报 markdown 视图
        s, _ = feed(s, key_ev("ENTER"))
        self.assertEqual(s["overlay"]["type"], "doc")
        g = tui.StyledGrid(30, 100)
        tui.render(s, g)
        txt = g.text()
        self.assertNotIn("**", txt)
        self.assertNotIn("`", txt)
        self.assertNotIn("https://example.com", txt)
        self.assertIn("设计文档", txt)
        self.assertIn("go test ./internal/store/...", txt)
        # 检查表格行对齐和标题蓝色加粗
        has_bold_title = any(ch == "群" and st == "accent_bold" for ch, st in g.cells[2])
        self.assertTrue(has_bold_title)
        # Esc 返回详情页且仍停在 view:report
        s, _ = feed(s, key_ev("ESC"))
        self.assertEqual(s["overlay"]["type"], "detail")
        self.assertEqual(s["overlay"]["selected_key"], "view:report")

        # 移动到分身 a27 并回车下钻分身详情
        while s["overlay"]["selected_key"] != "fork:a27":
            s, _ = feed(s, key_ev("DOWN"))
        s, acts = feed(s, key_ev("ENTER"))
        self.assertEqual(acts, [{"type": "open_detail", "code": "a27"}])
        s, _ = feed(s, {"type": "detail_data", "code": "a27", "meta": {"has_log": True, "latest_step": "正在改 store.go"}})
        self.assertEqual(s["overlay"]["code"], "a27")
        self.assertIn("a26", s["overlay"]["parent_label"])
        # Esc 回到父详情页且仍选中 fork:a27
        s, _ = feed(s, key_ev("ESC"))
        self.assertEqual(s["overlay"]["code"], "a26")
        self.assertEqual(s["overlay"]["selected_key"], "fork:a27")
        # 再按 Esc 回到任务页且仍选中 a26
        s, _ = feed(s, key_ev("ESC"))
        self.assertIsNone(s["overlay"])
        self.assertEqual(s["selected_code"], "a26")

        # 在跑任务默认停在运行日志，且实时 tick 刷新保留原位置
        s_live, _ = feed(dict(self.state, selected_code="a62"), {"type": "detail_data", "code": "a62", "meta": {"has_log": True, "latest_step": "正在跑测试"}})
        self.assertEqual(s_live["overlay"]["selected_key"], "view:log")
        s_live, _ = feed(s_live, key_ev("DOWN"))
        self.assertEqual(s_live["overlay"]["selected_key"], "view:procs")
        s_live, _ = feed(s_live, key_ev("DOWN"))
        self.assertEqual(s_live["overlay"]["selected_key"], "fork:a63")
        _, tick_acts = feed(s_live, {"type": "tick", "now": self.now + 2})
        self.assertIn({"type": "open_detail", "code": "a62", "refresh_in_place": True}, tick_acts)
        s_live, _ = feed(s_live, {"type": "detail_data", "code": "a62", "refresh_in_place": True, "meta": {"has_log": True, "latest_step": "正在提交"}})
        self.assertEqual(s_live["overlay"]["selected_key"], "fork:a63")

    def test_log_follow_scroll_and_end(self):
        s, _ = feed(self.state, key_ev("l"))
        s, _ = feed(s, {"type": "log_data", "code": "a62", "lines": [f"line {i}" for i in range(40)], "log_pos": 100, "done": False, "replace": True})
        self.assertTrue(s["overlay"]["follow_bottom"])
        scroll_bottom = s["overlay"]["scroll"]
        s, _ = feed(s, key_ev("UP"))
        self.assertFalse(s["overlay"]["follow_bottom"])
        self.assertLess(s["overlay"]["scroll"], scroll_bottom)
        s, _ = feed(s, key_ev("END"))
        self.assertTrue(s["overlay"]["follow_bottom"])
        self.assertEqual(s["overlay"]["scroll"], scroll_bottom)

    def test_tell_and_stop_confirm_arrows_only(self):
        # 插话
        s, _ = feed(dict(self.state, selected_code="a62"), key_ev("t"), key_ev("先"), key_ev("跑"), key_ev("ENTER"))
        self.assertIsNone(s["overlay"])
        s, _ = feed(s, {"type": "tell_done", "result": {"ok": True, "message": "Sent to a62"}})
        self.assertIn("已发送", s["message"])
        # 排队插话
        s, _ = feed(s, {"type": "tell_done", "result": {"ok": True, "message": "Sent to a65 (queued)"}})
        self.assertIn("第一项", s["message"])
        # 停掉确认默认停在「取消」，→ 切到「停掉」再回车
        stop_info = {"ok": True, "code": "a62", "run": self.rd["runs"][0], "workers": [self.rd["runs"][1], self.rd["runs"][2]]}
        s, _ = feed(dict(self.state, selected_code="a62"), {"type": "stop_info", "result": stop_info})
        self.assertEqual(s["overlay"]["btn_idx"], 0)
        s_cancel, acts_c = feed(s, key_ev("ENTER"))
        self.assertIsNone(s_cancel["overlay"])
        self.assertEqual(acts_c, [])
        s_go, acts_g = feed(s, key_ev("RIGHT"), key_ev("ENTER"))
        self.assertIsNone(s_go["overlay"])
        self.assertEqual(acts_g, [{"type": "do_stop", "code": "a62"}])

    def test_settings_options_custom_reset_and_live_lang_switch(self):
        s = tui.new_state(runs_data=self.rd, settings_data=self.sd, now=self.now, width=100, height=30, initial_tab="settings")
        self.assertEqual(s["tab"], "settings")
        flat = tui._settings_flat_items(self.sd)
        self.assertEqual(flat[0]["alias"], "boss")
        lang_item = next(x for x in flat if x["alias"] == "lang")
        # 打开语言选项并切成英文，整个界面马上换语言
        s, _ = feed(s, {"type": "setting_options", "item": lang_item, "options": ["auto", "en", "zh"], "warning": ""})
        self.assertEqual(s["overlay"]["type"], "setting_select")
        self.assertEqual(s["overlay"]["entries"][s["overlay"]["idx"]]["value"], "zh")
        s, acts = feed(s, key_ev("UP"), key_ev("ENTER"))
        self.assertEqual(acts, [{"type": "save_setting", "name": "AGY_LANG", "value": "en", "role_tool": ""}])
        s, _ = feed(s, {"type": "setting_saved", "result": {"ok": True, "spec": settings.SPEC_BY_KEY["AGY_LANG"], "after": "en", "warning": ""}})
        self.assertEqual(s["lang"], "en")
        self.assertIn("Updated:", s["message"])
        g = tui.StyledGrid(30, 100)
        tui.render(s, g)
        self.assertIn("Tasks", g.row_text(0))
        self.assertIn("Settings", g.row_text(0))

        # 模型类含「自动」与「手动输入」，改过的末尾含「恢复默认」
        worker_model = next(x for x in flat if x["alias"] == "worker-model")
        worker_model_mod = dict(worker_model, source="global", value="fake-model-x", tool="agy", auto_display="gemini-helium-xhigh")
        s_zh = tui.new_state(runs_data=self.rd, settings_data=self.sd, now=self.now, width=100, height=30, lang="zh", initial_tab="settings")
        s_zh, _ = feed(s_zh, {"type": "setting_options", "item": worker_model_mod, "options": ["fake-model-a", "fake-model-x"], "warning": ""})
        kinds = [e["kind"] for e in s_zh["overlay"]["entries"]]
        self.assertEqual(kinds[-2:], ["custom", "reset"])
        labels = [e["label"] for e in s_zh["overlay"]["entries"]]
        self.assertIn("自动", labels)
        self.assertIn("手动输入", labels)
        self.assertTrue(any("恢复默认" in lb for lb in labels))

    def test_roles_table_interaction_and_boss_auto_dim(self):
        with open(os.path.join(self.tmp_home, "boss.last"), "w", encoding="utf-8") as f:
            f.write("boss_tool=claude\nboss_app=Claude Code\nboss_ver=2.1.354\nboss_model=claude-opus-5-6\nboss_effort=max\n")
        settings.save_file({"AGY_REVIEWER": "boss", "AGY_LANG": "zh"}, home=self.tmp_home)
        sd = settings.resolve_all(env={}, home=self.tmp_home, cwd=self.tmp_home)
        sd["boss_last"] = status.read_boss_last(self.tmp_home)
        st = tui.new_state(runs_data=self.rd, settings_data=sd, now=self.now, width=120, height=28, lang="zh", initial_tab="settings")

        # 老板设为 auto 时模型/强度灰色显示 boss.last 真实值，←→ 跳过不可改格
        g = tui.StyledGrid(28, 120)
        tui.render(st, g)
        row3 = g.row_text(3)
        self.assertIn("跟随会话", row3)
        self.assertIn("claude-opus-5-6", row3)
        self.assertIn("max", row3)
        c_model_x = tui.display_width(row3[:row3.index("claude-opus-5-6")])
        self.assertEqual(g.cells[3][c_model_x][1], "dim")
        st_r, _ = feed(st, key_ev("RIGHT"))
        self.assertEqual(st_r["settings_col"], 0)
        # 手动把光标放到不可改格并回车，应提示不能单独改
        st_bad, acts_bad = feed(dict(st, settings_col=1), key_ev("ENTER"))
        self.assertEqual(acts_bad, [])
        self.assertIn("不能单独改", st_bad["message"])

        # 编排（agy）可以 ←→ 换列到 model、effort，选中格为 btn_active
        st_p, _ = feed(st, key_ev("DOWN"), key_ev("RIGHT"))
        self.assertEqual((st_p["settings_idx"], st_p["settings_col"]), (1, 1))
        g_p = tui.StyledGrid(28, 120)
        tui.render(st_p, g_p)
        row4 = g_p.row_text(4)
        self.assertIn("gemini-4-carbon-high", row4)
        cx = tui.display_width(row4[:row4.index("gemini-4-carbon-high")])
        self.assertEqual(g_p.cells[4][cx][1], "btn_active")
        # 审核设为 boss，从编排模型列 ↓ 过去自动回退到工具列
        st_rev, _ = feed(st_p, key_ev("DOWN"))
        self.assertEqual((st_rev["settings_idx"], st_rev["settings_col"]), (2, 0))
        # 继续 ↓ 进入并发组，←→ 在角色表外无效
        st_conc, _ = feed(st_rev, key_ev("DOWN"), key_ev("DOWN"), key_ev("RIGHT"))
        self.assertEqual((st_conc["settings_idx"], st_conc["settings_col"]), (4, 0))

        # 选模型弹层：claude 模型无探测列表时仍显示「自动」和「手动输入」
        with mock.patch.object(settings, "probe_models_for_tool", return_value=(None, "claude model list is not probed")):
            opts, warn = tui._probe_options_for_item({"key": "AGY_PLANNER_MODEL", "alias": "planner-model", "tool": "claude"}, lang="zh")
        self.assertEqual(opts, ["auto"])
        self.assertTrue(warn)
        s_opt, _ = feed(st_p, {"type": "setting_options", "item": {"key": "AGY_PLANNER_MODEL", "alias": "planner-model", "tool": "claude", "value": "auto", "source": "default"}, "options": opts, "warning": warn})
        self.assertEqual([e["label"] for e in s_opt["overlay"]["entries"]], ["自动", "手动输入"])

        # 换角色工具时提示模型和强度已回到自动
        s_sw, _ = feed(st_p, {"type": "setting_saved", "result": {"ok": True, "spec": settings.SPEC_BY_KEY["AGY_PLANNER"], "after": "codex", "reset_keys": ["AGY_PLANNER_MODEL", "AGY_PLANNER_EFFORT"]}})
        self.assertIn("已回到自动", s_sw["message"])

        # 无 boss.last 记录时显示 —
        sd_empty = dict(sd, boss_last={})
        st_e = tui.new_state(runs_data=self.rd, settings_data=sd_empty, now=self.now, width=120, height=28, lang="zh", initial_tab="settings")
        ge = tui.StyledGrid(28, 120)
        tui.render(st_e, ge)
        self.assertEqual(ge.row_text(3).count("—"), 2)

    def test_detail_todo_window_from_review_prio_and_reviewing_list(self):
        runs_dir = os.path.join(self.tmp_home, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        now = int(self.now)
        # 构造主任务 a10（高优先）+ 分身 a11 + 正在审核任务 a12 + 审核记录 c12 + 已完成带审核结论 a13
        review_md = os.path.join(self.tmp_home, "review.md")
        with open(review_md, "w", encoding="utf-8") as f:
            f.write("结论：通过\n\n## 必须改\n\n无。\n")
        helpers.write_rec(self.tmp_home, "a10", {"kind": "agy", "role": "lead", "batch": "prio-b", "proj": "demo", "st": "running", "start": str(now - 60)})
        helpers.write_rec(self.tmp_home, "a11", {"kind": "agy", "role": "worker", "parent": "a10", "name": "sub", "batch": "sub", "proj": "demo", "st": "running", "start": str(now - 50)})

        r10 = {
            "code": "a10", "kind": "agy", "role": "lead", "group": "5d0a7e94-0000", "via": "side",
            "batch": "prio-b", "title": "高优先任务", "proj": "demo", "root": "~/work/demo",
            "model": "gemini-helium-xhigh", "conv": "conv-10", "prio": "normal",
            "st": "running", "start": str(now - 60), "run": str(now - 60), "last": now - 1,
        }
        r11 = {
            "code": "a11", "kind": "agy", "role": "worker", "parent": "a10", "name": "sub",
            "group": "5d0a7e94-0000", "batch": "sub", "proj": "demo", "prio": "normal",
            "st": "running", "start": str(now - 50), "run": str(now - 50), "last": now - 2,
        }
        r12 = {
            "code": "a12", "kind": "agy", "role": "lead", "group": "5d0a7e94-0000",
            "batch": "rev-b", "title": "审核中任务", "proj": "demo",
            "st": "done", "rc": "0", "start": str(now - 200), "run": str(now - 200), "end": str(now - 20), "last": now - 20,
        }
        c12 = {
            "code": "c12", "kind": "review", "parent": "a12", "group": "5d0a7e94-0000",
            "batch": "rev-b", "proj": "demo", "st": "running", "start": str(now - 15), "run": str(now - 15), "last": now - 1,
        }
        r13 = {
            "code": "a13", "kind": "agy", "role": "lead", "group": "5d0a7e94-0000",
            "batch": "done-rev", "title": "已审核任务", "proj": "demo", "review_verdict": "pass", "review_file": review_md,
            "st": "done", "rc": "0", "tokens": "20000", "start": str(now - 400), "run": str(now - 400), "end": str(now - 100), "last": now - 100,
        }
        runs = [r10, r11, r12, c12, r13]
        sessions = {"5d0a7e94-0000": {"host": "5d0a7e94abcd", "group": "5d0a7e94-0000"}}
        rd = {"now": now, "runs": runs, "groups": status._grouped(runs, sessions), "sessions": sessions, "footer": {"heavy": "idle", "pressure": "1", "running": 0, "queued": 0, "cap": 5, "fork_cap": 8}}

        # 列表页：a12 在默认 only_live=True 下保留并显示「正在审核」，不把 c12 展开成分身
        st_list = tui.new_state(runs_data=rd, settings_data=self.sd, now=now, width=120, height=28, lang="zh", only_live=True)
        codes = [row["code"] for row in st_list["rows"] if row["selectable"]]
        self.assertIn("a12", codes)
        self.assertNotIn("c12", codes)
        g_list = tui.StyledGrid(28, 120)
        tui.render(st_list, g_list)
        self.assertIn("正在审核", g_list.text())

        # 按 p 切换优先级，写入 a10.rec 和分身 a11.rec，并显示黄色 ↑ 与「取消优先」
        st_det, _ = feed(dict(st_list, selected_code="a10"), {"type": "detail_data", "code": "a10", "run": r10, "runs": runs, "sessions": sessions, "meta": {"has_log": True, "todo": {"t": now, "items": [{"text": f"步骤 {i}", "state": "done" if i < 6 else ("doing" if i == 6 else "todo")} for i in range(1, 22)]}}})
        # 待办超出高度时围绕 doing 窗口化，末尾显示「还有 N 项」
        g_todo = tui.StyledGrid(30, 120)
        tui.render(dict(st_det, height=30), g_todo)
        self.assertIn("来自", g_todo.text())
        self.assertIn("5/21", g_todo.text())
        self.assertIn("步骤 6", g_todo.text())
        self.assertIn("还有 ", g_todo.text())
        # 无待办时不显示「待办」
        st_notodo, _ = feed(st_det, {"type": "detail_data", "code": "a10", "run": dict(r10, via=""), "runs": runs, "sessions": sessions, "meta": {"has_log": True}})
        g_notodo = tui.StyledGrid(30, 120)
        tui.render(dict(st_notodo, height=30), g_notodo)
        self.assertNotIn("待办", g_notodo.text())
        self.assertNotIn("来自", g_notodo.text())

        st_det, acts_p = feed(st_det, key_ev("p"))
        self.assertEqual(acts_p, [{"type": "toggle_prio", "code": "a10"}])
        st_det = tui.execute_actions(st_det, acts_p)
        self.assertEqual(session.load(os.path.join(runs_dir, "a10.rec")).get("prio"), "high")
        self.assertEqual(session.load(os.path.join(runs_dir, "a11.rec")).get("prio"), "high")
        g_prio = tui.StyledGrid(30, 120)
        tui.render(dict(st_det, height=30), g_prio)
        self.assertIn("取消优先", g_prio.text())
        row0 = g_prio.row_text(0)
        up_x = tui.display_width(row0[:row0.index("↑")])
        self.assertEqual(g_prio.cells[0][up_x][1], "warn")
        # 列表行同样显示黄色 ↑
        g_list_p = tui.StyledGrid(28, 120)
        tui.render(dict(st_det, overlay=None, height=28), g_list_p)
        p_line_idx = next(y for y in range(28) if "prio-b" in g_list_p.row_text(y))
        p_line = g_list_p.row_text(p_line_idx)
        self.assertEqual(g_list_p.cells[p_line_idx][tui.display_width(p_line[:p_line.index("↑")])][1], "warn")

        # 已完成任务含 review_file / review_verdict，显示「审核结论」并可回车打开 Markdown
        meta13 = tui._collect_detail_meta(r13, "zh")
        st_done, _ = feed(st_list, {"type": "detail_data", "code": "a13", "run": r13, "runs": runs, "sessions": sessions, "meta": meta13})
        g_done = tui.StyledGrid(30, 120)
        tui.render(dict(st_done, height=30), g_done)
        self.assertIn("审核结论", g_done.text())
        self.assertIn("通过", g_done.text())
        st_rev_doc, _ = feed(st_done, key_ev("ENTER"))
        self.assertEqual(st_rev_doc["overlay"]["type"], "doc")
        g_rdoc = tui.StyledGrid(30, 120)
        tui.render(dict(st_rev_doc, height=30), g_rdoc)
        self.assertIn("必须改", g_rdoc.text())

        # status.py 命令行格式化兼容全部新字段
        det_cli = status.format_detail(dict(r13, prio="high", boss_tool="claude", boss_app="Claude Code", boss_ver="2.1.354", boss_model="claude-opus-5-6", boss_effort="max"), runs, now=now, sessions=sessions, lang="zh", max_w=100)
        for token in ("任务：", "优先级：高", "老板：Claude Code 2.1.354 · claude-opus-5-6 · max", "审核：通过"):
            self.assertIn(token, det_cli)
        # 80x24 / 60x20 中英文布局不变量（设置页角色表 + 含待办详情页 + 审核中/优先列表）
        st_set = dict(st_list, tab="settings", overlay=None)
        for lang in ("zh", "en"):
            for w, h in ((80, 24), (60, 20)):
                for sname, s_obj in (("set", st_set), ("det_todo", st_det), ("list", dict(st_det, overlay=None))):
                    with self.subTest(lang=lang, size=f"{w}x{h}", page=sname):
                        gg = tui.StyledGrid(h, w)
                        tui.render(dict(s_obj, lang=lang, width=w, height=h), gg)
                        assert_grid_invariants(self, gg, h, w, f"{lang}/{sname}@{w}x{h}")

    def test_detail_title_fallback_from_brief(self):
        state_dir = os.path.join(self.tmp_home, "state")
        os.makedirs(state_dir, exist_ok=True)
        with open(os.path.join(state_dir, "wires-3.md"), "w", encoding="utf-8") as f:
            f.write("## 背景\n旧任务名不准\n\n## 要做的\n1. **修好连线高亮**：支持悬停\n2. 补齐单测\n")
        now = int(self.now)
        sessions = {"5d0a7e94-0000": {"host": "5d0a7e94abcd", "group": "5d0a7e94-0000"}}

        def _render_task_val(run_obj):
            meta = tui._collect_detail_meta(run_obj, "zh")
            ov = tui._build_detail_overlay(run_obj["code"], run_obj, [run_obj], sessions, now, "zh", meta=meta)
            left, _ = tui._detail_attr_pairs(ov, "zh")
            return dict(left)["任务"]

        # 登记为通用词或缺失时，现读说明文件
        r_generic = {"code": "a21", "kind": "agy", "group": "5d0a7e94-0000", "batch": "wires-3", "title": "背景", "state": state_dir, "st": "running", "start": str(now - 10)}
        r_empty = dict(r_generic, code="a22", title="")
        r_rw_manual = dict(r_generic, code="a23", title="返工第 1 轮（wires-3）")
        for r_case in (r_generic, r_empty, r_rw_manual):
            self.assertEqual(_render_task_val(r_case), "修好连线高亮 等 2 项")
            det_cli = status.format_detail(r_case, [r_case], now=now, sessions=sessions, lang="zh", max_w=100)
            self.assertIn("任务：修好连线高亮 等 2 项", det_cli)

        # 说明文件读不到时，TUI 回退批次名，CLI 不显示通用词
        r_miss = {"code": "a24", "kind": "agy", "group": "5d0a7e94-0000", "batch": "no-brief", "title": "结论", "state": state_dir, "st": "running", "start": str(now - 10)}
        self.assertEqual(_render_task_val(r_miss), "no-brief")
        det_miss = status.format_detail(r_miss, [r_miss], now=now, sessions=sessions, lang="zh", max_w=100)
        self.assertNotIn("任务：", det_miss)

        # 自动返工标题非通用时保持不变；前缀与通用词原标题自动清理/回读原批次说明
        r_rw_auto = dict(r_generic, code="a25", title="返工第 1 轮：原有任务名")
        self.assertEqual(_render_task_val(r_rw_auto), "返工第 1 轮：原有任务名")
        det_auto = status.format_detail(r_rw_auto, [r_rw_auto], now=now, sessions=sessions, lang="zh", max_w=100)
        self.assertIn("任务：返工第 1 轮：原有任务名", det_auto)

        r_prefixed = dict(r_generic, code="a26", title="wires-3：修好连线")
        self.assertEqual(_render_task_val(r_prefixed), "修好连线")
        self.assertIn("任务：修好连线", status.format_detail(r_prefixed, [r_prefixed], now=now, sessions=sessions, lang="zh", max_w=100))

        r_brief_prefix = dict(r_generic, code="a27", title="本批任务（一次提交）：修好对齐")
        ov_no_meta = tui._build_detail_overlay(r_brief_prefix["code"], r_brief_prefix, [r_brief_prefix], sessions, now, "zh", meta={})
        self.assertEqual(dict(tui._detail_attr_pairs(ov_no_meta, "zh")[0])["任务"], "修好对齐")

        r_rw_generic = dict(r_generic, code="a28", batch="wires-3-fix1", title="返工第 1 轮：背景")
        self.assertEqual(_render_task_val(r_rw_generic), "返工第 1 轮：修好连线高亮 等 2 项")
        self.assertIn(
            "任务：返工第 1 轮：修好连线高亮 等 2 项",
            status.format_detail(r_rw_generic, [r_rw_generic], now=now, sessions=sessions, lang="zh", max_w=100),
        )

        # 详情页「任务」下面显示「接着」，没有就不显示
        r_queued = dict(r_generic, code="a29", title="连续派批第一步", queue="step-2,step-3")
        ov_q = tui._build_detail_overlay(r_queued["code"], r_queued, [r_queued], sessions, now, "zh", meta={})
        left_q, _ = tui._detail_attr_pairs(ov_q, "zh")
        self.assertEqual(left_q[0], ("任务", "连续派批第一步"))
        self.assertEqual(left_q[1], ("接着", "step-2, step-3"))
        self.assertIn("接着：step-2, step-3", status.format_detail(r_queued, [r_queued], now=now, sessions=sessions, lang="zh", max_w=100))
        ov_no_q = tui._build_detail_overlay(r_empty["code"], r_empty, [r_empty], sessions, now, "zh", meta={})
        self.assertNotIn("接着", dict(tui._detail_attr_pairs(ov_no_q, "zh")[0]))


class TuiLayoutAndI18nTest(unittest.TestCase):
    def setUp(self):
        self.tmp_home = helpers.make_temp_dir("agy-tui-layout-")
        self.patchers = [
            mock.patch.object(activity, "RUNS", os.path.join(self.tmp_home, "runs")),
            mock.patch.object(status, "HOME", self.tmp_home),
            mock.patch.object(status, "RUNS", os.path.join(self.tmp_home, "runs")),
            mock.patch.object(session, "HOME", self.tmp_home),
        ]
        for p in self.patchers:
            p.start()

    def tearDown(self):
        for p in self.patchers:
            p.stop()
        helpers.rmtree_safe(self.tmp_home)

    def test_layout_matrix_extreme_and_300_runs(self):
        now, rd, sd = make_realistic_data(n_history=300, include_extreme=True)
        for lang in ("zh", "en"):
            sd_lang = dict(sd, items=[
                (dict(x, value=lang) if x["key"] == "AGY_LANG" else x)
                for x in sd["items"]
            ])
            # 准备多种页面状态
            base = tui.new_state(runs_data=rd, settings_data=sd_lang, now=now, width=100, height=30, lang=lang, only_live=False)
            live_only = tui.new_state(runs_data=rd, settings_data=sd_lang, now=now, width=100, height=30, lang=lang, only_live=True)
            empty = tui.new_state(
                runs_data={"now": now, "runs": [], "groups": [], "sessions": {}, "footer": {"heavy": "idle", "pressure": "1", "running": 0, "queued": 0, "cap": 3, "fork_cap": 4}},
                settings_data=sd_lang, now=now, width=100, height=30, lang=lang,
            )
            page2, _ = feed(base, key_ev("RIGHT"))
            det_done, _ = feed(dict(base, selected_code="a26"), {"type": "detail_data", "code": "a26", "meta": sample_detail_meta(lang)})
            det_live, _ = feed(dict(base, selected_code="a62"), {"type": "detail_data", "code": "a62", "meta": {"has_log": True, "latest_step": "正在跑测试" if lang == "zh" else "running tests", "brief_path": "/fake/repo/.agy/login.md"}})
            det_fork, _ = feed(dict(base, selected_code="a63"), {"type": "detail_data", "code": "a63", "meta": {"has_log": True, "latest_step": "正在改 store.go" if lang == "zh" else "editing store.go"}})
            doc_st, _ = feed(det_done, key_ev("ENTER"))
            log_st, _ = feed(base, {"type": "log_data", "code": "a62", "lines": ["步骤 1：运行单元测试", "log line with very long path /a/b/c/d/e/f/g/h/i/j/k.go", "ok 0.4s"], "done": False, "replace": True})
            stop_st, _ = feed(dict(base, selected_code="a62"), {"type": "stop_info", "result": {"ok": True, "code": "a62", "run": rd["runs"][0], "workers": [rd["runs"][1]]}})
            tell_st, _ = feed(dict(base, selected_code="a62"), key_ev("t"), key_ev("测"), key_ev("试"))
            set_st = tui.new_state(runs_data=rd, settings_data=sd_lang, now=now, width=100, height=30, lang=lang, initial_tab="settings")
            mode_item = next(x for x in sd_lang["items"] if x["alias"] == "mode")
            set_opt, _ = feed(set_st, {"type": "setting_options", "item": mode_item, "options": ["gentle", "balanced", "extreme"], "warning": ""})
            hlp_st, _ = feed(base, key_ev("?"))

            states = [
                ("runs_live", live_only), ("runs", base), ("empty", empty), ("page2", page2),
                ("det_done", det_done), ("det_live", det_live), ("det_fork", det_fork),
                ("doc", doc_st), ("log", log_st), ("stop", stop_st),
                ("tell", tell_st), ("settings", set_st), ("set_opt", set_opt), ("help", hlp_st),
            ]
            for w in (40, 49, 50, 60, 80, 100, 120, 200):
                for h in (12, 24, 30, 60):
                    for sname, st in states:
                        g = tui.StyledGrid(h, w)
                        tui.render(dict(st, width=w, height=h), g)
                        assert_grid_invariants(self, g, h, w, f"{lang}/{sname}@{w}x{h}")
                        if w < tui.MIN_WIDTH:
                            self.assertIn(tui._tr("tui.too_small", lang), g.text())

    def test_chinese_no_unexpected_english_words(self):
        now, rd, sd = make_realistic_data(n_history=20)
        base = tui.new_state(runs_data=rd, settings_data=sd, now=now, width=100, height=30, lang="zh", only_live=False)
        det_done, _ = feed(dict(base, selected_code="a26"), {"type": "detail_data", "code": "a26", "meta": sample_detail_meta("zh")})
        det_live, _ = feed(dict(base, selected_code="a62"), {"type": "detail_data", "code": "a62", "meta": {"has_log": True, "latest_step": "正在跑测试", "brief_path": "/fake/repo/.agy/login.md"}})
        set_st = tui.new_state(runs_data=rd, settings_data=sd, now=now, width=100, height=30, lang="zh", initial_tab="settings")
        mode_item = next(x for x in sd["items"] if x["alias"] == "mode")
        set_opt, _ = feed(set_st, {"type": "setting_options", "item": mode_item, "options": ["gentle", "balanced", "extreme"], "warning": ""})
        stop_st, _ = feed(dict(base, selected_code="a62"), {"type": "stop_info", "result": {"ok": True, "code": "a62", "run": rd["runs"][0], "workers": [rd["runs"][1]]}})
        hlp_st, _ = feed(base, key_ev("?"))
        empty_st = tui.new_state(runs_data={"now": now, "runs": [], "groups": [], "sessions": {}, "footer": {"heavy": "idle", "pressure": "1", "running": 0, "queued": 0, "cap": 3, "fork_cap": 4}}, settings_data=sd, now=now, width=100, height=30, lang="zh")

        user_tokens = [
            "Claude Code", "pixel/bots-m1", "agy-skill", "pixel", "site", "mygo", "backend", "ui", "concurrency",
            "multi-1", "en-1", "bad-build", "bots-edit-1", "release-fix-", "gemini-helium-xhigh", "gemini-4-carbon-high",
            "clirelay/gpt-6.3-astra", "clirelay", "gpt-6.3-as", "claude-fable-5-2", "bots-edit-1.md", "bots-edit-1.out.md",
            "login.md", "/fake/repo/.agy/", "store.go", "handler", "frontend",
            "7c1e9a20", "2f8b4c61", "9f8e7d6c",
        ] + [f"release-fix-{i}" for i in range(40)] + [f"历史批次-{i}" for i in range(40)]
        g_set_zh = tui.StyledGrid(40, 100)  # 高到几组设置一屏放得下
        tui.render(dict(set_st, height=40), g_set_zh)
        for sec in ("角色", "并发", "流程", "界面"):
            self.assertIn(sec, g_set_zh.text())
        self.assertNotIn("group", g_set_zh.text())
        for name, st in (
            ("runs", base), ("empty", empty_st), ("det_done", det_done), ("det_live", det_live),
            ("settings", set_st), ("set_opt", set_opt), ("stop", stop_st), ("help", hlp_st),
        ):
            g = tui.StyledGrid(30, 100)
            tui.render(st, g)
            g_txt = g.text()
            bad = [
                w for w in test_i18n.unexpected_english_words(g_txt, user_tokens)
                if not (re.search(rf"{re.escape(w)}[^\s]*…", g_txt) and any(w in ut for ut in user_tokens))
            ]
            self.assertEqual(bad, [], f"unexpected English in zh {name}: {bad}\n{g_txt}")
        g_runs = tui.StyledGrid(30, 100)
        tui.render(base, g_runs)
        self.assertIn("刚启动，正在看说明", g_runs.text())
        self.assertIn("排队：同目录有另一个 agy 在跑", g_runs.text())
        g_stop = tui.StyledGrid(30, 100)
        tui.render(stop_st, g_stop)
        self.assertNotIn("bots-edit-1", g_stop.row_text(0))

    def test_wrap_text_no_punct_at_line_start(self):
        lines = tui.wrap_text("中文排版测试数据，这里不应该让逗号落到行首。English word should stay intact.", 14)
        for line in lines:
            self.assertLessEqual(tui.display_width(line), 14, line)
            if line:
                self.assertNotIn(line[0], tui._NO_LINE_START, f"line starts with punctuation: {line!r}")

    def test_shot_html_themes_and_optional_capture(self):
        now, rd, sd = make_realistic_data(n_history=38)
        zh_st = tui.new_state(runs_data=rd, settings_data=sd, now=now, width=100, height=30, lang="zh")
        g = tui.StyledGrid(30, 100)
        tui.render(zh_st, g)
        h_dark = shot_html.grid_to_html(g, theme="dark", title="tasks-dark")
        h_light = shot_html.grid_to_html(g, theme="light", title="tasks-light")
        self.assertIn("#0f1117", h_dark)
        self.assertIn("#5fafff", h_dark)
        self.assertIn("#ffffff", h_light)
        self.assertIn("#005fd7", h_light)
        plain_dark = re.sub(r"<[^>]+>|\s+", "", h_dark)
        plain_light = re.sub(r"<[^>]+>|\s+", "", h_light)
        self.assertIn("登录页改版", plain_dark)
        self.assertIn("登录页改版", plain_light)
        self.assertIn("<!doctype html>", h_dark)

        if os.environ.get("AGY_WRITE_SHOTS") == "1":
            write_all_shots()


def write_all_shots(out_dir=None):
    """生成 ui-1 的字符截图与彩色 PNG 截图（用于审阅，不污染仓库源码）。"""
    out_dir = out_dir or os.path.join(helpers.REPO_ROOT, ".agy", "shots", "ui-1")
    os.makedirs(out_dir, exist_ok=True)
    now, rd, sd = make_realistic_data(n_history=38)
    sd_zh = dict(sd, items=[dict(x, value="zh") if x["key"] == "AGY_LANG" else x for x in sd["items"]])
    sd_en = dict(sd, items=[dict(x, value="en") if x["key"] == "AGY_LANG" else x for x in sd["items"]])
    rd_idle = dict(rd, runs=[r for r in rd["runs"] if r["st"] not in status.LIVE], footer=dict(rd["footer"], running=0, queued=0, pressure="1"))
    rd_empty = {"now": now, "runs": [], "groups": [], "sessions": {}, "footer": {"heavy": "idle", "pressure": "1", "running": 0, "queued": 0, "cap": 3, "fork_cap": 4}}

    base = tui.new_state(runs_data=rd, settings_data=sd_zh, now=now, width=100, height=30, lang="zh")
    idle = tui.new_state(runs_data=rd_idle, settings_data=sd_zh, now=now, width=100, height=30, lang="zh")
    empty = tui.new_state(runs_data=rd_empty, settings_data=sd_zh, now=now, width=100, height=30, lang="zh")
    page2, _ = feed(base, key_ev("RIGHT"))
    det_done, _ = feed(dict(base, selected_code="a26"), {"type": "detail_data", "code": "a26", "meta": sample_detail_meta("zh")})
    det_live, _ = feed(dict(base, selected_code="a62"), {"type": "detail_data", "code": "a62", "meta": {"has_log": True, "latest_step": "正在跑测试", "brief_path": "/fake/repo/.agy/login.md"}})
    det_fork, _ = feed(dict(base, selected_code="a27"), {"type": "detail_data", "code": "a27", "meta": {"has_log": True, "latest_step": "git commit"}})
    doc_st, _ = feed(det_done, key_ev("ENTER"))
    stop_st, _ = feed(dict(base, selected_code="a62"), {"type": "stop_info", "result": {"ok": True, "code": "a62", "run": rd["runs"][0], "workers": [rd["runs"][1], rd["runs"][2]]}})
    tell_st, _ = feed(dict(base, selected_code="a62"), key_ev("t"), key_ev("先"), key_ev("跑"), key_ev("单"), key_ev("测"))
    set_st = tui.new_state(runs_data=rd, settings_data=sd_zh, now=now, width=100, height=30, lang="zh", initial_tab="settings")
    mode_item = next(x for x in sd_zh["items"] if x["alias"] == "mode")
    set_opt, _ = feed(set_st, {"type": "setting_options", "item": mode_item, "options": ["gentle", "balanced", "extreme"], "warning": ""})
    hlp_st, _ = feed(base, key_ev("?"))
    en_runs = tui.new_state(runs_data=rd, settings_data=sd_en, now=now, width=100, height=30, lang="en")
    en_set = tui.new_state(runs_data=rd, settings_data=sd_en, now=now, width=100, height=30, lang="en", initial_tab="settings")

    for name, st in (
        ("runs-zh", base), ("runs-idle-zh", idle), ("runs-empty-zh", empty), ("runs-page2-zh", page2),
        ("detail-done-zh", det_done), ("detail-live-zh", det_live), ("detail-fork-zh", det_fork),
        ("report-zh", doc_st), ("stop-confirm-zh", stop_st), ("tell-zh", tell_st),
        ("settings-zh", set_st), ("settings-mode-zh", set_opt), ("help-zh", hlp_st),
        ("runs-en", en_runs), ("settings-en", en_set),
    ):
        for w, h in ((80, 24), (100, 30)):
            g = tui.StyledGrid(h, w)
            tui.render(dict(st, width=w, height=h), g)
            with open(os.path.join(out_dir, f"{name}-{w}x{h}.txt"), "w", encoding="utf-8") as f:
                f.write(g.text() + "\n")

    # 窗口太小
    g_sm = tui.StyledGrid(9, 44)
    tui.render(dict(base, width=44, height=9), g_sm)
    with open(os.path.join(out_dir, "too-small-zh.txt"), "w", encoding="utf-8") as f:
        f.write(g_sm.text() + "\n")

    # 彩色 PNG（100x30）
    png_specs = (
        ("tasks-dark.png", base, "dark"),
        ("tasks-light.png", base, "light"),
        ("detail-done-dark.png", det_done, "dark"),
        ("report-dark.png", doc_st, "dark"),
        ("stop-confirm-dark.png", stop_st, "dark"),
        ("settings-option-dark.png", set_opt, "dark"),
    )
    for fname, st, theme in png_specs:
        g = tui.StyledGrid(30, 100)
        tui.render(st, g)
        shot_html.render_png(g, os.path.join(out_dir, fname), theme=theme, title=fname)


class TuiPtyTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-tui-home-")
        self.repo = helpers.make_temp_dir("agy-tui-repo-")
        self.state = helpers.init_repo(self.repo)
        self.bin_dir = helpers.make_temp_dir("agy-tui-bin-")
        helpers.make_fake_agy(self.bin_dir, os.path.join(self.home, "agy.jsonl"))
        self.sleeper = helpers.spawn_sleeper()
        now = int(time.time())
        helpers.write_rec(self.home, "a1", {
            "kind": "agy", "role": "lead", "group": "sess-11112222", "host": "host1111",
            "batch": "pty-live-1", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 30), "run": str(now - 25), "pid": str(self.sleeper.pid),
            "model": "gemini-helium-xhigh", "effort": "xhigh",
        })
        for i in range(25):
            helpers.write_rec(self.home, f"a{10 + i}", {
                "kind": "agy", "role": "lead", "group": "sess-11112222", "host": "host1111",
                "batch": f"pty-hist-{i}", "proj": "demo", "root": self.repo, "state": self.state,
                "start": str(now - 500 - i * 100), "run": str(now - 490 - i * 100),
                "end": str(now - 400 - i * 100), "rc": "0", "tokens": "12000",
                "model": "gemini-helium-xhigh", "effort": "xhigh",
            })

    def tearDown(self):
        helpers.kill_proc(self.sleeper)
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)
        helpers.rmtree_safe(self.bin_dir)

    def _run_pty_sequence(self, args, extra_env, steps):
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 100, 0, 0))
        attrs = termios.tcgetattr(slave)
        attrs[3] |= termios.ECHO | termios.ICANON
        termios.tcsetattr(slave, termios.TCSANOW, attrs)
        before = termios.tcgetattr(slave)
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=extra_env)

        def _attach():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        proc = subprocess.Popen(
            [AGYCTL, *args], cwd=self.repo, env=env,
            stdin=slave, stdout=slave, stderr=slave,
            close_fds=True, preexec_fn=_attach,
        )
        buf = b""
        try:
            screen = VT(24, 100)
            dec = codecs.getincrementaldecoder("utf-8")("replace")

            def drain(wait_s, marker=None):
                """读到 marker 出现为止。界面只重画变化的部分，整串字不一定连着输出，所以看画面；
                TERM=dumb 时是一行行往下打，可能滚出画面，所以原始输出也看。"""
                nonlocal buf
                fresh = ""
                deadline = time.time() + wait_s
                while time.time() < deadline:
                    if marker and (marker in fresh or marker in screen.text()):
                        return
                    r, _, _ = select.select([master], [], [], 0.05)
                    if r:
                        try:
                            chunk = os.read(master, 8192)
                        except OSError:
                            break
                        if not chunk:
                            break
                        buf += chunk
                        text = dec.decode(chunk)
                        fresh += text
                        screen.feed(text)
                else:
                    if marker:
                        raise AssertionError(f"没等到「{marker}」：{screen.text()}")

            drain(WAIT, "pty-live-1")
            for step in steps:
                payload, pause = step[0], step[1]
                marker = step[2] if len(step) > 2 else None
                os.write(master, payload)
                drain(pause, marker)
            deadline = time.time() + WAIT
            while proc.poll() is None and time.time() < deadline:
                drain(0.05)
            rc = proc.wait(timeout=WAIT)
            after = termios.tcgetattr(master)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=WAIT)
            os.close(slave)
            os.close(master)
        return rc, buf.decode("utf-8", "replace"), before, after

    def test_pty_both_arrow_encodings_and_vt_verify(self):
        for name, right, left, down in (
            ("csi", b"\x1b[C", b"\x1b[D", b"\x1b[B"),
            ("ss3", b"\x1bOC", b"\x1bOD", b"\x1bOB"),
        ):
            with self.subTest(encoding=name):
                # → ← ↓ 回车 Esc Tab q
                rc, out, before, after = self._run_pty_sequence(
                    ["tui"],
                    {"TERM": "xterm-256color", "AGY_LANG": "zh"},
                    [
                        (right, 0.2),
                        (left, 0.2),
                        (down, 0.2),
                        (b"\r", WAIT, "给它插话"),
                        (b"\x1b", WAIT, "设置"),
                        (b"\t", WAIT, "近 7 天"),
                        (b"\t", WAIT, "档位"),
                        (b"q", 0.2),
                    ],
                )
                self.assertEqual(rc, 0)
                vt = VT(24, 100)
                vt.feed(out)
                txt = vt.text()
                self.assertIn("任务", txt)
                self.assertIn("设置", txt)
                self.assertIn("档位", txt)
                self.assertEqual(after[3] & (termios.ECHO | termios.ICANON), before[3] & (termios.ECHO | termios.ICANON))
                self.assertEqual(after[0], before[0])

    def test_pty_key_right_after_esc_is_not_lost(self):
        # Esc 和后面的键一起到（机器忙时常见）：先回列表，再切到统计页，后一个键不能被吞掉
        rc, _, _, _ = self._run_pty_sequence(
            ["tui"], {"TERM": "xterm-256color", "AGY_LANG": "zh"},
            [(b"\r", WAIT, "Esc 返回"), (b"\x1b\t", WAIT, "近 7 天"), (b"q", 0.2)],
        )
        self.assertEqual(rc, 0)
        for nxt, put_back in (("\t", "unget_wch"), (tui.curses.KEY_DOWN, "ungetch")):
            scr = mock.Mock()
            scr.get_wch.return_value = nxt
            with self.subTest(key=nxt), mock.patch.object(tui.curses, put_back) as back:
                self.assertEqual(tui._read_curses_esc_key(scr), "ESC")
                back.assert_called_once_with(nxt)

    def test_pty_english_and_ctrl_c_and_no_color_and_dumb(self):
        rc_en, out_en, before_en, after_en = self._run_pty_sequence(
            ["tui"], {"TERM": "xterm-256color", "AGY_LANG": "en"}, [(b"\t", WAIT, "Last 7 days"), (b"\t", WAIT, "Roles"), (b"\x03", 0.2)]
        )
        self.assertEqual(rc_en, 0)
        vt = VT(24, 100)
        vt.feed(out_en)
        self.assertIn("Tasks", vt.text())
        self.assertIn("Settings", vt.text())
        self.assertEqual(after_en[3] & (termios.ECHO | termios.ICANON), before_en[3] & (termios.ECHO | termios.ICANON))

        rc_nc, out_nc, _, _ = self._run_pty_sequence(
            ["tui"], {"TERM": "xterm-256color", "NO_COLOR": "1", "AGY_LANG": "zh"}, [(b"q", 0.2)]
        )
        self.assertEqual(rc_nc, 0)
        self.assertIn("pty-live-1", out_nc)

        rc_d, out_d, _, _ = self._run_pty_sequence(
            ["tui"], {"TERM": "dumb", "AGY_LANG": "zh"}, [(b"\x1b[C", 0.2), (b"q", 0.2)]
        )
        self.assertEqual(rc_d, 0)
        self.assertIn("pty-live-1", out_d)

    def test_pty_matches_render_80x24_and_120x30(self):
        # 避免跨整分导致时钟 HH:MM 不一致
        if time.localtime().tm_sec >= 50:
            time.sleep(61 - time.localtime().tm_sec)
        # 固定假门禁信号与汇报文件，保证子进程与画面函数数据完全一致
        fake_gate = os.path.join(self.home, "fake-gate.json")
        with open(fake_gate, "w", encoding="utf-8") as f:
            json.dump({"level": 1, "r": 0.8, "load": 0.2, "out_mb": 0.0, "ncpu": 8, "mem_gb": 16}, f)
        now = int(time.time())
        # 把 a1 改成整分钟偏移，避免 1-2 秒内「30s -> 31s」跳动
        helpers.write_rec(self.home, "a1", {
            "kind": "agy", "role": "lead", "group": "sess-11112222", "host": "host1111",
            "batch": "pty-live-1", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 600), "run": str(now - 600), "pid": str(self.sleeper.pid),
            "model": "gemini-helium-xhigh", "effort": "xhigh",
        })
        for i in range(25):
            bname = f"pty-hist-{i}"
            with open(os.path.join(self.state, f"{bname}.out.md"), "w", encoding="utf-8") as f:
                f.write(f"# {bname} 汇报\n\n已完成改动并验证通过。\n")

        extra_env = {
            "TERM": "xterm-256color",
            "LC_ALL": "zh_CN.UTF-8",
            "AGY_LANG": "zh",
            "AGY_MODE": "balanced",
            "AGY_HEAVY_MAX": "3",
            "AGY_MAX_WORKERS": "auto",
            "AGY_GATE_FAKE": fake_gate,
        }
        seq = [
            ("tasks", None),
            ("all", b"a"),
            ("page2", b"\x1b[C"),
            ("detail", b"\r"),
            ("report", b"\r"),
            ("back_detail", b"\x1b"),
            ("back_list", b"\x1b"),
            ("settings", b"3"),
        ]
        for rows_n, cols_n in ((24, 80), (30, 120)):
            with self.subTest(size=f"{cols_n}x{rows_n}"):
                # 在同一环境下构造画面函数的基准状态
                env_dict = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=extra_env)
                with mock.patch.dict(os.environ, env_dict, clear=True), \
                     mock.patch.object(activity, "RUNS", os.path.join(self.home, "runs")), \
                     mock.patch.object(status, "HOME", self.home), \
                     mock.patch.object(status, "RUNS", os.path.join(self.home, "runs")), \
                     mock.patch.object(session, "HOME", self.home), \
                     mock.patch.object(session, "SESS", os.path.join(self.home, "sessions")):
                    cur_now = time.time()
                    rd, sd = tui._load_all_data()
                    sim = tui.new_state(runs_data=rd, settings_data=sd, now=cur_now, width=cols_n, height=rows_n, lang="zh")

                master, slave = pty.openpty()
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows_n, cols_n, 0, 0))
                def _attach():
                    os.setsid()
                    fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
                proc = subprocess.Popen(
                    [AGYCTL, "tui"], cwd=self.repo, env=env_dict,
                    stdin=slave, stdout=slave, stderr=slave,
                    close_fds=True, preexec_fn=_attach,
                )
                vt = VT(rows_n, cols_n)
                dec = codecs.getincrementaldecoder("utf-8")("replace")

                def pump(wait_s):
                    end = time.time() + wait_s
                    while time.time() < end:
                        r, _, _ = select.select([master], [], [], 0.03)
                        if r:
                            try:
                                chunk = os.read(master, 65536)
                            except OSError:
                                return
                            if not chunk:
                                return
                            vt.feed(dec.decode(chunk))

                try:
                    # 等待首帧完成
                    deadline = time.time() + WAIT
                    while time.time() < deadline:
                        pump(0.1)
                        if "pty-live-1" in vt.text():
                            break
                    for step_name, key_bytes in seq:
                        dur_re = re.compile(r"\d+ 小时 \d{2} 分 \d{2} 秒|\d+ 分 \d{2} 秒|\d+ 秒")
                        clk_re = re.compile(r"\d{2}:\d{2}:\d{2}")

                        def _mask(lines_in):
                            out = [dur_re.sub("<DUR>", ln) for ln in lines_in]
                            if out:
                                out[0] = clk_re.sub("<CLK>", out[0])
                            return out

                        if key_bytes is not None:
                            os.write(master, key_bytes)
                        with mock.patch.dict(os.environ, env_dict, clear=True), \
                             mock.patch.object(activity, "RUNS", os.path.join(self.home, "runs")), \
                             mock.patch.object(status, "HOME", self.home), \
                             mock.patch.object(status, "RUNS", os.path.join(self.home, "runs")), \
                             mock.patch.object(session, "HOME", self.home), \
                             mock.patch.object(session, "SESS", os.path.join(self.home, "sessions")):
                            if key_bytes is not None:
                                kmap = {b"a": "a", b"\x1b[C": "RIGHT", b"\r": "ENTER", b"\x1b": "ESC", b"3": "3"}
                                sim, acts = tui.handle_event(sim, {"type": "key", "key": kmap[key_bytes]})
                                if acts:
                                    sim = tui.execute_actions(sim, acts)
                            # 等到真实画面和画面函数一致为止；机器忙时按键后要过一会儿才刷完
                            deadline = time.time() + WAIT
                            while True:
                                pump(0.1)
                                g = tui.StyledGrid(rows_n, cols_n)
                                tui.render(sim, g)
                                exp = [ln.rstrip() for ln in g.lines()]
                                got = vt.lines()
                                if _mask(got) == _mask(exp) or time.time() >= deadline:
                                    break
                        if step_name in ("tasks", "all", "detail"):
                            self.assertTrue(any(dur_re.search(ln) for ln in got), f"no duration text at {step_name}: {got}")
                            self.assertTrue(any(dur_re.search(ln) for ln in exp), f"no duration text in exp at {step_name}: {exp}")
                        self.assertEqual(
                            _mask(got),
                            _mask(exp),
                            f"step {step_name} mismatch at {cols_n}x{rows_n}",
                        )
                    os.write(master, b"q")
                    # 一直读到进程退出：收尾输出没人读，macOS 会让它卡在退出那一步
                    deadline = time.time() + WAIT
                    while proc.poll() is None and time.time() < deadline:
                        pump(0.05)
                    proc.wait(timeout=WAIT)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        try:
                            proc.wait(timeout=WAIT)
                        except subprocess.TimeoutExpired:
                            pass
                    os.close(slave)
                    os.close(master)

    def test_pty_seconds_tick_tasks_and_detail(self):
        # 给 a1 写入运行中的步骤与固定偏移，避免测试期间混淆
        now = int(time.time())
        helpers.write_rec(self.home, "a1", {
            "kind": "agy", "role": "lead", "group": "sess-11112222", "host": "host1111",
            "batch": "pty-live-1", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 25), "run": str(now - 25), "pid": str(self.sleeper.pid),
            "model": "gemini-helium-xhigh", "effort": "xhigh",
        })
        with open(os.path.join(self.home, "runs", "a1.steps"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"i": "1", "t": now - 10, "d": "$ pnpm gen"}) + "\n")
        helpers.write_rec(self.home, "a2", {
            "kind": "agy", "role": "lead", "group": "sess-11112222", "host": "host1111",
            "batch": "pty-live-2", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 20), "run": str(now - 20), "pid": str(self.sleeper.pid),
            "model": "gemini-helium-xhigh", "effort": "xhigh",
        })
        with open(os.path.join(self.home, "runs", "a2.steps"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"i": "1", "t": now - 5, "e": now - 3, "s": 2, "d": "read_file /tmp/beta_watch.py", "o": "20 lines, 400 bytes"}) + "\n")

        def _parse_zh_sec(txt):
            m = re.fullmatch(r"(\d+) 小时 (\d{2}) 分 (\d{2}) 秒", txt)
            if m:
                return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
            m = re.fullmatch(r"(\d+) 分 (\d{2}) 秒", txt)
            if m:
                return int(m.group(1)) * 60 + int(m.group(2))
            m = re.fullmatch(r"(\d+) 秒", txt)
            if m:
                return int(m.group(1))
            raise AssertionError(f"unexpected duration: {txt!r}")

        dur_pat = r"(?:\d+ 小时 \d{2} 分 \d{2} 秒|\d+ 分 \d{2} 秒|\d+ 秒)"
        rows_n, cols_n = 24, 100
        env_dict = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"TERM": "xterm-256color", "LC_ALL": "zh_CN.UTF-8", "AGY_LANG": "zh"})
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows_n, cols_n, 0, 0))

        def _attach():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        proc = subprocess.Popen(
            [AGYCTL, "tui"], cwd=self.repo, env=env_dict,
            stdin=slave, stdout=slave, stderr=slave,
            close_fds=True, preexec_fn=_attach,
        )
        vt = VT(rows_n, cols_n)
        dec = codecs.getincrementaldecoder("utf-8")("replace")

        def pump(wait_s):
            end = time.time() + wait_s
            while time.time() < end:
                r, _, _ = select.select([master], [], [], 0.03)
                if r:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError:
                        return
                    if not chunk:
                        return
                    vt.feed(dec.decode(chunk))

        def record_seq(extract_fn, seconds=5.0):
            total_seq = []
            step_seq = []
            deadline = time.time() + seconds
            while time.time() < deadline:
                pump(0.08)
                t_val, s_val = extract_fn(vt.lines())
                if t_val is not None and (not total_seq or total_seq[-1] != t_val):
                    total_seq.append(t_val)
                if s_val is not None and (not step_seq or step_seq[-1] != s_val):
                    step_seq.append(s_val)
            return total_seq, step_seq

        def record_steady(extract_fn):
            """机器忙时画面偶尔会漏一秒：最多录 3 轮，有一轮一秒不漏就行。"""
            for _ in range(3):
                seqs = record_seq(extract_fn)
                if all(len(q) >= 4 and q == list(range(q[0], q[0] + len(q))) for q in seqs):
                    break
            return seqs

        def extract_tasks(lines):
            for ln in lines:
                if "pty-live-1" in ln and "a1" in ln:
                    ms = re.findall(dur_pat, ln)
                    if ms:
                        t_v = _parse_zh_sec(ms[-1])
                        sm = re.search(rf"· ({dur_pat})", ln)
                        s_v = _parse_zh_sec(sm.group(1)) if sm else None
                        return t_v, s_v
            return None, None

        def extract_detail(lines):
            for ln in lines:
                if "已经 " in ln:
                    tm = re.search(rf"已经 ({dur_pat})", ln)
                    sm = re.search(rf"· ({dur_pat})", ln)
                    t_v = _parse_zh_sec(tm.group(1)) if tm else None
                    s_v = _parse_zh_sec(sm.group(1)) if sm else None
                    return t_v, s_v
            return None, None

        try:
            deadline = time.time() + WAIT
            while time.time() < deadline:
                pump(0.08)
                if "pty-live-1" in vt.text():
                    break
            t_tasks, s_tasks = record_steady(extract_tasks)
            self.assertGreaterEqual(len(t_tasks), 4, f"tasks total seq too short: {t_tasks}")
            self.assertEqual([b - a for a, b in zip(t_tasks, t_tasks[1:])], [1] * (len(t_tasks) - 1), f"tasks total jumped: {t_tasks}")
            self.assertGreaterEqual(len(s_tasks), 4, f"tasks step seq too short: {s_tasks}")
            self.assertEqual([b - a for a, b in zip(s_tasks, s_tasks[1:])], [1] * (len(s_tasks) - 1), f"tasks step jumped: {s_tasks}")

            # 换选中项后「最近动作」跟着换（a2 start 较新排第 1 行，a1 排第 2 行）
            self.assertIn("a2 最近动作", vt.text())
            self.assertIn("beta_watch.py", vt.text())
            os.write(master, b"\x1b[B")
            deadline = time.time() + WAIT
            while time.time() < deadline:
                pump(0.08)
                if "a1 最近动作" in vt.text() and "pnpm gen" in vt.text():
                    break
            self.assertIn("a1 最近动作", vt.text())
            self.assertIn("pnpm gen", vt.text())

            os.write(master, b"\r")
            deadline = time.time() + WAIT
            while time.time() < deadline:
                pump(0.08)
                if "已经 " in vt.text():
                    break
            t_det, s_det = record_steady(extract_detail)
            self.assertGreaterEqual(len(t_det), 4, f"detail total seq too short: {t_det}")
            self.assertEqual([b - a for a, b in zip(t_det, t_det[1:])], [1] * (len(t_det) - 1), f"detail total jumped: {t_det}")
            self.assertGreaterEqual(len(s_det), 4, f"detail step seq too short: {s_det}")
            self.assertEqual([b - a for a, b in zip(s_det, s_det[1:])], [1] * (len(s_det) - 1), f"detail step jumped: {s_det}")

            quit_deadline = time.time() + WAIT
            os.write(master, b"\x1b")
            while time.time() < quit_deadline and proc.poll() is None:
                pump(0.2)
                if "已经 " not in vt.text():
                    break
            try:
                os.write(master, b"q")
            except OSError:
                pass
            while time.time() < quit_deadline and proc.poll() is None:
                pump(0.2)
                if proc.poll() is None:
                    try:
                        os.write(master, b"q")
                    except OSError:
                        break
            proc.wait(timeout=WAIT)
        finally:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=WAIT)
                except subprocess.TimeoutExpired:
                    pass
            os.close(slave)
            os.close(master)

    def test_pty_log_follow_pause_end(self):
        now = int(time.time())
        helpers.write_rec(self.home, "a1", {
            "kind": "agy", "role": "lead", "group": "sess-11112222", "host": "host1111",
            "batch": "pty-log-1", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 60), "run": str(now - 60), "pid": str(self.sleeper.pid),
            "model": "gemini-helium-xhigh", "effort": "xhigh",
        })
        steps_path = os.path.join(self.home, "runs", "a1.steps")
        with open(steps_path, "w", encoding="utf-8") as f:
            for i in range(1, 36):
                f.write(json.dumps({
                    "i": str(i), "t": now - 50 + i, "e": now - 49 + i, "s": 1,
                    "d": f"read_file /tmp/step_{i}.py", "o": "10 lines, 120 bytes",
                }) + "\n")
        rows_n, cols_n = 24, 100
        env_dict = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"TERM": "xterm-256color", "LC_ALL": "zh_CN.UTF-8", "AGY_LANG": "zh"})
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", rows_n, cols_n, 0, 0))

        def _attach():
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)

        proc = subprocess.Popen(
            [AGYCTL, "tui"], cwd=self.repo, env=env_dict,
            stdin=slave, stdout=slave, stderr=slave,
            close_fds=True, preexec_fn=_attach,
        )
        vt = VT(rows_n, cols_n)
        dec = codecs.getincrementaldecoder("utf-8")("replace")

        def pump(wait_s):
            end = time.time() + wait_s
            while time.time() < end:
                r, _, _ = select.select([master], [], [], 0.03)
                if r:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError:
                        return
                    if not chunk:
                        return
                    vt.feed(dec.decode(chunk))

        try:
            deadline = time.time() + WAIT
            while time.time() < deadline:
                pump(0.08)
                if "pty-log-1" in vt.text():
                    break
            os.write(master, b"l")
            deadline = time.time() + WAIT
            while time.time() < deadline:
                pump(0.08)
                if "自动追最新" in vt.text() and "step_35.py" in vt.text():
                    break
            self.assertIn("自动追最新", vt.text())
            self.assertIn("step_35.py", vt.text())

            os.write(master, b"\x1b[A")
            deadline = time.time() + WAIT
            while time.time() < deadline:
                pump(0.08)
                if "已暂停" in vt.text():
                    break
            self.assertIn("已暂停", vt.text())

            os.write(master, b"\x1b[F")
            deadline = time.time() + WAIT
            while time.time() < deadline:
                pump(0.08)
                if "自动追最新" in vt.text() and "step_35.py" in vt.text():
                    break
            self.assertIn("自动追最新", vt.text())
            self.assertIn("step_35.py", vt.text())

            quit_deadline = time.time() + WAIT
            os.write(master, b"\x1b")
            while time.time() < quit_deadline and proc.poll() is None:
                pump(0.15)
                if "自动追最新" not in vt.text():
                    break
            while time.time() < quit_deadline and proc.poll() is None:
                try:
                    os.write(master, b"q")
                except OSError:
                    break
                pump(0.15)
            proc.wait(timeout=WAIT)
        finally:
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=WAIT)
                except subprocess.TimeoutExpired:
                    pass
            os.close(slave)
            os.close(master)

    def test_pty_custom_colors_and_reset_104(self):
        # 256 色终端下能看到 init_color 改色序列和退出时的 OSC 104 还原序列
        rc, out, _, _ = self._run_pty_sequence(
            ["tui"], {"TERM": "xterm-256color", "AGY_LANG": "zh"}, [(b"q", 0.2)]
        )
        self.assertEqual(rc, 0)
        self.assertIn("\x1b]4;67;", out)
        self.assertIn("\x1b]4;73;", out)
        self.assertIn("\x1b]4;236;", out)
        self.assertIn("\x1b]4;253;", out)
        self.assertIn("\x1b]104;67;73;236;253\x07", out)
        # NO_COLOR 与 8 色终端下两种序列都不出现
        rc_nc, out_nc, _, _ = self._run_pty_sequence(
            ["tui"], {"TERM": "xterm-256color", "NO_COLOR": "1", "AGY_LANG": "zh"}, [(b"q", 0.2)]
        )
        self.assertEqual(rc_nc, 0)
        self.assertNotIn("\x1b]4;67;", out_nc)
        self.assertNotIn("\x1b]104;", out_nc)
        rc_8, out_8, _, _ = self._run_pty_sequence(
            ["tui"], {"TERM": "xterm", "AGY_LANG": "zh"}, [(b"q", 0.2)]
        )
        self.assertEqual(rc_8, 0)
        self.assertNotIn("\x1b]4;67;", out_8)
        self.assertNotIn("\x1b]104;", out_8)

    def test_tui_rejects_non_tty(self):
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"AGY_LANG": "en"})
        r = subprocess.run([AGYCTL, "tui"], cwd=self.repo, env=env, input="", capture_output=True, text=True, timeout=120)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("interactive terminal", r.stderr)


if __name__ == "__main__":
    unittest.main()
