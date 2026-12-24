"""每一步的完整内容：命令原文、输出、改了哪些行。stream.py 边跑边写，agyctl 的步骤详情页来读。

- runs/<编号>.detail：一行一步的 JSON，只有自己能读（0600）；和登记一起在 7 天后清掉。
- runs/<编号>.use：每次模型回复一行 {"t": 时刻, "k": 用量}，统计页靠它把用量算到具体的钟点。
写之前先遮掉口令；单步和整批都有大小上限，写不进去也不影响干活。"""
import difflib
import json
import os
import re
import subprocess
import time

STEP_OUT = 48 * 1024       # 单步输出最多留这么多：开头四分之一，结尾四分之三
STEP_DIFF = 48 * 1024
RUN_CAP = 6 * 1024 * 1024  # 一批总共最多写这么多，超过后只记命令，不再记输出和差异
FILE_CAP = 512 * 1024      # 比这大的文件不做差异
CACHE_CAP = 24 * 1024 * 1024

EDIT_TOOLS = ("edit_file", "write_file", "apply_edits", "edits", "edit", "write", "replace_file_content", "multi_replace_file_content", "write_to_file")
READ_TOOLS = ("read_file", "view_file", "read_slices", "slices", "read")
_PATH_KEYS = ("TargetFile", "AbsolutePath", "Path", "File", "path", "file")
_EXIT_RE = re.compile(r"^Command exited with code (-?\d+)\.?\s*(?:Command output:\r?\n)?")

_SECRETS = (
    (re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S), "-----PRIVATE KEY ***-----"),
    (re.compile(r"(?i)\b(authorization[\"']?\s*[:=]\s*[\"']?(?:bearer|basic|token)\s+)[^\s\"',]+"), r"\1***"),
    (re.compile(r"\b((?:[A-Z][A-Z0-9_]*)?(?:TOKEN|SECRET|PASSWORD|PASSWD|API_?KEY|ACCESS_KEY|PRIVATE_KEY)[A-Z0-9_]*\s?[=:]\s?)(?!\d{1,9}\b)(\"[^\"\n]*\"|'[^'\n]*'|[^\s\"';&|]+)"), r"\1***"),
    (re.compile(r"(?i)([\"'](?:[\w-]*(?:token|secret|password|passwd|api[_-]?key))[\"']\s*:\s*[\"'])[^\"'\n]+"), r"\1***"),
    (re.compile(r"(?i)(\s--?(?:password|passwd|token|api-key|secret)[= ])(\"[^\"]*\"|'[^']*'|[^\s]+)"), r"\1***"),
    (re.compile(r"\b(sk-|gh[pousr]_|github_pat_|xox[abprs]-|AKIA|AIza|ya29\.|glpat-|npm_)[A-Za-z0-9_\-]{12,}"), r"\1***"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]*"), "eyJ***"),
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s@/]+@"), r"\1***@"),
)


def redact(text):
    """遮掉常见写法的口令：密钥赋值、Authorization 头、各家 token 前缀、网址里的密码。"""
    s = str(text or "")
    for rx, to in _SECRETS:
        s = rx.sub(to, s)
    return s


def clip(text, cap):
    """太长就留头留尾，中间写明省了多少行。"""
    s = str(text or "")
    if len(s) <= cap:
        return s
    head, tail = s[: cap // 4], s[-(cap - cap // 4):]
    head = head[: head.rfind("\n") + 1] or head
    tail = tail[tail.find("\n") + 1:] or tail
    cut = s.count("\n") - head.count("\n") - tail.count("\n")
    return f"{head}\n[[cut {max(1, cut)}]]\n{tail}"


def tool_tail(name):
    low = str(name or "").lower()
    if low.startswith("mcp_"):
        for t in ("apply_edits", "batch_search", "read_slices", "quick_outline", "run_checks", "update_steps"):
            if low.endswith(t):
                return t
        return low.split("_")[-1]
    return low


def paths_of(params):
    """参数里点到的文件，按出现顺序去重。"""
    out = []

    def add(v):
        if isinstance(v, str) and v.strip() and v not in out:
            out.append(v)

    if isinstance(params, dict):
        for k in _PATH_KEYS:
            add(params.get(k))
        for k in ("edits", "slices", "files"):
            for it in params.get(k) or [] if isinstance(params.get(k), list) else []:
                if isinstance(it, dict):
                    for pk in _PATH_KEYS:
                        add(it.get(pk))
        for it in params.get("paths") or [] if isinstance(params.get("paths"), list) else []:
            add(it)
        for it in params.get("lineRanges") or [] if isinstance(params.get("lineRanges"), list) else []:
            if isinstance(it, str):
                add(re.sub(r":\d+(?:-\d+)?$", "", it))
    return out


def _slim(v, depth=0):
    if isinstance(v, str):
        return redact(clip(v, 16 * 1024))
    if isinstance(v, dict) and depth < 5:
        return {str(k): _slim(x, depth + 1) for k, x in list(v.items())[:60]}
    if isinstance(v, list) and depth < 5:
        return [_slim(x, depth + 1) for x in v[:60]]
    return v if isinstance(v, (int, float, bool)) or v is None else str(v)[:200]


def _read(path):
    try:
        if os.path.getsize(path) > FILE_CAP:
            return None
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return None


def _committed(path):
    """上次提交时的内容；新文件或不在仓库里返回空串。"""
    try:
        r = subprocess.run(
            ["git", "-C", os.path.dirname(path) or ".", "show", "HEAD:./" + os.path.basename(path)],
            capture_output=True, timeout=3,
        )
        return r.stdout.decode("utf-8") if r.returncode == 0 and len(r.stdout) <= FILE_CAP else ""
    except (OSError, subprocess.SubprocessError, UnicodeDecodeError):
        return ""


class Store:
    """stream.py 用：started、finished 各写一行，后写的盖过先写的。任何一步出错都只是少记一点。"""

    def __init__(self, runs, code, root=""):
        self.path = os.path.join(runs, code + ".detail")
        self.use = os.path.join(runs, code + ".use")
        self.root = root
        self.seen, self.seen_size = {}, 0
        try:
            self.size = os.path.getsize(self.path)
        except OSError:
            self.size = 0

    def _put(self, row):
        line = json.dumps(row, ensure_ascii=False) + "\n"
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as f:
            f.write(line)
        self.size += len(line)

    def _abs(self, path):
        p = os.path.expanduser(path)
        return p if os.path.isabs(p) else os.path.join(self.root or os.getcwd(), p)

    def _remember(self, path, text):
        if text is None:
            return
        self.seen_size += len(text) - len(self.seen.get(path) or "")
        self.seen[path] = text
        while self.seen_size > CACHE_CAP and len(self.seen) > 1:
            self.seen_size -= len(self.seen.pop(next(iter(self.seen))))

    def _diffs(self, params):
        out = []
        for raw in paths_of(params)[:20]:
            path = self._abs(raw)
            after = _read(path)
            if after is None:
                continue
            before = self.seen.get(path)
            if before is None:
                before = _committed(path)
            self._remember(path, after)
            if before == after:
                continue
            text = "\n".join(difflib.unified_diff(before.split("\n"), after.split("\n"), "a", "b", n=3, lineterm=""))
            out.append({"path": path, "diff": redact(clip(text, STEP_DIFF)), **({} if before else {"new": 1})})
        return out

    def started(self, idx, su):
        try:
            info = su.get("tool_info") or {}
            self._put({"i": idx, "n": su.get("tool_name") or info.get("name") or "", "p": _slim(info.get("parameters") or {})})
        except Exception:
            pass

    def finished(self, idx, su):
        try:
            info = su.get("tool_info") or {}
            name = su.get("tool_name") or info.get("name") or ""
            params = info.get("parameters") or {}
            row = {"i": idx, "n": name, "p": _slim(params)}
            tail = tool_tail(name)
            err = info.get("error")
            if su.get("state") == "ERROR":
                row["x"] = redact(clip((err.get("message") if isinstance(err, dict) else err) or "", STEP_OUT))
            if tail in EDIT_TOOLS:
                files = self._diffs(params)
                if files and self.size < RUN_CAP:
                    row["f"] = files
            elif tail in READ_TOOLS:
                for raw in paths_of(params)[:20]:
                    path = self._abs(raw)
                    self._remember(path, _read(path))
            out = info.get("output")
            if isinstance(out, str) and out:
                code, body = split_exit(out)
                if code is not None:
                    row["c"] = code
                if self.size < RUN_CAP:
                    row["o"] = redact(clip(body, STEP_OUT))
                else:
                    row["big"] = 1
            self._put(row)
        except Exception:
            pass

    def used(self, usage):
        try:
            tok = int(usage.get("total_tokens") or 0)
            if tok > 0:
                with open(self.use, "a", encoding="utf-8") as f:
                    f.write(json.dumps({"t": int(time.time()), "k": tok}) + "\n")
        except Exception:
            pass


def split_exit(output):
    """agy 的命令结果 → (退出码, 真正的输出)；没写退出码时返回 (None, 原文)。"""
    m = _EXIT_RE.match(str(output or ""))
    return (int(m.group(1)), output[m.end():]) if m else (None, str(output or ""))


def load(runs, code, idx):
    """读一步的完整内容；没有记录（老版本跑的）返回 None。"""
    want, found = str(idx), None
    try:
        with open(os.path.join(runs, code + ".detail"), encoding="utf-8", errors="replace") as f:
            for line in f:
                if f'"i": "{want}"' not in line[:60]:
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if str(row.get("i")) == want:
                    found = {**(found or {}), **row}
    except OSError:
        return None
    return found
