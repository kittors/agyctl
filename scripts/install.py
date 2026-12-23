#!/usr/bin/env python3
"""agy 技能安装脚本：选语言、链接命令和技能目录、检查依赖命令。

可反复运行，绝不覆盖已有的别的文件、目录或指向别处的软链接。
"""
import os
import select
import shutil
import sys
import termios
import tty

SCRIPTS_DIR = os.path.dirname(os.path.realpath(__file__))
REPO_DIR = os.path.dirname(SCRIPTS_DIR)
if SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, SCRIPTS_DIR)

import i18n  # noqa: E402
import settings  # noqa: E402

LANG_OPTIONS = (("zh", "中文"), ("en", "English"))
HOST_DIRS = (".claude", ".codex", ".gemini")
DEP_CMDS = ("agy", "codex", "claude")


def _home_dir(env=None):
    cur = os.environ if env is None else env
    return os.path.abspath(cur.get("HOME") or os.path.expanduser("~"))


def _display_path(path, home):
    h = home.rstrip("/")
    if h and (path == h or path.startswith(h + "/")):
        return "~" + path[len(h):]
    return path


def render_lang_picker(selected_idx):
    """纯函数：渲染语言选择画面，供交互终端、单测和字符截图复用。"""
    idx = int(selected_idx) % len(LANG_OPTIONS)
    lines = [i18n.t("inst.title", "zh"), ""]
    for i, (_, label) in enumerate(LANG_OPTIONS):
        prefix = "  > " if i == idx else "    "
        lines.append(f"{prefix}{label}")
    lines.extend([
        "",
        i18n.t("inst.lang_hint", "zh"),
        i18n.t("inst.lang_hint", "en"),
    ])
    return "\n".join(lines)


def _read_key(fd, buf):
    def pop_byte(wait):
        if buf:
            return buf.pop(0)
        if wait is not None:
            r, _, _ = select.select([fd], [], [], wait)
            if not r:
                return None
        try:
            chunk = os.read(fd, 32)
        except OSError:
            return -1
        if not chunk:
            return -1
        buf.extend(chunk)
        return buf.pop(0)

    b = pop_byte(None)
    if b == -1 or b is None:
        return "CANCEL"
    if b == 3:  # Ctrl-C
        return "CANCEL"
    if b in (10, 13):  # Enter
        return "ENTER"
    if b == 27:  # Esc 或方向键转义序列
        b2 = pop_byte(0.05)
        if b2 is None or b2 == -1:
            return "ESC"
        if b2 in (ord("["), ord("O")):
            b3 = pop_byte(0.05)
            if b3 == ord("A"):
                return "UP"
            if b3 == ord("B"):
                return "DOWN"
            return "OTHER"
        return "ESC"
    return "OTHER"


def pick_lang(initial_lang=None):
    """在交互终端中用上下方向键选择语言，退出时保证恢复终端状态。"""
    cur = i18n.resolve_lang(initial_lang)
    idx = 0 if cur == "zh" else 1
    fd_in = sys.stdin.fileno()
    fd_out = sys.stdout.fileno()
    old_attrs = termios.tcgetattr(fd_in)
    buf = bytearray()

    def write_raw(text):
        os.write(fd_out, text.encode("utf-8"))

    def draw():
        frame = render_lang_picker(idx).replace("\n", "\r\n")
        write_raw(f"\x1b[H\x1b[2J{frame}")

    try:
        tty.setraw(fd_in)
        write_raw("\x1b[?1049h\x1b[?25l")
        draw()
        while True:
            key = _read_key(fd_in, buf)
            if key == "UP":
                idx = (idx - 1) % len(LANG_OPTIONS)
                draw()
            elif key == "DOWN":
                idx = (idx + 1) % len(LANG_OPTIONS)
                draw()
            elif key == "ENTER":
                return LANG_OPTIONS[idx][0]
            elif key in ("ESC", "CANCEL"):
                return None
    except KeyboardInterrupt:
        return None
    finally:
        try:
            write_raw("\x1b[?25h\x1b[?1049l")
        except OSError:
            pass
        termios.tcsetattr(fd_in, termios.TCSADRAIN, old_attrs)


def parse_args(argv):
    """解析命令行参数，仅接受 --lang zh|en（或 --lang=zh|en）。"""
    lang_arg = None
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--lang":
            if i + 1 >= len(argv):
                cur = i18n.resolve_lang()
                return None, i18n.t("inst.lang_bad", cur, val="")
            val = argv[i + 1]
            i += 2
        elif arg.startswith("--lang="):
            val = arg[len("--lang="):]
            i += 1
        else:
            cur = i18n.resolve_lang()
            return None, (
                i18n.t("cli.err.unknown_opt", cur, opt=arg)
                + "\n"
                + i18n.t("cli.err.usage", cur, usage="install.sh [--lang zh|en]")
            )
        if val not in ("zh", "en"):
            cur = i18n.resolve_lang()
            return None, i18n.t("inst.lang_bad", cur, val=val)
        lang_arg = val
    return lang_arg, ""


def _path_contains(target_dir, env):
    norm_target = os.path.normpath(target_dir)
    raw = env.get("PATH") or ""
    for entry in raw.split(os.pathsep):
        if not entry:
            continue
        if os.path.normpath(os.path.expanduser(entry)) == norm_target:
            return True
    return False


def _link_bin(repo_dir, home, lang, env, lines):
    src = os.path.join(repo_dir, "scripts", "agyctl")
    bin_dir = os.path.join(home, ".local", "bin")
    dest = os.path.join(bin_dir, "agyctl")
    disp_dest = _display_path(dest, home)
    disp_dir = _display_path(bin_dir, home)

    if os.path.islink(dest) and os.path.realpath(dest) == os.path.realpath(src):
        lines.append("✓ " + i18n.t("inst.bin_ok", lang, dest=disp_dest))
    elif os.path.lexists(dest):
        lines.append("– " + i18n.t("inst.bin_skip", lang, dest=disp_dest))
    else:
        os.makedirs(bin_dir, exist_ok=True)
        os.symlink(src, dest)
        lines.append("✓ " + i18n.t("inst.bin_linked", lang, dest=disp_dest))

    if not _path_contains(bin_dir, env):
        lines.append("– " + i18n.t("inst.path_hint", lang, dir=disp_dir, line='export PATH="$HOME/.local/bin:$PATH"'))


def _link_skills(repo_dir, home, lang, lines):
    real_repo = os.path.realpath(repo_dir)
    for host in HOST_DIRS:
        host_dir = os.path.join(home, host)
        dest = os.path.join(host_dir, "skills", "agy")
        disp_dest = _display_path(dest, home)
        if not os.path.isdir(host_dir):
            lines.append("– " + i18n.t("inst.skill_skip_host", lang, dest=disp_dest))
            continue
        if os.path.realpath(dest) == real_repo:  # 链接指过来的，或者源目录本来就放在这里
            lines.append("✓ " + i18n.t("inst.skill_ok", lang, dest=disp_dest))
            continue
        if os.path.lexists(dest):
            lines.append("– " + i18n.t("inst.skill_skip_other", lang, dest=disp_dest))
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        os.symlink(repo_dir, dest)
        lines.append("✓ " + i18n.t("inst.skill_linked", lang, dest=disp_dest))


def _install_bars_font(repo_dir, home, lang, lines, platform=None):
    """macOS 上把走势图小字体复制到 ~/Library/Fonts/（内容相同不重写）；非 macOS 跳过。"""
    cur_plat = sys.platform if platform is None else platform
    if cur_plat != "darwin":
        lines.append("– " + i18n.t("inst.font_skip_os", lang))
        return
    src = os.path.join(repo_dir, "assets", "agyctl-bars.ttf")
    if not os.path.isfile(src):
        lines.append("– " + i18n.t("inst.font_missing", lang))
        return
    fonts_dir = os.path.join(home, "Library", "Fonts")
    dest = os.path.join(fonts_dir, "agyctl-bars.ttf")
    disp_dest = _display_path(dest, home)
    try:
        with open(src, "rb") as f:
            src_data = f.read()
    except OSError:
        lines.append("– " + i18n.t("inst.font_missing", lang))
        return
    if os.path.isfile(dest):
        try:
            with open(dest, "rb") as f:
                if f.read() == src_data:
                    lines.append("✓ " + i18n.t("inst.font_ok", lang, dest=disp_dest))
                    return
        except OSError:
            pass
    os.makedirs(fonts_dir, exist_ok=True)
    tmp = dest + ".tmp"
    with open(tmp, "wb") as f:
        f.write(src_data)
    os.replace(tmp, dest)
    lines.append("✓ " + i18n.t("inst.font_installed", lang, dest=disp_dest))


def _check_deps(lang, env, lines):
    search_path = env.get("PATH")
    for cmd in DEP_CMDS:
        if shutil.which(cmd, path=search_path):
            lines.append("✓ " + i18n.t("inst.cmd_ok", lang, cmd=cmd))
        else:
            lines.append("– " + i18n.t(f"inst.cmd_missing_{cmd}", lang))


def run_install(chosen_lang, repo_dir=REPO_DIR, env=None):
    """执行语言保存、命令与技能软链接、依赖检查，返回输出行列表。"""
    cur_env = os.environ if env is None else env
    home = _home_dir(cur_env)
    agy_home = cur_env.get("AGY_HOME") or os.path.join(home, ".local", "state", "agy")
    res = settings.set_value("lang", chosen_lang, home=agy_home, env=cur_env)
    if not res["ok"]:
        raise RuntimeError(i18n.translate_setting_error(res, chosen_lang))
    lines = ["✓ " + i18n.t("inst.lang_saved", chosen_lang)]
    _link_bin(repo_dir, home, chosen_lang, cur_env, lines)
    _link_skills(repo_dir, home, chosen_lang, lines)
    _install_bars_font(repo_dir, home, chosen_lang, lines)
    _check_deps(chosen_lang, cur_env, lines)
    lines.append("")
    lines.append(i18n.t("inst.done_open", chosen_lang))
    lines.append(i18n.t("inst.done_start", chosen_lang))
    return lines


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    lang_arg, err = parse_args(args)
    if err:
        print(err, file=sys.stderr)
        return 2
    if lang_arg is not None:
        chosen = lang_arg
    elif sys.stdin.isatty() and sys.stdout.isatty():
        chosen = pick_lang()
        if chosen is None:
            print(i18n.t("inst.canceled", i18n.resolve_lang()))
            return 130
    else:
        chosen = i18n.detect_system_lang()
    for line in run_install(chosen):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
