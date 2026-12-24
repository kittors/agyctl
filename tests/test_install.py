"""install.sh 与 scripts/install.py 全路径测试（隔离 HOME 与 AGY_HOME）。"""
import fcntl
import os
import pty
import select
import shutil
import struct
import subprocess
import sys
import termios
import time
import unittest

from tests import helpers

REPO_DIR = os.path.dirname(helpers.SCRIPTS_DIR)
INSTALL_SH = os.path.join(REPO_DIR, "install.sh")
sys.path.insert(0, helpers.SCRIPTS_DIR)
import install  # noqa: E402
import i18n  # noqa: E402
import settings  # noqa: E402


def _make_stub_cmd(bin_dir, name):
    path = os.path.join(bin_dir, name)
    with open(path, "w", encoding="utf-8") as f:
        f.write("#!/bin/sh\nexit 0\n")
    os.chmod(path, 0o755)
    return path


def _make_python_only_path(bin_dir):
    """构造只含 python3 与基础 POSIX 工具（不含 agy/codex/claude）的 PATH。"""
    py = shutil.which("python3")
    if py:
        dest = os.path.join(bin_dir, "python3")
        if not os.path.exists(dest):
            os.symlink(py, dest)
    for cmd in ("readlink", "dirname", "pwd", "sh"):
        src = shutil.which(cmd)
        if src:
            dest = os.path.join(bin_dir, cmd)
            if not os.path.exists(dest):
                os.symlink(src, dest)
    return bin_dir


def _read_pty_until(fd, needle, timeout=120.0):
    buf = b""
    deadline = time.time() + timeout
    while time.time() < deadline:
        r, _, _ = select.select([fd], [], [], 0.05)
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


def _drain_pty(fd, proc, timeout=120.0):
    buf = b""
    deadline = time.time() + timeout
    while proc.poll() is None and time.time() < deadline:
        r, _, _ = select.select([fd], [], [], 0.05)
        if not r:
            continue
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
    while True:
        r, _, _ = select.select([fd], [], [], 0.05)
        if not r:
            break
        try:
            chunk = os.read(fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        buf += chunk
    return buf.decode("utf-8", "replace")


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.user_home = helpers.make_temp_dir("agy-inst-user-")
        self.agy_home = helpers.make_temp_dir("agy-inst-state-")
        self.fake_bin = helpers.make_temp_dir("agy-inst-bin-")
        self.py_bin = helpers.make_temp_dir("agy-inst-pybin-")
        _make_python_only_path(self.py_bin)

    def tearDown(self):
        helpers.rmtree_safe(self.user_home)
        helpers.rmtree_safe(self.agy_home)
        helpers.rmtree_safe(self.fake_bin)
        helpers.rmtree_safe(self.py_bin)

    def _env(self, path=None, extra=None):
        env = {
            "HOME": self.user_home,
            "AGY_HOME": self.agy_home,
            "PATH": path if path is not None else self.py_bin,
            "TERM": "xterm-256color",
            "LANG": "en_US.UTF-8",
        }
        if extra:
            env.update(extra)
        return env

    def _mk_hosts(self, names=(".claude", ".codex", ".gemini")):
        for h in names:
            os.makedirs(os.path.join(self.user_home, h), exist_ok=True)

    def _run_install(self, args=(), env=None, input_text=""):
        return subprocess.run(
            [INSTALL_SH, *args],
            cwd=self.user_home,
            env=env or self._env(),
            input=input_text,
            capture_output=True,
            text=True,
            timeout=120,
        )

    def test_fresh_and_repeat_install_zh_and_en(self):
        self._mk_hosts()
        for cmd in ("agy", "codex", "claude"):
            _make_stub_cmd(self.fake_bin, cmd)
        local_bin = os.path.join(self.user_home, ".local", "bin")
        full_path = os.pathsep.join([local_bin, self.fake_bin, self.py_bin])

        # 全新安装（中文）
        r = self._run_install(["--lang", "zh"], env=self._env(path=full_path))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(settings.load_file(self.agy_home).get("AGY_LANG"), "zh")
        self.assertEqual(
            os.path.realpath(os.path.join(local_bin, "agyctl")),
            os.path.realpath(os.path.join(REPO_DIR, "scripts", "agyctl")),
        )
        for h in (".claude", ".codex", ".gemini"):
            link = os.path.join(self.user_home, h, "skills", "agy")
            self.assertTrue(os.path.islink(link))
            self.assertEqual(os.path.realpath(link), os.path.realpath(REPO_DIR))
        self.assertNotIn(self.user_home, r.stdout)
        self.assertIn("~/.local/bin/agyctl", r.stdout)
        self.assertIn("✓ 已找到 agy", r.stdout)
        self.assertIn("✓ 已找到 codex", r.stdout)
        self.assertIn("✓ 已找到 claude", r.stdout)
        lines = r.stdout.splitlines()
        self.assertEqual(lines[-2], i18n.t("inst.done_open", "zh"))
        self.assertEqual(lines[-1], i18n.t("inst.done_start", "zh"))
        for ln in lines[:-3]:
            self.assertTrue(ln.startswith(("✓ ", "– ")), f"bad prefix: {ln!r}")

        # 重复安装（幂等）
        r2 = self._run_install(["--lang=zh"], env=self._env(path=full_path))
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("已就位", r2.stdout)

        # 切英文重跑（幂等）
        r3 = self._run_install(["--lang", "en"], env=self._env(path=full_path))
        self.assertEqual(r3.returncode, 0, r3.stderr)
        self.assertEqual(settings.load_file(self.agy_home).get("AGY_LANG"), "en")
        self.assertIn("already ready", r3.stdout)
        self.assertEqual(r3.stdout.splitlines()[-2], i18n.t("inst.done_open", "en"))
        self.assertEqual(r3.stdout.splitlines()[-1], i18n.t("inst.done_start", "en"))

    def test_existing_files_not_overwritten(self):
        self._mk_hosts()
        local_bin = os.path.join(self.user_home, ".local", "bin")
        os.makedirs(local_bin, exist_ok=True)
        existing_bin = os.path.join(local_bin, "agyctl")
        with open(existing_bin, "w", encoding="utf-8") as f:
            f.write("keep-me")

        # .claude 是普通目录
        claude_skill = os.path.join(self.user_home, ".claude", "skills", "agy")
        os.makedirs(claude_skill, exist_ok=True)
        marker = os.path.join(claude_skill, "marker.txt")
        with open(marker, "w", encoding="utf-8") as f:
            f.write("dir-marker")

        # .codex 是指向别处的软链接
        other_dir = helpers.make_temp_dir("agy-inst-other-")
        self.addCleanup(helpers.rmtree_safe, other_dir)
        codex_skills = os.path.join(self.user_home, ".codex", "skills")
        os.makedirs(codex_skills, exist_ok=True)
        codex_skill = os.path.join(codex_skills, "agy")
        os.symlink(other_dir, codex_skill)

        # .gemini 是坏软链接
        gemini_skills = os.path.join(self.user_home, ".gemini", "skills")
        os.makedirs(gemini_skills, exist_ok=True)
        gemini_skill = os.path.join(gemini_skills, "agy")
        os.symlink(os.path.join(self.user_home, "does-not-exist"), gemini_skill)

        r = self._run_install(["--lang", "zh"])
        self.assertEqual(r.returncode, 0, r.stderr)
        with open(existing_bin, encoding="utf-8") as f:
            self.assertEqual(f.read(), "keep-me")
        self.assertTrue(os.path.isfile(marker))
        self.assertEqual(os.readlink(codex_skill), other_dir)
        self.assertTrue(os.path.islink(gemini_skill))
        self.assertEqual(os.readlink(gemini_skill), os.path.join(self.user_home, "does-not-exist"))
        self.assertEqual(r.stdout.count("已有别的文件，未覆盖"), 4, r.stdout)

    def test_source_dir_inside_host_counts_as_ready(self):
        self._mk_hosts()
        repo = os.path.join(self.user_home, ".claude", "skills", "agy")
        os.makedirs(repo)
        lines = []
        install._link_skills(repo, self.user_home, "zh", lines)
        self.assertEqual(lines[0], "✓ " + i18n.t("inst.skill_ok", "zh", dest="~/.claude/skills/agy"))
        self.assertFalse(os.path.islink(repo))
        self.assertEqual(os.path.realpath(os.path.join(self.user_home, ".codex", "skills", "agy")), os.path.realpath(repo))

    def test_missing_hosts_skipped(self):
        # 只装了 .claude
        self._mk_hosts((".claude",))
        r = self._run_install(["--lang", "zh"])
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(os.path.islink(os.path.join(self.user_home, ".claude", "skills", "agy")))
        self.assertFalse(os.path.exists(os.path.join(self.user_home, ".codex")))
        self.assertFalse(os.path.exists(os.path.join(self.user_home, ".gemini")))
        self.assertEqual(r.stdout.count("没装这个宿主"), 2, r.stdout)

    def test_missing_path_and_missing_deps(self):
        self._mk_hosts()
        r = self._run_install(["--lang", "zh"], env=self._env(path=self.py_bin))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', r.stdout)
        self.assertIn("– 没找到 agy：", r.stdout)
        self.assertIn("– 没找到 codex：", r.stdout)
        self.assertIn("– 没找到 claude：", r.stdout)
        for rc_name in (".zshrc", ".bashrc", ".profile"):
            self.assertFalse(os.path.exists(os.path.join(self.user_home, rc_name)))

        # 英文缺 PATH 和缺依赖
        r_en = self._run_install(["--lang", "en"], env=self._env(path=self.py_bin))
        self.assertEqual(r_en.returncode, 0, r_en.stderr)
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', r_en.stdout)
        self.assertIn("– Missing agy:", r_en.stdout)
        self.assertIn("– Missing codex:", r_en.stdout)
        self.assertIn("– Missing claude:", r_en.stdout)

    def test_invalid_args_exit_2(self):
        for args in (["--lang"], ["--lang", "fr"], ["--lang", "auto"], ["--lang=中文"], ["--unknown"], ["extra"]):
            with self.subTest(args=args):
                r = self._run_install(args)
                self.assertEqual(r.returncode, 2, r.stdout + r.stderr)
                self.assertTrue(r.stderr.strip())

    def test_non_tty_uses_system_lang(self):
        self._mk_hosts()
        r_zh = self._run_install([], env=self._env(extra={"LANG": "zh_CN.UTF-8"}))
        self.assertEqual(r_zh.returncode, 0, r_zh.stderr)
        self.assertEqual(settings.load_file(self.agy_home).get("AGY_LANG"), "zh")
        self.assertIn("界面语言已设为中文。", r_zh.stdout)

        r_en = self._run_install([], env=self._env(extra={"LANG": "en_US.UTF-8"}))
        self.assertEqual(r_en.returncode, 0, r_en.stderr)
        self.assertEqual(settings.load_file(self.agy_home).get("AGY_LANG"), "en")
        self.assertIn("Language set to English.", r_en.stdout)

    def test_render_lang_picker_pure_function(self):
        zh_screen = install.render_lang_picker(0)
        en_screen = install.render_lang_picker(1)
        for txt in (zh_screen, en_screen):
            self.assertIn("选择语言 / Choose language", txt)
            self.assertIn("中文", txt)
            self.assertIn("English", txt)
            self.assertIn("↑↓ 选择   回车 确定   Esc 取消", txt)
            self.assertIn("↑↓ Move   Enter Confirm   Esc Cancel", txt)
        self.assertIn("> 中文", zh_screen)
        self.assertNotIn("> English", zh_screen)
        self.assertIn("> English", en_screen)
        self.assertNotIn("> 中文", en_screen)

    def _run_pty_keys(self, key_seq, locale="zh_CN.UTF-8", expect_needle="选择语言 / Choose language"):
        master, slave = pty.openpty()
        fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        before = termios.tcgetattr(slave)
        env = self._env(extra={"LANG": locale})
        proc = subprocess.Popen(
            [INSTALL_SH], cwd=self.user_home, env=env,
            stdin=slave, stdout=slave, stderr=slave, close_fds=True,
        )
        try:
            out = _read_pty_until(master, expect_needle)
            for item in key_seq:
                time.sleep(0.08)
                os.write(master, item)
            out += _drain_pty(master, proc)
            rc = proc.wait(timeout=120)
            after = termios.tcgetattr(slave)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=120)
            os.close(slave)
            os.close(master)
        # macOS 内核在退出 raw 模式恢复 ICANON 时会置 PENDIN (0x20000000) 状态位
        pendin = getattr(termios, "PENDIN", 0x20000000)
        norm_before = list(before)
        norm_after = list(after)
        norm_before[3] &= ~pendin
        norm_after[3] &= ~pendin
        self.assertEqual(norm_before, norm_after, "terminal termios state was not restored")
        return rc, out

    def test_pty_arrow_keys_and_cancel_restore_termios(self):
        self._mk_hosts()
        # 1. 中文环境默认中文，按 \x1b[B 下移选 English
        rc, out = self._run_pty_keys([b"\x1b[B", b"\r"], locale="zh_CN.UTF-8")
        self.assertEqual(rc, 0, out)
        self.assertEqual(settings.load_file(self.agy_home).get("AGY_LANG"), "en")
        self.assertIn("Language set to English.", out)

        # 2. 英文环境默认 English，按 \x1b[A 上移选 中文
        rc, out = self._run_pty_keys([b"\x1b[A", b"\r"], locale="en_US.UTF-8")
        self.assertEqual(rc, 0, out)
        self.assertEqual(settings.load_file(self.agy_home).get("AGY_LANG"), "zh")
        self.assertIn("界面语言已设为中文。", out)

        # 3. 应用光标模式 \x1bOB / \x1bOA（当前全机已是 zh，\x1bOB 到 English，\x1bOA 回 中文）
        rc, out = self._run_pty_keys([b"\x1bOB", b"\x1bOA", b"\r"], locale="en_US.UTF-8")
        self.assertEqual(rc, 0, out)
        self.assertEqual(settings.load_file(self.agy_home).get("AGY_LANG"), "zh")

        # 4. Esc 取消不改设置不建软链接（清空 AGY_HOME/settings 先）
        settings.save_file({}, home=self.agy_home)
        clean_home = helpers.make_temp_dir("agy-inst-cancel-")
        self.addCleanup(helpers.rmtree_safe, clean_home)
        orig_home = self.user_home
        self.user_home = clean_home
        try:
            rc_esc, out_esc = self._run_pty_keys([b"\x1b"], locale="zh_CN.UTF-8")
            self.assertEqual(rc_esc, 130, out_esc)
            self.assertEqual(settings.load_file(self.agy_home), {})
            self.assertFalse(os.path.exists(os.path.join(clean_home, ".local")))

            rc_cc, out_cc = self._run_pty_keys([b"\x03"], locale="en_US.UTF-8")
            self.assertEqual(rc_cc, 130, out_cc)
            self.assertEqual(settings.load_file(self.agy_home), {})
        finally:
            self.user_home = orig_home

    def test_install_bars_font_temp_home_and_idempotent(self):
        tmp_home = helpers.make_temp_dir("agy-inst-font-")
        self.addCleanup(helpers.rmtree_safe, tmp_home)
        dest = os.path.join(tmp_home, "Library", "Fonts", "agyctl-bars.ttf")
        # 1) macOS 首次安装：复制并提示路径与删除还原
        lines1 = []
        install._install_bars_font(REPO_DIR, tmp_home, "zh", lines1, platform="darwin")
        self.assertTrue(os.path.isfile(dest))
        with open(os.path.join(REPO_DIR, "assets", "agyctl-bars.ttf"), "rb") as f:
            src_bytes = f.read()
        with open(dest, "rb") as f:
            self.assertEqual(f.read(), src_bytes)
        self.assertTrue(any("~/Library/Fonts/agyctl-bars.ttf" in ln and "删掉" in ln for ln in lines1), lines1)

        # 2) 内容相同不重写
        os.utime(dest, (1700000000, 1700000000))
        lines2 = []
        install._install_bars_font(REPO_DIR, tmp_home, "zh", lines2, platform="darwin")
        self.assertEqual(int(os.stat(dest).st_mtime), 1700000000)
        self.assertTrue(any("已就位" in ln for ln in lines2), lines2)

        # 3) 非 macOS 跳过
        linux_home = helpers.make_temp_dir("agy-inst-linux-")
        self.addCleanup(helpers.rmtree_safe, linux_home)
        lines3 = []
        install._install_bars_font(REPO_DIR, linux_home, "zh", lines3, platform="linux")
        self.assertFalse(os.path.exists(os.path.join(linux_home, "Library", "Fonts", "agyctl-bars.ttf")))
        self.assertTrue(any("跳过" in ln for ln in lines3), lines3)


if __name__ == "__main__":
    unittest.main()
