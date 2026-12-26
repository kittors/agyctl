"""agyctl 命令行与原脚本兼容性全路径测试。"""
import importlib.machinery
import importlib.util
import json
import os
import pty
import re
import select
import signal
import subprocess
import sys
import time
import unittest
from unittest import mock

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import settings  # noqa: E402

AGYCTL = os.path.join(helpers.SCRIPTS_DIR, "agyctl")


_DUR_PAT = r"(?:\d+ 小时 \d{2} 分 \d{2} 秒|\d+ 分 \d{2} 秒|\d+ 秒|\d+h \d{2}m \d{2}s|\d+m \d{2}s|\d+s)"


def _norm_elapsed(text):
    return re.sub(
        rf"([（(]){_DUR_PAT}(?: ago|前)?([）)])|(· ){_DUR_PAT}",
        lambda m: f"{m.group(1)}<t>{m.group(2)}" if m.group(1) else f"{m.group(3)}<t>",
        text,
    )


def has_chinese(text):
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def strip_user_data(text, user_strings):
    out = text
    for s in sorted(user_strings, key=len, reverse=True):
        if s:
            out = out.replace(s, "")
    return out


def read_pty_until(fd, needle, timeout=120.0):
    buf = b""
    deadline = time.time() + timeout
    while time.time() < deadline:
        r, _, _ = select.select([fd], [], [], 0.1)
        if not r:
            continue
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
        if needle.encode("utf-8") in buf:
            break
    else:
        raise AssertionError(f"没等到「{needle}」：{buf!r}")
    return buf.decode("utf-8", "replace")


def read_pty_to_exit(fd, proc, timeout=120.0):
    """读到命令退出再关终端。看到想要的字就关的话，命令后面几行写不出去，会以 120 退出。"""
    buf = b""
    deadline = time.time() + timeout
    while time.time() < deadline:
        ended = proc.poll() is not None
        r, _, _ = select.select([fd], [], [], 0.1)
        if r:
            try:
                chunk = os.read(fd, 4096)
            except OSError:
                break
            if not chunk:
                break
            buf += chunk
        elif ended:
            break
    rc = proc.wait(timeout=max(1.0, deadline - time.time()))
    os.close(fd)
    return rc, buf.decode("utf-8", "replace")


def load_agyctl():
    """agyctl 没有 .py 后缀，按源码文件加载成模块。"""
    loader = importlib.machinery.SourceFileLoader("agyctl_mod", AGYCTL)
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("agyctl_mod", loader))
    loader.exec_module(mod)
    return mod


class AgyctlFullTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-ctl-home-")
        self.repo = helpers.make_temp_dir("agy-ctl-repo-")
        self.outside = helpers.make_temp_dir("agy-ctl-outside-")
        self.bin_dir = helpers.make_temp_dir("agy-ctl-bin-")
        self.state = helpers.init_repo(self.repo)
        self.agy_rec = os.path.join(self.home, "agy-calls.jsonl")
        self.codex_rec = os.path.join(self.home, "codex-calls.jsonl")
        helpers.make_fake_agy(self.bin_dir, self.agy_rec)
        helpers.make_fake_codex(self.bin_dir, self.codex_rec)
        self.symlink = os.path.join(self.bin_dir, "agyctl-link")
        os.symlink(AGYCTL, self.symlink)
        self.procs = []
        self._seed_runs()

    def tearDown(self):
        for p in self.procs:
            helpers.kill_proc(p)
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.repo)
        helpers.rmtree_safe(self.outside)
        helpers.rmtree_safe(self.bin_dir)

    def _spawn_sleep(self):
        p = helpers.spawn_sleeper()
        self.procs.append(p)
        return p

    def _seed_runs(self):
        now = int(time.time())
        os.makedirs(os.path.join(self.home, "sessions"), exist_ok=True)
        os.makedirs(os.path.join(self.home, "runs"), exist_ok=True)
        os.makedirs(os.path.join(self.home, "locks"), exist_ok=True)
        with open(os.path.join(self.home, "sessions", "sess-aaaa1111"), "w", encoding="utf-8") as f:
            f.write("group=sess-aaaa1111\nhost=host1111aa\nkind=\n")
        with open(os.path.join(self.home, "sessions", "sess-bbbb2222"), "w", encoding="utf-8") as f:
            f.write("group=sess-bbbb2222\nhost=host2222bb\nkind=\n")

        # 1. 在跑
        p_run = self._spawn_sleep()
        helpers.write_rec(self.home, "a1", {
            "kind": "agy", "role": "lead", "group": "sess-aaaa1111", "host": "host1111aa",
            "batch": "run-batch", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 90), "run": str(now - 80), "pid": str(p_run.pid),
            "model": "fake-model-a", "effort": "high", "conv": "conv-a1",
        })
        with open(os.path.join(self.home, "runs", "a1.steps"), "w", encoding="utf-8") as f:
            f.write(json.dumps({"i": "1", "t": now - 60, "d": "$ echo step1"}, ensure_ascii=False) + "\n")
        with open(os.path.join(self.state, "run-batch.log"), "w", encoding="utf-8") as f:
            f.write("start demo line1\nline2\n")

        # 2. 排队
        p_q = self._spawn_sleep()
        helpers.write_rec(self.home, "a2", {
            "kind": "agy", "role": "lead", "group": "sess-aaaa1111", "host": "host1111aa",
            "batch": "queued-batch", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 30), "pid": str(p_q.pid), "model": "fake-model-a", "effort": "high",
        })

        # 3. 在等重活
        p_heavy_holder = self._spawn_sleep()
        p_heavy_wait = self._spawn_sleep()
        hl = os.path.join(self.home, "heavy.lock")
        os.makedirs(hl, exist_ok=True)
        with open(os.path.join(hl, "pid"), "w", encoding="utf-8") as f:
            f.write(str(p_heavy_holder.pid))
        with open(os.path.join(hl, "who"), "w", encoding="utf-8") as f:
            f.write("a99：pytest（测试）")
        helpers.write_rec(self.home, "a3", {
            "kind": "agy", "role": "lead", "group": "sess-bbbb2222", "host": "host2222bb",
            "batch": "heavy-batch", "proj": "other", "root": self.repo, "state": self.state,
            "start": str(now - 50), "run": str(now - 40), "pid": str(p_heavy_wait.pid),
            "wait": f"heavy:{p_heavy_wait.pid}", "model": "fake-model-a", "effort": "xhigh",
        })

        # 4. 完成
        helpers.write_rec(self.home, "a4", {
            "kind": "agy", "role": "lead", "group": "sess-aaaa1111", "host": "host1111aa",
            "batch": "done-batch", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 500), "run": str(now - 490), "end": str(now - 400),
            "rc": "0", "tokens": "1234", "conv": "conv-a4", "model": "fake-model-a", "effort": "xhigh",
        })
        with open(os.path.join(self.state, "done-batch.out.md"), "w", encoding="utf-8") as f:
            f.write("完成汇报第一行\n")

        # 5. 已停掉
        helpers.write_rec(self.home, "a5", {
            "kind": "agy", "role": "lead", "group": "sess-bbbb2222", "host": "host2222bb",
            "batch": "stopped-batch", "proj": "other", "root": self.repo, "state": self.state,
            "start": str(now - 300), "run": str(now - 290), "end": str(now - 250),
            "stopped": str(now - 250), "rc": "137", "tokens": "500", "model": "fake-model-a", "effort": "xhigh",
        })

        # 6. 进程已不在（用一个确定不存在的 pid）
        dead = subprocess.Popen(["true"])
        dead.wait()
        helpers.write_rec(self.home, "a6", {
            "kind": "agy", "role": "lead", "group": "sess-bbbb2222", "host": "host2222bb",
            "batch": "gone-batch", "proj": "other", "root": self.repo, "state": self.state,
            "start": str(now - 180), "run": str(now - 170), "pid": str(dead.pid),
            "model": "fake-model-a", "effort": "xhigh",
        })

        # 7. codex（在跑）
        p_cx = self._spawn_sleep()
        helpers.write_rec(self.home, "c1", {
            "kind": "codex", "role": "codex", "group": "sess-aaaa1111", "host": "host1111aa",
            "batch": "plan-batch", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 40), "run": str(now - 40), "pid": str(p_cx.pid),
            "model": "custom/codex", "effort": "ultra",
        })

        # 8. 带分身的负责人
        p_lead = self._spawn_sleep()
        p_w1 = self._spawn_sleep()
        helpers.write_rec(self.home, "a7", {
            "kind": "agy", "role": "lead", "group": "sess-aaaa1111", "host": "host1111aa",
            "batch": "lead-batch", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 100), "run": str(now - 95), "pid": str(p_lead.pid),
            "model": "fake-model-a", "effort": "xhigh",
        })
        helpers.write_rec(self.home, "a8", {
            "kind": "agy", "role": "worker", "parent": "a7", "name": "sub1",
            "branch": "agy/lead-batch-sub1", "wt": self.outside,
            "group": "sess-aaaa1111", "host": "host1111aa",
            "batch": "lead-batch-sub1", "proj": "demo", "root": self.repo, "state": self.state,
            "start": str(now - 90), "run": str(now - 85), "pid": str(p_w1.pid),
            "model": "fake-model-a", "effort": "xhigh",
        })

    def _run(self, args, cwd=None, extra_env=None, input_text=None, exe=None, timeout=120):
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=extra_env)
        return subprocess.run(
            [exe or AGYCTL, *args],
            cwd=cwd or self.outside, env=env, capture_output=True, text=True, timeout=timeout,
            # tell 没给内容会去读标准输入，不能让它接着外面的
            **({"stdin": subprocess.DEVNULL} if input_text is None else {"input": input_text}),
        )

    def test_symlink_and_help_and_no_args_overview(self):
        # 经软链接从仓库外调用
        r = self._run([], exe=self.symlink, extra_env={"COLUMNS": "120"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Running (", r.stdout)
        self.assertIn("host1111", r.stdout)
        self.assertIn("host2222", r.stdout)
        self.assertIn("a1", r.stdout)
        self.assertIn("a2", r.stdout)
        self.assertIn("waiting for heavy queue", r.stdout)
        self.assertIn("a4", r.stdout)
        self.assertIn("stopped", r.stdout)
        self.assertIn("process gone", r.stdout)
        self.assertIn("codex plan-batch", r.stdout)
        self.assertIn("fork sub1", r.stdout)
        self.assertIn("Heavy queue:", r.stdout)
        self.assertIn("memory pressure", r.stdout)
        self.assertNotIn("this group", r.stdout)
        self.assertNotIn("this session", r.stdout)

        # help / -h / --help
        for flag in ("help", "-h", "--help"):
            rh = self._run([flag], exe=self.symlink)
            self.assertEqual(rh.returncode, 0)
            self.assertIn("agyctl —", rh.stdout)
            self.assertFalse(has_chinese(rh.stdout), rh.stdout)

        # 未知子命令
        bad = self._run(["bogus"])
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("Unknown command", bad.stderr)
        self.assertFalse(has_chinese(bad.stderr), bad.stderr)

    def test_no_args_in_pty_opens_tui_and_quits(self):
        import fcntl, struct, termios
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"TERM": "xterm-256color"})
        proc = subprocess.Popen(
            [AGYCTL], cwd=self.outside, env=env,
            stdin=slave, stdout=slave, stderr=slave, close_fds=True,
        )
        os.close(slave)
        try:
            out = read_pty_until(master, "Tasks")
            os.write(master, b"q")
            deadline = time.time() + 120
            while proc.poll() is None and time.time() < deadline:
                r, _, _ = select.select([master], [], [], 0.1)
                if r:
                    try:
                        chunk = os.read(master, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    out += chunk.decode("utf-8", "replace")
            rc = proc.wait(timeout=120)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=120)
            os.close(master)
        self.assertEqual(rc, 0, out)
        self.assertIn("Tasks", out)

    def test_status_and_list_paths(self):
        # status 不带参数
        r0 = self._run(["status"], extra_env={"COLUMNS": "120"})
        self.assertEqual(r0.returncode, 0)
        self.assertIn("Concurrency: agy 4 leaders + 1 fork (fork cap ", r0.stdout)
        self.assertIn("codex 1", r0.stdout)
        self.assertIn("Running (", r0.stdout)

        # status <编号> 与 status.sh <编号> 一致
        ra = self._run(["status", "a1"])
        self.assertEqual(ra.returncode, 0)
        rs = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "status.sh"), "a1"],
            cwd=self.outside, env=helpers.clean_env(self.home, path_prefix=[self.bin_dir]),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rs.returncode, 0)
        self.assertEqual(_norm_elapsed(ra.stdout), _norm_elapsed(rs.stdout))

        # status <组编号>
        rg = self._run(["status", "host1111"])
        self.assertEqual(rg.returncode, 0)
        self.assertIn("group host1111", rg.stdout)
        self.assertIn("a1", rg.stdout)

        # list
        rl = self._run(["list"])
        self.assertEqual(rl.returncode, 0)
        self.assertIn("host1111", rl.stdout)
        self.assertIn("host2222", rl.stdout)

        # status / list 出错路径
        for args in (["status", "a999"], ["status", "ab"], ["status", "host"], ["status", "no-such-group"], ["status", "a1", "extra"], ["list", "extra"]):
            err = self._run(args)
            self.assertNotEqual(err.returncode, 0, f"expected fail for {args}")
            self.assertTrue(err.stderr.strip(), args)
            self.assertFalse(has_chinese(err.stderr), err.stderr)

    def test_tell_paths_and_terminal_source(self):
        # 即使带 CLAUDE_CODE_SESSION_ID，agyctl tell 来源仍标 terminal
        r = self._run(["tell", "a1", "请先改测试"], extra_env={"CLAUDE_CODE_SESSION_ID": "sess-99998888"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("Sent to a1: saved, not read yet", r.stdout)
        self.assertIn("The command it is running now will not stop", r.stdout, "不能让人以为已经生效")
        inbox = os.path.join(self.state, "run-batch.inbox.md")
        with open(inbox, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("from terminal", content)
        self.assertIn("请先改测试", content)

        # 状态里写几段没读、等了多久；看过没改名的不算没读，之后又来的才算
        with open(inbox, "w", encoding="utf-8") as f:
            f.write("".join(f"\n## {time.strftime('%m-%d %H:%M', time.localtime(time.time() - m * 60))} from terminal\n\n请先改测试\n" for m in (50, 30, 20)))
        self.assertRegex(self._run(["status", "a1"]).stdout, r"Unread notes: 3, waiting 5\dm: ")
        steps = os.path.join(self.home, "runs", "a1.steps")
        with open(steps, "a", encoding="utf-8") as f:
            f.write(json.dumps({"i": "900", "t": int(time.time()) - 40 * 60, "d": f"read_file {inbox}"}) + "\n")
        self.assertRegex(self._run(["status", "a1"]).stdout, r"Unread notes: 2, waiting 3\dm: ")
        with open(steps, "a", encoding="utf-8") as f:
            f.write(json.dumps({"i": "901", "t": int(time.time()) + 1, "d": "$ read-inbox"}) + "\n")
        self.assertNotIn("Unread", self._run(["status", "a1"]).stdout)
        # 看过改了名的先收进 .seen，不会被下一次改名盖掉
        os.rename(inbox, inbox + ".read")
        now = int(time.time())
        with open(steps, "a", encoding="utf-8") as f:
            f.write(json.dumps({"i": "901", "t": now - 60}) + "\n" + json.dumps({"i": "902", "t": now, "d": "$ read-inbox"}) + "\n")
        self._run(["tell", "a1", "第二段"])
        os.utime(inbox, (now + 1, now + 1))
        self.assertIn("Unread notes: 1", self._run(["status", "a1"]).stdout, "刚看完，同一分钟里又来的也算没读")
        os.replace(inbox, inbox + ".read")
        self._run(["tell", "a1", "第三段"])
        with open(inbox + ".seen", encoding="utf-8") as f:
            self.assertRegex(f.read(), r"(?s)请先改测试.*第二段")
        self.assertFalse(os.path.exists(inbox + ".read"))

        # 标准输入传内容，以及排队中的 agy
        rq = self._run(["tell", "a2"], input_text="排队留言\n")
        self.assertEqual(rq.returncode, 0, rq.stderr)
        self.assertIn("(queued)", rq.stdout)

        # 原 tell.sh 在带会话环境变量时仍标 session
        rt = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "tell.sh"), "a1", "会话留言"],
            cwd=self.outside,
            env=helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"CLAUDE_CODE_SESSION_ID": "sess-99998888"}),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rt.returncode, 0, rt.stdout + rt.stderr)
        with open(inbox, encoding="utf-8") as f:
            self.assertIn("from session sess-999", f.read())

        # 出错路径
        for args in (["tell"], ["tell", "a1"], ["tell", "a999", "hi"], ["tell", "a4", "hi"], ["tell", "a6", "hi"], ["tell", "c1", "hi"]):
            err = self._run(args)
            self.assertNotEqual(err.returncode, 0, f"expected fail for {args}")
            self.assertTrue(err.stderr.strip(), args)
            self.assertFalse(has_chinese(err.stderr), err.stderr)

    def test_stop_paths_and_interactive_confirm(self):
        # 非交互没带 -y 被拒（显式传空 stdin 保证非 tty）
        r_no_y = self._run(["stop", "a7"], input_text="")
        self.assertNotEqual(r_no_y.returncode, 0)
        self.assertIn("-y", r_no_y.stderr)

        # 交互输入 n 取消
        master, slave = pty.openpty()
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir])
        proc = subprocess.Popen(
            [AGYCTL, "stop", "a7"], cwd=self.outside, env=env,
            stdin=slave, stdout=slave, stderr=slave, close_fds=True,
        )
        os.close(slave)
        prompt = read_pty_until(master, "Stop this task?")
        os.write(master, b"n\n")
        rc, rest = read_pty_to_exit(master, proc)
        self.assertEqual(rc, 0, rest)
        self.assertIn("lead-batch", prompt)
        self.assertIn("With forks: a8 (sub1)", prompt)
        self.assertIn("Canceled.", rest)

        # 交互输入 y 停掉（连同分身 a8）
        master, slave = pty.openpty()
        proc2 = subprocess.Popen(
            [AGYCTL, "stop", "a7"], cwd=self.outside, env=env,
            stdin=slave, stdout=slave, stderr=slave, close_fds=True,
        )
        os.close(slave)
        read_pty_until(master, "Stop this task?")
        os.write(master, b"y\n")
        rc2, out2 = read_pty_to_exit(master, proc2)
        self.assertEqual(rc2, 0, out2)
        self.assertIn("Stopped a7 and forks a8 (sub1).", out2)

        # 带 -y 停掉 a1
        ry = self._run(["stop", "a1", "-y"], timeout=120)
        self.assertEqual(ry.returncode, 0, ry.stderr)
        self.assertIn("Stopped a1", ry.stdout)

        # agyctl stop 对已结束的返回非 0；原 agy-stop.sh 仍返回 0
        rd = self._run(["stop", "a4", "-y"])
        self.assertNotEqual(rd.returncode, 0)
        self.assertFalse(has_chinese(rd.stderr), rd.stderr)
        rs = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-stop.sh"), "a4"],
            cwd=self.outside, env=env, capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rs.returncode, 0)
        self.assertIn("already stopped", rs.stdout)

        # 其它出错路径
        for args in (["stop"], ["stop", "a999", "-y"], ["stop", "bad", "-y"], ["stop", "a2", "--bad"]):
            err = self._run(args)
            self.assertNotEqual(err.returncode, 0, f"expected fail for {args}")
            self.assertTrue(err.stderr.strip(), args)
            self.assertFalse(has_chinese(err.stderr), err.stderr)

    def test_wait_paths(self):
        # 对已结束的 wait 返回其退出码
        r_done = self._run(["wait", "a4"])
        self.assertEqual(r_done.returncode, 0)
        self.assertIn("already finished", r_done.stdout)

        # 原 agy-wait.sh 行为一致
        rw = subprocess.run(
            ["zsh", os.path.join(helpers.SCRIPTS_DIR, "agy-wait.sh"), "a4"],
            cwd=self.outside, env=helpers.clean_env(self.home, path_prefix=[self.bin_dir]),
            capture_output=True, text=True, timeout=120,
        )
        self.assertEqual(rw.returncode, 0)
        self.assertEqual(r_done.stdout, rw.stdout)

        # 对在跑的等待直到结束
        p_short = subprocess.Popen(["sleep", "0.8"], start_new_session=True)
        self.procs.append(p_short)
        now = int(time.time())
        rec = helpers.write_rec(self.home, "a20", {
            "kind": "agy", "role": "lead", "batch": "short-batch", "pid": str(p_short.pid),
            "start": str(now), "run": str(now), "state": self.state, "root": self.repo,
        })
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"AGY_POLL": "0.1"})
        waiter = subprocess.Popen(
            [AGYCTL, "wait", "a20"], cwd=self.outside, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        time.sleep(0.3)
        with open(rec, "a", encoding="utf-8") as f:
            f.write(f"end={int(time.time())}\nrc=0\n")
        helpers.kill_proc(p_short)
        out, err = waiter.communicate(timeout=120)
        self.assertEqual(waiter.returncode, 0, out + err)

        # 出错路径
        for args in (["wait"], ["wait", "a999"], ["wait", "bad"]):
            e = self._run(args)
            self.assertNotEqual(e.returncode, 0)
            self.assertTrue(e.stderr.strip(), args)
            self.assertFalse(has_chinese(e.stderr), e.stderr)

    def test_ctrl_c_exits_quietly_whenever_it_lands(self):
        mod = load_agyctl()
        for fn, args, rc in (("_cmd_log", ["log", "a1"], 0), ("_cmd_status", ["status"], 130), ("_cmd_stop", ["stop", "a1"], 130)):
            with self.subTest(fn=fn), mock.patch.object(mod, fn, side_effect=KeyboardInterrupt):
                self.assertEqual(mod.main(args), rc)

    def test_log_static_follow_and_sigint(self):
        # 静态查看
        r = self._run(["log", "a1"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("echo step1", r.stdout)
        self.assertIn("start demo line1", r.stdout)
        self.assertIn("line2", r.stdout)

        # -f 跟着刷新到结束（等读到第一行输出再追加，最多等 2 分钟避免卡死）
        def _read_first_line(proc, timeout=120.0):
            fd = proc.stdout.fileno()
            buf = b""
            deadline = time.time() + timeout
            while time.time() < deadline:
                rem = max(0.0, deadline - time.time())
                r, _, _ = select.select([fd], [], [], rem)
                if not r:
                    break
                chunk = os.read(fd, 4096)
                if not chunk:
                    break
                buf += chunk
                if b"\n" in buf:
                    return buf.decode("utf-8", "replace"), False
            return buf.decode("utf-8", "replace"), True

        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"AGY_POLL": "0.1", "PYTHONUNBUFFERED": "1"})
        proc = subprocess.Popen(
            [AGYCTL, "log", "a1", "-f"], cwd=self.outside, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            first_line, timed_out = _read_first_line(proc)
            if timed_out or not first_line:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=120)
                err_txt = proc.stderr.read().decode("utf-8", "replace")
                self.fail(f"log -f initial line failed (timed_out={timed_out}); rc={proc.poll()} stderr={err_txt!r}")
            now = int(time.time())
            with open(os.path.join(self.home, "runs", "a1.steps"), "a", encoding="utf-8") as f:
                f.write(json.dumps({"i": "2", "t": now, "d": "$ echo step2"}, ensure_ascii=False) + "\n")
            with open(os.path.join(self.state, "run-batch.log"), "a", encoding="utf-8") as f:
                f.write("line3-live\n")
            time.sleep(0.3)
            with open(os.path.join(self.home, "runs", "a1.rec"), "a", encoding="utf-8") as f:
                f.write(f"end={now}\nrc=0\n")
            rest_b, err_b = proc.communicate(timeout=120)
            out = first_line + rest_b.decode("utf-8", "replace")
            err = err_b.decode("utf-8", "replace")
            self.assertEqual(proc.returncode, 0, err)
            self.assertIn("echo step2", out)
            self.assertIn("line3-live", out)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=120)
            proc.stdout.close()
            proc.stderr.close()

        # -f 收到 SIGINT（Ctrl-C）不报错、退出码 0（读到第一行输出再发，最多等 2 分钟）
        proc2 = subprocess.Popen(
            [AGYCTL, "log", "a3", "-f"], cwd=self.outside, env=env,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        try:
            first2, timed_out2 = _read_first_line(proc2)
            if timed_out2 or not first2:
                if proc2.poll() is None:
                    proc2.kill()
                    proc2.wait(timeout=120)
                err2_txt = proc2.stderr.read().decode("utf-8", "replace")
                self.fail(f"log -f (a3) initial line failed (timed_out={timed_out2}); rc={proc2.poll()} stderr={err2_txt!r}")
            proc2.send_signal(signal.SIGINT)
            _, err2_b = proc2.communicate(timeout=120)
            err2 = err2_b.decode("utf-8", "replace")
            self.assertEqual(proc2.returncode, 0, err2)
            self.assertNotIn("Traceback", err2)
        finally:
            if proc2.poll() is None:
                proc2.kill()
                proc2.wait(timeout=120)
            proc2.stdout.close()
            proc2.stderr.close()

        # 出错路径
        for args in (["log"], ["log", "a999"], ["log", "bad"], ["log", "a1", "--nope"]):
            e = self._run(args)
            self.assertNotEqual(e.returncode, 0)
            self.assertTrue(e.stderr.strip(), args)
            self.assertFalse(has_chinese(e.stderr), e.stderr)

    def test_log_pipe_no_ansi_and_filters_start_meta(self):
        # 写入真实 agy-run.sh 形态的 start 元信息行与真实报错行
        log_p = os.path.join(self.state, "run-batch.log")
        with open(log_p, "w", encoding="utf-8") as f:
            f.write("start 2026-12-22 12:00:00 code=a1 model=m timeout=0s resume=无\nFATAL: boom happened\n")
        r = self._run(["log", "a1"], extra_env={"AGY_LANG": "zh"})
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertNotIn("\x1b", r.stdout)
        self.assertNotIn("timeout=0s", r.stdout)
        self.assertIn("其他输出", r.stdout)
        self.assertIn("FATAL: boom happened", r.stdout)
        # 仅含 start 元信息行、root agent idle、end exit=0 时，不出现「其他输出」
        with open(log_p, "w", encoding="utf-8") as f:
            f.write(
                "start 2026-12-22 12:00:00 code=a1 model=m timeout=0s resume=无\n"
                "root agent idle; waiting for 1 background task(s) to finish\n"
                "end 2026-12-22 14:07:47 exit=0\n"
            )
        r2 = self._run(["log", "a1"])
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertNotIn("Other output", r2.stdout)
        self.assertNotIn("其他输出", r2.stdout)
        # NO_COLOR 也不带控制字符
        r3 = self._run(["log", "a1"], extra_env={"NO_COLOR": "1", "TERM": "xterm-256color"})
        self.assertNotIn("\x1b", r3.stdout)

    def test_config_set_unset_paths(self):
        # 不在仓库里运行 config：不再报错，只看全机设置
        self._run(["set", "workers", "2"])
        ro = self._run(["config"], cwd=self.outside, extra_env={"AGY_EFFORT": "high"})
        self.assertEqual(ro.returncode, 0, ro.stderr)
        lines = ro.stdout.splitlines()
        self.assertEqual(lines[0], "Not in a git repo; showing global settings only.")
        self.assertIn("*", ro.stdout)
        self._run(["unset", "workers"])

        # 在仓库里运行 config（显示四级来源）
        with open(os.path.join(self.state, "config.zsh"), "w", encoding="utf-8") as f:
            f.write("AGY_MODEL=proj-m\n")
        rs_init = self._run(["set", "workers", "2"])
        self.assertEqual(rs_init.returncode, 0, rs_init.stderr)
        self.assertIn("next run", rs_init.stdout)
        self.assertIn("unset", rs_init.stdout)
        self.assertIn("2", rs_init.stdout)

        rc = self._run(["config"], cwd=self.repo, extra_env={"AGY_EFFORT": "high"})
        self.assertEqual(rc.returncode, 0, rc.stderr)
        self.assertIn("(project)", rc.stdout)
        self.assertIn("(env)", rc.stdout)
        self.assertIn("*", rc.stdout)
        self.assertIn("mode", rc.stdout)
        self.assertIn("heavy", rc.stdout)

        # mode 只收英文值；中文参数报英文错误并列出 gentle|balanced|extreme
        with open(os.path.join(self.state, "config.zsh"), "w", encoding="utf-8") as f:
            f.write("AGY_MODEL=proj-m\nAGY_MODE=extreme\nAGY_HEAVY_MAX=16\n")
        rmode_bad = self._run(["set", "mode", "均衡"])
        self.assertNotEqual(rmode_bad.returncode, 0)
        self.assertIn("gentle|balanced|extreme", rmode_bad.stderr)
        self.assertFalse(has_chinese(rmode_bad.stderr.replace("均衡", "")))
        rmode = self._run(["set", "mode", "gentle"])
        self.assertEqual(rmode.returncode, 0, rmode.stderr)
        self.assertIn("gentle", rmode.stdout)
        self.assertIn("within seconds", rmode.stdout)
        rmode_ext = self._run(["set", "mode", "extreme"])
        self.assertEqual(rmode_ext.returncode, 0, rmode_ext.stderr)
        self.assertIn("extreme", rmode_ext.stdout)
        self._run(["set", "mode", "gentle"])
        rheavy = self._run(["set", "heavy", "3"])
        self.assertEqual(rheavy.returncode, 0, rheavy.stderr)
        self.assertIn("within seconds", rheavy.stdout)
        rhelp = self._run(["help"])
        for token in (
            "boss / AGY_BOSS", "planner / AGY_PLANNER", "reviewer / AGY_REVIEWER",
            "worker / AGY_WORKER", "mode / AGY_MODE", "heavy / AGY_HEAVY_MAX",
            "fix-rounds / AGY_FIX_ROUNDS", "boss-context / AGY_BOSS_CONTEXT",
        ):
            self.assertIn(token, rhelp.stdout)
        rc2 = self._run(["config"], cwd=self.repo)
        self.assertEqual(rc2.returncode, 0, rc2.stderr)
        mode_line = [ln for ln in rc2.stdout.splitlines() if ln.startswith("mode ")][0]
        heavy_line = [ln for ln in rc2.stdout.splitlines() if ln.startswith("heavy ")][0]
        self.assertIn("gentle*", mode_line)
        self.assertIn("3*", heavy_line)
        self._run(["unset", "mode"])
        self._run(["unset", "heavy"])

        # 友好名 & 变量名 set
        r_m = self._run(["set", "agy-model", "fake-model-a"])
        self.assertEqual(r_m.returncode, 0, r_m.stderr)
        r_e = self._run(["set", "AGY_EFFORT", "high"])
        self.assertEqual(r_e.returncode, 0, r_e.stderr)
        r_ce = self._run(["set", "codex-effort", "ultra"])
        self.assertEqual(r_ce.returncode, 0, r_ce.stderr)

        # 探测失败接受并提示 Could not verify
        r_fb = self._run(["set", "agy-model", "any-offline-model"], extra_env={"FAKE_AGY_MODELS_FAIL": "1"})
        self.assertEqual(r_fb.returncode, 0, r_fb.stderr)
        self.assertIn("Could not verify", r_fb.stdout)

        # unset 成功 & 幂等
        ru = self._run(["unset", "workers"])
        self.assertEqual(ru.returncode, 0, ru.stderr)
        self.assertIn("2 -> default (auto)", ru.stdout)
        ru2 = self._run(["unset", "workers"])
        self.assertEqual(ru2.returncode, 0, ru2.stderr)
        self.assertIn("not set globally", ru2.stdout)

        # 出错路径：非法值列出可选值、未知项、缺参数
        bad_m = self._run(["set", "agy-model", "no-such-model"])
        self.assertNotEqual(bad_m.returncode, 0)
        self.assertIn("Options: ", bad_m.stderr)

        bad_w = self._run(["set", "workers", "33"])
        self.assertNotEqual(bad_w.returncode, 0)
        self.assertIn("1-32", bad_w.stderr)

        for args in (["set"], ["set", "workers"], ["set", "unknown", "1"], ["unset"], ["unset", "unknown"], ["config", "extra"]):
            e = self._run(args, cwd=self.repo)
            self.assertNotEqual(e.returncode, 0, f"expected fail for {args}")
            self.assertTrue(e.stderr.strip(), args)
            self.assertFalse(has_chinese(e.stderr), e.stderr)

    def test_footer_and_waiting_for_with_new_tickets(self):
        sys.path.insert(0, helpers.SCRIPTS_DIR)
        import activity  # noqa: E402
        import gate  # noqa: E402
        import status  # noqa: E402

        clean_home = helpers.make_temp_dir("agy-footer-home-")
        self.addCleanup(helpers.rmtree_safe, clean_home)
        hdir = gate.heavy_dir(clean_home)
        os.makedirs(hdir, exist_ok=True)
        p1, p2, p3 = self._spawn_sleep(), self._spawn_sleep(), self._spawn_sleep()
        for idx, p in enumerate((p1, p2), start=1):
            with open(os.path.join(hdir, f"r.0000000000000000000{idx}.{p.pid}"), "w", encoding="utf-8") as f:
                json.dump({"who": f"a{idx}", "cmd": "job", "solo": False, "why": ""}, f)
        w_path = os.path.join(hdir, f"w.00000000000000000003.{p3.pid}")
        with open(w_path, "w", encoding="utf-8") as f:
            json.dump({"who": "a3", "cmd": "job", "solo": False, "why": "low memory headroom"}, f)

        fake = os.path.join(clean_home, "fake.json")
        with open(fake, "w", encoding="utf-8") as f:
            json.dump({"level": 1, "r": 0.7, "load": 0.3, "out_mb": 0.0}, f)

        env_patch = {"AGY_GATE_FAKE": fake, "AGY_MODE": "balanced", "AGY_HEAVY_MAX": "3"}
        with mock.patch.dict(os.environ, env_patch):
            info = status.footer_info(home=clean_home)
            legacy_info = status.footer_info(home=self.home)
        self.assertEqual(legacy_info["running"], 1)  # setUp 里自带的活 heavy.lock 算 1 个在跑
        self.assertEqual(info["running"], 2)
        self.assertEqual(info["queued"], 1)
        self.assertEqual(info["mode"], "balanced")
        self.assertEqual(info["cap"], 3)
        self.assertEqual(info["heavy"], "2 running · 1 queued")
        self.assertEqual(info["pressure"], "1")
        self.assertIn("old_lock", info)
        text = status.format_footer(info)
        self.assertEqual(text, "Heavy queue: 2 running · 1 queued · balanced (cap 3) · memory pressure 1 (1 normal, 2 warning, 4 critical)")

        q_info = dict(info, quota={"phase": "wait", "until": time.time() + 300, "what": "RESOURCE_EXHAUSTED/8"})
        self.assertIn("Quota backoff:", status.format_footer(q_info))

        # 加入小活运行票后，agyctl list 最后一行（中英文）显示小活数量
        p_light = self._spawn_sleep()
        with open(os.path.join(hdir, f"r.00000000000000000004.{p_light.pid}"), "w", encoding="utf-8") as f:
            json.dump({"who": "a4", "cmd": "mini", "solo": False, "light": True, "why": ""}, f)
        with mock.patch.dict(os.environ, env_patch):
            info_l = status.footer_info(home=clean_home)
        self.assertEqual(info_l["running"], 2)
        self.assertEqual(info_l["light_running"], 1)
        self.assertIn("小活 1 个在跑", status.format_footer(info_l, lang="zh"))
        self.assertIn("1 light running", status.format_footer(info_l, lang="en"))

        # 被判可能卡住的重活，在 agyctl status / list 中显示「可能卡住：… N 分钟没动静」
        p_stuck = self._spawn_sleep()
        now_t = time.time()
        with open(os.path.join(hdir, f"r.00000000000000000005.{p_stuck.pid}"), "w", encoding="utf-8") as f:
            json.dump({"who": "a79", "cmd": "python3 test_x.py", "solo": False, "light": False, "why": ""}, f)
        with open(os.path.join(hdir, ".cpu"), "w", encoding="utf-8") as f:
            json.dump({f"r.00000000000000000005.{p_stuck.pid}": {"stuck": True, "stuck_since": now_t - 240}}, f)
        rec_stuck = {"code": "a79", "kind": "agy", "st": "running", "pid": str(p_stuck.pid), "run": str(int(now_t - 300)), "start": str(int(now_t - 300))}
        with mock.patch.object(activity, "RUNS", os.path.join(clean_home, "runs")):
            self.assertEqual(status.doing(rec_stuck, now=now_t, lang="zh"), "可能卡住：python3 test_x.py 4 分钟没动静")
            self.assertEqual(status.doing(rec_stuck, now=now_t, lang="en"), "may be stalled: python3 test_x.py idle 4m")
            self.assertEqual(status.quiet_note(rec_stuck, runs=[rec_stuck], now=now_t, lang="zh"), "")
        # 认不出命令（sleep 45）时中文显示「重活」
        with open(os.path.join(hdir, f"r.00000000000000000005.{p_stuck.pid}"), "w", encoding="utf-8") as f:
            json.dump({"who": "a79", "cmd": "sleep 45", "solo": False, "light": False, "why": ""}, f)
        with mock.patch.object(activity, "RUNS", os.path.join(clean_home, "runs")):
            self.assertEqual(status.doing(rec_stuck, now=now_t, lang="zh"), "可能卡住：重活 4 分钟没动静")
            self.assertEqual(status.doing(rec_stuck, now=now_t, lang="en"), "may be stalled: heavy job idle 4m")
        # 页脚显示处理器空闲比例（不再用 load）
        fake_idle = os.path.join(clean_home, "fake_idle.json")
        with open(fake_idle, "w", encoding="utf-8") as f:
            json.dump({"level": 1, "r": 0.7, "load": 2.5, "cpu_idle": 0.65, "out_mb": 0.0}, f)
        with mock.patch.dict(os.environ, {"AGY_GATE_FAKE": fake_idle, "AGY_MODE": "balanced", "AGY_HEAVY_MAX": "3"}):
            info_idle = status.footer_info(home=clean_home)
        self.assertNotIn("load", info_idle)
        self.assertAlmostEqual(info_idle["cpu_idle"], 0.65, places=4)
        self.assertIn("处理器空闲 65%", status.format_footer(info_idle, lang="zh"))
        self.assertIn("CPU idle 65%", status.format_footer(info_idle, lang="en"))

        # agyctl config 在 auto 时写出实际生效值（中英文）
        rc_en = self._run(["config"], cwd=self.repo, extra_env={"AGY_LANG": "en", "AGY_MODE": "extreme"})
        self.assertEqual(rc_en.returncode, 0, rc_en.stderr)
        self.assertIn("auto (60s)", rc_en.stdout)
        self.assertIn("auto (40%)", rc_en.stdout)
        self.assertIn("auto (10%)", rc_en.stdout)
        rc_zh = self._run(["config"], cwd=self.repo, extra_env={"AGY_LANG": "zh", "AGY_MODE": "extreme"})
        self.assertEqual(rc_zh.returncode, 0, rc_zh.stderr)
        self.assertIn("自动（60 秒）", rc_zh.stdout)
        self.assertIn("自动（40%）", rc_zh.stdout)
        self.assertIn("自动（10%）", rc_zh.stdout)

        # waiting_for 优先读新票 w. 原因；改成 r. 后不再报 waiting for heavy queue
        rec = {"code": "a3", "kind": "agy", "pid": str(p3.pid), "run": "100", "wait": f"mem:{p3.pid}"}
        with mock.patch.object(activity, "RUNS", os.path.join(clean_home, "runs")):
            self.assertEqual(activity.waiting_for(rec), "waiting for heavy queue: low memory headroom")
            os.replace(w_path, os.path.join(hdir, f"r.00000000000000000003.{p3.pid}"))
            self.assertEqual(activity.waiting_for(rec), "waiting for memory")

    def test_all_subcommands_output_english_only(self):
        # 植入包含中文用户数据的运行记录，验证除了用户数据以外所有命令输出均无汉字
        user_data = ["中文批次甲", "中文项目乙", "中文分身", "中文插话内容", "中文汇报首行", "a99：pytest（测试）", "均衡"]
        now = int(time.time())
        p_zh = self._spawn_sleep()
        p_zw = self._spawn_sleep()
        helpers.write_rec(self.home, "a10", {
            "kind": "agy", "role": "lead", "group": "sess-aaaa1111", "host": "host1111aa",
            "batch": "中文批次甲", "proj": "中文项目乙", "root": self.repo, "state": self.state,
            "start": str(now - 60), "run": str(now - 50), "pid": str(p_zh.pid),
            "model": "fake-model-a", "effort": "xhigh",
        })
        helpers.write_rec(self.home, "a11", {
            "kind": "agy", "role": "worker", "parent": "a10", "name": "中文分身",
            "branch": "agy/zh-sub", "wt": self.outside,
            "group": "sess-aaaa1111", "host": "host1111aa",
            "batch": "中文批次甲", "proj": "中文项目乙", "root": self.repo, "state": self.state,
            "start": str(now - 55), "run": str(now - 45), "pid": str(p_zw.pid),
            "model": "fake-model-a", "effort": "xhigh",
        })
        with open(os.path.join(self.state, "中文批次甲.log"), "w", encoding="utf-8") as f:
            f.write("log line 1\n")
        with open(os.path.join(self.state, "done-batch.out.md"), "w", encoding="utf-8") as f:
            f.write("中文汇报首行\n")

        commands = [
            (["help"], self.outside, None),
            (["-h"], self.outside, None),
            (["--help"], self.outside, None),
            ([], self.outside, None),
            (["status"], self.outside, None),
            (["status", "a10"], self.outside, None),
            (["status", "a11"], self.outside, None),
            (["status", "a4"], self.outside, None),
            (["status", "host1111"], self.outside, None),
            (["status", "a999"], self.outside, None),
            (["list"], self.outside, None),
            (["tell", "a10", "中文插话内容"], self.outside, None),
            (["tell", "c1", "hi"], self.outside, None),
            (["log", "a10"], self.outside, None),
            (["log", "a4"], self.outside, None),
            (["wait", "a4"], self.outside, None),
            (["wait", "bad"], self.outside, None),
            (["config"], self.outside, None),
            (["config"], self.repo, None),
            (["set", "mode", "均衡"], self.repo, None),
            (["set", "mode", "extreme"], self.repo, None),
            (["set", "heavy", "3"], self.repo, None),
            (["set", "workers", "9"], self.repo, None),
            (["unset", "mode"], self.repo, None),
            (["unset", "mode"], self.repo, None),
            (["stop", "a10"], self.outside, ""),
            (["stop", "a10", "-y"], self.outside, None),
            (["stop", "a4", "-y"], self.outside, None),
            (["tui"], self.outside, ""),
            (["bogus"], self.outside, None),
        ]
        for args, cwd, stdin_data in commands:
            with self.subTest(args=args, cwd=cwd):
                r = self._run(args, cwd=cwd, input_text=stdin_data, timeout=120)
                cleaned = strip_user_data(r.stdout + "\n" + r.stderr, user_data + ["完成汇报第一行"])
                self.assertFalse(has_chinese(cleaned), f"CJK found in {args!r}:\n{cleaned}")

        # 确认底层 Python 入口同样不接受中文别名
        for mod, bad_args in (
            ("status.py", ["状态"]),
            ("status.py", ["列表"]),
            ("tell.py", ["插话", "a1", "hi"]),
            ("stop.py", ["停"]),
            ("watch.py", ["等"]),
        ):
            r = subprocess.run(
                ["python3", "-I", os.path.join(helpers.SCRIPTS_DIR, mod), *bad_args],
                cwd=self.outside, env=helpers.clean_env(self.home, path_prefix=[self.bin_dir]),
                capture_output=True, text=True, timeout=120,
            )
            cleaned = strip_user_data(r.stdout + "\n" + r.stderr, bad_args)
            self.assertFalse(has_chinese(cleaned), f"CJK found in {mod} {bad_args!r}:\n{cleaned}")

    def test_widths_and_alignment_zh_and_en(self):
        sys.path.insert(0, helpers.SCRIPTS_DIR)
        import i18n  # noqa: E402
        from tests.test_i18n import unexpected_english_words  # noqa: E402

        # 额外植入：同一组 5 个项目、超长批次名、带派活来源 via 的运行记录
        now = int(time.time())
        p_extra = self._spawn_sleep()
        helpers.write_rec(self.home, "a12", {
            "kind": "agy", "role": "lead", "client": "claude",
            "group": "sess-aaaa1111", "by": "sess-side9999", "via": "side", "host": "side9999xxxx",
            "batch": "very-long-batch-name-for-truncation-check", "proj": "proj-three",
            "root": self.repo, "state": self.state,
            "start": str(now - 70), "run": str(now - 60), "pid": str(p_extra.pid),
            "model": "fake-model-a", "effort": "xhigh",
        })
        for idx, pname in enumerate(("proj-four", "proj-five", "proj-six"), start=13):
            helpers.write_rec(self.home, f"a{idx}", {
                "kind": "agy", "role": "lead", "group": "sess-aaaa1111", "host": "host1111aa",
                "batch": f"done-extra-{idx}", "proj": pname, "root": self.repo, "state": self.state,
                "start": str(now - 800), "run": str(now - 780), "end": str(now - 700),
                "rc": "0", "tokens": "342210", "model": "fake-model-a", "effort": "xhigh",
            })
        with open(os.path.join(self.home, "sessions", "sess-side9999"), "w", encoding="utf-8") as f:
            f.write("group=sess-aaaa1111\nhost=side9999xxxx\nkind=side\nclient=claude\n")
        with open(os.path.join(self.state, "config.zsh"), "w", encoding="utf-8") as f:
            f.write("AGY_MODEL=proj-model-override\n")
        self._run(["set", "workers", "2"])

        def col_offset(line, token):
            pos = line.index(token)
            return i18n.display_width(line[:pos])

        user_tokens = [
            "run-batch", "queued-batch", "heavy-batch", "done-batch", "stopped-batch",
            "gone-batch", "plan-batch", "lead-batch", "sub1",
            "very-long-batch-name-for-truncation-check", "done-extra-13", "done-extra-14", "done-extra-15",
            "demo", "other", "proj-three", "proj-four", "proj-five", "proj-six",
            "host1111", "host2222", "side9999", "sess-aaa", "sess-bbb",
            "proj-model-override", "fake-model-a", "clirelay/gpt-6.3-astra", "claude-fable-5-2",
            "gemini-helium-xhigh", "custom/codex",
            self.state, self.repo, self.home,
        ]
        # 也纳入可能被截断的 user token 前缀及命令步骤数据
        user_tokens.extend(["very-long-batch", "proj-model", "a99：pytest（测试）", "pytest", "echo step1", "echo", "step1"])

        for lang in ("zh", "en"):
            for cols in (80, 120):
                with self.subTest(lang=lang, cols=cols):
                    env = {"AGY_LANG": lang, "COLUMNS": str(cols), "AGY_EFFORT": "high"}
                    # 1. config（仓库内 & 仓库外）
                    for cwd, in_repo in ((self.repo, True), (self.outside, False)):
                        rc = self._run(["config"], cwd=cwd, extra_env=env)
                        self.assertEqual(rc.returncode, 0, rc.stderr)
                        lines = rc.stdout.splitlines()
                        for ln in lines:
                            self.assertLessEqual(i18n.display_width(ln), cols, f"overflow ({cols}): {ln!r}")
                        self.assertNotIn("(AGY_", rc.stdout)
                        hdr_idx = 0 if in_repo else 1
                        hdr = lines[hdr_idx]
                        h_key = "项" if lang == "zh" else "Setting"
                        h_val = "值" if lang == "zh" else "Value"
                        h_desc = "说明" if lang == "zh" else "Description"
                        off_key = col_offset(hdr, h_key)
                        off_val = col_offset(hdr, h_val)
                        off_desc = col_offset(hdr, h_desc)
                        data_lines = lines[hdr_idx + 2:-1]
                        self.assertEqual(len(data_lines), len(settings.SPECS))
                        for dl in data_lines:
                            import re as _re
                            spans = [(m.start(), m.group(0)) for m in _re.finditer(r"[^ ]+(?: [^ ]+)*", dl)]
                            self.assertGreaterEqual(len(spans), 3, dl)
                            self.assertEqual(i18n.display_width(dl[:spans[0][0]]), off_key, dl)
                            self.assertEqual(i18n.display_width(dl[:spans[1][0]]), off_val, dl)
                            self.assertEqual(i18n.display_width(dl[:spans[2][0]]), off_desc, dl)
                        if in_repo:
                            self.assertIn("项目另外设了" if lang == "zh" else "(project)", rc.stdout)
                        self.assertIn("环境变量另外设了" if lang == "zh" else "(env)", rc.stdout)
                        self.assertIn("workers", rc.stdout)
                        self.assertIn("2*", rc.stdout)
                        if lang == "zh":
                            bad = [
                                w for w in unexpected_english_words(rc.stdout, user_tokens)
                                if not (f"{w}…" in rc.stdout and any(kw.startswith(w) for kw in ("gentle", "balanced", "extreme")))
                            ]
                            self.assertEqual(bad, [], rc.stdout)

                    # 2. status & list（含 5 项目缩写、对齐、无超宽）
                    for cmd in (["status"], ["list"]):
                        rs = self._run(cmd, extra_env=env)
                        self.assertEqual(rs.returncode, 0, rs.stderr)
                        lines = rs.stdout.splitlines()
                        for ln in lines:
                            self.assertLessEqual(i18n.display_width(ln), cols, f"{cmd} overflow ({cols}): {ln!r}")
                        self.assertIn("等 5 个" if lang == "zh" else "(of 5)", rs.stdout)
                        # 同区块顶层任务行编号与批次列对齐，且全表时长/用量/时间三列右对齐
                        if cmd == ["list"]:
                            a1_ln = [ln for ln in lines if ln.startswith("  a1 ")][0]
                            a3_ln = [ln for ln in lines if ln.startswith("  a3 ")][0]
                            self.assertEqual(col_offset(a1_ln, "run-batch"), col_offset(a3_ln, "heavy-batch"))
                        if cmd == ["status"]:
                            import re as _re
                            task_lines = [ln for ln in lines if _re.match(r"^\s+(?:└\s+)?[ac]\d+\s+", ln)]
                            self.assertGreaterEqual(len(task_lines), 6)
                            # 每一行的末尾三列（时长、用量、时间）右端显示宽度偏移完全一致
                            end_cols = []
                            for tl in task_lines:
                                toks = list(_re.finditer(r"\S+", tl))
                                self.assertGreaterEqual(len(toks), 5, tl)
                                end_cols.append(i18n.display_width(tl[:toks[-1].end()]))
                            self.assertEqual(len(set(end_cols)), 1, f"right edge misaligned: {list(zip(end_cols, task_lines))}")
                            a1_ln = [ln for ln in task_lines if "run-batch" in ln][0]
                            self.assertTrue(a1_ln.rstrip().endswith("—"), a1_ln)
                            self.assertGreaterEqual(a1_ln.count("—"), 2, a1_ln)
                            a6_ln = [ln for ln in task_lines if "gone-batch" in ln][0]
                            self.assertGreaterEqual(a6_ln.count("—"), 2, a6_ln)
                        if lang == "zh":
                            # 仅忽略用户数据因列宽被截断产生的片段（后接非空白字符至 … 且为 user_tokens 子串）
                            bad = [
                                w for w in unexpected_english_words(rs.stdout, user_tokens)
                                if not (re.search(rf"{re.escape(w)}[^\s]*…", rs.stdout) and any(w in ut for ut in user_tokens))
                            ]
                            self.assertEqual(bad, [], f"{cmd} zh extra english: {bad}\n{rs.stdout}")

                    # 3. help（三组 + 环境变量）
                    rh = self._run(["help"], extra_env=env)
                    self.assertEqual(rh.returncode, 0, rh.stderr)
                    for ln in rh.stdout.splitlines():
                        self.assertLessEqual(i18n.display_width(ln), cols, f"help overflow ({cols}): {ln!r}")
                    for heading in (("看", "管", "设置") if lang == "zh" else ("View", "Manage", "Settings")):
                        self.assertIn(heading, rh.stdout.splitlines())
                    self.assertIn("agyctl set [<key> <val>]", rh.stdout)
                    if lang == "zh":
                        self.assertEqual(unexpected_english_words(rh.stdout, user_tokens), [], rh.stdout)

                    # 4. status <id> 与 status.sh <id> 一致且不超宽（忽略跨秒跳动）
                    import re as _re
                    rd = self._run(["status", "a1"], extra_env=env)
                    rs_sh = subprocess.run(
                        ["zsh", os.path.join(helpers.SCRIPTS_DIR, "status.sh"), "a1"],
                        cwd=self.outside,
                        env=helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra=env),
                        capture_output=True, text=True, timeout=120,
                    )
                    self.assertEqual(_norm_elapsed(rd.stdout), _norm_elapsed(rs_sh.stdout))
                    for ln in rd.stdout.splitlines():
                        self.assertLessEqual(i18n.display_width(ln), cols, f"detail overflow ({cols}): {ln!r}")

        # 5. 极端窄屏 50 列也不崩溃、不超宽
        for cmd in (["config"], ["status"], ["list"], ["help"]):
            rn = self._run(cmd, cwd=self.repo, extra_env={"AGY_LANG": "zh", "COLUMNS": "50"})
            self.assertEqual(rn.returncode, 0, rn.stderr)
            for ln in rn.stdout.splitlines():
                self.assertLessEqual(i18n.display_width(ln), 50, f"narrow overflow: {ln!r}")

        self._run(["unset", "workers"])

    def test_set_no_args_opens_settings_tui_and_help(self):
        import fcntl
        import struct
        import termios

        for lang in ("zh", "en"):
            r = self._run(["set"], input_text="", extra_env={"AGY_LANG": lang})
            self.assertEqual(r.returncode, 2)
            self.assertIn("agyctl set [<key> <value>]", r.stderr)
            rh = self._run(["help"], extra_env={"AGY_LANG": lang})
            self.assertEqual(rh.returncode, 0)
            self.assertIn("agyctl set [<key> <val>]", rh.stdout)
            self.assertIn("设置页" if lang == "zh" else "settings UI", rh.stdout)

        mod = load_agyctl()
        calls = []

        def fake_run_with_tab(initial_tab="runs"):
            calls.append(("tab", initial_tab))
            return 0

        fake_tui = type("FakeTui", (), {"run_tui": staticmethod(fake_run_with_tab)})
        with mock.patch.dict(sys.modules, {"tui": fake_tui}), \
             mock.patch.object(sys.stdin, "isatty", return_value=True), \
             mock.patch.object(sys.stdout, "isatty", return_value=True):
            self.assertEqual(mod._cmd_set([]), 0)
        self.assertEqual(calls, [("tab", "settings")])

        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        env = helpers.clean_env(self.home, path_prefix=[self.bin_dir], extra={"TERM": "xterm-256color"})
        proc = subprocess.Popen(
            [AGYCTL, "set"], cwd=self.outside, env=env,
            stdin=slave, stdout=slave, stderr=slave, close_fds=True,
        )
        os.close(slave)
        try:
            out = read_pty_until(master, "Roles")
            os.write(master, b"G")
            out += read_pty_until(master, "Language")
            os.write(master, b"q")
            deadline = time.time() + 120
            while proc.poll() is None and time.time() < deadline:
                r, _, _ = select.select([master], [], [], 0.1)
                if r:
                    try:
                        chunk = os.read(master, 8192)
                    except OSError:
                        break
                    if not chunk:
                        break
                    out += chunk.decode("utf-8", "replace")
            rc = proc.wait(timeout=120)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=120)
            os.close(master)
        self.assertEqual(rc, 0, out)
        self.assertIn("Roles", out)
        self.assertIn("Language", out)


if __name__ == "__main__":
    unittest.main()
