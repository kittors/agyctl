"""项目在 GitHub 上的几个入口，以及报告问题时要带的版本和系统信息。

只在用户点了才打开浏览器；这里不联网，也不替用户提交任何东西。"""
import os
import platform
import shutil
import subprocess
import sys
import urllib.parse

import settings

REPO_URL = "https://github.com/kittors/agyctl"
REPO_DIR = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
LINKS = ("star", "issue", "idea", "pr", "releases")


def _out(args, timeout=5):
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.stdout.strip() if r.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return ""


def version(repo=REPO_DIR):
    """版本号取自 git 标签：正好在标签上是 v0.2.0，之后又有提交是 v0.2.0+3 (abc1234)。"""
    txt = _out(["git", "-C", repo, "describe", "--tags", "--long", "--match", "v[0-9]*"])
    if not txt:
        return _out(["git", "-C", repo, "rev-parse", "--short", "HEAD"]) or "unknown"
    tag, ahead, commit = txt.rsplit("-", 2)
    return tag if ahead == "0" else f"{tag}+{ahead} ({commit[1:]})"


def system_text():
    if sys.platform == "darwin":
        return f"macOS {platform.mac_ver()[0]} ({platform.machine()})"
    return f"{platform.system()} {platform.release()} ({platform.machine()})"


def agy_version():
    if not shutil.which("agy"):
        return ""
    first = _out(["agy", "--version"], 10).splitlines()
    return first[0].strip()[:60] if first else ""


def terminal_text(env=None):
    e = os.environ if env is None else env
    name = {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm2", "vscode": "VS Code"}.get(e.get("TERM_PROGRAM", ""), e.get("TERM_PROGRAM", "")) or e.get("TERM", "")
    ver = e.get("TERM_PROGRAM_VERSION", "")
    return f"{name} {ver}".strip() + (" (SSH)" if e.get("SSH_CONNECTION") else "")


def info():
    """「这台电脑」那几行；除了数据目录，其余会预填进问题报告。"""
    return {
        "version": version(),
        "system": system_text(),
        "python": platform.python_version(),
        "agy": agy_version(),
        "terminal": terminal_text(),
        "home": settings.home_dir(),
    }


def link(name, data=None):
    """每个入口的网址；报告问题的那个带上版本和系统信息，用户在网页上看过、改过才会提交。"""
    if name == "issue":
        d = data or {}
        env = "\n".join(f"{k}: {d[v]}" for k, v in (("System", "system"), ("Python", "python"), ("agy", "agy"), ("Terminal", "terminal")) if d.get(v))
        q = {"template": "bug_report.yml", "version": d.get("version", ""), "environment": env}
        return f"{REPO_URL}/issues/new?" + urllib.parse.urlencode({k: v for k, v in q.items() if v}, quote_via=urllib.parse.quote)
    return {
        "star": REPO_URL,
        "idea": f"{REPO_URL}/issues/new?template=feature_request.yml",
        "pr": f"{REPO_URL}/blob/main/CONTRIBUTING.md",
        "releases": f"{REPO_URL}/releases",
    }[name]


def short_url(url):
    return url.split("://", 1)[-1].split("?", 1)[0]


def open_url(url, env=None):
    """用默认浏览器打开；远程登录时浏览器在另一台电脑上，直接返回 False 让界面显示网址。"""
    e = os.environ if env is None else env
    if e.get("SSH_CONNECTION") or e.get("SSH_TTY"):
        return False
    tool = "open" if sys.platform == "darwin" else shutil.which("xdg-open")
    if not tool:
        return False
    try:
        return subprocess.run([tool, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False
