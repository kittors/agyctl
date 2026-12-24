"""agy 用自己存的登录文件、不抢钥匙串：什么时候打开开关、什么时候退回去。登录内容全是假的，不碰真实的登录。"""
import json
import os
import shutil
import subprocess
import sys
import unittest
from unittest import mock

from tests import helpers

sys.path.insert(0, helpers.SCRIPTS_DIR)
import own_login  # noqa: E402

FAKE_AGY = """#!/usr/bin/env python3
import os, sys, time
with open(os.environ["FAKE_CALLS"], "a") as f:
    f.write("file " if os.environ.get("AGY_CLI_FORCE_FILE_TOKEN_STORAGE") else "keychain ")
who = os.environ.get("FAKE_FILE" if os.environ.get("AGY_CLI_FORCE_FILE_TOKEN_STORAGE") else "FAKE_KEYCHAIN", "a@example.com")
if sys.argv[1:] != ["login", "--status"]:
    sys.exit(9)
if who == "network":
    sys.stderr.write("Error: could not reach the server\\n"); sys.exit(1)
if who == "none":
    sys.stderr.write("Error: not signed in (saved credentials are expired or revoked); run 'agy login' to sign in\\n"); sys.exit(1)
print(f"Signed in as {who} (Google OAuth).")
"""


class OwnLoginTest(unittest.TestCase):
    def setUp(self):
        self.tmp = helpers.make_temp_dir()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.home = os.path.join(self.tmp, "home")
        self.folder = os.path.join(self.home, ".gemini", "antigravity-cli")
        self.agy_home = os.path.join(self.tmp, "state")
        os.makedirs(self.folder)
        os.makedirs(self.agy_home)
        self.token = os.path.join(self.folder, own_login.TOKEN)
        self.marker = os.path.join(self.folder, own_login.MARKER)
        with open(self.token, "w") as f:
            f.write("{}")
        self.calls = os.path.join(self.tmp, "calls")
        bin_dir = os.path.join(self.tmp, "bin")
        helpers.write_exec(os.path.join(bin_dir, "agy"), FAKE_AGY)
        self.env = helpers.clean_env(self.agy_home, path_prefix=[bin_dir], extra={"HOME": self.home, "FAKE_CALLS": self.calls})
        del self.env["AGY_OWN_LOGIN"]
        self.created = "20260101000000Z"
        self.now = 1000000.0

    def ask(self, platform="darwin", **extra):
        """判断一次，返回 (开不开, 这次问了 agy 几回、分别用哪种登录)。"""
        env = dict(self.env, **extra)
        if os.path.exists(self.calls):
            os.remove(self.calls)
        with mock.patch.dict(os.environ, env, clear=True), \
                mock.patch.object(own_login, "keychain_created", lambda: self.created), \
                mock.patch.object(own_login.time, "time", lambda: self.now):
            on = own_login.main(os.environ, platform)
        calls = ""
        if os.path.exists(self.calls):
            with open(self.calls) as f:
                calls = f.read().strip()
        return on, calls

    def test_same_account_turns_on_and_is_remembered(self):
        self.assertEqual(self.ask(), (True, "file keychain"))
        self.assertEqual(os.stat(self.marker).st_size, 0)
        self.assertEqual(os.stat(self.marker).st_mode & 0o777, 0o600)
        with open(self.token) as f:
            self.assertEqual(f.read(), "{}")
        self.assertEqual(self.ask(), (True, ""))
        self.now += own_login.RECHECK_SECONDS
        self.assertEqual(self.ask(), (True, "file"))
        self.now += own_login.COMPARE_SECONDS
        self.assertEqual(self.ask(), (True, "file keychain"))
        with open(os.path.join(self.agy_home, "login.json")) as f:
            self.assertEqual(set(json.load(f)), {"created", "on", "at", "compared"})

    def test_new_desktop_login_with_another_account_turns_off(self):
        self.assertTrue(self.ask()[0])
        self.created = "20260102000000Z"
        self.assertEqual(self.ask(FAKE_KEYCHAIN="b@example.com"), (False, "file keychain"))
        self.now += own_login.RECHECK_SECONDS
        self.assertEqual(self.ask(FAKE_KEYCHAIN="b@example.com", FAKE_FILE="b@example.com"), (True, "file keychain"))

    def test_lost_keychain_entry_keeps_working_from_the_file(self):
        self.created = ""
        self.assertEqual(self.ask(), (True, "file"))

    def test_falls_back_when_the_file_is_no_longer_valid(self):
        self.assertTrue(self.ask()[0])
        self.now += own_login.RECHECK_SECONDS
        self.assertEqual(self.ask(FAKE_FILE="none"), (False, "file"))
        self.assertEqual(self.ask(), (False, ""))
        self.now += own_login.RECHECK_SECONDS
        self.assertEqual(self.ask(FAKE_KEYCHAIN="none"), (True, "file keychain"))

    def test_unknown_status_keeps_the_last_answer_and_retries_soon(self):
        # 从没成功过：不打开，一分钟内不再查
        self.assertEqual(self.ask(FAKE_FILE="network"), (False, "file"))
        self.assertEqual(self.ask(), (False, ""))
        self.now += own_login.RETRY_SECONDS
        self.assertEqual(self.ask(FAKE_KEYCHAIN="network"), (False, "file keychain"))
        self.now += own_login.RETRY_SECONDS
        self.assertEqual(self.ask(), (True, "file keychain"))
        # 已经在用了：查不出来就接着用
        self.now += own_login.RECHECK_SECONDS
        self.assertEqual(self.ask(FAKE_FILE="network"), (True, "file"))
        self.now += own_login.RETRY_SECONDS
        self.assertEqual(self.ask(), (True, "file"))
        # 桌面端重新登录过又查不出来：先不用
        self.created = "20260102000000Z"
        self.assertEqual(self.ask(FAKE_FILE="network"), (False, "file"))

    def test_slow_agy_counts_as_unknown(self):
        with mock.patch.object(own_login.subprocess, "run", side_effect=subprocess.TimeoutExpired("agy", 1)):
            self.assertIsNone(own_login.account(True, self.env))

    def test_does_nothing_without_a_file_off_macos_or_when_disabled(self):
        self.assertEqual(self.ask(platform="linux"), (False, ""))
        self.assertEqual(self.ask(AGY_OWN_LOGIN="0"), (False, ""))
        os.remove(self.token)
        self.assertEqual(self.ask(), (False, ""))
        self.assertFalse(os.path.exists(self.marker))

    def test_broken_state_file_is_ignored(self):
        for text in ("not json", "[]", '{"created": "20260101000000Z", "at": "x"}'):
            with open(os.path.join(self.agy_home, "login.json"), "w") as f:
                f.write(text)
            self.assertIn(self.ask()[0], (True, False))

    @unittest.skipUnless(sys.platform == "darwin", "只有 macOS 有钥匙串")
    def test_shell_helper_sets_and_clears_the_switch(self):
        lib = os.path.join(helpers.SCRIPTS_DIR, "lib.zsh")
        show = "print -r -- \"${AGY_CLI_FORCE_FILE_TOKEN_STORAGE:-none}\""

        def sh(body, **extra):
            r = subprocess.run(["zsh", "-f", "-c", f'source "{lib}"; {body}'], env=dict(self.env, **extra), capture_output=True, text=True, timeout=120)
            self.assertEqual(r.returncode, 0, r.stderr)
            return r.stdout.split()

        self.assertEqual(sh(f"use_own_login; {show}"), ["1"])
        # 失效后下一次启动自动退回去
        self.assertEqual(sh(f'use_own_login; {show}; rm -f "$AGY_HOME/login.json"; export FAKE_FILE=none; use_own_login; {show}'), ["1", "none"])
        # 在项目 config.zsh 里关掉也算数（那里的变量没有 export）
        self.assertEqual(sh(f"AGY_OWN_LOGIN=0; use_own_login; {show}"), ["none"])
        # 用户自己设的不动
        self.assertEqual(sh(f"use_own_login; {show}", FAKE_FILE="none", AGY_CLI_FORCE_FILE_TOKEN_STORAGE="mine"), ["mine"])

    def test_every_place_that_starts_agy_decides_first(self):
        for name in ("agy-run.sh", "ask.sh", "plan.sh", "review.sh"):
            with self.subTest(name=name), open(os.path.join(helpers.SCRIPTS_DIR, name), encoding="utf-8") as f:
                text = f.read()
                starts = min(i for i in (text.find(' agy "${agy_args[@]}"'), text.find(' agy "${AGY_ARGS[@]}"')) if i > 0)
                self.assertIn("\n    use_own_login\n" if name in ("agy-run.sh", "review.sh") else "\n  use_own_login\n", text[:starts])


if __name__ == "__main__":
    unittest.main()
