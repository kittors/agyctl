"""Shell 命令剥外壳与挑主命令（纯标准库，供 stream.py 和 i18n.py 共用）。

- 绝不保留环境变量赋值（含 $(...) 内嵌值），防止把口令写进 .steps 或显示到界面。
- 先按引号与 $(...) 感知切分语句和管道，再剥离外壳、挑出最能代表实际动作的那一条命令。
"""
import os
import re

_WRAPPER_CMDS = {"nohup", "time", "exec", "sudo", "command"}
_SKIP_CMDS = {"cd", "set", "export", "unset", "source", ".", "true", "umask", "mkdir", "sleep", ":"}
_PIPE_TAIL_CMDS = {"tail", "head", "grep"}
_SHELL_CMDS = {"sh", "bash", "zsh"}
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_HEREDOC_RE = re.compile(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)['\"]?")
_TEST_CMD_RE = re.compile(
    r"\b(pytest|unittest|go\s+test|npm\s+(?:run\s+)?test|pnpm\s+(?:run\s+)?test|cargo\s+test|jest|vitest|ctest|make\s+test|make\s+check)\b",
    re.I,
)
_BUILD_CMD_RE = re.compile(
    r"\b(go\s+build|pnpm\s+(?:run\s+)?build|npm\s+(?:run\s+)?build|vite\s+build|cargo\s+build|make\s+build|tsc|typecheck|pnpm\s+typecheck)\b",
    re.I,
)
_GIT_KEY_SUBS = {"commit", "merge", "rebase", "push"}
_GO_TEST_VAL_FLAGS = {
    "-p", "-count", "-parallel", "-timeout", "-tags", "-coverprofile",
    "-coverpkg", "-covermode", "-ldflags", "-gcflags", "-o", "-mod",
    "-exec", "-bench", "-benchtime", "-cpu", "-memprofile", "-cpuprofile", "-trace",
}
_PNPM_VAL_FLAGS = {"--filter", "-F", "--dir", "-C", "--prefix", "--workspace-concurrency"}
_INBOXdef pick_command(cmd):
    """返回 (summary, is_script)；认不出时返回 ("", False)。"""
    cands = _collect_candidates(cmd)
    if not cands:
        return "", False
    # 稳定挑优先级最高的（同级取最靠前的一条）
    best = min(cands, key=_priority)
    return best[0], best[2]


def clean_command(cmd, max_len=140):
    """剥外壳并挑主命令，再截断到 max_len。"""
    summary, _ = pick_command(cmd)
    if not summary:
        return ""
    s = " ".join(summary.split())
    return s if len(s) <= max_len else s[: max_len - 3] + "..."
