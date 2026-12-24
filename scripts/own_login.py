"""让 agyctl 启动的 agy 用它自己存的登录文件，不去写 macOS 钥匙串。

agy 命令行和 Antigravity 桌面端共用钥匙串里的同一条登录。好几个 agy 同时刷新时会抢着写这一条，
偶尔把它弄丢，桌面端就会要求重新登录。agy 每次刷新都会另存一份登录文件，它自带的开关
AGY_CLI_FORCE_FILE_TOKEN_STORAGE 打开后只读写这份文件。

这里只决定要不要打开开关：不登录，不读、不复制登录内容，联网和刷新都由 agy 自己做。
登录文件失效、或者和桌面端不是同一个账号时不打开，和以前一样用钥匙串。
电脑太忙或断网查不出来时沿用上次的结果：越忙越容易抢写，这时退回去正好撞上。

用法：python3 -I own_login.py   打印 on 或 off"""
import fcntl
import json
import os
import re
import subprocess
import sys
import time

SWITCH = "AGY_CLI_FORCE_FILE_TOKEN_STORAGE"
TOKEN = "antigravity-oauth-token-unified"
# agy 只有看到这个空文件，才会在开关打开时去读上面那份登录
MARKER = TOKEN + "-session"
RECHECK_SECONDS = 600
# 隔多久再和桌面端比一次账号，防止它换了账号但钥匙串里那条没重建
COMPARE_SECONDS = 6 * 3600
# 查不出来时隔多久再试
RETRY_SECONDS = 60
STATUS_TIMEOUT = 40


def keychain_created():
    """钥匙串里那条登录是什么时候建的（只看条目信息，不取内容）。重新登录会换一条新的；没有这一条返回空串。"""
    try:
        r = subprocess.run(
            ["/usr/bin/security", "find-generic-password", "-s", "gemini", "-a", "antigravity-unified"],
            capture_output=True, text=True, errors="replace", timeout=10, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    m = re.search(r'"cdat"<timedate>=.*?"(\d{14}Z)', r.stdout) if r.returncode == 0 else None
    return m.group(1) if m else ""


def account(use_file, environ):
    """agy 现在登录的账号：没登录返回空串，查不出来返回 None。"""
    env = {k: v for k, v in environ.items() if k != SWITCH}
    if use_file:
        env[SWITCH] = "1"
    try:
        r = subprocess.run(
            ["agy", "login", "--status"], env=env, capture_output=True, text=True,
            errors="replace", timeout=STATUS_TIMEOUT, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if r.returncode != 0:
        return "" if "not signed in" in (r.stdout + r.stderr).lower() else None
    m = re.search(r"[^\s<>()]+@[^\s<>()]+", r.stdout + r.stderr)
    return m.group(0).lower().rstrip(".,") if m else None


def decide(folder, created, last, environ, now):
    """返回 (开不开, 要记下的结果)。结果没变时 10 分钟内不重复查。"""
    if not os.path.isfile(os.path.join(folder, TOKEN)):
        return False, None
    same = last.get("created") == created
    if same and 0 <= now - float(last.get("at") or 0) < RECHECK_SECONDS:
        return bool(last.get("on")), None
    marker = os.path.join(folder, MARKER)
    if not os.path.exists(marker):
        os.close(os.open(marker, os.O_CREAT | os.O_WRONLY, 0o600))
    was_on = bool(same and last.get("on"))
    compared = float(last.get("compared") or 0) if was_on else 0
    mine = account(True, environ)
    on, known = bool(mine), mine is not None
    # 桌面端重新登录过，可能换了账号：对得上才用文件。钥匙串里那条已经丢了就没得比，文件能用就用
    if on and created and not 0 <= now - compared < COMPARE_SECONDS:
        theirs = account(False, environ)
        on, known = theirs in ("", mine), theirs is not None
        if known:
            compared = now
    if not known:
        on, now = was_on, now - RECHECK_SECONDS + RETRY_SECONDS
    return on, {"created": created, "on": on, "at": now, "compared": compared}


def main(environ=os.environ, platform=sys.platform):
    if platform != "darwin" or environ.get("AGY_OWN_LOGIN") == "0":
        return False
    home = environ.get("AGY_HOME") or os.path.expanduser("~/.local/state/agy")
    folder = os.path.expanduser("~/.gemini/antigravity-cli")
    try:
        created = keychain_created()
        if created is None:
            return False
        # 几个任务同时启动时排队查，后面的直接用前面的结果
        with open(os.path.join(home, "login.lock"), "a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            path = os.path.join(home, "login.json")
            try:
                with open(path, encoding="utf-8") as f:
                    last = json.load(f)
            except (OSError, ValueError):
                last = {}
            on, result = decide(folder, created, last if isinstance(last, dict) else {}, environ, time.time())
            if result:
                with open(path + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(result, f)
                os.replace(path + ".tmp", path)
            return on
    except (OSError, ValueError, TypeError):
        return False


if __name__ == "__main__":
    print("on" if main() else "off")
