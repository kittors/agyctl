"""hand_off / adopt 编码防回归测试：无 LANG、LC_ALL 时中文、引号、换行、$ 和数组须按字节一致。"""
import os
import stat
import subprocess
import unittest

from tests import helpers


class HandoffUtf8Test(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-handoff-home-")
        self.work = helpers.make_temp_dir("agy-handoff-work-")

    def tearDown(self):
        helpers.rmtree_safe(self.home)
        helpers.rmtree_safe(self.work)

    def test_handoff_adopt_preserves_utf8_bytes_without_locale(self):
        prompt_parts = [
            "长说明：测试无 LANG、LC_ALL 场景下的中转变量读写。",
            "包含 '单引号'、\"双引号\"、`反引号`、反斜杠 \\ 和多行换行。",
            "包含变量字面量：$HOME、${FOO:-bar}、$(echo 不要执行)、$((1+2))。",
        ]
        # 拉长到超过 2KB，覆盖长说明与边界字符
        prompt = "\n".join(prompt_parts * 20) + "\n结尾：一字不差。\n"
        arr_items = [
            "--add-dir",
            "/tmp/中文 目录",
            "带'单引号'和\"双引号\"",
            "带$HOME与\n换行",
        ]
        prompt_src = os.path.join(self.work, "prompt.txt")
        arr_src = os.path.join(self.work, "arr.bin")
        prompt_dst = os.path.join(self.work, "prompt.out")
        arr_dst = os.path.join(self.work, "arr.out")
        with open(prompt_src, "wb") as f:
            f.write(prompt.encode("utf-8"))
        with open(arr_src, "wb") as f:
            f.write(b"".join(x.encode("utf-8") + b"\0" for x in arr_items))

        lib_path = os.path.join(helpers.SCRIPTS_DIR, "lib.zsh")
        script_path = os.path.join(self.work, "driver.zsh")
        script = f"""#!/bin/zsh
set -u
source {lib_path!r}
if [[ -n ${{AGY_INNER:-}} ]]; then
  adopt "$AGY_INNER"
  rm -f "$AGY_INNER"
  unset AGY_INNER
  rec pid $$
  print -rn -- "$PROMPT" > {prompt_dst!r}
  for x in "${{ARR[@]}}"; do
    printf '%s\\0' "$x"
  done > {arr_dst!r}
  rec end "$(date +%s)"
  rec rc 0
  exit 0
fi
CODE=a1
: > "$RUNS/$CODE.rec"
PROMPT=$(LC_ALL=C.UTF-8 cat {prompt_src!r}; print -rn -- x)
PROMPT=${{PROMPT%x}}
ARR=()
while IFS= read -r -d '' item; do
  ARR+=("$item")
done < <(LC_ALL=C.UTF-8 cat {arr_src!r})
hand_off "${{0:A}}" CODE PROMPT ARR
"""
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(script)
        os.chmod(script_path, os.stat(script_path).st_mode | stat.S_IXUSR)

        env = helpers.clean_env(self.home, extra={"AGY_POLL": "0.1"})
        for k in list(env):
            if k == "LANG" or k.startswith("LC_"):
                env.pop(k)
        # 确认测试环境确实没设 LANG / LC_ALL
        self.assertNotIn("LANG", env)
        self.assertNotIn("LC_ALL", env)

        r = subprocess.run(
            ["zsh", script_path],
            cwd=self.work, env=env, capture_output=True, text=True, timeout=120,
        )
        out_file = os.path.join(self.home, "runs", "a1.out")
        out_log = ""
        if os.path.exists(out_file):
            with open(out_file, encoding="utf-8", errors="replace") as f:
                out_log = f.read()
        self.assertEqual(r.returncode, 0, f"{r.stdout}{r.stderr}\n--- a1.out ---\n{out_log}")
        with open(prompt_src, "rb") as f1, open(prompt_dst, "rb") as f2:
            self.assertEqual(f1.read(), f2.read())
        with open(arr_src, "rb") as f1, open(arr_dst, "rb") as f2:
            self.assertEqual(f1.read(), f2.read())


class LockTest(unittest.TestCase):
    def setUp(self):
        self.home = helpers.make_temp_dir("agy-lock-home-")
        self.addCleanup(helpers.rmtree_safe, self.home)

    def _zsh(self, code, *args):
        return subprocess.run(
            ["zsh", "-c", 'source "$1/lib.zsh"; shift; ' + code, "zsh", helpers.SCRIPTS_DIR, *args],
            env=helpers.clean_env(self.home), capture_output=True, text=True, timeout=120,
        )

    def test_lock_whose_pid_now_belongs_to_another_program_is_taken_over(self):
        lock = os.path.join(self.home, "locks", "root-x")
        os.makedirs(lock)
        other = helpers.spawn_sleeper()
        self.addCleanup(helpers.kill_proc, other)

        def write(name, text):
            with open(os.path.join(lock, name), "w", encoding="utf-8") as f:
                f.write(text)

        write("pid", f"{other.pid}\n")
        # 主人还在：没记启动时间的旧锁、启动时间对得上的，都不能抢
        self.assertEqual(self._zsh('lock_stale "$1"', lock).returncode, 1)
        write("born", self._zsh('_born "$1"', str(other.pid)).stdout)
        self.assertEqual(self._zsh('lock_stale "$1"', lock).returncode, 1)
        # 启动时间对不上：进程号被别的程序占了，直接接手，不等
        write("born", "Thu Jan  1 00:00:00 2026\n")
        r = self._zsh('take_lock "$1" me && cat "$1/who" && [[ $(cat "$1/pid") == $$ ]]', lock)
        self.assertEqual((r.returncode, r.stdout), (0, "me\n"), r.stderr)


if __name__ == "__main__":
    unittest.main()
