"""一批任务现在真正在跑的程序：进程、CPU、内存、开了多久、监听端口和所在目录。只看不动。"""
import os
import re
import subprocess

import activity


_WRAPPER = re.compile(r"^\S*/time -l -o \S*agy-heavy")
_APP = re.compile(r"^/.*?/([^/]+)\.app/Contents/.*?(?=\s--?\w|$)")
_SHELL_SCRIPT = re.compile(r"^(?:\S*/)?(?:zsh|bash|sh)\s+(?!-)(\S*/)([^\s/]+)(?=\s|$)")


def _run(args, timeout):
    try:
        r = subprocess.run(args, capture_output=True, timeout=timeout)
        return r.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.SubprocessError):
        return ""


def etime_sec(text):
    """ps 的 etime（[[天-]时:]分:秒）→ 秒。"""
    day, _, rest = str(text).rpartition("-")
    try:
        sec = 0
        for part in rest.split(":"):
            sec = sec * 60 + int(part)
        return sec + int(day or 0) * 86400
    except ValueError:
        return 0


def parse_ps(out):
    """ps 输出 → {进程号: {...}}。"""
    rows = {}
    for line in out.splitlines():
        p = line.split(None, 6)
        if len(p) < 7:
            continue
        try:
            pid = int(p[0])
            rows[pid] = {
                "pid": pid, "ppid": int(p[1]), "pgid": int(p[2]), "cpu": float(p[3].replace(",", ".")),
                "rss": int(p[4]) * 1024, "sec": etime_sec(p[5]), "cmd": p[6].strip(),
            }
        except ValueError:
            continue
    return rows


def tree(rows, root):
    """root 下面的进程，按父子顺序排好并带上层级；常驻插件（连同它的子进程）不算。"""
    kids = {}
    for r in rows.values():
        kids.setdefault(r["ppid"], []).append(r["pid"])
    if root not in rows:
        return []
    out, seen = [], {root}

    def walk(pid, depth):
        for k in sorted(kids.get(pid, [])):
            if k in seen:
                continue
            seen.add(k)
            if activity.is_resident_plugin(rows[k]["cmd"]) or rows[k]["cmd"].startswith("("):
                continue
            if _WRAPPER.search(rows[k]["cmd"]):
                walk(k, depth)  # agy-heavy 用来计内存的一层，列出来只是噪音
                continue
            out.append(dict(rows[k], depth=depth))
            walk(k, depth + 1)

    walk(root, 0)
    # 进程组里父进程已经退出的（放到后台的服务）也算这批的
    if rows[root]["pgid"] == root:
        for pid in sorted(p for p, r in rows.items() if r["pgid"] == root and p not in seen):
            if pid not in seen and not activity.is_resident_plugin(rows[pid]["cmd"]):
                seen.add(pid)
                out.append(dict(rows[pid], depth=0))
                walk(pid, 1)
    return out


def parse_lsof(out):
    """lsof -F pfn → ({进程号: [监听地址]}, {进程号: 目录})。"""
    ports, cwds, pid, fd = {}, {}, 0, ""
    for line in out.splitlines():
        tag, val = line[:1], line[1:]
        if tag == "p":
            pid = int(val) if val.isdigit() else 0
        elif tag == "f":
            fd = val
        elif tag == "n" and pid:
            if fd == "cwd":
                cwds[pid] = val
            else:
                addr = val.replace("[::1]", "localhost").replace("127.0.0.1", "localhost")
                port = addr.rsplit(":", 1)[-1]
                if port.isdigit() and port not in [a.rsplit(":", 1)[-1] for a in ports.get(pid, [])]:
                    ports.setdefault(pid, []).append(addr)
    return ports, cwds


def snapshot(rec, prev=()):
    """一批的进程列表；已经结束或看不到进程表时返回空列表。prev 是上一次的结果：机器忙、lsof 没查完时沿用它的端口和目录。"""
    root = str(rec.get("agy_pid") or "")
    if not root.isdigit():
        root = str(rec.get("pid") or "")
    if not root.isdigit():
        return []
    rows = parse_ps(_run(["ps", "-axww", "-o", "pid=,ppid=,pgid=,%cpu=,rss=,etime=,args="], 20))
    out = tree(rows, int(root))
    if not out:
        return []
    pids = ",".join(str(r["pid"]) for r in out)
    old = {r["pid"]: r for r in prev or ()}
    cwds = parse_lsof(_run(["lsof", "-a", "-d", "cwd", "-p", pids, "-Fpfn"], 20))[1]
    ports = parse_lsof(_run(["lsof", "-nP", "-a", "-p", pids, "-iTCP", "-sTCP:LISTEN", "-Fpfn"], 20))[0]
    for r in out:
        was = old.get(r["pid"]) or {}
        r["cwd"] = cwds.get(r["pid"]) or was.get("cwd", "")
        # 目录查到了就说明 lsof 是好的，这时没有端口就是真的没在监听
        r["ports"] = ports.get(r["pid"]) or ([] if cwds else was.get("ports", []))
    return out


def mem_text(n):
    mb = n / 1048576.0
    if mb >= 1024:
        return f"{mb / 1024:.1f} GB"
    return f"{mb:.0f} MB" if mb >= 1 else "<1 MB"


def tidy(cmd, cwd=""):
    """命令写短一点：程序只留名字，所在目录下的路径写相对的，别处的长路径只留文件名。"""
    s = str(cmd)
    m = _APP.match(s)
    if m:
        s = m.group(1) + s[m.end():]
    else:
        m = _SHELL_SCRIPT.match(s)
        if m:
            s = m.group(2) + s[m.end():]
        else:
            head, sep, rest = s.partition(" ")
            s = (os.path.basename(head) or head) + sep + rest
    if len(cwd) > 1:
        s = s.replace(cwd.rstrip("/") + "/", "")
    s = re.sub(r"(?<=\s)(?:~|/[^\s/]+)/(?:[^\s/]+/)+(?=[^\s/]+)", "…/", s)
    return s.replace(os.path.expanduser("~") + "/", "~/")
