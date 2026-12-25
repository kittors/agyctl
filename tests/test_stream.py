"""stream.py 与 agy-run.sh 汇报提取测试：最后一条消息 >= 80 字只写最后一条，否则写全部。"""
import json
import os
import subprocess
import sys
import unittest

from tests import helpers

SCRIPTS = helpers.SCRIPTS_DIR
STREAM_PY = os.path.join(SCRIPTS, "stream.py")
AGY_RUN_SH = os.path.join(SCRIPTS, "agy-run.sh")

sys.path.insert(0, SCRIPTS)
import cmdparse  # noqa: E402


def _extract_out_md_snippet():
    with open(AGY_RUN_SH, encoding="utf-8") as f:
        text = f.read()
    marker = "summary=$(python3 -I - \"$STATE/$run_batch.json\" \"$STATE/$run_batch.out.md\" \"$run_prev\" <<'PY'\n"
    idx = text.index(marker) + len(marker)
    end = text.index("\nPY\n", idx)
    return text[idx:end]


class StreamAndReportTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-stream-home-")
        self.runs = os.path.join(self.home, "runs")
        os.makedirs(self.runs, exist_ok=True)
        self.out_json = os.path.join(self.home, "batch.json")
        self.out_md = os.path.join(self.home, "batch.out.md")
        self.prev_json = os.path.join(self.home, "prev.json")

    def tearDown(self):
        helpers.rmtree_safe(self.home)

    def _run_stream(self, events):
        payload = "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n"
        r = subprocess.run(
            ["python3", "-I", STREAM_PY, self.out_json, self.runs, "a1"],
            input=payload, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.out_json, encoding="utf-8") as f:
            return json.load(f)

    def _run_extract(self):
        code = _extract_out_md_snippet()
        r = subprocess.run(
            ["python3", "-I", "-", self.out_json, self.out_md, self.prev_json],
            input=code, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(self.out_md, encoding="utf-8") as f:
            return f.read()

    def test_over_budget_asks_to_wrap_up_once(self):
        """单批用量过了上限：留一次话让它收尾，不强停；同一步重复上报不重复算，没设上限就不管。"""
        state = os.path.join(self.home, "state")
        os.makedirs(state)
        inbox = os.path.join(state, "b1.inbox.md")

        def step(idx, tok):
            return {"event": "step_update", "step_update": {
                "step_index": idx, "state": "DONE", "step_type": "agent_response", "usage": {"total_tokens": tok}}}

        events = [step(1, 60000), step(1, 60000), step(2, 30000), {"event": "result", "result": {"response": "好"}}]
        fields = {"kind": "agy", "batch": "b1", "state": state, "pid": str(os.getpid()), "budget": "100000"}
        helpers.write_rec(self.home, "a1", fields)
        self._run_stream(events)
        self.assertFalse(os.path.exists(inbox), "9 万没过 10 万的上限")

        self._run_stream([step(1, 60000), step(2, 50000), step(3, 40000), events[-1]])
        with open(inbox, encoding="utf-8") as f:
            txt = f.read()
        self.assertEqual(txt.count("用量上限："), 1)
        self.assertIn("已经用了 11 万 token，上限是 10 万", txt)
        with open(os.path.join(self.runs, "a1.rec"), encoding="utf-8") as f:
            self.assertEqual(f.read().count("over_budget=110000"), 1)

        os.remove(inbox)
        helpers.write_rec(self.home, "a1", {k: v for k, v in fields.items() if k != "budget"})
        self._run_stream([step(1, 9000000), events[-1]])
        self.assertFalse(os.path.exists(inbox))

    def test_reading_without_changing_anything_gets_a_nudge(self):
        """压缩 3 次还一处没改就留话让它动手，每 3 次提醒一回；动过手、断网前已经提交过的都不提醒。"""
        repo, state = os.path.join(self.home, "repo"), os.path.join(self.home, "state")
        for d in (repo, state):
            os.makedirs(d)
        helpers.init_repo(repo)
        inbox = os.path.join(state, "b1.inbox.md")
        fields = {"kind": "agy", "batch": "b1", "state": state, "pid": str(os.getpid()), "root": repo}

        def compact(times):
            self._run_stream([{"event": "step_update", "step_update": {"step_type": "checkpoint", "step_index": i, "state": "DONE"}}
                              for i in range(times)] + [{"event": "result", "result": {"response": "好"}}])

        helpers.write_rec(self.home, "a1", fields)
        compact(2)
        self.assertFalse(os.path.exists(inbox), "两次还不算")
        compact(7)
        with open(inbox, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.count("先动手："), 2)
        self.assertIn("已经压缩了 3 次，还一处没改", text)
        with open(os.path.join(self.runs, "a1.rec"), encoding="utf-8") as f:
            self.assertEqual(f.read().count("nudged="), 2)

        os.remove(inbox)
        with open(os.path.join(repo, "new.txt"), "w", encoding="utf-8") as f:
            f.write("改了\n")
        compact(6)  # 登记里记着开工时的样子，中途重新进来也认得出已经动过
        self.assertFalse(os.path.exists(inbox))
        helpers.write_rec(self.home, "a1", {k: v for k, v in fields.items() if k != "root"})
        compact(3)
        self.assertFalse(os.path.exists(inbox), "不知道工作目录就不管")

    def test_describe_strips_shell_and_records_targets(self):
        sys.path.insert(0, SCRIPTS)
        import stream as _stream  # noqa: E402
        # 四条真实命令原文（验证剥外壳、去环境变量口令、挑主命令、python3 -c）
        c1 = 'cd /repo && agy-heavy env TEST_DATABASE_URL="postgres://u:s3cr3t@h/db" FOO=1 go test ./internal/app/...'
        c2 = 'git status --short && git add a.go && PATH="$(go env GOROOT)/bin:$PATH" git commit -m "fix"'
        c3 = 'set -o pipefail; PATH="$(GOWORK=off go env GOROOT)/bin:$PATH" agy-heavy env TOKEN=s3cr3t go test -count=1 ./... | tail -n 20'
        c4 = 'python3 -c " import csv\nprint(1)"'
        _, d1 = _stream.describe({"tool_name": "run_command", "tool_info": {"parameters": {"CommandLine": c1}}})
        _, d2 = _stream.describe({"tool_name": "run_command", "tool_info": {"parameters": {"CommandLine": c2}}})
        _, d3 = _stream.describe({"tool_name": "run_command", "tool_info": {"parameters": {"CommandLine": c3}}})
        _, d4 = _stream.describe({"tool_name": "run_command", "tool_info": {"parameters": {"CommandLine": c4}}})
        self.assertEqual(d1, "$ go test ./internal/app/...")
        self.assertNotIn("s3cr3t", d1)
        self.assertEqual(d2, "$ git commit")
        self.assertEqual(d3, "$ go test ./...")
        self.assertNotIn("s3cr3t", d3)
        self.assertEqual(d4, "$ python3 -c")
        # 搜索类记查询词，批量编辑类记文件名，run_checks 记检查名
        _, ds = _stream.describe({"tool_name": "mcp_agy-fast_fast_batch_search", "tool_info": {"parameters": {"queries": [{"pattern": "handle_event"}, {"pattern": "clock"}]}}})
        self.assertEqual(ds, "mcp_agy-fast_fast_batch_search handle_event (+1)")
        _, de = _stream.describe({"tool_name": "mcp_agy-fast_fast_apply_edits", "tool_info": {"parameters": {"edits": [{"path": "/a/undo.go"}, {"path": "/a/b.go"}, {"path": "/a/c.go"}]}}})
        self.assertEqual(de, "mcp_agy-fast_fast_apply_edits undo.go (+2)")
        _, dc = _stream.describe({"tool_name": "mcp_agy-fast_fast_run_checks", "tool_info": {"parameters": {"commands": [{"name": "lint"}, {"command": "pytest -q"}]}}})
        self.assertEqual(dc, "mcp_agy-fast_fast_run_checks lint (+1)")

    def test_stream_cli_invocation_writes_cleaned_steps(self):
        events = [
            {"event": "init", "conversation_id": "conv-cli"},
            {"event": "step_update", "step_update": {
                "step_index": 2, "step_type": "tool", "state": "ACTIVE", "tool_name": "run_command",
                "tool_info": {"name": "run_command", "parameters": {"CommandLine": 'cd /repo && agy-heavy env SECRET=s3cr3t go test ./internal/app'}},
            }},
            {"event": "step_update", "step_update": {
                "step_index": 2, "step_type": "tool", "state": "DONE", "tool_name": "run_command",
                "duration_seconds": 3.0, "tool_info": {"name": "run_command", "output": "ok ./internal/app 0.5s"},
            }},
            {"event": "step_update", "step_update": {
                "step_index": 4, "step_type": "tool", "state": "ACTIVE", "tool_name": "mcp_agy-fast_fast_apply_edits",
                "tool_info": {"name": "mcp_agy-fast_fast_apply_edits", "parameters": {"edits": [{"path": "/x/a.go"}, {"path": "/x/b.go"}]}},
            }},
            {"event": "step_update", "step_update": {
                "step_index": 4, "step_type": "tool", "state": "DONE", "tool_name": "mcp_agy-fast_fast_apply_edits",
                "tool_info": {"name": "mcp_agy-fast_fast_apply_edits", "output": "ok"},
            }},
            {"event": "result", "result": {"status": "SUCCESS", "response": "done"}},
        ]
        res = self._run_stream(events)
        self.assertEqual(res["status"], "SUCCESS")
        with open(os.path.join(self.runs, "a1.steps"), encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
        self.assertEqual(rows[0]["d"], "$ go test ./internal/app")
        self.assertNotIn("s3cr3t", json.dumps(rows, ensure_ascii=False))
        self.assertEqual(rows[2]["d"], "mcp_agy-fast_fast_apply_edits a.go (+1)")

    def test_failed_step_counts_as_finished(self):
        tool = {"step_index": 4, "step_type": "tool", "tool_name": "run_command",
                "tool_info": {"name": "run_command", "parameters": {"CommandLine": "pnpm lint"}}}
        failed = dict(tool, state="ERROR", duration_seconds=2.2)
        failed["tool_info"] = dict(tool["tool_info"], error={"type": "TOOL_ERROR", "message": "permission denied\nmore"})
        self._run_stream([
            {"event": "init", "conversation_id": "conv-1"},
            {"event": "step_update", "step_update": dict(tool, state="ACTIVE")},
            {"event": "step_update", "step_update": failed},
            {"event": "result", "result": {"status": "SUCCESS", "response": ""}},
        ])
        merged = {}
        with open(os.path.join(self.runs, "a1.steps"), encoding="utf-8") as f:
            for line in f:
                merged.update(json.loads(line))
        self.assertIn("e", merged)
        self.assertEqual((merged["o"], merged["s"], merged["x"]), ("permission denied", 2, 1))
        sys.path.insert(0, SCRIPTS)
        import i18n
        zh = i18n.humanize_step_detail(merged, "zh")
        self.assertIn("没成功，2 秒", zh)
        self.assertNotIn("正在", zh)
        self.assertIn("(failed, 2s)", i18n.humanize_step_detail(merged, "en"))

    def test_last_message_long_writes_only_last(self):
        final_msg = "这是最终完整汇报。" + "已经完成功能实现、补充单元测试并核验全部界面截图与边界情况，没有发现遗留问题。" * 2
        self.assertGreaterEqual(len(final_msg), 80)
        events = [
            {"event": "init", "conversation_id": "conv-123"},
            {"event": "step_update", "step_update": {"step_type": "agent_response", "step_index": 1, "state": "DONE", "text": "等待 lint 结果…"}},
            {"event": "step_update", "step_update": {"step_type": "thinking", "step_index": 2, "state": "DONE", "text": "内部思考不应覆盖"}},
            {"event": "step_update", "step_update": {"step_type": "agent_response", "step_index": 3, "state": "ACTIVE", "delta": final_msg[:20]}},
            {"event": "step_update", "step_update": {"step_type": "agent_response", "step_index": 3, "state": "DONE", "delta": final_msg[20:]}},
            {"event": "result", "result": {"conversation_id": "conv-123", "status": "SUCCESS", "response": "等待 lint 结果…\n" + final_msg, "usage": {"total_tokens": 500}}},
        ]
        res = self._run_stream(events)
        self.assertEqual(res["last_response"], final_msg)
        out = self._run_extract()
        self.assertEqual(out, final_msg)
        self.assertNotIn("等待 lint", out)
        self.assertNotIn("内部思考", out)

    def test_last_message_short_or_empty_falls_back_to_full(self):
        full_resp = "过程话 1\n过程话 2\n短结尾"
        events = [
            {"event": "init", "conversation_id": "conv-456"},
            {"event": "step_update", "step_update": {"step_type": "agent_response", "step_index": 1, "state": "DONE", "text": "短结尾"}},
            {"event": "result", "result": {"conversation_id": "conv-456", "status": "SUCCESS", "response": full_resp, "usage": {"total_tokens": 100}}},
        ]
        self._run_stream(events)
        self.assertEqual(self._run_extract(), full_resp)

        # 空的或无 last_response 也写全部
        with open(self.out_json, "w", encoding="utf-8") as f:
            json.dump({"conversation_id": "conv-789", "status": "SUCCESS", "response": full_resp}, f)
        self.assertEqual(self._run_extract(), full_resp)
        with open(self.out_json, "w", encoding="utf-8") as f:
            json.dump({"conversation_id": "conv-789", "status": "SUCCESS", "response": full_resp, "last_response": "   "}, f)
        self.assertEqual(self._run_extract(), full_resp)

    def test_checkpoint_records_compact_once_per_step(self):
        self._run_stream([
            {"event": "init", "conversation_id": "conv-cmp"},
            {"event": "step_update", "step_update": {"step_type": "checkpoint", "step_index": 9, "state": "ACTIVE"}},
            {"event": "step_update", "step_update": {"step_type": "checkpoint", "step_index": 9, "state": "DONE"}},
            {"event": "step_update", "step_update": {"step_type": "checkpoint", "step_index": 9, "state": "DONE"}},
            {"event": "step_update", "step_update": {"step_type": "checkpoint", "step_index": 16, "state": "DONE"}},
            {"event": "result", "result": {"conversation_id": "conv-cmp", "status": "SUCCESS", "response": "ok"}},
        ])
        with open(os.path.join(self.runs, "a1.rec"), encoding="utf-8") as f:
            compacts = [ln.strip() for ln in f if ln.startswith("compact=")]
        self.assertEqual(len(compacts), 2)
        for c in compacts:
            self.assertRegex(c, r"^compact=\d+$")


class ReadOnlyCommandTest(unittest.TestCase):
    def test_reads_only_is_strict(self):
        yes = (
            "git show 8eae1642 -- a/b.tsx | sed -n '1,140p'; echo \"---\"",
            "git -C /repo --no-pager log -n 3 --oneline 2>/dev/null | head -5",
            "cd /repo && grep -rn 'a > b' src 2>&1 | sort | uniq -c",
            "find . -name '*.ts' | wc -l",
        )
        no = (
            "", "echo x > a.txt", "cat a >> b", "sed -i '' s/a/b/ f", "sed -n -i s/a/b/ f", "git stash", "git checkout -- a",
            "git diff --output=a.patch", "find . -delete", "find . -exec rm {} +", "sort -o a a", "rm -f a", "python3 -c 'x'",
            "cat $(rm a)", "cat <<EOF\nx\nEOF", "ls; npm run build", "ls | tee a.txt",
        )
        self.assertEqual([c for c in yes if not cmdparse.reads_only(c)], [])
        self.assertEqual([c for c in no if cmdparse.reads_only(c)], [])


if __name__ == "__main__":
    unittest.main()
