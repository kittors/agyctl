"""设计稿标记 → 逐格 (字符, 样式)。每行内容宽 110 列；120 列窗口左边距 5。
{x|文字} 上色；@N@ 补空格到第 N 列；>> 后面的靠右；--- 是整行分隔线。没上色的是 normal。"""
import re, sys, unicodedata
STY = {"a":"accent","A":"accent_bold","B":"btn_active","d":"dim","D":"bold_dim","w":"white","y":"warn","g":"done","r":"failed","v":"violet","c":"cyan","l":"line"}
W = 110
def cw(ch): return 2 if unicodedata.east_asian_width(ch) in "WF" else 1
def spans(s):
    for m in re.finditer(r"\{([a-zA-Z])\|([^}]*)\}|@(\d+)@|([^{@]+)", s):
        if m[1]: yield STY[m[1]], m[2]
        elif m[3]: yield None, int(m[3])
        else: yield "normal", m[4]
def cells(s):
    out = []
    for st, v in spans(s):
        if st is None:
            assert v >= len(out), (s, v, len(out)); out += [(" ", "normal")] * (v - len(out))
        else:
            for ch in v: out += [(ch, st)] + ([("", st)] if cw(ch) == 2 else [])
    return out
def parse(path):
    rows = []
    for ln in open(path, encoding="utf-8").read().rstrip("\n").split("\n"):
        if ln == "---": rows.append([("─", "line")] * W); continue
        l, _, r = ln.partition(">>"); a, b = cells(l), cells(r)
        assert len(a) + len(b) <= W, (len(a) + len(b), ln)
        rows.append(a + [(" ", "normal")] * (W - len(a) - len(b)) + b)
    return rows
if __name__ == "__main__":
    for p in sys.argv[1:]:
        rows = parse(p); print(p, len(rows), "行")
        for r in rows: print("".join(c for c, _ in r).rstrip())
