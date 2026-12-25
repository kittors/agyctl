"""老板信息采集、标题提取、上下文提醒、update_steps 待办、优先级与 agyctl boss 测试。"""
import datetime
import json
import os
import subprocess
import sys
import time
import unittest

from tests import helpers

SCRIPTS = helpers.SCRIPTS_DIR
BOSS_INFO_PY = os.path.join(SCRIPTS, "boss_info.py")
STREAM_PY = os.path.join(SCRIPTS, "stream.py")
AGYCTL = os.path.join(SCRIPTS, "agyctl")

if SCRIPTS not in sys.path:
    sys.path.insert(0, SCRIPTS)
import boss_info  # noqa: E402
import session  # noqa: E402


class BossInfoTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-info-home-")
        self.runs = os.path.join(self.home, "runs")
        os.makedirs(self.runs, exist_ok=True)
        self.projects = os.path.join(self.home, "claude-projects")
        os.makedirs(self.projects, exist_ok=True)

    def tearDown(self):
        helpers.rmtree_safe(self.home)

    def _write_claude_jsonl(self, sid, lines, subdir="proj-a"):
        folder = os.path.join(self.projects, subdir)
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, f"{sid}.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for item in lines:
                if isinstance(item, str):
                    f.write(item + "\n")
                else:
                    f.write(json.dumps(item, ensure_ascii=False) + "\n")
        return path

    def _run_py(self, script, args, extra_env=None):
        env = helpers.clean_env(self.home, extra=extra_env)
        return subprocess.run(
            ["python3", "-I", script, *args],
            env=env, capture_output=True, text=True, timeout=120,
        )

    def test_title_from_brief(self):
        p1 = os.path.join(self.home, "b1.md")
        with open(p1, "w", encoding="utf-8") as f:
            f.write("\n引言\n## 本批任务：修好菜单对齐\n\n### 二级标题\n")
        self.assertEqual(boss_info.title_from_brief(p1), "修好菜单对齐")

        p2 = os.path.join(self.home, "b2.md")
        with open(p2, "w", encoding="utf-8") as f:
            f.write("# 本批任务: 兼容旧格式  \n正文\n")
        self.assertEqual(boss_info.title_from_brief(p2), "兼容旧格式")

        p3 = os.path.join(self.home, "b3.md")
        with open(p3, "w", encoding="utf-8") as f:
            f.write("# 仅一个普通标题\n")
        self.assertEqual(boss_info.title_from_brief(p3), "仅一个普通标题")

        p4 = os.path.join(self.home, "b4.md")
        with open(p4, "w", encoding="utf-8") as f:
            f.write("没有标题的正文\n- 列表项\n")
        self.assertEqual(boss_info.title_from_brief(p4), "")
        self.assertEqual(boss_info.title_from_brief(os.path.join(self.home, "missing.md")), "")

        r = self._run_py(BOSS_INFO_PY, ["title", p1])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "修好菜单对齐")

    def _write_brief(self, name, text):
        path = os.path.join(self.home, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_title_from_brief_rules(self):
        # 1) 「背景」「结论」开头跳过，取下一个非通用标题；代码块内注释忽略
        p_bg = self._write_brief(
            "bg.md",
            "```bash\n# 代码注释不是标题\n```\n## 背景\n老问题\n## 修好详情页标题\n细节\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_bg), "修好详情页标题")

        p_concl = self._write_brief(
            "concl.md",
            "# 结论（先看这里）\n总结\n## 概述\n概述内容\n## 合并菜单栏样式\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_concl), "合并菜单栏样式")

        # 2) 全部通用词及括号补充 + 仅有验收标准列表 -> 返回空串
        p_empty = self._write_brief(
            "only-generic.md",
            "\n".join([
                "## 背景", "## 结论", "## 目标", "## 说明", "## 概述", "## 现状",
                "## 范围", "## 要做的", "## 要改的（按顺序，每项做完单独提交）",
                "## 本批任务（一次提交）", "## 验收", "## 验收标准",
                "1. 单测通过", "2. 门禁通过",
            ]) + "\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_empty), "")

        # 3) 去掉开头重复批次名与「本批任务：」；保留普通英文冒号标题
        for fname, heading, expected in (
            ("w.md", "# wires-3：修好连线", "修好连线"),
            ("s.md", "## smooth-1-fix2: 补齐动画帧", "补齐动画帧"),
            ("ws.md", "## 本批任务：wires-3：修好连线", "修好连线"),
            ("bp.md", "## 本批任务（一次提交）：修好对齐", "修好对齐"),
            ("demo.md", "# demo：自定义批次名", "自定义批次名"),
            ("ui.md", "# UI：调整字号", "UI：调整字号"),
        ):
            self.assertEqual(boss_info.title_from_brief(self._write_brief(fname, heading + "\n")), expected)

        # 4) 编号标题任务（### 1. xxx），单项与多项；不混算验收章节
        p_h_one = self._write_brief(
            "h-one.md",
            "## 本批任务（一次提交）\n\n### 1. 修好悬停高亮\n细节\n\n## 验收标准\n### 1. 单测通过\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_h_one), "修好悬停高亮")

        p_h_multi = self._write_brief(
            "h-multi.md",
            "## 背景\n原因\n## 要改的（按顺序，每项做完单独提交）\n"
            "### 1. 修好悬停高亮\n细节\n### 2. 补充键盘导航\n细节\n## 验收标准\n### 1. 单测通过\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_h_multi), "修好悬停高亮 等 2 项")

        # 5) 编号列表任务（1. **xxx** / 1. xxx / 超长取第一句 / 优先任务节 / 忽略缩进子项）
        p_l_bold = self._write_brief(
            "l-bold.md",
            "## 背景\n1. 旧现状一\n2. 旧现状二\n\n"
            "## 要做的（不拆，一次提交）\n"
            "1. **修好标题提取**：跳过通用词\n"
            "   1. 缩进子项不计数\n"
            "2. 详情页现读兜底\n"
            "3. 更新文档\n\n"
            "## 验收标准\n1. 单测全过\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_l_bold), "修好标题提取 等 3 项")

        p_l_concl = self._write_brief(
            "l-concl.md",
            "## 结论\n1. 统一空态文案\n2. 补齐边界用例\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_l_concl), "统一空态文案 等 2 项")

        p_l_long = self._write_brief(
            "l-long.md",
            "## 目标\n1. 把详情页的任务名改成优先跳过通用词：如果登记里没有标题或者只是通用词，就现读一次说明文件。\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_l_long), "把详情页的任务名改成优先跳过通用词")

        p_l_long_dot = self._write_brief(
            "l-long-dot.md",
            "## 目标\n1. 修复：如果第一个标题是通用词就跳过并继续往下寻找。后面还有补充细节。\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_l_long_dot), "修复：如果第一个标题是通用词就跳过并继续往下寻找")

        # 加粗闭合星号内自带句末/分句标点（短句也不混入后续正文）
        for fname, text, expected in (
            ("b-in-1.md", "## 要做的\n1. **出方案也登记老板。** 调一次 record\n", "出方案也登记老板"),
            ("b-in-2.md", "## 要做的\n1. **先跑检查：** 确保全过\n2. 补测试\n", "先跑检查 等 2 项"),
            ("b-in-3.md", "## 要做的\n1. **修好按钮，** 顺便补测试\n", "修好按钮"),
        ):
            self.assertEqual(boss_info.title_from_brief(self._write_brief(fname, text)), expected)

        # 超长任务项中的文件:行号、时间与 URL 不被英文冒号误截断；英文冒号后接空白才断句
        p_l_file_line = self._write_brief(
            "l-file-line.md",
            "## 目标\n1. 把 tui.py:1485 和 status.py:961 的详情页任务名改成现读说明文件兜底。\n",
        )
        self.assertEqual(
            boss_info.title_from_brief(p_l_file_line),
            "把 tui.py:1485 和 status.py:961 的详情页任务名改成现读说明文件兜底",
        )
        p_l_url_time = self._write_brief(
            "l-url-time.md",
            "## 目标\n1. 检查 https://example.com/a/b 在 12:30:00 的定时任务日志输出是否完整。\n",
        )
        self.assertEqual(
            boss_info.title_from_brief(p_l_url_time),
            "检查 https://example.com/a/b 在 12:30:00 的定时任务日志输出是否完整",
        )
        p_l_en_colon = self._write_brief(
            "l-en-colon.md",
            "## 目标\n1. Update detail title logic: read the brief file when missing.\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_l_en_colon), "Update detail title logic")

        # 6) 手写返工跳过取第一条任务；自动返工格式保持不变
        p_manual_rw_h = self._write_brief(
            "rw-manual-h.md",
            "## 本批任务：返工第 1 轮（wires-3）\n\n### 1. 修好按钮状态\n### 2. 补充边界测试\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_manual_rw_h), "修好按钮状态 等 2 项")

        p_manual_rw_l = self._write_brief(
            "rw-manual-l.md",
            "# 返工第 2 轮(smooth-1-fix1)\n\n1. **对齐图标基线**：差 1 像素\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_manual_rw_l), "对齐图标基线")

        p_auto_rw = self._write_brief(
            "rw-auto.md",
            "## 返工第 1 轮：修好菜单对齐\n\n### 必须改\n- 问题一\n",
        )
        self.assertEqual(boss_info.title_from_brief(p_auto_rw), "返工第 1 轮：修好菜单对齐")

        # 7) is_generic_title 与 resolve_title
        for g in (
            "背景", "结论", "本批任务（一次提交）", "wires-3：背景",
            "返工第 1 轮（wires-3）", "返工第 1 轮：背景", "返工第 1 轮：", "",
        ):
            self.assertTrue(boss_info.is_generic_title(g), g)
        for ng in ("修好菜单对齐", "返工第 1 轮：修好菜单对齐", "修好背景透明问题"):
            self.assertFalse(boss_info.is_generic_title(ng), ng)

        state_dir = os.path.join(self.home, "state")
        os.makedirs(state_dir, exist_ok=True)
        with open(os.path.join(state_dir, "wires-3.md"), "w", encoding="utf-8") as f:
            f.write("## 背景\n说明\n## 修好连线高亮\n")
        self.assertEqual(boss_info.resolve_title({"batch": "wires-3", "title": "背景", "state": state_dir}), "修好连线高亮")
        self.assertEqual(boss_info.resolve_title({"batch": "wires-3", "title": "", "state": state_dir}), "修好连线高亮")
        self.assertEqual(boss_info.resolve_title({"batch": "wires-3", "title": "wires-3：修好连线", "state": state_dir}), "修好连线")
        self.assertEqual(boss_info.resolve_title({"batch": "wires-3", "title": "本批任务（一次提交）：修好对齐", "state": state_dir}), "修好对齐")
        self.assertEqual(boss_info.resolve_title({"batch": "wires-3", "title": "返工第 1 轮：修好旧问题", "state": state_dir}), "返工第 1 轮：修好旧问题")
        self.assertEqual(
            boss_info.resolve_title({"batch": "wires-3-fix1", "title": "返工第 1 轮：背景", "state": state_dir}),
            "返工第 1 轮：修好连线高亮",
        )
        self.assertEqual(
            boss_info.resolve_title({"batch": "wires-3-fix1", "title": "返工第 1 轮：", "state": state_dir}),
            "返工第 1 轮：修好连线高亮",
        )
        self.assertEqual(
            boss_info.resolve_title({"batch": "wires-3-fix1", "title": "返工第 1 轮：wires-3：修好旧问题", "state": state_dir}),
            "返工第 1 轮：修好旧问题",
        )
        self.assertEqual(boss_info.resolve_title({"batch": "missing-b-fix1", "title": "返工第 1 轮：背景", "state": state_dir}), "")
        self.assertEqual(boss_info.resolve_title({"batch": "missing-b", "title": "背景", "state": state_dir}), "")

    def test_collect_boss_claude_extracts_metadata_only(self):
        sid = "claude-session-1234"
        secret_body = "绝密对话正文_DO_NOT_LEAK_BODY"
        fake_email = "secret-user@example.invalid"
        fake_token = "tok_super_secret_value"
        self._write_claude_jsonl(sid, [
            {"type": "assistant", "message": {"model": "claude-old-1", "content": [{"text": secret_body}], "usage": {"input_tokens": 500}}},
            {"type": "assistant", "message": {"model": "claude-opus-5-6", "content": [{"text": secret_body}]}},
            {"type": "assistant", "message": {"model": "<synthetic>", "content": [{"text": "synthetic"}]}},
        ])
        env = {
            "CLAUDE_CODE_SESSION_ID": sid,
            "AI_AGENT": "claude-code_2-1-354_agent",
            "CLAUDE_EFFORT": "xhigh",
            "CLAUDE_CODE_EFFORT_LEVEL": "low",
            "CLAUDE_CODE_USER_EMAIL": fake_email,
            "CLAUDE_CODE_MESSAGING_TOKEN": fake_token,
        }
        info = boss_info.collect_boss(env=env, home=self.home, projects_dir=self.projects)
        self.assertEqual(info, {
            "boss_tool": "claude",
            "boss_app": "Claude Code",
            "boss_ver": "2.1.354",
            "boss_model": "claude-opus-5-6",
            "boss_effort": "xhigh",
        })
        blob = json.dumps(info, ensure_ascii=False)
        for forbidden in (secret_body, fake_email, fake_token):
            self.assertNotIn(forbidden, blob)

        # 未设 CLAUDE_EFFORT 时回退到 CLAUDE_CODE_EFFORT_LEVEL
        env2 = {
            "CLAUDE_CODE_SESSION_ID": sid,
            "AI_AGENT": "claude-code_2-1-354_agent",
            "CLAUDE_CODE_EFFORT_LEVEL": "high",
        }
        self.assertEqual(
            boss_info.collect_boss(env=env2, home=self.home, projects_dir=self.projects)["boss_effort"],
            "high",
        )

    def test_collect_boss_claude_reads_only_tail_64kb(self):
        sid = "claude-tail-5678"
        old_line = {"type": "assistant", "message": {"model": "claude-too-old"}}
        filler = {"type": "user", "text": "x" * 70000}
        new_line = {"type": "assistant", "message": {"model": "claude-recent-ok"}}
        self._write_claude_jsonl(sid, [old_line, filler, new_line])
        info = boss_info.collect_boss(
            env={"CLAUDE_CODE_SESSION_ID": sid}, home=self.home, projects_dir=self.projects,
        )
        self.assertEqual(info["boss_model"], "claude-recent-ok")

        # 若末尾 64KB 内没有 model，绝不往前翻旧记录
        sid2 = "claude-tail-none"
        self._write_claude_jsonl(sid2, [old_line, filler, {"type": "user", "text": "plain tail"}])
        info2 = boss_info.collect_boss(
            env={"CLAUDE_CODE_SESSION_ID": sid2}, home=self.home, projects_dir=self.projects,
        )
        self.assertEqual(info2["boss_model"], "")

    def test_collect_boss_codex_antigravity_and_terminal(self):
        codex = boss_info.collect_boss(env={"CODEX_THREAD_ID": "codex-thread-0001"}, home=self.home)
        self.assertEqual(codex["boss_tool"], "codex")
        self.assertEqual(codex["boss_app"], "Codex")
        self.assertEqual(codex["boss_model"], "")

        codex2 = boss_info.collect_boss(env={
            "CODEX_THREAD_ID": "codex-thread-0002",
            "CODEX_VERSION": "0.9.1",
            "CODEX_MODEL": "gpt-6.3-astra",
            "CODEX_EFFORT": "high",
        }, home=self.home)
        self.assertEqual(codex2, {
            "boss_tool": "codex",
            "boss_app": "Codex",
            "boss_ver": "0.9.1",
            "boss_model": "gpt-6.3-astra",
            "boss_effort": "high",
        })

        agy = boss_info.collect_boss(env={
            "ANTIGRAVITY_CONVERSATION_ID": "agy-conv-12345678",
            "ANTIGRAVITY_LS_VERSION": "1.5.2",
            "ANTIGRAVITY_CSRF_TOKEN": "csrf_never_read_me",
        }, home=self.home)
        self.assertEqual(agy["boss_tool"], "antigravity")
        self.assertEqual(agy["boss_app"], "Antigravity")
        self.assertEqual(agy["boss_ver"], "1.5.2")
        self.assertNotIn("csrf_never_read_me", json.dumps(agy))

        term = boss_info.collect_boss(env={}, home=self.home)
        self.assertEqual(term, {
            "boss_tool": "terminal",
            "boss_app": "",
            "boss_ver": "",
            "boss_model": "",
            "boss_effort": "",
        })

    def test_last_boss_and_record_boss(self):
        self.assertEqual(boss_info.load_last_boss(home=self.home), {})
        sid = "claude-rec-9999"
        self._write_claude_jsonl(sid, [
            {"type": "assistant", "message": {"model": "claude-opus-5-6", "content": "private text"}},
        ])
        rec_path = os.path.join(self.runs, "a1.rec")
        with open(rec_path, "w", encoding="utf-8") as f:
            f.write("kind=agy\n")
        boss_info.record_boss(
            rec_path,
            env={"CLAUDE_CODE_SESSION_ID": sid, "AI_AGENT": "claude-code_2-1-354_agent", "CLAUDE_EFFORT": "xhigh"},
            home=self.home,
            projects_dir=self.projects,
        )
        rec_data = session.load(rec_path)
        self.assertEqual(rec_data["boss_tool"], "claude")
        self.assertEqual(rec_data["boss_app"], "Claude Code")
        self.assertEqual(rec_data["boss_ver"], "2.1.354")
        self.assertEqual(rec_data["boss_model"], "claude-opus-5-6")
        self.assertEqual(rec_data["boss_effort"], "xhigh")

        last = boss_info.load_last_boss(home=self.home)
        self.assertEqual(last["boss_tool"], "claude")
        self.assertEqual(last["boss_model"], "claude-opus-5-6")
        self.assertTrue(last["t"].isdigit())

        # terminal 记录写入 .rec 但不覆盖 boss.last
        rec2 = os.path.join(self.runs, "a2.rec")
        boss_info.record_boss(rec2, env={}, home=self.home, projects_dir=self.projects)
        self.assertEqual(session.load(rec2)["boss_tool"], "terminal")
        self.assertEqual(boss_info.load_last_boss(home=self.home)["boss_tool"], "claude")

        # boss.last 白名单过滤多余键
        with open(boss_info.last_boss_path(self.home), "a", encoding="utf-8") as f:
            f.write("email=bad@example.com\ntoken=nope\n")
        loaded = boss_info.load_last_boss(home=self.home)
        self.assertNotIn("email", loaded)
        self.assertNotIn("token", loaded)

        # CLI: record & last
        rec3 = os.path.join(self.runs, "a3.rec")
        r_rec = self._run_py(BOSS_INFO_PY, ["record", rec3], extra_env={
            "CODEX_THREAD_ID": "codex-cli-12345",
            "CODEX_MODEL": "gpt-6.3-astra",
        })
        self.assertEqual(r_rec.returncode, 0, r_rec.stderr)
        self.assertEqual(session.load(rec3)["boss_tool"], "codex")
        r_last = self._run_py(BOSS_INFO_PY, ["last", "--json"])
        self.assertEqual(r_last.returncode, 0, r_last.stderr)
        self.assertEqual(json.loads(r_last.stdout)["boss_model"], "gpt-6.3-astra")

    def test_boss_calls_per_batch_hint(self):
        """老板会话最近十来批平均每批调了几次；返工批不算批数，同一次回复记成几行只算一次。"""
        sid, runs = "claude-calls-01", os.path.join(self.home, "runs")
        os.makedirs(runs, exist_ok=True)
        now = int(time.time())
        for i, extra in enumerate(("", "", "", "fix_of=a1\n")):
            with open(os.path.join(runs, f"a{i + 1}.rec"), "w", encoding="utf-8") as f:
                f.write(f"kind=agy\nrole=lead\nby={sid}\nstart={now - 900 + i}\n{extra}")

        def put(n):
            at = datetime.datetime.fromtimestamp(now - 60, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            old = {"type": "assistant", "timestamp": "2020-01-01T00:00:00.000Z", "message": {"id": "old", "usage": {}}}
            rows = [{"type": "assistant", "timestamp": at, "message": {"id": f"m{i // 2}", "usage": {}}} for i in range(n * 2)]
            path = os.path.join(self.projects, "p", sid + ".jsonl")
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(x, separators=(",", ":")) + "\n" for x in [old, *rows])

        def hint(code="a3", lang="zh"):
            return boss_info.calls_hint(code, home=self.home, projects_dir=self.projects, lang=lang)

        put(18)
        self.assertEqual(boss_info.boss_calls("a3", home=self.home, projects_dir=self.projects), (18, 3))
        self.assertEqual(hint(), "")
        put(21)
        self.assertIn("最近 3 批平均每批调用 7 次（目标 6 次以内）", hint())
        self.assertIn("averaged 7 calls per batch", hint(lang="en"))
        os.remove(os.path.join(runs, "a2.rec"))
        self.assertEqual(hint(), "", "不到 3 批看不出什么")
        self.assertEqual(hint("a99"), "")

    def test_context_tokens_and_hint(self):
        sid = "claude-ctx-0001"
        self._write_claude_jsonl(sid, [
            {"type": "assistant", "message": {"usage": {
                "input_tokens": 1000,
                "cache_creation_input_tokens": 2000,
                "cache_read_input_tokens": 3000,
                "output_tokens": 999,
            }}},
            {"type": "assistant", "message": {"content": "对话内容", "usage": {
                "input_tokens": 20000,
                "cache_creation_input_tokens": 30000,
                "cache_read_input_tokens": 135000,
                "output_tokens": 500,
            }}},
        ])
        env = {"CLAUDE_CODE_SESSION_ID": sid}
        self.assertEqual(
            boss_info.read_boss_context_tokens(env=env, home=self.home, projects_dir=self.projects),
            185000,
        )
        self.assertEqual(
            boss_info.context_hint(0, env=env, home=self.home, projects_dir=self.projects, lang="zh"),
            "",
        )
        self.assertEqual(
            boss_info.context_hint(185000, env=env, home=self.home, projects_dir=self.projects, lang="zh"),
            "",
        )
        zh = boss_info.context_hint(150000, env=env, home=self.home, projects_dir=self.projects, lang="zh")
        self.assertIn("18.5万", zh)
        self.assertIn("不用换会话", zh)
        en = boss_info.context_hint(150000, env=env, home=self.home, projects_dir=self.projects, lang="en")
        self.assertIn("185k", en)
        self.assertIn("no need to switch sessions", en)

        # CLI：设 fake HOME 让 default ~/.claude/projects 命中临时记录
        fake_home = os.path.join(self.home, "fake-home")
        proj_dir = os.path.join(fake_home, ".claude", "projects", "p1")
        os.makedirs(proj_dir, exist_ok=True)
        with open(os.path.join(proj_dir, f"{sid}.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"message": {"usage": {
                "input_tokens": 100000, "cache_creation_input_tokens": 50000, "cache_read_input_tokens": 10000,
            }}}) + "\n")
        r_hi = self._run_py(BOSS_INFO_PY, ["context-hint", "150000"], extra_env={
            "HOME": fake_home, "CLAUDE_CODE_SESSION_ID": sid, "AGY_LANG": "zh",
        })
        self.assertEqual(r_hi.returncode, 0, r_hi.stderr)
        self.assertIn("16万", r_hi.stdout)
        self.assertIn("ask.sh", r_hi.stdout)

        r_lo = self._run_py(BOSS_INFO_PY, ["context-hint", "200000"], extra_env={
            "HOME": fake_home, "CLAUDE_CODE_SESSION_ID": sid, "AGY_LANG": "zh",
        })
        self.assertEqual(r_lo.returncode, 0)
        self.assertEqual(r_lo.stdout, "")

    def test_stream_update_steps_writes_todo_atomically(self):
        out_json = os.path.join(self.home, "batch.json")
        # 采用真实 agy -p --output-format stream-json 抓到的 update_steps 事件结构
        events = [
            {"event": "init", "conversation_id": "85758ba6-1652-4f3a-9e70-97c99c346fbe"},
            {"event": "step_update", "step_update": {
                "conversation_id": "85758ba6-1652-4f3a-9e70-97c99c346fbe",
                "step_index": 4,
                "state": "ACTIVE",
                "step_type": "tool",
                "tool_name": "update_steps",
                "tool_info": {
                    "name": "update_steps",
                    "parameters": {
                        "steps": [
                            {"status": "done", "title": "Inspect workspace state"},
                            {"status": "in_progress", "title": "Report step progress"},
                            {"status": "pending", "title": "Complete final response"},
                        ]
                    },
                },
            }},
            {"event": "step_update", "step_update": {
                "conversation_id": "85758ba6-1652-4f3a-9e70-97c99c346fbe",
                "step_index": 4,
                "state": "DONE",
                "step_type": "tool",
                "tool_name": "update_steps",
                "duration_seconds": 0.781599,
                "tool_info": {
                    "name": "update_steps",
                    "parameters": {
                        "steps": [
                            {"status": "done", "title": "Inspect workspace state"},
                            {"status": "in_progress", "title": "Report step progress"},
                            {"status": "pending", "title": "Complete final response"},
                        ]
                    },
                    "output": "OK",
                },
            }},
            {"event": "result", "result": {"status": "SUCCESS", "response": "OK"}},
        ]
        payload = "\n".join(json.dumps(e, ensure_ascii=False) for e in events) + "\n"
        before = int(time.time())
        r = subprocess.run(
            ["python3", "-I", STREAM_PY, out_json, self.runs, "a1"],
            input=payload, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        todo = boss_info.read_todo("a1", home=self.home)
        self.assertIsNotNone(todo)
        self.assertGreaterEqual(todo["t"], before)
        self.assertEqual(todo["items"], [
            {"text": "Inspect workspace state", "state": "done"},
            {"text": "Report step progress", "state": "doing"},
            {"text": "Complete final response", "state": "todo"},
        ])
        self.assertFalse(os.path.exists(os.path.join(self.runs, "a1.todo.tmp")))

        # 状态映射覆盖及 ERROR 不覆盖已有 .todo
        events2 = [
            {"event": "step_update", "step_update": {
                "step_index": 1, "state": "DONE", "step_type": "tool", "tool_name": "update_steps",
                "tool_info": {"name": "update_steps", "parameters": {"steps": [
                    {"status": "completed", "title": "s1"},
                    {"status": "skipped", "title": "s2"},
                    {"status": "failed", "title": "s3"},
                    {"status": "active", "title": "s4"},
                    {"status": "doing", "title": "s5"},
                    {"status": "todo", "title": "s6"},
                ]}},
            }},
            {"event": "step_update", "step_update": {
                "step_index": 2, "state": "ERROR", "step_type": "tool", "tool_name": "update_steps",
                "tool_info": {"name": "update_steps", "parameters": {"steps": [
                    {"status": "pending", "title": "should-not-overwrite"},
                ]}, "error": {"message": "bad args"}},
            }},
        ]
        r2 = subprocess.run(
            ["python3", "-I", STREAM_PY, out_json, self.runs, "a2"],
            input="\n".join(json.dumps(e) for e in events2) + "\n",
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)
        todo2 = boss_info.read_todo("a2", home=self.home)
        self.assertEqual(todo2["items"], [
            {"text": "s1", "state": "done"},
            {"text": "s2", "state": "done"},
            {"text": "s3", "state": "done"},
            {"text": "s4", "state": "doing"},
            {"text": "s5", "state": "doing"},
            {"text": "s6", "state": "todo"},
        ])

    def test_agyctl_prio_updates_lead_and_children(self):
        helpers.write_rec(self.home, "a1", {"kind": "agy", "batch": "lead"})
        helpers.write_rec(self.home, "a2", {"kind": "agy", "parent": "a1", "name": "w1"})
        helpers.write_rec(self.home, "a3", {"kind": "agy", "parent": "a1", "name": "w2"})
        helpers.write_rec(self.home, "a4", {"kind": "agy", "batch": "other"})
        helpers.write_rec(self.home, "c1", {"kind": "codex", "batch": "plan"})

        r = self._run_py(AGYCTL, ["prio", "a1", "high"], extra_env={"AGY_LANG": "zh"})
        self.assertEqual(r.returncode, 0, r.stderr)
        for code in ("a1", "a2", "a3"):
            self.assertEqual(session.load(os.path.join(self.runs, f"{code}.rec")).get("prio"), "high")
        self.assertNotIn("prio", session.load(os.path.join(self.runs, "a4.rec")))

        r2 = self._run_py(AGYCTL, ["prio", "A1", "NORMAL"], extra_env={"AGY_LANG": "en"})
        self.assertEqual(r2.returncode, 0, r2.stderr)
        for code in ("a1", "a2", "a3"):
            self.assertEqual(session.load(os.path.join(self.runs, f"{code}.rec")).get("prio"), "normal")

        rc1 = self._run_py(AGYCTL, ["prio", "c1", "high"])
        self.assertEqual(rc1.returncode, 0, rc1.stderr)
        self.assertEqual(session.load(os.path.join(self.runs, "c1.rec")).get("prio"), "high")

        # 非法输入与不存在编号
        for bad_args, exp_rc in (
            (["prio", "a1"], 2),
            (["prio", "x1", "high"], 2),
            (["prio", "a1", "urgent"], 2),
            (["prio", "a99", "high"], 1),
        ):
            rb = self._run_py(AGYCTL, bad_args)
            self.assertEqual(rb.returncode, exp_rc, f"{bad_args}: {rb.returncode} {rb.stderr}")

        # boss_info.py prio CLI
        r_cli = self._run_py(BOSS_INFO_PY, ["prio", "a1", "high"])
        self.assertEqual(r_cli.returncode, 0, r_cli.stderr)
        self.assertEqual(session.load(os.path.join(self.runs, "a2.rec")).get("prio"), "high")

    def test_agyctl_boss_auto_and_dry_run(self):
        # auto（默认）
        rz = self._run_py(AGYCTL, ["boss"], extra_env={"AGY_LANG": "zh"})
        self.assertEqual(rz.returncode, 0, rz.stderr)
        self.assertIn("在哪个会话里派活，哪个就是老板", rz.stdout)

        re_ = self._run_py(AGYCTL, ["boss"], extra_env={"AGY_LANG": "en"})
        self.assertEqual(re_.returncode, 0, re_.stderr)
        self.assertTrue(re_.stdout.strip())

        for tool in ("claude", "codex", "agy"):
            r = self._run_py(AGYCTL, ["boss"], extra_env={"AGY_BOSS": tool, "AGY_BOSS_DRY_RUN": "1"})
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(r.stdout.strip(), tool)
            info = boss_info.open_boss_cmd(env={"AGY_BOSS": tool}, home=self.home, lang="zh")
            self.assertEqual(info["cmd"], [tool])
            self.assertTrue(info["ok"])

        rb = self._run_py(AGYCTL, ["boss", "extra"])
        self.assertEqual(rb.returncode, 2)

    def test_agyctl_help_and_config_fallback(self):
        for lang in ("zh", "en"):
            rh = self._run_py(AGYCTL, ["help"], extra_env={"AGY_LANG": lang})
            self.assertEqual(rh.returncode, 0, rh.stderr)
            self.assertIn("agyctl prio", rh.stdout)
            self.assertIn("agyctl boss", rh.stdout)

            rc = self._run_py(AGYCTL, ["config"], extra_env={"AGY_LANG": lang})
            self.assertEqual(rc.returncode, 0, rc.stderr)
            self.assertIn("boss-context", rc.stdout)
            self.assertIn("fix-rounds", rc.stdout)

    def test_codex_rollout_context_tokens_and_antigravity_none(self):
        fake_home = helpers.make_temp_dir("agy-codex-home-")
        self.addCleanup(helpers.rmtree_safe, fake_home)
        tid = "01a290ec-f9c2-7433-9f73-317e7366a940"
        sdir = os.path.join(fake_home, ".codex", "sessions", "2026", "12", "22")
        os.makedirs(sdir, exist_ok=True)
        rollout = os.path.join(sdir, f"rollout-2026-12-22T10-00-00-{tid}.jsonl")
        with open(rollout, "w", encoding="utf-8") as f:
            f.write(json.dumps({"type": "event_msg", "payload": {"type": "user_message", "text": "SECRET_PROMPT_CONTENT"}}) + "\n")
            f.write(json.dumps({
                "type": "event_msg",
                "payload": {
                    "type": "token_count",
                    "info": {
                        "total_token_usage": {"total_tokens": 900000},
                        "last_token_usage": {"input_tokens": 120000, "output_tokens": 500, "total_tokens": 165000},
                    },
                },
            }) + "\n")
        env_cx = {"HOME": fake_home, "CODEX_THREAD_ID": tid}
        self.assertEqual(boss_info.read_boss_context_tokens(env=env_cx), 165000)
        hint_zh = boss_info.context_hint(150000, env=env_cx, home=self.home, lang="zh")
        self.assertIn("16.5万", hint_zh)
        self.assertIn("不用换会话", hint_zh)
        self.assertNotIn("SECRET_PROMPT_CONTENT", hint_zh)
        self.assertEqual(boss_info.context_hint(200000, env=env_cx, home=self.home, lang="zh"), "")
        # Antigravity 取不到就不提醒
        env_ag = {"HOME": fake_home, "ANTIGRAVITY_CONVERSATION_ID": "9f8e7d6c-1111-2222-3333-444455556666"}
        self.assertIsNone(boss_info.read_boss_context_tokens(env=env_ag))
        self.assertEqual(boss_info.context_hint(1000, env=env_ag, home=self.home, lang="zh"), "")


if __name__ == "__main__":
    unittest.main()
