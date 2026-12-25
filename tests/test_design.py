"""设计稿逐格对齐、统一颜色表、走势小字体与过滤规则测试。"""
import json
import os
import sys
import time
import unittest
from unittest import mock

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS_DIR = os.path.join(REPO_DIR, "scripts")
if REPO_DIR not in sys.path:
    sys.path.insert(0, REPO_DIR)
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import activity  # noqa: E402
import i18n  # noqa: E402
import metrics  # noqa: E402
import mkbars  # noqa: E402
import palette  # noqa: E402
import session  # noqa: E402
import settings  # noqa: E402
import status  # noqa: E402
import tui  # noqa: E402
import watch  # noqa: E402
from tests import helpers, shot_html  # noqa: E402

ROLES_DRAFT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "design")

W, H, OX, CW = 120, 28, 5, 110
BASE = 0xF5000


def _at(s):
    return int(time.mktime(time.strptime("2026-12-22 " + s, "%Y-%m-%d %H:%M:%S")))


def _60(s):
    return [int(c) for c in s[:30] + s[32:]]


CONC = _60("65443223344444444444333333332222022222233333333322222234445544")
REQ = _60("32133466767633632264337430530310002342135444454332323304656651")
dw = i18n.display_width


def _bars(series, base_style, tip_style):
    out = []
    for k, v in enumerate(series):
        st = "line" if v == 0 else (tip_style if k == len(series) - 1 else base_style)
        out.append((16 + k, chr(BASE + 2 * v), st))
    return out


def _bars_plain(series, base_style, tip_style):
    vs = [max(series[i], series[i + 1]) for i in range(0, 60, 2)]
    return [
        (16 + 2 * k, "▁" if v == 0 else "▁▂▃▄▅▆▇"[v - 1], "line" if v == 0 else (tip_style if k == 29 else base_style))
        for k, v in enumerate(vs)
    ]


def _r(text, style):
    return (CW - dw(text), text, style)


LINE = [(0, "─" * CW, "line")]


def _step(ts, act, act_st, target, res, res_st, dur, dur_st):
    segs = [(0, ts, "dim"), (10, act, act_st), (14, target, "normal"), _r(dur, dur_st)]
    return segs + ([(82, res, res_st)] if res else [])


def _tasks_target(conc, req):
    return {
        0: [
            (0, "任务", "accent_bold"), (7, "统计", "dim"), (14, "设置", "dim"), (21, "关于", "dim"), _r("11:42:07", "dim"),
        ],
        1: LINE,
        2: [(0, "并发", "dim"), (5, "3", "white"), (7, "个", "bold"), _r("近 1 小时最高 6 个", "dim")] + conc,
        3: [(0, "请求", "dim"), (5, "11", "white"), (8, "次/分", "bold"), _r("最高 7 次", "dim")] + req,
        4: [
            (0, "分身 0/8", "dim"), (11, "重活", "dim"), (16, "1/5", "white"),
            (22, "排队 0", "dim"), (31, "codex 0", "dim"), _r("内存紧张", "warn"),
        ],
        5: LINE,
        6: [
            (0, "›", "accent"), (2, "●", "accent"), (4, "a74", "accent"), (9, "be-3", "accent"),
            (20, "Comet/comet-backend", "dim"), (41, "正在跑", "normal"), (48, "pnpm typecheck", "violet"),
            (63, "· 23 秒", "dim"), _r("25 分 08 秒", "normal"),
        ],
        7: [
            (2, "●", "accent"), (4, "a75", "dim"), (9, "smooth-1", "normal"), (20, "pixel/bots-m1", "dim"),
            (41, "正在想下一步 · 4 秒", "dim"), _r("9 分 55 秒", "normal"),
        ],
        8: [
            (2, "◌", "warn"), (4, "a77", "dim"), (9, "readsec-1", "normal"), (20, "agy/agy-skill", "dim"),
            (41, "等内存腾出来", "warn"), _r("6 分 41 秒", "normal"),
        ],
        9: LINE,
        10: [(0, "a74 最近动作", "dim")],
        11: _step("11:41:02", "读", "dim", "middleware.go", "186 行", "dim", "1 秒", "dim"),
        12: _step("11:41:14", "改", "cyan", "undo.go 等 3 个文件", "", "", "14 秒", "normal"),
        13: _step("11:41:33", "跑", "violet", "go test ./internal/app", "通过", "done", "7 秒", "dim"),
        14: _step("11:41:44", "跑", "violet", "pnpm typecheck", "● 进行中", "accent", "23 秒", "accent"),
        26: LINE,
        27: [
            (0, "↑↓", "normal"), (3, "选择", "dim"), (10, "回车", "normal"), (15, "查看", "dim"),
            (22, "Tab", "normal"), (26, "切换", "dim"), (33, "q", "normal"), (35, "退出", "dim"),
        ],
    }


LOG_TARGET = {
    0: [(0, "‹", "accent"), (2, "a75", "white"), (7, "运行日志", "normal"), _r("共 5 步，2 步没成功 · 自动追最新", "dim")],
    1: LINE,
    2: _step("11:35:16", "读", "dim", "group_page.go", "364 行", "dim", "1 秒", "dim"),
    3: _step("11:35:43", "查", "dim", "SoftEdgeColor", "18 处", "dim", "2 秒", "dim"),
    4: _step("11:35:53", "读", "dim", "chat_follow_release_test.go", "✗ 文件不存在", "failed", "2 秒", "dim"),
    5: _step("11:36:04", "改", "cyan", "native_scroll.go", "", "", "17 秒", "normal"),
    6: [(-2, "›", "accent")] + _step("11:36:33", "跑", "violet", "make check-fast", "✗ 2 个没通过", "failed", "1 分 12 秒", "warn"),
    7: [(0, "●", "accent"), (14, "想下一步", "accent"), _r("9 秒", "accent")],
    26: LINE,
    27: [
        (0, "↑↓", "normal"), (3, "选择", "dim"), (10, "回车", "normal"), (15, "看这一步", "dim"),
        (26, "End", "normal"), (30, "追最新", "dim"), (39, "Esc", "normal"), (43, "返回", "dim"),
    ],
}


def _step_rec(i, t, s, d, o="", x=0, live=False):
    r = {"i": str(i), "t": _at(t), "d": d}
    if not live:
        r.update(e=_at(t) + s, s=s, o=o)
    if x:
        r["x"] = 1
    return r


def _tasks_grid(bars_font=True):
    now = _at("11:42:07")
    mk = lambda code, batch, proj, dur, k: {
        "code": code, "kind": "agy", "role": "lead", "group": "s", "batch": batch, "proj": proj,
        "st": "running", "start": now - dur, "run": now - dur, "last": now - k,
    }
    runs = [
        mk("a74", "be-3", "Comet/comet-backend", 1508, 1),
        mk("a75", "smooth-1", "pixel/bots-m1", 595, 2),
        mk("a77", "readsec-1", "agy/agy-skill", 401, 3),
    ]
    steps = {
        "a74": [
            _step_rec(1, "11:41:02", 1, "read_file /repo/middleware.go", "186 lines, 5000 bytes"),
            _step_rec(2, "11:41:14", 14, "mcp_agy-fast_fast_apply_edits undo.go (+2)", "ok"),
            _step_rec(3, "11:41:33", 7, "$ go test ./internal/app", "PASS"),
            _step_rec(4, "11:41:44", 0, "$ pnpm typecheck", live=True),
        ],
        "a75": [_step_rec(1, "11:42:00", 3, "read_file /repo/x.go", "9 lines, 90 bytes")],
        "a77": [_step_rec(1, "11:41:50", 0, "$ make check-fast", live=True)],
    }
    m = {
        "now": now, "minutes": 60, "cur_conc": 3, "cur_req": 11, "conc_series": CONC, "req_series": REQ,
        "max_conc": max(CONC), "max_req": max(REQ), "recent_steps": steps,
    }
    rd = {
        "now": now, "runs": runs, "groups": status._grouped(runs, {}), "sessions": {}, "metrics": m,
        "recent_steps": steps, "footer": {"heavy": "1/5", "pressure": "2", "running": 1, "queued": 0, "cap": 5, "fork_cap": 8},
    }
    st = tui.new_state(runs_data=rd, settings_data={"items": []}, now=now, width=W, height=H, lang="zh", bars_font=bars_font)
    st["selected_code"] = "a74"
    g = tui.StyledGrid(H, W)
    with mock.patch.object(activity, "waiting_for", lambda r: "waiting for memory" if r.get("code") == "a77" else ""):
        tui.render(st, g)
    return g


def _log_grid():
    now = _at("11:37:54")
    steps = [
        _step_rec(1, "11:35:16", 1, "read_file /repo/group_page.go", "364 lines, 9000 bytes"),
        _step_rec(2, "11:35:43", 2, "grep_search SoftEdgeColor", "Found 18 matching lines"),
        _step_rec(3, "11:35:53", 2, "read_file /repo/chat_follow_release_test.go", "file does not exist", x=1),
        _step_rec(4, "11:36:04", 17, "edit_file /repo/native_scroll.go", "ok"),
        _step_rec(5, "11:36:33", 72, "$ make check-fast", "2 failed"),
    ]
    st = tui.new_state(
        runs_data={"runs": [], "groups": [], "sessions": {}, "footer": {}},
        settings_data={"items": []}, now=now, width=W, height=H, lang="zh", bars_font=True,
    )
    st, _ = tui.handle_event(st, {"type": "log_data", "code": "a75", "steps": steps, "extra_lines": [], "done": False, "replace": True})
    g = tui.StyledGrid(H, W)
    tui.render(st, g)
    return g


def _diff_grid(grid, target):
    bad = []
    for y in range(H):
        want = {}
        for x, text, style in target.get(y, []):
            for ch in text:
                want[x] = (ch, style)
                if dw(ch) == 2:
                    want[x + 1] = ("", style)
                x += dw(ch)
        for col in range(W):
            x = col - OX
            wch, wst = want.get(x, (" ", None))
            ch, st = grid.cells[y][col]
            if ch != wch or (ch.strip() and st != wst):
                bad.append((y, x, wch, wst, ch, st))
    return bad


def _load_design_module():
    import importlib.util
    path = os.path.join(ROLES_DRAFT_DIR, "design.py")
    spec = importlib.util.spec_from_file_location("roles_design", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _diff_design_rows(grid, rows, ox=OX):
    bad = []
    w = grid.size()[1]
    for y, row in enumerate(rows):
        for col in range(w):
            x = col - ox
            wch, wst = row[x] if 0 <= x < len(row) else (" ", "normal")
            ch, st = grid.cells[y][col]
            if ch != wch or (ch.strip() and st != wst):
                bad.append((y, x, wch, wst, ch, st))
    return bad


class DesignAlignmentTest(unittest.TestCase):
    def test_roles_settings_and_detail_zero_diff(self):
        design_mod = _load_design_module()
        # 1. settings.txt（120x28）：流程组后来新增的几项先过滤掉，
        # 按原 22 项基准校验原行逐格 0 diff，并单独校验新增的行
        raw_settings_rows = design_mod.parse(os.path.join(ROLES_DRAFT_DIR, "settings.txt"))
        self.assertEqual(len(raw_settings_rows), 28)

        tmp_home = helpers.make_temp_dir("agy-design-home-")
        self.addCleanup(helpers.rmtree_safe, tmp_home)
        with open(os.path.join(tmp_home, "boss.last"), "w", encoding="utf-8") as f:
            f.write("boss_tool=claude\nboss_app=Claude Code\nboss_ver=2.1.354\nboss_model=claude-opus-5-6\nboss_effort=max\n")
        settings.save_file({
            "AGY_PLANNER": "claude",
            "AGY_PLANNER_MODEL": "claude-opus-5-6",
            "AGY_PLANNER_EFFORT": "xhigh",
            "AGY_MODE": "extreme",
            "AGY_HEAVY_MAX": "5",
            "AGY_MAX_WORKERS": "8",
            "AGY_WORKER_MODE": "helium",
            "AGY_LANG": "zh",
        }, home=tmp_home)
        sd = settings.resolve_all(env={}, home=tmp_home, cwd=tmp_home)
        sd["boss_last"] = status.read_boss_last(tmp_home)
        # 所有项都在、窗口够高时，渲染无越界且全部显示
        st_full = tui.new_state(
            runs_data={"runs": [], "groups": [], "sessions": {}, "footer": {}},
            settings_data=sd,
            now=_at("15:30:00"),
            width=120,
            height=40,
            lang="zh",
            initial_tab="settings",
        )
        g_full = tui.StyledGrid(40, 120)
        tui.render(st_full, g_full)
        full_txt = g_full.text()
        self.assertIn("只用 Helium", full_txt)
        self.assertIn("gemini-4-neon-xhigh", full_txt)
        self.assertIn("快审模型", full_txt)
        self.assertIn("gemini-helium-high", full_txt)
        self.assertIn("干活上下文封顶", full_txt)
        self.assertIn("到 20 万 token 压缩", full_txt)
        self.assertIn("单批用量上限", full_txt)
        self.assertIn("到 300 万 token 收尾", full_txt)
        self.assertIn("查询推理强度", full_txt)
        # 过滤掉新增 9 项后仍与 22 项角色稿 settings.txt（120x28）逐格 0 diff
        new_aliases = {"review-fast-model", "worker-context", "worker-budget", "ask-effort", "self-check",
                       "worker-mode", "hard-model", "normal-model", "easy-model"}
        sd_22 = dict(sd)
        sd_22["items"] = [it for it in sd["items"] if it.get("alias") not in new_aliases]
        st_set = tui.new_state(
            runs_data={"runs": [], "groups": [], "sessions": {}, "footer": {}},
            settings_data=sd_22,
            now=_at("15:30:00"),
            width=120,
            height=28,
            lang="zh",
            initial_tab="settings",
        )
        st_set["settings_idx"] = 2
        st_set["settings_col"] = 1
        g_set = tui.StyledGrid(28, 120)
        tui.render(st_set, g_set)
        bad_set = _diff_design_rows(g_set, raw_settings_rows)
        self.assertEqual(bad_set, [], f"settings.txt diff ({len(bad_set)}): {bad_set[:10]}")

        # 2. detail.txt（120x30）：全部 30 行逐格字符与样式 0 diff
        detail_rows = design_mod.parse(os.path.join(ROLES_DRAFT_DIR, "detail.txt"))
        self.assertEqual(len(detail_rows), 30)
        runs_dir = os.path.join(tmp_home, "runs")
        os.makedirs(runs_dir, exist_ok=True)
        now = _at("15:27:12")
        steps = [
            _step_rec(1, "15:25:41", 1, "read_file /repo/TaskDetailPage.tsx", "527 lines, 10000 bytes"),
            _step_rec(2, "15:25:51", 1, "update_steps"),
            _step_rec(3, "15:26:05", 1, "apply_edits ts-loader.mjs (+4)"),
            _step_rec(4, "15:26:12", 1, "edit_file journeys.ts", "boom", x=1),
            _step_rec(5, "15:26:18", 1, "edit_file journeys.ts"),
            _step_rec(6, "15:26:27", 0, "$ pnpm test", live=True),
        ]
        with open(os.path.join(runs_dir, "a99.steps"), "w", encoding="utf-8") as f:
            for s in steps:
                f.write(json.dumps(s, ensure_ascii=False) + "\n")
        run = {
            "code": "a99", "kind": "agy", "role": "lead",
            "group": "5d0a7e94-0000-0000-0000-000000000000",
            "by": "8e3c15f7-7c31-4e0a-9b52-6d1f0a83c7e4", "via": "side", "batch": "base-5",
            "title": "返回键改成回到列表", "proj": "comet", "root": "~/work/comet",
            "state": ".agy", "model": "gemini-helium-xhigh", "effort": "xhigh",
            "conv": "agy-conv-9999-xxxx",
            "boss_tool": "claude", "boss_app": "Claude Code", "boss_ver": "2.1.354",
            "boss_model": "claude-opus-5-6", "boss_effort": "max",
            "st": "running", "start": str(now - 260), "run": str(now - 260), "last": now - 1,
        }
        todo = {
            "t": now,
            "items": [
                {"text": "读说明和现有代码", "state": "done"},
                {"text": "改 ts-loader.mjs 等 5 个文件", "state": "done"},
                {"text": "补返回键的单测", "state": "done"},
                {"text": "跑 pnpm test", "state": "doing"},
                {"text": "截 4 张关键图", "state": "todo"},
                {"text": "提交", "state": "todo"},
                {"text": "写汇报", "state": "todo"},
            ],
        }
        with open(os.path.join(runs_dir, "a99.todo"), "w", encoding="utf-8") as f:
            json.dump(todo, f, ensure_ascii=False)
        sessions = {
            "5d0a7e94-0000-0000-0000-000000000000": {
                "host": "5d0a7e94abcd",
                "group": "5d0a7e94-0000-0000-0000-000000000000",
            },
        }
        meta = {
            "has_log": True,
            "step_summary": "共 54 步，2 步没成功",
            "brief_path": ".agy/base-5.md",
            "todo": status.read_todo("a99", home=tmp_home),
        }
        with mock.patch.object(activity, "RUNS", runs_dir), \
             mock.patch.object(status, "RUNS", runs_dir), \
             mock.patch.object(status, "HOME", tmp_home), \
             mock.patch.object(session, "HOME", tmp_home):
            st_det = tui.new_state(
                runs_data={"runs": [run], "groups": [], "sessions": sessions, "footer": {}},
                settings_data={"items": []},
                now=now,
                width=120,
                height=30,
                lang="zh",
            )
            st_det, _ = tui.handle_event(st_det, {
                "type": "detail_data", "code": "a99", "run": run, "runs": [run], "sessions": sessions, "meta": meta,
            })
            g_det = tui.StyledGrid(30, 120)
            tui.render(st_det, g_det)
        bad_det = _diff_design_rows(g_det, detail_rows)
        self.assertEqual(bad_det, [], f"detail.txt diff ({len(bad_det)}): {bad_det[:10]}")
        det_text = g_det.text()
        self.assertIn("8e3c15f7-7c31-4e0a-9b52-6d1f0a83c7e4", det_text)
        self.assertNotIn("agy-conv-9999-xxxx", det_text)
        # 窄屏同样显示老板会话 by 而不是 agy 会话 conv
        st_narrow = dict(st_det, width=80, height=24)
        g_narrow = tui.StyledGrid(24, 80)
        tui.render(st_narrow, g_narrow)
        narrow_text = g_narrow.text()
        self.assertIn("8e3c15f7-7c31-4e0a-9b52-6d1f0a83c7e4", narrow_text)
        self.assertNotIn("agy-conv-9999-xxxx", narrow_text)

    def test_design_target_zero_diff(self):
        cases = {
            "tasks_font": (_tasks_grid(True), _tasks_target(_bars(CONC, "bar_conc", "accent"), _bars(REQ, "bar_req", "cyan"))),
            "tasks_plain": (_tasks_grid(False), _tasks_target(_bars_plain(CONC, "bar_conc", "accent"), _bars_plain(REQ, "bar_req", "cyan"))),
            "log": (_log_grid(), LOG_TARGET),
        }
        for name, (grid, target) in cases.items():
            with self.subTest(case=name):
                bad = _diff_grid(grid, target)
                self.assertEqual(bad, [], f"{name} diff ({len(bad)}): {bad[:10]}")

    def test_palette_single_source_and_shot_html(self):
        self.assertEqual(palette.DARK_256["line"], 236)
        self.assertEqual(palette.LIGHT_256["line"], 252)
        self.assertEqual(palette.DARK_256["white"], 231)
        self.assertEqual(palette.DARK_256["bar_conc"], 67)
        self.assertEqual(palette.DARK_256["bar_req"], 73)
        self.assertNotIn("done", palette.BOLD_STYLES)
        self.assertNotIn("bar_conc", palette.BOLD_STYLES)
        self.assertNotIn("bar_req", palette.BOLD_STYLES)
        self.assertEqual(shot_html.THEMES["dark"]["bg"], "#0f1117")
        self.assertEqual(shot_html.THEMES["light"]["bg"], "#ffffff")
        self.assertEqual(shot_html.THEMES["dark"]["bar_conc"], "#4983be")
        self.assertEqual(shot_html.THEMES["dark"]["bar_req"], "#49a0a1")
        self.assertEqual(shot_html.THEMES["dark"]["line"], "#2b2f38")
        self.assertEqual(shot_html.THEMES["dark"]["fg"], "#d7dae0")
        self.assertEqual(shot_html.THEMES["light"]["bar_conc"], "#478ce2")
        self.assertEqual(shot_html.THEMES["light"]["bar_req"], "#47a9a9")
        # 向上取整换算 0-1000 后再换回 0-255 必须一模一样
        for c in range(256):
            r, _, _ = palette.hex_to_curses_rgb(f"#{c:02x}0000")
            self.assertEqual((r * 255) // 1000, c)
        self.assertEqual(palette.reset_colors_seq([]), "")
        self.assertEqual(palette.reset_colors_seq([253, 67, 73, 236]), "\x1b]104;67;73;236;253\x07")
        self.assertEqual(shot_html.CELL_W, 8)
        self.assertEqual(shot_html.LINE_H, 20)
        html_doc = shot_html.grid_to_html(_tasks_grid(True), theme="dark")
        self.assertIn("agyctl-bars", html_doc)
        self.assertIn("data:font/ttf;base64,", html_doc)
        self.assertIn("position: absolute;", html_doc)
        self.assertIn("JetBrainsMono Nerd Font", html_doc)
        self.assertIn("PingFang SC", html_doc)
        # ANSI 调色板无 bold 的 done
        pal = palette.ansi_palette(light=False)
        self.assertEqual(pal["done"], "\x1b[38;5;71m")
        self.assertEqual(pal["line"], "\x1b[38;5;236m")

    def test_mkbars_byte_identical_to_asset(self):
        asset_path = os.path.join(REPO_DIR, "assets", "agyctl-bars.ttf")
        with open(asset_path, "rb") as f:
            expected = f.read()
        generated = mkbars.build_bars_ttf()
        self.assertEqual(generated, expected)

    def test_has_bars_font_cases(self):
        tmp_home = helpers.make_temp_dir("agy-bars-home-")
        self.addCleanup(helpers.rmtree_safe, tmp_home)
        font_dir = os.path.join(tmp_home, "Library", "Fonts")
        os.makedirs(font_dir, exist_ok=True)
        font_path = os.path.join(font_dir, "agyctl-bars.ttf")

        self.assertFalse(tui.has_bars_font(env={"HOME": tmp_home}, platform="darwin"))
        with open(font_path, "wb") as f:
            f.write(b"ttf")
        self.assertTrue(tui.has_bars_font(env={"HOME": tmp_home}, platform="darwin"))
        self.assertFalse(tui.has_bars_font(env={"HOME": tmp_home}, platform="linux"))
        self.assertFalse(tui.has_bars_font(env={"HOME": tmp_home, "SSH_CONNECTION": "1 2 3 4"}, platform="darwin"))
        self.assertFalse(tui.has_bars_font(env={"HOME": tmp_home, "SSH_TTY": "/dev/ttys001"}, platform="darwin"))

    def test_bar_scaling_zero_and_short_series(self):
        # 最高 <= 7：1 个 = 2 档
        self.assertEqual([tui._bar_level(v, 7, 14) for v in (0, 1, 3, 7)], [0, 2, 6, 14])
        # 最高 = 8：按最高值缩放到 14 档，非零至少 1 档
        self.assertEqual(tui._bar_level(0, 8, 14), 0)
        self.assertEqual(tui._bar_level(8, 8, 14), 14)
        self.assertEqual(tui._bar_level(1, 8, 14), 2)
        # 最高 = 30：非零 1 仍然至少 1 档
        self.assertEqual(tui._bar_level(1, 30, 14), 1)
        self.assertEqual(tui._bar_level(30, 30, 14), 14)
        # 全是零与不足 60 分钟：不报错，零值全画 line 色基线
        g_zero = tui.StyledGrid(1, 110)
        tui._render_spark_row(g_zero, 0, 0, 110, "并发", "0 个", [0] * 10, 0, "近 1 小时最高 0 个", "bar_conc", "accent", 60, use_font=True)
        for col in range(16, 76):
            self.assertEqual(g_zero.cells[0][col], (chr(BASE), "line"))
        # 不足 60 分钟前面补零
        g_short = tui.StyledGrid(1, 110)
        tui._render_spark_row(g_short, 0, 0, 110, "请求", "2 次/分", [1, 2], 2, "最高 2 次", "bar_req", "cyan", 60, use_font=True)
        self.assertEqual(g_short.cells[0][16], (chr(BASE), "line"))
        self.assertEqual(g_short.cells[0][74], (chr(BASE + 2), "bar_req"))
        self.assertEqual(g_short.cells[0][75], (chr(BASE + 4), "cyan"))

    def test_sanitize_line_allows_bars_pua_only(self):
        bars = "".join(chr(BASE + i) for i in range(15))
        self.assertEqual(tui.sanitize_line(bars), bars)
        self.assertEqual(tui.display_width(bars), 15)
        # 普通 emoji 仍被过滤
        self.assertEqual(tui.sanitize_line("ok 😀"), "ok ")

    def test_filter_extra_log_lines_non_errors(self):
        lines = [
            "start 2026-12-22 12:00:00 code=a1 model=m timeout=0s resume=无",
            "root agent idle; waiting for 1 background task(s) to finish",
            "end 2026-12-22 14:07:47 exit=0",
            "end 2026-12-22 14:07:47 exit=1",
            "FATAL: real error",
        ]
        self.assertEqual(
            watch.filter_extra_log_lines(lines),
            ["end 2026-12-22 14:07:47 exit=1", "FATAL: real error"],
        )

    def test_metrics_recent_steps_limit_40(self):
        self.assertEqual(metrics.RECENT_STEPS_LIMIT, 40)
        d = helpers.make_temp_dir("agy-steps-40-")
        self.addCleanup(helpers.rmtree_safe, d)
        import json
        p = os.path.join(d, "a1.steps")
        with open(p, "w", encoding="utf-8") as f:
            for i in range(1, 56):
                f.write(json.dumps({"i": str(i), "t": 1700000000 + i, "e": 1700000001 + i, "s": 1, "d": f"read_file /r/f{i}.py"}) + "\n")
        _, _, rec = metrics.load_steps_cached(d, "a1")
        self.assertEqual(len(rec), 40)
        self.assertEqual(rec[0]["i"], "16")
        self.assertEqual(rec[-1]["i"], "55")

    def test_layout_matrix_bars_font_and_plain(self):
        now = _at("11:42:07")
        runs = [
            {"code": "a74", "kind": "agy", "role": "lead", "group": "s", "batch": "be-3", "proj": "Comet/comet-backend", "st": "running", "start": now - 1508, "run": now - 1508, "last": now - 1},
            {"code": "a75", "kind": "agy", "role": "lead", "group": "s", "batch": "smooth-1", "proj": "pixel/bots-m1", "st": "running", "start": now - 595, "run": now - 595, "last": now - 2},
        ]
        steps = {"a74": [_step_rec(i, f"11:40:{i:02d}", 1, f"read_file /repo/中文模块_{i}.py", "12 lines, 200 bytes") for i in range(1, 15)]}
        m = {
            "now": now, "minutes": 60, "cur_conc": 2, "cur_req": 5, "conc_series": CONC, "req_series": REQ,
            "max_conc": max(CONC), "max_req": max(REQ), "recent_steps": steps,
        }
        rd = {"now": now, "runs": runs, "groups": status._grouped(runs, {}), "sessions": {}, "metrics": m, "recent_steps": steps, "footer": {"heavy": "1/5", "pressure": "2", "running": 1, "queued": 0, "cap": 5, "fork_cap": 8}}
        for lang in ("zh", "en"):
            for use_font in (True, False):
                for w in (50, 64, 80, 100, 120):
                    for h in (10, 18, 24, 28):
                        with self.subTest(lang=lang, bars_font=use_font, size=f"{w}x{h}"):
                            st = tui.new_state(runs_data=rd, settings_data={"items": []}, now=now, width=w, height=h, lang=lang, bars_font=use_font)
                            g = tui.StyledGrid(h, w)
                            tui.render(st, g)
                            for y in range(h):
                                row = g.cells[y]
                                x = 0
                                while x < w:
                                    ch, _ = row[x]
                                    self.assertNotEqual(ch, "", f"orphan continuation at ({y},{x})")
                                    if tui.char_width(ch) == 2:
                                        self.assertLess(x + 1, w, f"wide char overflow at ({y},{x})")
                                        self.assertEqual(row[x + 1][0], "", f"missing wide pad at ({y},{x})")
                                        x += 2
                                    else:
                                        x += 1


if __name__ == "__main__":
    unittest.main()
