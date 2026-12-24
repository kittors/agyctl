"""步骤完整内容（stepstore）、上色（highlight）、进程（procs），以及步骤详情页、进程页和日志页选步。"""
import json
import os
import stat
import subprocess
import sys
import unittest
from unittest import mock

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import highlight  # noqa: E402
import procs  # noqa: E402
import status  # noqa: E402
import stepstore  # noqa: E402
import tui  # noqa: E402

NOW = 1790000000


def _text(spans):
    return "".join(s for s, _ in spans)


def _styles(spans):
    return {s.strip(): st for s, st in spans if s.strip()}


def _state(width=110, height=30, lang="en", **kw):
    return tui.new_state(
        runs_data={"runs": [], "groups": [], "sessions": {}, "footer": {}},
        settings_data={"items": []}, now=NOW, width=width, height=height, lang=lang, bars_font=False, **kw
    )


def _screen(st):
    g = tui.StyledGrid(st["height"], st["width"])
    tui.render(st, g)
    return g


def _feed(st, *events):
    acts = []
    for e in events:
        st, more = tui.handle_event(st, {"type": "key", "key": e} if isinstance(e, str) else e)
        acts += more
    return st, acts


class StepStoreTest(unittest.TestCase):
    def setUp(self):
        self.dir = helpers.make_temp_dir("agy-steps-")
        self.addCleanup(helpers.rmtree_safe, self.dir)
        self.runs = os.path.join(self.dir, "runs")
        self.repo = os.path.join(self.dir, "repo")
        os.makedirs(self.runs)
        helpers.init_repo(self.repo)

    def test_secrets_are_masked_and_plain_text_is_not(self):
        hidden = {
            'export API_KEY="abc def"': "abc",
            "GITHUB_TOKEN=ghx-secret-1 make": "ghx-secret-1",
            "Authorization: Bearer abc.def-123": "abc.def-123",
            '{"password": "hunter2"}': "hunter2",
            "curl --token s3cr3t https://x.y": "s3cr3t",
            "postgres://me:pa55@db:5432/app": "pa55",
            "key ghp_" + "a1B2" * 6: "a1B2a1B2",
            "-----BEGIN RSA PRIVATE KEY-----\nMIIE\n-----END RSA PRIVATE KEY-----": "MIIE",
        }
        for raw, secret in hidden.items():
            with self.subTest(raw=raw[:30]):
                out = stepstore.redact(raw)
                self.assertNotIn(secret, out)
                self.assertIn("***", out)
        for plain in ("MAX_TOKENS=200", "https://example.com/a:b", "tokens: 1200", "pnpm test --run"):
            self.assertEqual(stepstore.redact(plain), plain)

    def test_clip_keeps_both_ends_and_counts_what_is_missing(self):
        text = "\n".join(f"line {i}" for i in range(1000))
        out = stepstore.clip(text, 400)
        self.assertTrue(out.startswith("line 0\n"))
        self.assertTrue(out.endswith("line 999"))
        cut = int(out.split("[[cut ")[1].split("]]")[0])
        self.assertEqual(cut + len([x for x in out.split("\n") if x.startswith("line ")]), 1000)
        self.assertEqual(stepstore.clip("short", 400), "short")

    def test_command_output_exit_code_and_private_file(self):
        store = stepstore.Store(self.runs, "a1", self.repo)
        params = {"CommandLine": "pnpm test", "Cwd": self.repo}
        store.started("3", {"tool_name": "run_command", "tool_info": {"parameters": params}})
        self.assertNotIn("o", stepstore.load(self.runs, "a1", 3))
        store.finished("3", {"tool_name": "run_command", "state": "DONE", "tool_info": {
            "parameters": params, "output": "Command exited with code 2.\nCommand output:\nFAIL src/a.test.ts\nTOKEN=abcdef",
        }})
        row = stepstore.load(self.runs, "a1", "3")
        self.assertEqual((row["c"], row["o"]), (2, "FAIL src/a.test.ts\nTOKEN=***"))
        self.assertEqual(row["p"]["CommandLine"], "pnpm test")
        mode = stat.S_IMODE(os.stat(os.path.join(self.runs, "a1.detail")).st_mode)
        self.assertEqual(mode, 0o600)
        self.assertIsNone(stepstore.load(self.runs, "a2", "1"))

    def test_edits_become_diffs_against_the_last_seen_version(self):
        path = os.path.join(self.repo, "README.md")
        store = stepstore.Store(self.runs, "a1", self.repo)

        def edit(idx, name, text):
            with open(os.path.join(self.repo, name), "w", encoding="utf-8") as f:
                f.write(text)
            store.finished(idx, {"tool_name": "edit_file", "tool_info": {"parameters": {"TargetFile": os.path.join(self.repo, name)}, "output": "ok"}})
            return stepstore.load(self.runs, "a1", idx).get("f")

        first = edit("1", "README.md", "test\nsecond\n")
        self.assertEqual(first[0]["path"], path)
        self.assertEqual(highlight.diff_stat(first[0]["diff"]), (1, 0))
        # 第二次只比这一步改的，不把第一步的也算进来
        second = edit("2", "README.md", "test\nthird\n")
        self.assertEqual(highlight.diff_stat(second[0]["diff"]), (1, 1))
        self.assertIsNone(edit("3", "README.md", "test\nthird\n"))
        new = edit("4", "new.ts", "export const a = 1\n")
        self.assertEqual(new[0]["new"], 1)

    def test_big_batches_stop_recording_output(self):
        store = stepstore.Store(self.runs, "a1", self.repo)
        store.size = stepstore.RUN_CAP
        store.finished("9", {"tool_name": "run_command", "tool_info": {"parameters": {"CommandLine": "make"}, "output": "x" * 100}})
        row = stepstore.load(self.runs, "a1", "9")
        self.assertEqual(row["big"], 1)
        self.assertNotIn("o", row)

    def test_stream_writes_detail_and_use_next_to_steps(self):
        call = {"step_type": "tool", "step_index": 1, "tool_name": "run_command", "tool_info": {"name": "run_command", "parameters": {"CommandLine": "echo hi"}}}
        done = dict(call, state="DONE", duration_seconds=1, tool_info=dict(call["tool_info"], output="Command exited with code 3.\nCommand output:\nhi"))
        events = [
            {"event": "step_update", "step_update": dict(call, state="ACTIVE")},
            {"event": "step_update", "step_update": done},
            {"event": "step_update", "step_update": {"step_type": "agent_response", "step_index": 2, "state": "DONE", "text": "好了", "usage": {"total_tokens": 1234}}},
            {"event": "result", "result": {"status": "SUCCESS"}},
        ]
        r = subprocess.run(
            ["python3", "-I", os.path.join(helpers.SCRIPTS_DIR, "stream.py"), os.path.join(self.dir, "b.json"), self.runs, "a1"],
            input="\n".join(json.dumps(e) for e in events) + "\n", capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        row = stepstore.load(self.runs, "a1", "1")
        self.assertIsNotNone(row, sorted(os.listdir(self.runs)))
        self.assertEqual((row["c"], row["o"].strip()), (3, "hi"))
        with open(os.path.join(self.runs, "a1.steps"), encoding="utf-8") as f:
            self.assertEqual([json.loads(x).get("c") for x in f][-1], 3)
        with open(os.path.join(self.runs, "a1.use"), encoding="utf-8") as f:
            self.assertEqual(json.loads(f.readline())["k"], 1234)

    def test_old_records_take_the_new_files_with_them(self):
        old = NOW - 8 * 86400
        helpers.write_rec(self.dir, "a1", {"kind": "agy", "role": "lead", "batch": "old", "start": str(old), "run": str(old), "end": str(old + 60), "rc": "0"})
        for ext in (".steps", ".detail", ".use"):
            with open(os.path.join(self.runs, "a1" + ext), "w", encoding="utf-8") as f:
                f.write("{}\n")
        for name in os.listdir(self.runs):
            os.utime(os.path.join(self.runs, name), (old, old))
        self.assertEqual(status.all_runs(now=NOW, home=self.dir), [])
        self.assertEqual(os.listdir(self.runs), [])


class HighlightTest(unittest.TestCase):
    def test_text_survives_coloring(self):
        samples = {
            "a.ts": "import { a } from './a' // why\nconst n = 42\nexport function go(x: string) {\n  return `v${x}`\n}",
            "b.py": 'def go(x):\n    """doc\n    more"""\n    return x + 1  # done',
            "c.json": '{\n  "a": [1, true, null],\n  "b": "x"\n}',
            "d.sh": 'for f in *.txt; do echo "$f"; done',
            "e.md": "# Title\n\n- item `code`\n\n```js\nlet a = 1\n```",
            "f.unknown": "plain text",
        }
        for path, text in samples.items():
            with self.subTest(path=path):
                rows = highlight.code_lines(text, highlight.lang_for_path(path))
                self.assertEqual("\n".join(_text(r) for r in rows), text)

    def test_strings_comments_and_keywords_get_their_own_colors(self):
        row = highlight.code_lines("const s = 'if' // return", highlight.lang_for_path("a.ts"))[0]
        st = _styles(row)
        self.assertEqual(st["// return"], "dim")
        self.assertEqual(st["'if'"], "done")
        self.assertNotIn(st["const"], ("normal", "dim"))
        # 跨行注释第二行仍是注释
        rows = highlight.code_lines("/* one\n return */ let a", highlight.lang_for_path("a.ts"))
        self.assertEqual(rows[1][0][1], "dim")

    def test_diff_rows_number_both_sides(self):
        diff = "--- a\n+++ b\n@@ -10,3 +10,4 @@ function go\n keep\n-old\n+new\n+more\n end"
        rows = highlight.diff_rows(diff, "a.ts")
        self.assertEqual([(n, m) for n, m, _ in rows], [("", "@"), (10, " "), (11, "-"), (11, "+"), (12, "+"), (13, " ")])
        self.assertEqual(highlight.diff_stat(diff), (2, 1))

    def test_output_marks_failures_and_drops_control_codes(self):
        self.assertEqual(highlight.strip_ansi("\x1b[31mred\x1b[0m\r\n10%\r100%"), "red\n100%")
        rows = highlight.output_lines("ok 3 passed\nError: boom\nsrc/a.ts:12:3 bad")
        self.assertEqual(_styles(rows[0]).get("3 passed"), "done")
        self.assertIn("failed", {st for _, st in rows[1]})
        self.assertEqual(_styles(rows[2]).get("src/a.ts:12:3"), "cyan")
        # 单行 JSON 会排版开
        self.assertGreater(len(highlight.output_lines('{"a":1,"b":[1,2]}')), 3)

    def test_tool_lines_mark_the_words_searched_for(self):
        rows = highlight.tool_lines("## Query: useCart\nsrc/a.ts:12:const c = useCart()", ["useCart"])
        self.assertEqual(rows[0][0][1], "bold")
        self.assertEqual(_styles(rows[1]).get("useCart"), "warn")
        # 不是合法正则也不能报错
        self.assertEqual(_styles(highlight.tool_lines("a.ts:1:f(x", ["f(x"])[0]).get("f(x"), "warn")


PS = """  100     1   100   0.0  20000    10:00 /bin/zsh /x/agy-run.sh
  101   100   100  12.5 204800    02:05 node /repo/node_modules/.bin/vite --port 5173
  102   100   100   0.0   1024    02:00 /usr/bin/time -l -o /tmp/agy-heavy-time.X zsh -c pnpm test
  103   102   100  80.0 512000 1-01:00:00 pnpm test
  200     1   200   0.0   1024    00:01 other
"""


class ProcsTest(unittest.TestCase):
    def test_tree_hides_the_memory_wrapper_and_other_programs(self):
        rows = procs.tree(procs.parse_ps(PS), 100)
        self.assertEqual([(r["pid"], r["depth"]) for r in rows], [(101, 0), (103, 0)])
        self.assertEqual(rows[1]["sec"], 90000)
        self.assertEqual(procs.tree(procs.parse_ps(PS), 999), [])

    def test_ports_and_folders_survive_a_slow_lsof(self):
        def fake(args, timeout):
            if args[0] == "ps":
                return PS
            return "p101\nfcwd\nn/repo\n" if "cwd" in args else "p101\nf20\nn127.0.0.1:5173\nf21\nn[::1]:5173\n"

        with mock.patch.object(procs, "_run", fake):
            first = procs.snapshot({"agy_pid": "100"})
        self.assertEqual((first[0]["ports"], first[0]["cwd"]), (["localhost:5173"], "/repo"))
        with mock.patch.object(procs, "_run", lambda a, t: PS if a[0] == "ps" else ""):
            again = procs.snapshot({"agy_pid": "100"}, first)
            self.assertEqual((again[0]["ports"], again[0]["cwd"]), (["localhost:5173"], "/repo"))
            self.assertEqual(procs.snapshot({"agy_pid": ""}), [])

    def test_commands_are_shortened(self):
        self.assertEqual(procs.tidy("/opt/bin/node /repo/server.js", "/repo"), "node server.js")
        self.assertEqual(procs.tidy("/bin/zsh /a/b/agy-run.sh one"), "agy-run.sh one")
        self.assertEqual(procs.mem_text(1536 * 1024 * 1024), "1.5 GB")


STEPS = [{"i": str(i), "t": NOW - 100 + i, "e": NOW - 99 + i, "s": 1, "d": f"$ echo {i}", "o": "ok"} for i in range(1, 41)]
LOG = {"type": "log_data", "code": "a1", "steps": STEPS, "extra_lines": [], "done": True, "replace": True}


def _step_event(i=40, detail=None, **kw):
    return dict({
        "type": "step_data", "code": "a1", "step": STEPS[i - 1], "detail": detail,
        "keys": [s["i"] for s in STEPS], "pos": i - 1, "root": "/repo",
    }, **kw)


class StepPagesTest(unittest.TestCase):
    def test_log_selects_a_step_and_opens_it(self):
        st, _ = _feed(_state(), LOG)
        self.assertIn("› ", _screen(st).text())
        st, acts = _feed(st, "UP", "UP", "ENTER")
        self.assertEqual(acts, [{"type": "open_step", "code": "a1", "i": "38"}])
        # 往回看时停住，按 End 继续追最新
        self.assertFalse(st["overlay"]["follow_bottom"])
        st, acts = _feed(st, "END", "ENTER")
        self.assertTrue(st["overlay"]["follow_bottom"])
        self.assertEqual(acts[-1]["i"], "40")
        # 选中的步骤滚出画面时，画面跟着走
        st, _ = _feed(st, *["UP"] * 35)
        self.assertIn("echo 5", _screen(st).text())

    def test_step_page_shows_command_output_and_exit_code(self):
        det = {"i": "40", "n": "run_command", "p": {"CommandLine": "pnpm test --run", "Cwd": "/repo/web"}, "o": "1 failed\nsrc/a.ts:3", "c": 1}
        for lang, words in (("en", ("Command", "Output", "Exit code 1", "step 40 of 40")), ("zh", ("命令", "输出", "退出码 1", "第 40 / 40 步"))):
            with self.subTest(lang=lang):
                st, _ = _feed(_state(lang=lang), LOG, _step_event(detail=det))
                txt = _screen(st).text()
                for w in words + ("pnpm test --run", "/repo/web", "src/a.ts:3"):
                    self.assertIn(w, txt)

    def test_step_page_shows_diff_and_explains_old_records(self):
        det = {"i": "40", "n": "edit_file", "p": {"TargetFile": "/repo/src/a.ts"}, "f": [{"path": "/repo/src/a.ts", "diff": "@@ -1,2 +1,2 @@\n keep\n-const old = 1\n+const next = 2"}]}
        st, _ = _feed(_state(), LOG, _step_event(detail=det))
        g = _screen(st)
        txt = g.text()
        self.assertIn("src/a.ts", txt)
        self.assertIn("const next = 2", txt)
        cells = {s for row in g.cells for c, s in row if c.strip()}
        self.assertTrue({"done", "failed"} <= cells)
        st, _ = _feed(_state(), LOG, _step_event())
        self.assertIn("older version", _screen(st).text())

    def test_previous_next_and_back_to_the_same_step(self):
        st, _ = _feed(_state(), LOG, _step_event())
        st, acts = _feed(st, "RIGHT")
        self.assertEqual(acts, [])
        self.assertTrue(st["message"])
        st, acts = _feed(st, "LEFT")
        self.assertEqual(acts, [{"type": "open_step", "code": "a1", "i": "39", "replace": True}])
        st, _ = _feed(st, _step_event(39, replace=True), "ESC")
        self.assertEqual((st["overlay"]["type"], st["overlay"]["sel"]), ("log", "39"))

    def test_late_refresh_does_not_pull_you_back(self):
        st, _ = _feed(_state(), LOG, _step_event(), "ESC", _step_event(refresh=True))
        self.assertEqual(st["overlay"]["type"], "log")

    def test_process_page_lists_ports_and_details(self):
        rows = [
            {"pid": 101, "ppid": 100, "pgid": 100, "cpu": 12.5, "rss": 204800 * 1024, "sec": 125, "cmd": "node /repo/vite --port 5173", "depth": 0, "ports": ["localhost:5173"], "cwd": "/repo"},
            {"pid": 103, "ppid": 100, "pgid": 100, "cpu": 80.0, "rss": 512000 * 1024, "sec": 61, "cmd": "pnpm test", "depth": 0, "ports": [], "cwd": "/repo"},
        ]
        st, acts = _feed(_state(), {"type": "procs_open", "code": "a1"})
        self.assertIn({"type": "load_procs", "code": "a1"}, acts)
        self.assertIn("Looking at running processes", _screen(st).text())
        st, _ = _feed(st, {"type": "procs_data", "code": "a1", "procs": rows})
        txt = _screen(st).text()
        for w in ("5173", "200 MB", "PID 101", "Listening on localhost:5173"):
            self.assertIn(w, txt)
        st, _ = _feed(st, "DOWN")
        self.assertIn("PID 103", _screen(st).text())
        # 别的任务的结果晚到，不能盖掉这一页
        st, _ = _feed(st, {"type": "procs_data", "code": "a2", "procs": []})
        self.assertEqual(len(st["overlay"]["procs"]), 2)

    def test_pages_fit_every_window_size(self):
        det = {"i": "40", "n": "run_command", "p": {"CommandLine": "x" * 300}, "o": "宽字符" * 80, "c": 0}
        for w, h in ((50, 10), (80, 24), (110, 30), (160, 50)):
            for lang in ("en", "zh"):
                with self.subTest(size=(w, h), lang=lang):
                    st, _ = _feed(_state(w, h, lang), LOG, _step_event(detail=det))
                    for ln in _screen(st).lines():
                        self.assertLessEqual(tui.display_width(ln), w)


if __name__ == "__main__":
    unittest.main()
