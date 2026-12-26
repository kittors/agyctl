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
_INBOX_READ_CMDS = {"mv", "cat", "ls", "test", "[", "stat", "head", "tail", "sed", "grep", "echo", "wc"}
_MULTI_SUFFIX_RE = re.compile(r"\s+\(\+(\d+)\)$")


def _advance_subst(s, i):
    """从 $( 之后推进到匹配的 )；返回闭合 ) 后的索引。"""
    n = len(s)
    depth = 1
    in_s = False
    in_d = False
    while i < n and depth > 0:
        ch = s[i]
        if ch == "\\" and not in_s and i + 1 < n:
            i += 2
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
        elif ch == '"' and not in_s:
            in_d = not in_d
        elif not in_s and not in_d:
            if ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
        i += 1
    return i


def _strip_heredocs(s):
    """保留 heredoc 标记所在命令行，丢弃后续脚本正文避免误切分。"""
    lines = s.splitlines()
    if len(lines) <= 1:
        return s
    out = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        out.append(ln)
        m = _HEREDOC_RE.search(ln)
        if m:
            delim = m.group(1)
            i += 1
            while i < len(lines) and lines[i].strip() != delim:
                i += 1
        i += 1
    return "\n".join(out)


def _split_top(s, seps):
    """按顶层分隔符切分（感知引号、转义与 $(...)）。seps 为长度降序元组。"""
    out = []
    start = 0
    i = 0
    n = len(s)
    in_s = False
    in_d = False
    while i < n:
        ch = s[i]
        if ch == "\\" and not in_s and i + 1 < n:
            i += 2
            continue
        if ch == "'" and not in_d:
            in_s = not in_s
            i += 1
            continue
        if ch == '"' and not in_s:
            in_d = not in_d
            i += 1
            continue
        if not in_s and ch == "$" and i + 1 < n and s[i + 1] == "(":
            i = _advance_subst(s, i + 2)
            continue
        if not in_s and not in_d:
            matched = None
            for sep in seps:
                if s.startswith(sep, i):
                    matched = sep
                    break
            if matched:
                seg = s[start:i].strip()
                if seg:
                    out.append(seg)
                i += len(matched)
                start = i
                continue
        i += 1
    tail = s[start:].strip()
    if tail:
        out.append(tail)
    return out


def _tokenize(seg):
    """引号和 $(...) 感知切分 token，保留原始引号形态供后续脱壳。"""
    toks = []
    i = 0
    n = len(seg)
    while i < n:
        while i < n and seg[i].isspace():
            i += 1
        if i >= n:
            break
        start = i
        in_s = False
        in_d = False
        while i < n:
            ch = seg[i]
            if ch == "\\" and not in_s and i + 1 < n:
                i += 2
                continue
            if ch == "'" and not in_d:
                in_s = not in_s
                i += 1
                continue
            if ch == '"' and not in_s:
                in_d = not in_d
                i += 1
                continue
            if not in_s and ch == "$" and i + 1 < n and seg[i + 1] == "(":
                i = _advance_subst(seg, i + 2)
                continue
            if not in_s and not in_d and ch.isspace():
                break
            i += 1
        toks.append(seg[start:i])
    return toks


def _unquote(tok):
    if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
        inner = tok[1:-1]
        if tok[0] == '"':
            inner = re.sub(r'\\(["\\$`])', r"\1", inner)
        return inner
    return tok.replace("\\ ", " ")


def _clean_arg_value(tok):
    """清洗要保留的参数：过滤包含 $(...) 或环境变量赋值的危险片段。"""
    if _ENV_ASSIGN_RE.match(tok) or "$(" in tok or "`" in tok:
        return ""
    v = _unquote(tok).strip()
    if not v or v in ("...", "…"):
        return ""
    if "\n" in v:
        return ""
    if v.startswith(("/", "~")) and "/" in v[1:]:
        base = os.path.basename(v.rstrip("/"))
        return base or ""
    return v


_SAFE_SUB_FLAGS = {"-C", "-f", "--file", "--cwd", "-c"}


def _is_inbox_only_seg(prog, rest):
    if prog not in _INBOX_READ_CMDS:
        return False
    found_inbox = False
    for tk in rest:
        u = _unquote(tk)
        if not u or u.startswith("-") or u in ("]", "||", "&&") or u.startswith(("2>", ">", "<")):
            continue
        if u.endswith(".inbox.md") or ".inbox.md" in u:
            found_inbox = True
        elif prog in ("ls", "test", "[", "stat") and u in ("-f", "-e", "-s", "-la", "-l", "-d"):
            continue
        elif prog in ("head", "tail") and u.isdigit():
            continue
        else:
            return False
    return found_inbox


def _sanitize_ident(s):
    if "$(" in str(s or ""):
        return ""
    s = re.sub(r"[\s|&;()<>'\"\\`]", "", str(s or ""))
    s = s.strip()
    return "" if s in ("...", "…") else s


def _format_go_test(rest):
    run_pat = ""
    pkgs = []
    j = 0
    while j < len(rest):
        tk = rest[j]
        u = _unquote(tk)
        if tk in ("2>&1", ">&2", "1>&2", ">", ">>", "<", "2>", "&>"):
            j += 2 if tk in (">", ">>", "<", "2>", "&>") else 1
            continue
        if u == "-run" and j + 1 < len(rest):
            run_pat = _sanitize_ident(_unquote(rest[j + 1]).split("|", 1)[0])
            j += 2
            continue
        if u.startswith("-run="):
            run_pat = _sanitize_ident(u.split("=", 1)[1].split("|", 1)[0])
            j += 1
            continue
        if u in _GO_TEST_VAL_FLAGS and j + 1 < len(rest):
            j += 2
            continue
        if u.startswith("-"):
            j += 1
            continue
        v = _clean_arg_value(tk)
        if v:
            pkgs.append(_sanitize_ident(v))
        j += 1
    pkgs = [p for p in pkgs if p]
    if run_pat:
        return f"go test {run_pat}", False
    if pkgs:
        extra = f" (+{len(pkgs) - 1})" if len(pkgs) > 1 else ""
        return f"go test {pkgs[0]}{extra}", False
    return "go test", False


def _format_python(prog, rest, raw_seg):
    if any(_unquote(t) == "-c" for t in rest) or "<<" in raw_seg:
        return f"{prog} -c", True
    j = 0
    while j < len(rest):
        u = _unquote(rest[j])
        if u == "-m" and j + 1 < len(rest):
            mod = _unquote(rest[j + 1]).strip()
            if mod == "unittest":
                targets = []
                k = j + 2
                while k < len(rest):
                    ku = _unquote(rest[k])
                    if ku in ("-s", "-p", "-t", "-k") and k + 1 < len(rest):
                        k += 2
                        continue
                    if ku.startswith("-") or ku in ("discover", "2>&1"):
                        k += 1
                        continue
                    kv = _clean_arg_value(rest[k])
                    if kv:
                        targets.append(kv)
                    k += 1
                if targets:
                    return f"{prog} -m unittest {targets[0]}", False
                return f"{prog} -m unittest", False
            return f"{prog} -m {mod}", False
        if u.startswith("-"):
            j += 1
            continue
        v = _clean_arg_value(rest[j])
        if v:
            return f"{prog} {v}", False
        j += 1
    return prog, False


def _format_vitest(rest):
    files = []
    for tk in rest:
        u = _unquote(tk)
        if not u or u.startswith("-") or u in ("run", "watch", "2>&1"):
            continue
        v = _clean_arg_value(tk)
        if not v:
            continue
        if "/" in v:
            v = os.path.basename(v.rstrip("/")) or v
        files.append(v)
    if files:
        # 优先挑含 .test. / .spec. 的文件名
        best = next((x for x in files if ".test." in x or ".spec." in x), files[0])
        return f"vitest {best}", False
    return "vitest", False


def _format_candidate(prog, rest, raw_seg):
    base = prog
    if base in ("read-inbox", "__inbox__"):
        return "read-inbox", False
    if _is_inbox_only_seg(base, rest):
        return "read-inbox", False
    is_py = base in ("python", "python2", "python3") or base.startswith("python3.")
    if is_py:
        return _format_python(base, rest, raw_seg)
    if base in ("node", "nodejs"):
        if any(_unquote(t) in ("-e", "--eval", "-p", "--print") for t in rest) or "<<" in raw_seg:
            return f"{base} -e", True
    if "<<" in raw_seg and base in _SHELL_CMDS:
        return f"{base} -c", True
    if base == "go" and rest and _unquote(rest[0]) == "test":
        return _format_go_test(rest[1:])
    if base == "vitest":
        return _format_vitest(rest)
    if base == "pnpm":
        # 跳过 --filter <pkg> / --dir <d> 以及 exec / dlx 外壳，直接露出真实工具
        j = 0
        while j < len(rest):
            u = _unquote(rest[j])
            if u in _PNPM_VAL_FLAGS and j + 1 < len(rest):
                j += 2
                continue
            if u.startswith("--filter=") or u.startswith("--dir=") or u in ("-r", "-w"):
                j += 1
                continue
            if u in ("exec", "dlx") and j + 1 < len(rest):
                sub_prog = os.path.basename(_unquote(rest[j + 1]))
                return _format_candidate(sub_prog, rest[j + 2 :], raw_seg)
            break
        rest = rest[j:]
    if base == "git":
        j = 0
        while j < len(rest) and rest[j].startswith("-"):
            if rest[j] in _SAFE_SUB_FLAGS and j + 1 < len(rest):
                j += 2
            else:
                j += 1
        if j < len(rest):
            sub = _clean_arg_value(rest[j])
            if sub:
                return f"git {sub}", False
        return "git", False

    if base == "grep":
        return "grep", False
    parts = [base]
    kept_args = 0
    j = 0
    while j < len(rest) and kept_args < 2:
        tk = rest[j]
        if tk in ("2>&1", ">&2", "1>&2", ">", ">>", "<", "2>", "&>"):
            j += 2 if tk in (">", ">>", "<", "2>", "&>") else 1
            continue
        if tk.startswith(">") or tk.startswith("2>") or tk.startswith("<") or tk.startswith("<<"):
            j += 1
            continue
        if tk.startswith("-"):
            if base == "go" and tk in ("-C",) and j + 1 < len(rest):
                j += 2
                continue
            if base in _SHELL_CMDS and tk == "-o" and j + 1 < len(rest):
                j += 2
                continue
            if tk in ("-m", "--message", "-e", "--eval") and j + 1 < len(rest):
                j += 2
                continue
            # 短旗标（如 -count=1 / -q / -v）若不含敏感赋值且参数还少则保留
            if tk in ("-q", "-v", "-s", "-x", "--solo") or re.match(r"^-count=\d+$", tk):
                parts.append(tk)
            j += 1
            continue
        v = _clean_arg_value(tk)
        if not v:
            j += 1
            continue
        if v.startswith("./") and "/" in v[2:]:
            pass
        elif re.search(r"[\\|&;<>'\"`$]", v):
            j += 1
            continue
        if base in ("node", "nodejs", "python", "python3") and "/" in v:
            v = os.path.basename(v.rstrip("/")) or v
        if v in ("...", "…"):
            j += 1
            continue
        parts.append(v)
        kept_args += 1
        j += 1
    return " ".join(parts).strip(), False


def _strip_loop_prefix(stmt):
    """剥掉 for x in ...; do ...; done 与 do/then/else/done/fi 控制壳。"""
    s = stmt.strip()
    m = re.match(r"^for\s+[A-Za-z_][A-Za-z0-9_]*\s+in\b.*$", s, re.S)
    if m:
        return ""
    s = re.sub(r"^(?:do|then|else)\s+", "", s)
    s = re.sub(r"\s+(?:done|fi)$", "", s)
    if s in ("done", "fi", "do", "then", "else"):
        return ""
    return s.strip()


def _collect_candidates(cmd, is_heavy=False, depth=0):
    if depth > 4:
        return []
    s = _strip_heredocs(str(cmd or "").strip())
    if not s:
        return []
    cands = []
    stmts = _split_top(s, ("&&", "||", ";", "\n"))
    for raw_stmt in stmts:
        stmt = _strip_loop_prefix(raw_stmt)
        if not stmt:
            continue
        pipes = _split_top(stmt, ("|",))
        for pidx, seg in enumerate(pipes):
            toks = _tokenize(seg)
            if not toks:
                continue
            i = 0
            seg_heavy = is_heavy
            recursed = False
            while i < len(toks):
                tk = toks[i]
                if _ENV_ASSIGN_RE.match(tk):
                    i += 1
                    continue
                if tk in ("2>&1", ">&2", "1>&2") or tk.startswith((">", "<")):
                    i += 1
                    continue
                b = os.path.basename(_unquote(tk))
                if b == "agy-heavy":
                    seg_heavy = True
                    i += 1
                    while i < len(toks):
                        nt = _unquote(toks[i])
                        if nt in ("--solo", "--"):
                            i += 1
                            if nt == "--":
                                break
                        elif nt in ("--timeout", "--name", "--label") and i + 1 < len(toks):
                            i += 2
                        elif nt.startswith("--") and i + 1 < len(toks) and "=" not in nt:
                            i += 1
                        else:
                            break
                    continue
                if b == "env":
                    i += 1
                    while i < len(toks):
                        nt = _unquote(toks[i])
                        if nt in ("-i", "-0", "--"):
                            i += 1
                            if nt == "--":
                                break
                        elif nt in ("-u", "-C", "-S") and i + 1 < len(toks):
                            i += 2
                        elif _ENV_ASSIGN_RE.match(toks[i]):
                            i += 1
                        else:
                            break
                    continue
                if b in _WRAPPER_CMDS:
                    i += 1
                    while i < len(toks):
                        nt = _unquote(toks[i])
                        if nt == "--":
                            i += 1
                            break
                        if b == "sudo" and nt in ("-u", "-g", "-C") and i + 1 < len(toks):
                            i += 2
                        elif nt.startswith("-"):
                            i += 1
                        else:
                            break
                    continue
                if b in _SHELL_CMDS and i + 2 < len(toks) and _unquote(toks[i + 1]) in ("-c", "-lc", "-ec"):
                    inner = _unquote(toks[i + 2])
                    sub_cands = _collect_candidates(inner, is_heavy=seg_heavy, depth=depth + 1)
                    if sub_cands:
                        # sh -c 'a && b && c' 一次跑多条：挑主命令并附 (+N)
                        best_sub = min(sub_cands, key=_priority)
                        label = best_sub[0]
                        if len(sub_cands) > 1 and not _MULTI_SUFFIX_RE.search(label):
                            label = f"{label} (+{len(sub_cands) - 1})"
                        cands.append((label, best_sub[1], best_sub[2]))
                        recursed = True
                        break
                    i += 3
                    continue
                break
            if recursed or i >= len(toks):
                continue
            prog_raw = _unquote(toks[i])
            if prog_raw.startswith(("'", '"')) and (len(prog_raw) == 1 or prog_raw[-1] != prog_raw[0]):
                prog_raw = prog_raw[1:].lstrip()
            prog = os.path.basename(prog_raw)
            if not prog or prog in _SKIP_CMDS or prog in ("...", "…"):
                continue
            # 过滤非法的环境变量碎片、URL 碎片（旧记录截断）或含引号/等号/问号的非法命令名
            if (
                _ENV_ASSIGN_RE.match(prog)
                or "=" in prog
                or "?" in prog
                or "://" in prog
                or "@" in prog
                or '"' in prog
                or "'" in prog
                or not re.search(r"^[A-Za-z0-9._-]+$", prog)
            ):
                continue
            if pidx > 0 and prog in _PIPE_TAIL_CMDS:
                continue
            rest = toks[i + 1 :]
            # 保留已经带 (+N) 的摘要后缀，保证摘要再过一遍摘要幂等不变
            preserved_suffix = ""
            if len(rest) >= 1 and re.fullmatch(r"\(\+\d+\)", _unquote(rest[-1])):
                preserved_suffix = " " + _unquote(rest[-1])
                rest = rest[:-1]
            summary, is_script = _format_candidate(prog, rest, seg)
            if summary:
                if preserved_suffix and not _MULTI_SUFFIX_RE.search(summary):
                    summary = summary + preserved_suffix
                cands.append((summary, seg_heavy, is_script))
    non_echo = [c for c in cands if c[0] != "echo" and not c[0].startswith("echo ")]
    return non_echo if non_echo else cands


def _priority(cand):
    summary, is_heavy, _ = cand
    if is_heavy:
        return 0
    if _TEST_CMD_RE.search(summary) or _BUILD_CMD_RE.search(summary):
        return 1
    if summary.startswith("git "):
        sub = summary.split()[1] if len(summary.split()) > 1 else ""
        if sub in _GIT_KEY_SUBS:
            return 2
    return 3


TEST_FILE_RE = re.compile(
    r"[\w@.+-]*[\w@+-](?:\.(?:spec|test|e2e)\.[cm]?[jt]sx?|_test\.(?:go|py|dart|rb|exs)|[-_]test\.[cm]?[jt]sx?)\b"
    r"|\btest_\w+\.py\b"
)
TEST_RUN_RE = re.compile(
    r"\b(?:tests?|vitest|jest|playwright|pytest|unittest|check|race|e2e)\b|[-_]test\b|\.(?:spec|test)\.", re.I
)


def test_files(text):
    """文字里出现过的测试文件名（只留文件名，去重，保持先后）。"""
    out = []
    for m in TEST_FILE_RE.finditer(str(text or "")):
        n = m.group(0).lstrip(".+-")
        if n and n not in out:
            out.append(n)
    return out


def runs_tests(text):
    """这条命令像不像在跑测试或检查。"""
    return bool(TEST_RUN_RE.search(str(text or "")))


_READ_CMDS = {
    "cat", "nl", "head", "tail", "less", "ls", "tree", "du", "stat", "file", "wc", "grep", "egrep", "fgrep", "rg",
    "find", "sed", "sort", "uniq", "cut", "tr", "diff", "cmp", "jq", "echo", "printf", "pwd", "cd", "which", "date",
    "basename", "dirname", "realpath", "shasum", "true", "test", "[",
}
_READ_GIT_SUBS = {
    "log", "show", "diff", "status", "blame", "grep", "ls-files", "ls-tree", "cat-file", "rev-parse", "rev-list",
    "merge-base", "describe", "shortlog",
}
_HARMLESS_REDIRECT_RE = re.compile(r"(?:&|\d)?>>?\s*/dev/null|\d?>&\d")


def reads_only(cmd):
    """命令是不是肯定只读：每一段都是认得的只读命令，也没往文件里写。拿不准的一律算不是。"""
    s = _HARMLESS_REDIRECT_RE.sub(" ", str(cmd or ""))
    if not s.strip() or any(x in s for x in ("$(", "`", "<<", "<(", ">(")):
        return False
    for seg in _split_top(s, ("&&", "||", ";", "|", "&", "\n")):
        toks = _tokenize(seg)
        if any(">" in t for t in toks if t[:1] not in "'\""):
            return False
        words = [_unquote(t) for t in toks]
        while words and _ENV_ASSIGN_RE.match(words[0]):
            words.pop(0)
        if not words:
            return False
        prog, rest = words[0].rsplit("/", 1)[-1], words[1:]
        if prog == "git":
            while rest and rest[0].startswith("-"):
                rest = rest[2:] if rest[0] in ("-C", "-c") else rest[1:]
            if not rest or rest[0] not in _READ_GIT_SUBS or any(w.startswith("--output") for w in rest):
                return False
        elif prog not in _READ_CMDS:
            return False
        elif prog == "sed" and ("-n" not in rest or any(re.match(r"-[a-zA-Z]*i|--in-place", w) for w in rest)):
            return False
        elif prog == "find" and any(w.startswith(("-exec", "-ok", "-delete", "-fprint", "-fls")) for w in rest):
            return False
        elif prog in ("sort", "tree") and any(w.startswith(("-o", "--output")) for w in rest):
            return False
    return True


def pick_command(cmd):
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
