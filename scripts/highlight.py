"""步骤详情页用的排版和高亮：代码、命令、差异、命令输出。

只用标准库；每行都是 [(文字, 样式)]，样式名和 palette.py 一致，不另加颜色：
  关键字 violet · 字符串 done · 数字 warn · 注释 dim · 类型和函数名 cyan
"""
import json
import os
import re

MAX_CODE_LINE = 2000  # 压缩过的单行文件：太长就不逐词上色

_EXT = {
    "py": "py", "pyi": "py",
    "js": "js", "jsx": "js", "mjs": "js", "cjs": "js", "ts": "js", "tsx": "js", "mts": "js", "vue": "js", "svelte": "js",
    "go": "go", "rs": "rust", "swift": "swift", "kt": "java", "kts": "java", "java": "java", "cs": "java", "scala": "java", "dart": "java",
    "c": "c", "h": "c", "cc": "c", "cpp": "c", "hpp": "c", "m": "c", "mm": "c", "metal": "c",
    "rb": "rb", "php": "js", "lua": "lua", "sql": "sql",
    "json": "json", "jsonl": "json", "json5": "json", "yaml": "yaml", "yml": "yaml", "toml": "toml", "ini": "toml", "cfg": "toml", "conf": "toml",
    "css": "css", "scss": "css", "less": "css", "html": "html", "htm": "html", "xml": "html", "svg": "html", "plist": "html",
    "sh": "sh", "zsh": "sh", "bash": "sh", "fish": "sh", "env": "sh",
    "md": "md", "mdx": "md", "txt": "", "diff": "diff", "patch": "diff",
}
_NAMES = {"makefile": "sh", "dockerfile": "sh", "go.mod": "go", ".gitignore": "sh", "gemfile": "rb", "rakefile": "rb"}

_KW = {
    "py": "and as assert async await break class continue def del elif else except finally for from global if import in is lambda "
          "match nonlocal not or pass raise return try while with yield None True False self",
    "js": "abstract any as async await boolean break case catch class const continue debugger declare default delete do else enum export "
          "extends false finally for from function get if implements import in instanceof interface keyof let namespace new null number of "
          "private protected public readonly return satisfies set static string super switch this throw true try type typeof undefined "
          "unknown var void while yield never",
    "go": "break case chan const continue default defer else fallthrough for func go goto if import interface map package range return "
          "select struct switch type var nil true false iota",
    "rust": "as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub ref "
            "return self Self static struct super trait true type unsafe use where while",
    "swift": "actor as associatedtype async await break case catch class continue default defer do else enum extension fallthrough false "
             "fileprivate final for func guard if import in init inout internal is lazy let mutating nil open override private protocol "
             "public repeat return self Self some static struct subscript super switch throw throws true try typealias var weak where while",
    "java": "abstract as async await base boolean break byte case catch char class companion const continue data default do double else "
            "enum extends false final finally float for fun if implements import in instanceof int interface internal is late let long "
            "namespace new null object open override package private protected public readonly record return sealed short static string "
            "super switch this throw throws true try typeof using val var virtual void volatile when where while with yield",
    "c": "auto bool break case catch char class const constexpr continue default delete do double else enum explicit extern false float "
         "for friend goto if inline int long namespace new nil NULL nullptr operator private protected public register return self short "
         "signed sizeof static struct switch template this throw true try typedef typename union unsigned using virtual void volatile while",
    "rb": "alias and begin break case class def do else elsif end ensure false for if in module next nil not or redo rescue retry return "
          "self super then true undef unless until when while yield require attr_reader attr_accessor",
    "lua": "and break do else elseif end false for function goto if in local nil not or repeat return then true until while",
    "sql": "add all alter and as asc begin between by case cascade check column commit constraint create cross default delete desc distinct "
           "drop else end exists explain foreign from full group having if in index inner insert into is join key left like limit not null "
           "offset on or order outer primary references returning right rollback select set table then union unique update using values "
           "view when where with",
    "sh": "if then elif else fi for while until do done case esac in function select return exit local export readonly set unset source "
          "break continue shift trap eval exec",
    "css": "important",
}
_KW = {k: frozenset(v.split()) for k, v in _KW.items()}

_HASH = ("py", "rb", "sh", "yaml", "toml")
_BLOCK = ("js", "go", "rust", "swift", "java", "c", "css")

_NUM = r"(?<![\w.])(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?)(?:ms|px|rem|em|vh|vw|s|%)?(?![\w])"
_WORD = r"[A-Za-z_$][\w$]*"
_DQ = r'"(?:[^"\\]|\\.)*"?'
_SQ = r"'(?:[^'\\]|\\.)*'?"


def lang_for_path(path):
    name = os.path.basename(str(path or "").rstrip("/")).lower()
    if name in _NAMES:
        return _NAMES[name]
    return _EXT.get(name.rsplit(".", 1)[-1], "") if "." in name else ""


def _merge(spans):
    out = []
    for txt, st in spans:
        if not txt:
            continue
        if out and out[-1][1] == st:
            out[-1] = (out[-1][0] + txt, st)
        else:
            out.append((txt, st))
    return out


def _code_re(lang):
    parts = []
    if lang in _HASH:
        parts.append(r"(?P<com>(?:(?<=\s)|^)#.*)" if lang in ("sh", "yaml") else r"(?P<com>#.*)")
    elif lang in ("sql", "lua"):
        parts.append(r"(?P<com>--.*)")
    elif lang in _BLOCK:
        parts.append(r"(?P<com>//.*)" if lang != "css" else r"(?P<com>(?!))")
        parts.append(r"(?P<blk>/\*)")
    if lang == "py":
        parts.append(r'(?P<tri>[rbfuRBFU]{0,2}(?:"""|\'\'\'))')
    if lang in ("js", "go"):
        parts.append(r"(?P<tick>`)")
    if lang in ("rust", "c", "java"):
        # 单引号只当字符字面量，免得 Rust 的生命周期 'a 把后半行吃掉
        parts.append(r"(?P<str>" + _DQ + r"|'(?:[^'\\]|\\.)')")
    else:
        parts.append(r"(?P<str>" + _DQ + "|" + _SQ + ")")
    parts.append(r"(?P<deco>@" + _WORD + ")" if lang in ("py", "java", "swift", "js") else r"(?P<deco>(?!))")
    if lang == "sh":
        parts.append(r"(?P<var>\$\{[^}]*\}|\$[\w@*#?!$-])")
    parts.append(r"(?P<num>" + (r"#[0-9a-fA-F]{3,8}\b|" if lang == "css" else "") + _NUM + ")")
    parts.append(r"(?P<word>" + (r"-{0,2}[A-Za-z_][\w-]*" if lang == "css" else _WORD) + ")")
    return re.compile("|".join(parts))


_RE_CACHE = {}


def _word_style(line, m, lang):
    w = m.group()
    low = w.lower() if lang == "sql" else w
    if low in _KW.get(lang, ()):
        return "violet"
    rest = line[m.end():]
    if lang == "css":
        return "cyan" if re.match(r"\s*:(?!:)", rest) else "normal"
    if rest.startswith("("):
        return "cyan"
    if w[0].isupper() and any(c.islower() for c in w):
        return "cyan"
    return "normal"


def _scan(line, lang, state):
    """逐词上色一行；state 是还没结束的多行注释或字符串的收尾标记和样式。"""
    out, pos = [], 0
    rx = _RE_CACHE.get(lang)
    if rx is None:
        rx = _RE_CACHE[lang] = _code_re(lang)
    while pos < len(line) or state:
        if state:
            end, st = state
            j = line.find(end, pos)
            if j < 0:
                out.append((line[pos:], st))
                return _merge(out), state
            out.append((line[pos:j + len(end)], st))
            pos, state = j + len(end), None
            continue
        m = rx.search(line, pos)
        if not m:
            out.append((line[pos:], "normal"))
            break
        out.append((line[pos:m.start()], "normal"))
        kind, tok = m.lastgroup, m.group()
        pos = m.end()
        if kind == "com":
            out.append((tok, "dim"))
        elif kind == "blk":
            out.append((tok, "dim"))
            state = ("*/", "dim")
        elif kind == "tri":
            out.append((tok, "done"))
            state = (tok[-3:], "done")
        elif kind == "tick":
            out.append((tok, "done"))
            state = ("`", "done")
        elif kind == "str":
            out.append((tok, "done"))
        elif kind == "num":
            out.append((tok, "warn"))
        elif kind == "deco":
            out.append((tok, "violet"))
        elif kind == "var":
            out.append((tok, "cyan"))
        else:
            out.append((tok, _word_style(line, m, lang)))
    return _merge(out), state


_JSON_RE = re.compile(r'(?P<key>"(?:[^"\\]|\\.)*"(?=\s*:))|(?P<str>"(?:[^"\\]|\\.)*"?)|(?P<lit>\b(?:true|false|null)\b)|(?P<num>-?\b\d[\d.eE+-]*)')
_JSON_ST = {"key": "cyan", "str": "done", "lit": "violet", "num": "warn"}
_HTML_RE = re.compile(r"(?P<com><!--.*?(?:-->|$))|(?P<tag></?[\w:-]+|/?>)|(?P<str>" + _DQ + r")|(?P<attr>[\w:@-]+(?==))")
_HTML_ST = {"com": "dim", "tag": "violet", "str": "done", "attr": "cyan"}
_KEY_RE = re.compile(r"^(\s*(?:- +)*)([\w.\"'/@$-][^:=#]*?)(\s*[:=])(?=\s|$)")


def _by_table(line, rx, table):
    out, pos = [], 0
    for m in rx.finditer(line):
        out.append((line[pos:m.start()], "normal"))
        out.append((m.group(), table[m.lastgroup]))
        pos = m.end()
    out.append((line[pos:], "normal"))
    return _merge(out)


def _scan_keyed(line, lang):
    """yaml、toml：键青色，其余按普通规则。"""
    if lang == "toml" and re.match(r"^\s*\[.*\]\s*$", line):
        return [(line, "violet")]
    m = _KEY_RE.match(line)
    if not m:
        return _scan(line, lang, None)[0]
    rest, _ = _scan(line[m.end():], lang, None)
    rest = [(t, "violet") if t.strip() in ("true", "false", "null", "yes", "no") else (t, s) for t, s in rest]
    return _merge([(m.group(1), "dim"), (m.group(2), "cyan"), (m.group(3), "dim")] + rest)


def _scan_md(line, fenced):
    s = line.lstrip()
    if s.startswith(("```", "~~~")):
        return [(line, "dim")], not fenced
    if fenced:
        return [(line, "done")], fenced
    if s.startswith("#"):
        return [(line, "bold")], fenced
    if s.startswith((">", "---")):
        return [(line, "dim")], fenced
    out, pos = [], 0
    for m in re.finditer(r"(?P<code>`[^`]+`)|(?P<bold>\*\*[^*]+\*\*)|(?P<link>https?://\S+)|(?P<bul>^\s*(?:[-*+]|\d+\.)(?=\s))", line):
        out.append((line[pos:m.start()], "normal"))
        out.append((m.group(), {"code": "done", "bold": "bold", "link": "accent", "bul": "violet"}[m.lastgroup]))
        pos = m.end()
    out.append((line[pos:], "normal"))
    return _merge(out), fenced


def code_lines(text, lang):
    """整段代码 → 每行一组 spans；认不出语言的原样返回。"""
    out, state, fenced = [], None, False
    for raw in str(text or "").split("\n"):
        line = raw.rstrip("\r").replace("\t", "    ")
        if not lang or len(line) > MAX_CODE_LINE:
            out.append([(line, "normal")] if line else [])
        elif lang == "json":
            out.append(_by_table(line, _JSON_RE, _JSON_ST))
        elif lang == "html":
            out.append(_by_table(line, _HTML_RE, _HTML_ST))
        elif lang == "md":
            spans, fenced = _scan_md(line, fenced)
            out.append(spans)
        elif lang in ("yaml", "toml"):
            out.append(_scan_keyed(line, lang))
        elif lang == "diff":
            out.append(diff_line(line))
        else:
            spans, state = _scan(line, lang, state)
            out.append(spans)
    return out


# ---------- 命令 ----------

_SH_RE = re.compile(
    r"(?P<sq>'[^']*'?)|(?P<dq>\"(?:[^\"\\]|\\.)*\"?)|(?P<esc>\\.)|(?P<var>\$\([^()]*\)|\$\{[^}]*\}|\$[\w@*#?!$-])"
    r"|(?P<op>&&|\|\||;;|\|&?|;|&(?!>|\d))|(?P<red>\d?>>?&?\d?|<<?-?|&>)|(?P<ws>[ \t]+)|(?P<word>[^\s'\"\\$|;&<>]+)|(?P<any>.)"
)
_ENV_RE = re.compile(r"^[A-Za-z_]\w*=")
_KEEP_CMD = ("sudo", "env", "time", "nice", "nohup", "exec", "command", "xargs", "then", "do", "else", "if", "while", "!", "{", "(")


def split_command(cmd):
    """把一长串命令按 &&、||、; 拆成几行，管道和引号里的不拆；带换行或 heredoc 的保持原样。"""
    s = str(cmd or "").strip("\n")
    if "\n" in s.strip():
        return s.split("\n")
    out, cur, depth = [], "", 0
    for m in _SH_RE.finditer(s.strip()):
        tok = m.group()
        cur += tok
        if m.lastgroup == "word":
            if tok in ("for", "while", "until", "if", "case", "{") or tok.startswith("("):
                depth += 1
            elif tok in ("done", "fi", "esac", "}") or (tok.endswith(")") and depth):
                depth = max(0, depth - 1)
        elif m.lastgroup == "op" and depth == 0 and tok in ("&&", "||", ";"):
            out.append(cur.strip())
            cur = ""
    if cur.strip():
        out.append(cur.strip())
    return [out[0]] + ["  " + x if out[i].endswith(("&&", "||")) else x for i, x in enumerate(out[1:])] if out else []


def command_lines(cmd):
    """命令 → 拆行并上色：程序名紫、参数青、字符串绿、连接符灰。"""
    rows, heredoc = [], ""
    for line in split_command(cmd):
        line = line.replace("\t", "    ")
        if heredoc:
            rows.append([(line, "dim" if line.strip() == heredoc else "done")] if line else [])
            if line.strip() == heredoc:
                heredoc = ""
            continue
        m = re.search(r"<<-?\s*(['\"]?)(\w+)\1", line)
        if m:
            heredoc = m.group(2)
        spans, want_cmd = [], True
        if line.lstrip().startswith("#"):
            rows.append([(line, "dim")])
            continue
        for m in _SH_RE.finditer(line):
            kind, tok = m.lastgroup, m.group()
            if kind == "ws":
                spans.append((tok, "normal"))
                continue
            if kind in ("op", "red"):
                spans.append((tok, "dim"))
                want_cmd = want_cmd or kind == "op"
                continue
            if kind == "word" and want_cmd and _ENV_RE.match(tok):
                spans.append((tok, "warn"))
                continue
            if kind == "word" and want_cmd:
                spans.append((tok, "violet"))
                want_cmd = tok in _KEEP_CMD
                continue
            want_cmd = False
            if kind in ("sq", "dq"):
                spans.append((tok, "done"))
            elif kind == "var":
                spans.append((tok, "cyan"))
            elif kind == "word" and tok.startswith("-"):
                spans.append((tok, "cyan"))
            else:
                spans.append((tok, "normal"))
        rows.append(_merge(spans))
    return rows


# ---------- 差异 ----------

def diff_line(line):
    if line.startswith(("+++", "---", "diff ", "index ", "new file", "deleted file", "similarity", "rename ")):
        return [(line, "dim")]
    if line.startswith("@@"):
        return [(line, "accent")]
    if line.startswith("+"):
        return [(line, "done")]
    if line.startswith("-"):
        return [(line, "failed")]
    return [(line, "normal")] if line else []


_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@ ?(.*)$")


def diff_stat(text):
    add = sub = 0
    for line in str(text or "").split("\n"):
        if line.startswith("+") and not line.startswith("+++"):
            add += 1
        elif line.startswith("-") and not line.startswith("---"):
            sub += 1
    return add, sub


def diff_rows(text, path=""):
    """统一差异 → [(行号, 标记, spans)]；没变的行按语言上色，增删整行绿红。标记为 @ 的是段落分隔。"""
    lang = lang_for_path(path)
    rows, old, new = [], 0, 0
    for line in str(text or "").split("\n"):
        if line.startswith(("---", "+++")) and not rows:
            continue
        m = _HUNK_RE.match(line)
        if m:
            old, new = int(m.group(1)), int(m.group(2))
            rows.append(("", "@", [(m.group(3).strip(), "dim")] if m.group(3).strip() else []))
            continue
        body = line[1:].replace("\t", "    ")
        if line.startswith("+"):
            rows.append((new, "+", [(body, "done")]))
            new += 1
        elif line.startswith("-"):
            rows.append((old, "-", [(body, "failed")]))
            old += 1
        elif line.startswith(" "):
            rows.append((new, " ", code_lines(body, lang)[0]))
            old += 1
            new += 1
    return rows


# ---------- 命令输出 ----------

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][A-Z0-9]|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BAD_LINE = re.compile(
    r"^\s*(?:FAIL|FAILED|ERROR|ERR!|FATAL|panic:|fatal:|error(?:\[\w+\])?:|Error:|\w*(?:Error|Exception):|✗|✕|✖|×|--- FAIL|not ok\b)"
    r"|:\s*(?:fatal )?error:|\bcommand not found\b|\bNo such file or directory\b|\bPermission denied\b"
)
_OUT_RE = re.compile(
    r"(?P<url>https?://[^\s\"')\]>]+)"
    r"|(?P<loc>(?:[\w.@~+-]*/)*[\w.@+-]+\.[A-Za-z]{1,5}:\d+(?::\d+)?)"
    r"|(?P<bad>\b[1-9]\d* (?:failed|failures?|errors?)\b|\b(?:FAIL|FAILED|ERROR)\b|[✗✕✖])"
    r"|(?P<warn>\b(?:WARN|WARNING|warning)\b:?|\b[1-9]\d* (?:warnings?|skipped)\b|⚠)"
    r"|(?P<good>\b\d+ (?:passed|successful)\b|\b(?:PASS|PASSED)\b|^ok\b|\bOK$|[✓✔]|--- PASS)"
    r"|(?P<ts>^\[?\d{4}-\d\d-\d\d[T ]\d\d:\d\d:\d\d[.,\dZ+:-]*\]?|^\[?\d\d:\d\d:\d\d(?:\.\d+)?\]?)"
    r"|(?P<q>\"[^\"]{1,80}\")"
    r"|(?P<num>(?<![\w./-])\d+(?:\.\d+)?(?:ms|s|m|KB|MB|GB|kB|B|%)(?![\w/]))"
)
_OUT_ST = {"url": "accent", "loc": "cyan", "bad": "failed", "warn": "warn", "good": "done", "ts": "dim", "q": "done", "num": "warn"}


def strip_ansi(text):
    """去掉颜色码等控制字符；\r 覆盖的进度行只留最后一次。"""
    s = _ANSI_RE.sub("", str(text or "").replace("\r\n", "\n"))
    return "\n".join(line.rstrip("\r").rsplit("\r", 1)[-1] for line in s.split("\n"))


def output_lines(text):
    """命令输出 → 每行一组 spans。整段是 JSON 就排版后上色，像差异就按差异上色，其余标出对错、位置和耗时。"""
    s = strip_ansi(text).strip("\n")
    if not s.strip():
        return []
    head = s.lstrip()[:1]
    if head in "{[" and len(s) < 200000:
        try:
            return code_lines(json.dumps(json.loads(s), ensure_ascii=False, indent=2), "json")
        except ValueError:
            pass
    lines = s.split("\n")
    is_diff = any(x.startswith("diff --git ") or _HUNK_RE.match(x) for x in lines[:40])
    out = []
    for line in lines:
        line = line.replace("\t", "    ").rstrip()
        if not line:
            out.append([])
        elif is_diff:
            out.append(diff_line(line))
        elif len(line) > MAX_CODE_LINE:
            out.append([(line, "normal")])
        elif _BAD_LINE.search(line):
            out.append(_merge([(t, "cyan" if st == "cyan" else "failed") for t, st in _by_table(line, _OUT_RE, _OUT_ST)]))
        elif re.match(r"^\s*(?:\$|>|\+) \S", line):
            out.append([(line, "violet")])
        else:
            out.append(_by_table(line, _OUT_RE, _OUT_ST))
    return out


_HIT_SPLIT = re.compile(r"^(\s*\d+)([:-])( ?)(.*)$")
_FAST_HEAD = re.compile(r"^## (?:Slice|Outline): (.+?)(?: \(\d+ lines\))?$")


def _patterns_re(patterns):
    words = [str(p) for p in patterns if p]
    for src in ("|".join(f"(?:{p})" for p in words), "|".join(re.escape(p) for p in words)) if words else ():
        try:
            return re.compile(src, re.I)
        except re.error:
            continue
    return None


def _mark_hits(body, rx):
    spans, pos = [], 0
    for h in rx.finditer(body) if rx else ():
        if h.end() > h.start():
            spans += [(body[pos:h.start()], "normal"), (h.group(), "warn")]
            pos = h.end()
    return spans + [(body[pos:], "normal")]


def tool_lines(text, patterns=()):
    """查找、读片段、批量检查这几个工具的输出：小标题加粗，文件名青色，行号灰色，命中的词或代码上色。"""
    rx, lang, out = _patterns_re(patterns), "", []
    for line in strip_ansi(text).strip("\n").split("\n"):
        line = line.replace("\t", "    ").rstrip()
        if not line:
            out.append([])
            continue
        m = _FAST_HEAD.match(line)
        if m:
            lang = lang_for_path(m.group(1))
            out.append([(line[3:], "bold")])
            continue
        if line.startswith("## "):
            head = line[3:]
            st = "done" if head.startswith("[PASS") else ("failed" if head.startswith(("[FAIL", "[ERROR", "[TIMEOUT")) else "bold")
            lang = ""
            out.append([(head, st)])
            continue
        if line.startswith("--- L"):
            out.append([(line, "dim")])
            continue
        if line.startswith("$ "):
            out.append([("$ ", "dim"), *command_lines(line[2:])[0]])
            continue
        m = _HIT_SPLIT.match(line)
        if m:
            body = _mark_hits(m.group(4), rx) if rx else code_lines(m.group(4), lang)[0]
            out.append(_merge([(m.group(1) + m.group(2) + m.group(3), "dim"), *body]))
            continue
        m = re.match(r"^((?:[\w.@~+-]*/)*[\w.@+-]+)([:-])(\d+)([:-])(.*)$", line)
        if m:
            out.append(_merge([(m.group(1), "cyan"), (m.group(2) + m.group(3) + m.group(4), "dim"), *_mark_hits(m.group(5), rx)]))
        elif re.match(r"^(?:[\w.@~+-]*/)*[\w.@+-]+$", line) and ("." in line or "/" in line):
            out.append([(line, "cyan")])
        elif rx and rx.search(line):
            out.append(_merge(_mark_hits(line, rx)))
        else:
            out.append((output_lines(line) or [[]])[0])
    return out
