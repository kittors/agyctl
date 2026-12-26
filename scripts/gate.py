"""自适应重活准入模块（纯标准库，不常驻，兼容 Python 3.9）。

每条 agy-heavy 在 $AGY_HOME/heavy/ 放一张票（w.<20 位纳秒>.<pid>），自己轮询；
只有队首在 flock(.gate) 里采样信号、调 decide()，过了当前档位的阈值才放行（原子改名为 r.*）。
刚开跑不到 20 秒的重活按历史峰值（没有则 500 MB）做内存预留，不再靠固定冷却间隔。
第 1 个重活沿用旧规矩保底；第 2 个起按档位加；--solo 最多等 60 秒且不拦别人。
旧 heavy.lock 的活持有者算 1 个在跑，不创建也不删除 heavy.lock。

直接运行：
  python3 -I gate.py enter <pid> [--solo] <说明>
  python3 -I gate.py leave <pid>
  python3 -I gate.py forks <workers 的值>
  python3 -I gate.py quota-note <日志> [--rec <登记>] [--model <模型>]
  python3 -I gate.py quota-wait <pid> [<登记>]
  python3 -I gate.py quota-clear
"""
import ctypes
import datetime
import errno
import fcntl
import json
import math
import os
import re
import shlex
import signal
import subprocess
import sys
import time
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cmdparse  # noqa: E402
import session  # noqa: E402
import settings  # noqa: E402

MODES = {
    "gentle": {
        "label": "gentle", "r": 0.66, "load": 0.60, "swap": 1.0,
        "floor": 1, "cpu_idle": 0.40,
        "warn_cap": 0, "warn_r": 1.0, "warn_load": 0.0, "warn_swap": 0.0,
    },
    "balanced": {
        "label": "balanced", "r": 0.50, "load": 1.2, "swap": 3.0,
        "floor": 2, "cpu_idle": 0.25,
        "warn_cap": 2, "warn_r": 0.50, "warn_load": 1.2, "warn_swap": 1.0,
    },
    "extreme": {
        "label": "extreme", "r": 0.40, "load": 2.5, "swap": 10.0,
        "floor": 3, "cpu_idle": 0.10,
        "warn_cap": 5, "warn_r": 0.40, "warn_load": 2.5, "warn_swap": 1.0,
    },
}
DEFAULT_MODE = "balanced"
WAIT_PREFIX = "w."
RUN_PREFIX = "r."
DEFAULT_POLL = 2.0
FAST_POLL = 0.5
FAST_POLL_RANK = 5
DEFAULT_EST_MEM_BYTES = 500 * 1024 * 1024
MEM_RESERVE_SEC = 20.0
DEFAULT_STUCK_SEC = 180.0
DEFAULT_STUCK_CPU = 1.0
DEFAULT_SOLO_STARVE_SEC = 60.0
ALWAYS_HEAVY = frozenset({"go", "mygo", "cargo", "swift", "xcodebuild", "make", "docker"})
LIGHT_MAX_MEM_BYTES = 400 * 1024 * 1024
LIGHT_MAX_CPU_RATIO = 1.5
LITE_WINDOW_SEC = 30.0  # 在跑的重活连续这么久都很轻，就不再占名额
LITE_MAX_NEW_PROCS = 3  # 不停起新进程的（编译、整套测试）看不准用量，照占名额
COST_MAX_RUNS = 10
COST_MAX_ENTRIES = 500
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$", re.S)
_WRAPPER_SKIP = frozenset({"agy-heavy", "nohup", "time", "exec", "sudo", "command"})
_SHELL_NAMES = frozenset({"sh", "bash", "zsh"})
_PREFIX_SKIP = frozenset({"cd", "export", "set", "unset", "source", ".", "true", "umask", "mkdir", "sleep"})
QUOTA_RE = re.compile(
    r"RESOURCE_EXHAUSTED|quota|\b429\b|exhausted your capacity|rate.?limit|usage limit",
    re.I,
)
NET_ERR_RE = re.compile(
    r"no such host|temporary failure in name resolution|name or service not known|"
    r"connection reset|connection refused|connection aborted|broken pipe|"
    r"network is unreachable|network is down|i/o timeout|timed? ?out|"
    r"deadline exceeded|unexpected eof|\beof\b|tls handshake|stream error|"
    r"bad gateway|gateway timeout|dial tcp|lookup [^:\n]+:|service unavailable",
    re.I,
)
# 开跑时断网，agy 取不到账号和模型列表，会报成「这个模型不支持 effort」。真填错模型时没有前面那句 auto 不可用
NET_BLIND_RE = re.compile(r"--mode auto is not available.*--effort is not supported for model", re.S)
NET_RETRYABLE_RE = re.compile(r'"?retryable"?\s*:\s*true\b', re.I)
NET_POLL_SEC = 15.0
NET_WAIT_MAX_SEC = 15 * 60.0
NET_MAX_RETRIES = 3
NET_CHECK_HOSTS = ("oauth2.googleapis.com", "generativelanguage.googleapis.com")
BACKOFF_STEPS = (120, 240, 480, 960, 1800)  # 2, 4, 8, 16, 30 分钟
MAX_BACKOFF = 6 * 3600
QUOTA_HALF_WINDOW = 1800
QUOTA_STREAK_WINDOW = 3600


def normalize_mode(value):
    """把档位名规整为 gentle/balanced/extreme；不认识返回 None。"""
    if value is None:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    low = raw.lower()
    if low in MODES:
        return low
    return None


def _read_machine_raw(key, home=None, env=None):
    """整机设置读取：环境变量 > 全机设置文件（不认项目 config.zsh）。"""
    cur_env = os.environ if env is None else env
    val = cur_env.get(key)
    if val is not None and str(val).strip():
        return str(val).strip()
    path = settings.settings_path(home)
    try:
        with open(path, encoding="utf-8") as f:
            for line in f.read().splitlines():
                s = line.strip()
                if not s or s.startswith("#"):
                    continue
                k, sep, v = line.partition("=")
                if sep and k.strip() == key and "\x00" not in v and v.strip():
                    return v.strip()
    except OSError:
        pass
    return ""


def current_mode(home=None, env=None):
    """每轮现读整机 mode 设置，返回 (mode_key, mode_dict)。"""
    key = normalize_mode(_read_machine_raw("AGY_MODE", home=home, env=env)) or DEFAULT_MODE
    return key, MODES[key]


def current_heavy_setting(home=None, env=None):
    """每轮现读整机 heavy 设置，返回 'auto' 或 settings.HEAVY_RANGE 内的整数。"""
    raw = _read_machine_raw("AGY_HEAVY_MAX", home=home, env=env)
    if not raw or raw.lower() == "auto":
        return "auto"
    if re.fullmatch(r"[0-9]+", raw):
        n = int(raw)
        lo, hi = settings.HEAVY_RANGE
        if lo <= n <= hi:
            return n
    return "auto"


def current_solo_wait(home=None, env=None):
    """每轮现读独占等待秒数：测试变量 AGY_GATE_SOLO_STARVE_SEC 优先，其次 AGY_SOLO_WAIT，默认 60 秒。"""
    cur_env = os.environ if env is None else env
    raw_test = str(cur_env.get("AGY_GATE_SOLO_STARVE_SEC", "")).strip()
    if raw_test:
        try:
            val = float(raw_test)
            if math.isfinite(val) and val >= 0:
                return val
        except ValueError:
            pass
    raw = _read_machine_raw("AGY_SOLO_WAIT", home=home, env=env)
    if raw and raw.lower() != "auto" and re.fullmatch(r"[0-9]+", raw):
        n = int(raw)
        lo, hi = settings.SOLO_WAIT_RANGE
        if lo <= n <= hi:
            return float(n)
    return float(DEFAULT_SOLO_STARVE_SEC)


def current_mem_floor(home=None, env=None):
    """每轮现读内存余量下限（0.10..0.90）；auto 返回 None。"""
    raw = _read_machine_raw("AGY_MEM_FLOOR", home=home, env=env)
    if raw and raw.lower() != "auto" and re.fullmatch(r"[0-9]+", raw):
        n = int(raw)
        lo, hi = settings.MEM_FLOOR_RANGE
        if lo <= n <= hi:
            return float(n) / 100.0
    return None


def current_cpu_floor(home=None, env=None):
    """每轮现读 CPU 空闲下限（0.00..0.90）；auto 返回 None。"""
    raw = _read_machine_raw("AGY_CPU_FLOOR", home=home, env=env)
    if raw and raw.lower() != "auto" and re.fullmatch(r"[0-9]+", raw):
        n = int(raw)
        lo, hi = settings.CPU_FLOOR_RANGE
        if lo <= n <= hi:
            return float(n) / 100.0
    return None


def effective_thresholds(mode_key, home=None, env=None):
    """按当前档位并叠加全机阈值覆盖，返回独立的阈值字典。"""
    T = dict(MODES.get(normalize_mode(mode_key) or DEFAULT_MODE, MODES[DEFAULT_MODE]))
    mf = current_mem_floor(home=home, env=env)
    if mf is not None:
        T["r"] = mf
        T["warn_r"] = mf
    cf = current_cpu_floor(home=home, env=env)
    if cf is not None:
        T["cpu_idle"] = cf
    return T


def hardware():
    """读取本机 (逻辑核数, 内存 GB)。"""
    ncpu = os.cpu_count() or 4
    mem_gb = 16.0
    if sys.platform == "darwin":
        try:
            out = subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True, text=True, timeout=5,
            ).stdout.strip()
            if out.isdigit() and int(out) > 0:
                return int(ncpu), int(out) / float(1024 ** 3)
        except Exception:
            pass
    try:
        pages = os.sysconf("SC_PHYS_PAGES")
        pgsize = os.sysconf("SC_PAGE_SIZE")
        if pages > 0 and pgsize > 0:
            mem_gb = (pages * pgsize) / float(1024 ** 3)
    except (ValueError, OSError, AttributeError):
        pass
    return int(ncpu), mem_gb


def caps(mode, ncpu, mem_gb):
    """按档位和硬件计算 auto 上限：{'heavy': int, 'forks': int}。"""
    m = normalize_mode(mode) or DEFAULT_MODE
    c = max(1.0, float(ncpu))
    g = max(0.0, float(mem_gb))
    eps = 1e-9
    if m == "gentle":
        heavy = max(1, min(math.floor(c / 4.0 + eps), math.floor(g / 8.0 + eps)))
        fork_cap = 2
    elif m == "extreme":
        heavy = max(1, min(math.floor(c + eps), math.floor(g / 1.5 + eps)))
        fork_cap = 16
    else:
        heavy = max(1, min(math.floor(c / 2.0 + eps), math.floor(g / 3.0 + eps)))
        fork_cap = max(1, min(4, math.floor(c / 2.0 + eps)))
    return {"heavy": int(heavy), "forks": int(fork_cap)}


def effective_heavy_cap(mode, hw, sample_dict=None, heavy_setting="auto"):
    """结合用户硬上限与假信号覆盖计算当前生效的重活上限。"""
    if heavy_setting != "auto":
        return int(heavy_setting)
    if sample_dict and sample_dict.get("cap") is not None:
        return max(1, int(sample_dict["cap"]))
    return caps(mode, hw[0], hw[1])["heavy"]


def parse_vm_stat(text):
    """解析 vm_stat 文本，返回 {'page_size': int, 'r': float|None, 'out_pages': int}。"""
    m = re.search(r"page size of\s+(\d+)\s+bytes", text)
    if m:
        page_size = int(m.group(1))
    else:
        try:
            page_size = int(os.sysconf("SC_PAGE_SIZE"))
        except (ValueError, OSError, AttributeError):
            page_size = 16384
    vals = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        k, _, rest = line.partition(":")
        num_m = re.match(r"\s*([0-9]+)", rest)
        if num_m:
            vals[k.strip().strip('"')] = int(num_m.group(1))
    free = vals.get("Pages free", 0)
    active = vals.get("Pages active", 0)
    inactive = vals.get("Pages inactive", 0)
    spec = vals.get("Pages speculative", 0)
    comp = vals.get("Pages occupied by compressor", 0)
    uncomp = free + active + inactive + spec
    denom = uncomp + comp
    r = (float(uncomp) / float(denom)) if denom > 0 else None
    out_pages = vals.get("Pageouts", 0) + vals.get("Swapouts", 0)
    return {"page_size": page_size, "r": r, "out_pages": out_pages}


def sample_swap_rate(prev, now_t, out_pages, page_size):
    """根据相邻两次采样计算换出速率（MB/s），返回 (rate_or_None, next_state)。"""
    cur = {"t": float(now_t), "pages": int(out_pages), "page_size": int(page_size), "rate": None}
    if not isinstance(prev, dict):
        return None, cur
    try:
        pt = float(prev["t"])
        pp = int(prev["pages"])
    except (KeyError, TypeError, ValueError):
        return None, cur
    dt = float(now_t) - pt
    if dt <= 0 or dt > 120 or int(out_pages) < pp:
        return None, cur
    if dt < 0.5:
        old_rate = prev.get("rate")
        return (float(old_rate) if old_rate is not None else None), prev
    rate = (int(out_pages) - pp) * int(page_size) / float(1024 * 1024) / dt
    cur["rate"] = rate
    return rate, cur


def _read_pressure_level():
    if sys.platform != "darwin":
        return None
    try:
        out = subprocess.run(
            ["sysctl", "-n", "kern.memorystatus_vm_pressure_level"],
            capture_output=True, text=True, timeout=5,
        ).stdout.strip()
        if out.isdigit():
            return int(out)
    except Exception:
        pass
    return None


def read_cpu_ticks():
    """macOS 通过 ctypes 调 host_statistics 读取累计 (user, system, idle, nice) 计数；失败或非 macOS 返回 None。"""
    if sys.platform != "darwin":
        return None
    try:
        libc = ctypes.CDLL("/usr/lib/libc.dylib")
        libc.mach_host_self.restype = ctypes.c_uint
        libc.mach_task_self.restype = ctypes.c_uint
        libc.mach_port_deallocate.argtypes = [ctypes.c_uint, ctypes.c_uint]
        libc.mach_port_deallocate.restype = ctypes.c_int
        libc.host_statistics.argtypes = [
            ctypes.c_uint, ctypes.c_int,
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
        ]
        libc.host_statistics.restype = ctypes.c_int
        info = (ctypes.c_uint * 4)()
        cnt = ctypes.c_uint(4)
        host = libc.mach_host_self()
        try:
            kr = libc.host_statistics(host, 3, info, ctypes.byref(cnt))
        finally:
            libc.mach_port_deallocate(libc.mach_task_self(), host)
        if kr != 0 or cnt.value < 4:
            return None
        return (int(info[0]), int(info[1]), int(info[2]), int(info[3]))
    except Exception:
        return None


def sample_cpu_idle(prev, now_t, ticks):
    """根据相邻两次 CPU 计数计算空闲比例（0..1），返回 (idle_or_None, next_state)。"""
    if not ticks or len(ticks) < 4:
        return None, prev
    cur_ticks = [int(x) for x in ticks[:4]]
    cur = {"t": float(now_t), "ticks": cur_ticks, "idle": None}
    if not isinstance(prev, dict):
        return None, cur
    try:
        pt = float(prev["t"])
        pticks = [int(x) for x in prev["ticks"][:4]]
    except (KeyError, TypeError, ValueError, IndexError):
        return None, cur
    if len(pticks) < 4:
        return None, cur
    dt = float(now_t) - pt
    if dt <= 0 or dt > 120 or any(b < a for a, b in zip(pticks, cur_ticks)):
        return None, cur
    if dt < 1.0:
        old_idle = prev.get("idle")
        return (float(old_idle) if old_idle is not None else None), prev
    deltas = [b - a for a, b in zip(pticks, cur_ticks)]
    total = sum(deltas)
    if total <= 0:
        return None, cur
    idle_ratio = float(deltas[2]) / float(total)
    cur["idle"] = idle_ratio
    return idle_ratio, cur


def _read_fake_sample(path):
    """读 AGY_GATE_FAKE 指向的 JSON。文件损坏或缺失时直接抛错，触发 heavy.sh 兜底。"""
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError("AGY_GATE_FAKE must contain a JSON object")
    ncpu_def, mem_def = hardware()
    out_mb = None if ("out_mb" in data and data["out_mb"] is None) else float(data.get("out_mb", 0.0))
    s = {
        "level": int(data.get("level", 1)),
        "r": float(data.get("r", 1.0)),
        "load": float(data.get("load", 0.0)),
        "out_mb": out_mb,
        "ncpu": int(data["ncpu"]) if data.get("ncpu") is not None else ncpu_def,
        "mem_gb": float(data["mem_gb"]) if data.get("mem_gb") is not None else mem_def,
    }
    if "cpu_idle" in data:
        s["cpu_idle"] = None if data["cpu_idle"] is None else float(data["cpu_idle"])
    if "cooldown" in data and data["cooldown"] is not None:
        s["cooldown"] = float(data["cooldown"])
    if "cap" in data and data["cap"] is not None:
        s["cap"] = int(data["cap"])
    return s


def sample(env=None):
    """采集一次本机或假信号。真实信号读不到时返回 None；假信号 JSON 坏时抛错。"""
    cur_env = os.environ if env is None else env
    fake_path = cur_env.get("AGY_GATE_FAKE", "").strip()
    if fake_path:
        return _read_fake_sample(fake_path)
    lv = _read_pressure_level()
    if lv is None:
        return None
    try:
        vm_out = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
        vs = parse_vm_stat(vm_out)
        load1 = os.getloadavg()[0]
    except Exception:
        return None
    if vs["r"] is None:
        return None
    ncpu, mem_gb = hardware()
    return {
        "level": lv,
        "r": vs["r"],
        "load": float(load1) / float(max(1, ncpu)),
        "cpu_ticks": read_cpu_ticks(),
        "out_pages": vs["out_pages"],
        "page_size": vs["page_size"],
        "ncpu": ncpu,
        "mem_gb": mem_gb,
    }


def _cpu_ok(T, s, running, is_warn=False):
    """保底数以内不看处理器；达到保底数后优先看真实空闲比例，取不到时退回负载规则。"""
    if running < int(T.get("floor", 1)):
        return True
    cpu_idle = s.get("cpu_idle")
    if cpu_idle is not None:
        return float(cpu_idle) >= float(T["cpu_idle"])
    limit = T["warn_load"] if is_warn else T["load"]
    return float(s["load"]) <= float(limit)


def decide(T, s, rate, running, solo_busy, me_solo, reserved_bytes, waited, cap,
           light=False, light_running=0, light_cap=None,
           solo_wait=DEFAULT_SOLO_STARVE_SEC, solo_elapsed=None):
    """准入纯函数：返回 (是否放行, 原因说明)。"""
    if s is None:
        return running == 0, ("no signals, single slot" if running != 0 else "")
    if s["level"] >= 4:
        return False, "memory pressure critical"
    if light:
        if rate is None or rate > T["swap"]:
            return False, "swapping"
        lcap = int(light_cap) if light_cap is not None else max(1, int(s.get("ncpu", 4)) * 3)
        if light_running >= lcap:
            return False, f"light at cap {lcap}"
        return True, ""
    if running == 0:
        tight = s["level"] >= 2 and waited < 600 and (rate is None or rate > 3)
        return not tight, ("memory tight and swapping" if tight else "")
    eff_solo = bool(me_solo) and (float(waited) < float(solo_wait))
    eff_solo_busy = bool(solo_busy) and (solo_elapsed is None or float(solo_elapsed) < float(solo_wait))
    if eff_solo or eff_solo_busy:
        return False, "exclusive job, waiting for running jobs"
    if running >= cap:
        return False, f"at cap {cap}"
    total_gb = float(s.get("mem_gb") or 16.0)
    total_bytes = total_gb * (1024.0 ** 3)
    res_ratio = (float(reserved_bytes) / total_bytes) if (total_bytes > 0 and reserved_bytes and reserved_bytes > 0) else 0.0
    eff_r = float(s["r"]) - res_ratio
    if s["level"] >= 2:
        warn_cap = int(T.get("warn_cap", 0))
        if warn_cap <= 0:
            return False, "memory pressure warning"
        if running >= warn_cap:
            return False, f"memory pressure warning (at cap {warn_cap})"
        if eff_r < T["warn_r"]:
            return False, "low memory headroom"
        if not _cpu_ok(T, s, running, is_warn=True):
            return False, "CPU busy"
        if rate is None or rate > T["warn_swap"]:
            return False, "swapping"
        return True, ""
    if eff_r < T["r"]:
        return False, "low memory headroom"
    if not _cpu_ok(T, s, running, is_warn=False):
        return False, "CPU busy"
    if rate is None or rate > T["swap"]:
        return False, "swapping"
    return True, ""


def heavy_dir(home=None):
    return os.path.join(settings.home_dir(home), "heavy")


def _split_shell_segments(script):
    """按引号外的 &&、||、;、| 切分 shell 字符串，返回 [(seg, sep), ...]。"""
    segs = []
    buf = []
    quote = ""
    esc = False
    i = 0
    n = len(script)
    while i < n:
        ch = script[i]
        if esc:
            buf.append(ch)
            esc = False
            i += 1
            continue
        if ch == "\\" and quote != "'":
            buf.append(ch)
            esc = True
            i += 1
            continue
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = ""
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if script[i:i + 2] in ("&&", "||"):
            segs.append(("".join(buf), script[i:i + 2]))
            buf = []
            i += 2
            continue
        if ch in (";", "|"):
            segs.append(("".join(buf), ch))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    segs.append(("".join(buf), ""))
    return segs


def _safe_shlex_split(text):
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _strip_env_tokens(tokens, depth=0):
    """剥掉命令开头的环境变量赋值和 env 参数，避免口令落盘。"""
    toks = list(tokens)
    i = 0
    while i < len(toks):
        tk = toks[i]
        if _ENV_ASSIGN_RE.match(tk):
            i += 1
            continue
        base = os.path.basename(tk)
        if base == "env":
            i += 1
            while i < len(toks):
                opt = toks[i]
                if opt in ("-i", "-0", "--ignore-environment", "--null"):
                    i += 1
                elif opt in ("-u", "--unset") and i + 1 < len(toks):
                    i += 2
                elif opt.startswith("--unset=") or _ENV_ASSIGN_RE.match(opt):
                    i += 1
                elif opt == "--":
                    i += 1
                    break
                else:
                    break
            continue
        break
    rest = toks[i:]
    if depth < 4 and len(rest) >= 3 and os.path.basename(rest[0]) in _SHELL_NAMES and rest[1] in ("-c", "-lc", "-ec"):
        cleaned_inner = _strip_shell_script(rest[2], depth=depth + 1)
        rest = [rest[0], rest[1], shlex.quote(cleaned_inner), *rest[3:]]
    return rest


def _strip_shell_script(script, depth=0):
    if depth > 4 or not script:
        return script
    parts = []
    for seg, sep in _split_shell_segments(script):
        toks = _safe_shlex_split(seg)
        cleaned = _strip_env_tokens(toks, depth=depth)
        if cleaned:
            parts.append(" ".join(cleaned))
        if sep:
            parts.append(f" {sep} ")
    return "".join(parts).strip()


def clean_cmd_text(argv):
    """把命令参数转为去掉环境变量赋值后的稳定文本（不含口令值）。"""
    if isinstance(argv, str):
        return _strip_shell_script(argv)
    cleaned = _strip_env_tokens(list(argv or ()))
    return " ".join(cleaned).strip()


def cost_key(root, argv):
    """生成 cost.json 的键：项目根目录 + 去掉环境变量赋值后的完整命令。"""
    cmd = clean_cmd_text(argv)
    if not cmd:
        return ""
    r = str(root or "").strip().rstrip("/")
    return f"{r}\t{cmd}"


def _iter_executables(tokens, depth=0):
    """提取命令行（含嵌套 shell -c）中各分段的可执行文件 basename。"""
    if depth > 4 or not tokens:
        return
    i = 0
    while i < len(tokens):
        tk = tokens[i]
        if _ENV_ASSIGN_RE.match(tk):
            i += 1
            continue
        base = os.path.basename(tk)
        if base == "env":
            i += 1
            while i < len(tokens):
                opt = tokens[i]
                if opt in ("-i", "-0", "--ignore-environment", "--null"):
                    i += 1
                elif opt in ("-u", "--unset") and i + 1 < len(tokens):
                    i += 2
                elif opt.startswith("--unset=") or _ENV_ASSIGN_RE.match(opt):
                    i += 1
                elif opt == "--":
                    i += 1
                    break
                else:
                    break
            continue
        if base in _WRAPPER_SKIP:
            i += 1
            while i < len(tokens) and tokens[i] in ("--solo", "--"):
                i += 1
            continue
        if base in _SHELL_NAMES and i + 2 < len(tokens) and tokens[i + 1] in ("-c", "-lc", "-ec"):
            for seg, _sep in _split_shell_segments(tokens[i + 2]):
                yield from _iter_executables(_safe_shlex_split(seg), depth=depth + 1)
            return
        if base in _PREFIX_SKIP:
            return
        yield base
        return


def is_always_heavy(argv):
    """命中编译器/构建工具黑名单时永远算重活。"""
    if isinstance(argv, str):
        for seg, _sep in _split_shell_segments(argv):
            for exe in _iter_executables(_safe_shlex_split(seg)):
                if exe in ALWAYS_HEAVY:
                    return True
        return False
    for exe in _iter_executables(list(argv or ())):
        if exe in ALWAYS_HEAVY:
            return True
    return False


def parse_time_output(text):
    """解析 /usr/bin/time -l -o 输出，返回 {'mem': int, 'cpu': float, 'wall': float} 或 None。"""
    if not text:
        return None
    mt = re.search(
        r"([0-9]+(?:\.[0-9]+)?)\s+real\s+([0-9]+(?:\.[0-9]+)?)\s+user\s+([0-9]+(?:\.[0-9]+)?)\s+sys",
        text,
    )
    mm = re.search(r"([0-9]+)\s+maximum resident set size", text)
    mf = re.search(r"([0-9]+)\s+peak memory footprint", text)  # 含被压缩的内存，内存紧时比上面那个大得多
    if not mt or not mm:
        return None
    try:
        wall = float(mt.group(1))
        cpu = float(mt.group(2)) + float(mt.group(3))
        mem = max(int(mm.group(1)), int(mf.group(1)) if mf else 0)
    except ValueError:
        return None
    if mem < 0 or cpu < 0 or wall < 0:
        return None
    return {"mem": mem, "cpu": cpu, "wall": wall}


def cost_path(home=None):
    return os.path.join(heavy_dir(home), "cost.json")


def _valid_cost_sample(rec):
    if not isinstance(rec, dict):
        return False
    for k in ("mem", "cpu", "wall"):
        v = rec.get(k)
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)) or float(v) < 0:
            return False
    return True


def load_cost(home=None):
    """读取 cost.json；文件缺失或损坏时返回空字典，绝不影响跑命令。"""
    data = _read_json(cost_path(home))
    if not isinstance(data, dict):
        return {}
    out = {}
    for k, v in data.items():
        if not isinstance(k, str) or not isinstance(v, dict):
            continue
        runs = v.get("runs")
        if not isinstance(runs, list):
            continue
        clean_runs = [r for r in runs if _valid_cost_sample(r)]
        if not clean_runs:
            continue
        try:
            ts = float(v.get("t", clean_runs[-1].get("t", 0.0)))
        except (TypeError, ValueError):
            ts = 0.0
        out[k] = {"t": ts, "runs": clean_runs[-COST_MAX_RUNS:]}
    return out


def record_cost(root, argv, sample_cost, home=None, now=None):
    """加锁原子更新 cost.json：每条留最近 10 次，最多 500 条按最近时间淘汰旧条目。"""
    key = cost_key(root, argv)
    if not key or not _valid_cost_sample(sample_cost):
        return False
    hdir = heavy_dir(home)
    os.makedirs(hdir, exist_ok=True)
    lock_path = os.path.join(hdir, ".cost.lock")
    cpath = cost_path(home)
    cur_t = float(time.time() if now is None else now)
    entry_sample = {
        "mem": int(sample_cost["mem"]),
        "cpu": round(float(sample_cost["cpu"]), 4),
        "wall": round(float(sample_cost["wall"]), 4),
        "t": cur_t,
    }
    try:
        with open(lock_path, "a+") as lk:
            fcntl.flock(lk.fileno(), fcntl.LOCK_EX)
            try:
                data = load_cost(home)
                prev = data.get(key)
                runs = list(prev["runs"]) if isinstance(prev, dict) else []
                runs.append(entry_sample)
                data[key] = {"t": cur_t, "runs": runs[-COST_MAX_RUNS:]}
                if len(data) > COST_MAX_ENTRIES:
                    ordered = sorted(data.items(), key=lambda kv: kv[1].get("t", 0.0))
                    data = dict(ordered[-COST_MAX_ENTRIES:])
                _atomic_write_json(cpath, data)
            finally:
                fcntl.flock(lk.fileno(), fcntl.LOCK_UN)
        return True
    except OSError:
        return False


def is_light_job(root, argv, solo=False, home=None, cost_data=None):
    """判断命令是否符合小活标准：未命中黑名单、非独占、且每一次历史记录都 <400MB 且 cpu/wall <1.5。"""
    if solo or is_always_heavy(argv):
        return False
    key = cost_key(root, argv)
    if not key:
        return False
    data = load_cost(home) if cost_data is None else cost_data
    entry = data.get(key) if isinstance(data, dict) else None
    if not isinstance(entry, dict):
        return False
    runs = entry.get("runs")
    if not isinstance(runs, list) or not runs:
        return False
    for r in runs:
        if not _valid_cost_sample(r):
            return False
        if float(r["mem"]) >= LIGHT_MAX_MEM_BYTES:
            return False
        if (float(r["cpu"]) / max(float(r["wall"]), 0.01)) >= LIGHT_MAX_CPU_RATIO:
            return False
    return True


def _parse_ticket_name(name):
    if not (name.startswith(WAIT_PREFIX) or name.startswith(RUN_PREFIX)):
        return None
    parts = name.split(".")
    if len(parts) != 3 or not parts[1].isdigit() or not parts[2].isdigit():
        return None
    return parts[0], int(parts[1]), parts[2]


def _read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _atomic_write_json(path, data):
    parent = os.path.dirname(path)
    base = os.path.basename(path)
    tmp = os.path.join(parent, f".{base}.{os.getpid()}.tmp")
    payload = json.dumps(data, ensure_ascii=False) + "\n"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(payload)
            f.flush()
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def _read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def _old_heavy_holder(home=None):
    """读取旧 heavy.lock 的活持有者，绝不创建或删除 heavy.lock。"""
    hl = os.path.join(settings.home_dir(home), "heavy.lock")
    pid = _read_text(os.path.join(hl, "pid"))
    if pid and session.alive(pid):
        return pid, _read_text(os.path.join(hl, "who"))
    return "", ""


def _old_heavy_started_at(home=None):
    hl = os.path.join(settings.home_dir(home), "heavy.lock")
    for p in (os.path.join(hl, "pid"), hl):
        try:
            return os.path.getmtime(p)
        except OSError:
            pass
    return time.time()


def _ticket_started_at(item):
    raw = item["data"].get("started_at")
    if raw is not None:
        try:
            val = float(raw)
            if math.isfinite(val) and val > 0:
                return val
        except (TypeError, ValueError):
            pass
    try:
        return os.path.getmtime(item["path"])
    except OSError:
        return float(item["ns"]) / 1e9


def _fmt_en_dur(sec):
    s = max(0, int(sec))
    if s < 60:
        return f"{s}s"
    m = s // 60
    if m < 60:
        return f"{m}m"
    h, m = divmod(m, 60)
    return f"{h}h{m}m" if m else f"{h}h"


def _clip_width(text, max_w=24):
    """按终端显示宽度截断（中文 2 列、英文 1 列），超出末尾放 '…'。"""
    s = " ".join(str(text or "").split())
    if not s or max_w <= 0:
        return ""
    total_w = 0
    for ch in s:
        total_w += 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
    if total_w <= max_w:
        return s
    if max_w == 1:
        return "…"
    acc, w = [], 0
    for ch in s:
        cw = 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1
        if w + cw > max_w - 1:
            break
        acc.append(ch)
        w += cw
    return "".join(acc) + "…"


def _cmd_display(cmd, max_w=24):
    """复用 cmdparse.clean_command 取主命令摘要，再按显示宽度截断。"""
    summary = cmdparse.clean_command(str(cmd or "").strip(), max_len=200)
    return _clip_width(summary, max_w=max_w)


def _blocker_summary(items, now_wall, old_holder=None, queued_mode=False):
    """生成挡路者英文摘要（取耗时最久的一个；多于 1 个附总数）。"""
    cands = []
    for item in items or ():
        who = str(item["data"].get("who") or "job").strip() or "job"
        cmd = _cmd_display(item["data"].get("cmd", "")) or "heavy job"
        is_solo = bool(item["data"].get("solo"))
        base_t = _ticket_queued_at(item) if queued_mode else _ticket_started_at(item)
        elapsed = max(0.0, float(now_wall) - float(base_t))
        cands.append((elapsed, who, cmd, is_solo))
    if old_holder:
        old_who_raw, old_started = old_holder
        if "：" in old_who_raw:
            who_p, _, rest = old_who_raw.partition("：")
            who = who_p.strip() or "legacy"
            cmd = _cmd_display(rest.split("（", 1)[0]) or "heavy job"
        else:
            who = old_who_raw.strip() or "legacy"
            cmd = ""
        elapsed = max(0.0, float(now_wall) - float(old_started))
        cands.append((elapsed, who, cmd, False))
    if not cands:
        return ""
    cands.sort(key=lambda x: -x[0])
    elapsed, who, cmd, is_solo = cands[0]
    dur_txt = _fmt_en_dur(elapsed)
    target = f"{who}'s {cmd}" if cmd else who
    tags = []
    if is_solo:
        tags.append("exclusive")
    tags.append(f"queued {dur_txt}" if queued_mode else dur_txt)
    more = f", {len(cands)} total" if len(cands) > 1 else ""
    return f"waiting for {target} ({', '.join(tags)}){more}"


def stuck_for_who(who, home=None, now=None):
    """只读查询某任务编号（如 a79）名下是否有被判可能卡住的运行票，返回 {'cmd','idle_sec','pid','name'} 或 None。"""
    target_who = str(who or "").strip()
    if not target_who:
        return None
    cpu_states = read_cpu_states(home)
    if not cpu_states:
        return None
    cur_t = time.time() if now is None else float(now)
    _waits, runs = _scan_tickets(heavy_dir(home), cleanup=False)
    best = None
    for item in runs:
        if bool(item["data"].get("light")):
            continue
        if str(item["data"].get("who") or "").strip() != target_who:
            continue
        st = cpu_states.get(item["name"])
        if not isinstance(st, dict) or not st.get("stuck"):
            continue
        try:
            since = float(st["stuck_since"])
        except (KeyError, TypeError, ValueError):
            since = cur_t
        idle_sec = max(0.0, cur_t - since)
        cand = {
            "cmd": _cmd_display(item["data"].get("cmd", "")) or "heavy job",
            "idle_sec": idle_sec,
            "pid": item["pid"],
            "name": item["name"],
        }
        if best is None or idle_sec > best["idle_sec"]:
            best = cand
    return best


def _scan_tickets(hdir, cleanup=False):
    """扫描重活票目录，按文件名（到达顺序）返回 (wait_list, run_list)。"""
    waits, runs = [], []
    try:
        names = sorted(os.listdir(hdir))
    except OSError:
        return waits, runs
    for name in names:
        parsed = _parse_ticket_name(name)
        if parsed is None:
            continue
        state, ns, pid = parsed
        path = os.path.join(hdir, name)
        if not session.alive(pid):
            if cleanup:
                try:
                    os.remove(path)
                except OSError:
                    pass
            continue
        item = {"name": name, "path": path, "state": state, "ns": ns, "pid": pid, "data": _read_json(path)}
        (waits if state == "w" else runs).append(item)
    return waits, runs


def ticket(pid, home=None):
    """查某个 pid 的有效重活票（优先返回排队票 w.），没有返回 None。"""
    spid = str(pid).strip()
    if not spid.isdigit():
        return None
    waits, runs = _scan_tickets(heavy_dir(home), cleanup=False)
    for item in waits + runs:
        if item["pid"] == spid:
            out = dict(item["data"])
            out.update({"state": item["state"], "name": item["name"], "path": item["path"], "pid": item["pid"]})
            return out
    return None


def leave(pid, home=None):
    """删除属于指定 pid 的所有排队票与运行票（幂等）。"""
    spid = str(pid).strip()
    if not spid.isdigit():
        return
    hdir = heavy_dir(home)
    try:
        names = os.listdir(hdir)
    except OSError:
        return
    for name in names:
        parsed = _parse_ticket_name(name)
        if parsed is None:
            continue
        if parsed[2] == spid:
            try:
                os.remove(os.path.join(hdir, name))
            except OSError:
                pass


def _create_wait_ticket(hdir, owner_pid, data):
    ns = time.time_ns()
    payload = (json.dumps(data, ensure_ascii=False) + "\n").encode("utf-8")
    for _ in range(1000):
        name = f"{WAIT_PREFIX}{ns:020d}.{owner_pid}"
        path = os.path.join(hdir, name)
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        except FileExistsError:
            ns += 1
            continue
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(payload)
                f.flush()
        except Exception:
            try:
                os.remove(path)
            except OSError:
                pass
            raise
        return name, path
    raise RuntimeError("failed to create wait ticket")


def _float_env(name, default, env=None, allow_zero=False):
    cur_env = os.environ if env is None else env
    raw = str(cur_env.get(name, "")).strip()
    if raw:
        try:
            val = float(raw)
            if math.isfinite(val) and (val >= 0 if allow_zero else val > 0):
                return val
        except ValueError:
            pass
    return float(default)


def estimate_mem_bytes(root, argv, home=None, cost_data=None):
    """估算重活内存预留值：取 cost.json 历史峰值，没有历史按 500 MB。"""
    key = cost_key(root, argv)
    if not key:
        return DEFAULT_EST_MEM_BYTES
    data = load_cost(home) if cost_data is None else cost_data
    entry = data.get(key) if isinstance(data, dict) else None
    if not isinstance(entry, dict):
        return DEFAULT_EST_MEM_BYTES
    runs = entry.get("runs")
    if not isinstance(runs, list) or not runs:
        return DEFAULT_EST_MEM_BYTES
    peaks = [float(r["mem"]) for r in runs if _valid_cost_sample(r)]
    if not peaks:
        return DEFAULT_EST_MEM_BYTES
    return int(max(peaks))


def _ticket_est_bytes(item):
    raw = item["data"].get("est")
    if raw is not None and not isinstance(raw, bool):
        try:
            val = float(raw)
            if math.isfinite(val) and val >= 0:
                return int(val)
        except (TypeError, ValueError):
            pass
    return DEFAULT_EST_MEM_BYTES


def read_prio(who, home=None, _cache=None):
    """读取任务优先级（runs/<编号>.rec 中 prio=，后写算数）。自己没写的：分身跟 parent，接着做的批跟 from。"""
    cur = str(who or "").strip().lower()
    if not re.fullmatch(r"[ac]\d+", cur):
        return "normal"
    if _cache is not None and cur in _cache:
        return _cache[cur]
    runs_dir = os.path.join(settings.home_dir(home), "runs")
    seen = set()
    chain = []
    result = "normal"
    node = cur
    for _ in range(64):  # 切了好几批、每批又返工过的，一环接一环
        if not node or not re.fullmatch(r"[ac]\d+", node) or node in seen:
            break
        seen.add(node)
        if _cache is not None and node in _cache:
            result = _cache[node]
            break
        chain.append(node)
        rec = session.load(os.path.join(runs_dir, f"{node}.rec"))
        p_val = str(rec.get("prio", "")).strip().lower()
        if p_val:
            result = "high" if p_val == "high" else "normal"
            break
        # fix_of 是给旧版登记的返工批留的，那时还没有 from
        node = str(rec.get("parent") or rec.get("from") or rec.get("fix_of") or "").strip().lower()
    if _cache is not None:
        for c in chain:
            _cache[c] = result
    return result


def _sort_heavy_waits(waits, home=None):
    cache = {}
    return sorted(
        waits,
        key=lambda item: (0 if read_prio(item["data"].get("who"), home=home, _cache=cache) == "high" else 1, item["ns"], item["pid"]),
    )


def _poll_override(env=None):
    cur_env = os.environ if env is None else env
    raw = str(cur_env.get("AGY_GATE_POLL", "")).strip()
    if raw:
        try:
            val = float(raw)
            if math.isfinite(val) and val > 0:
                return val
        except ValueError:
            pass
    return None


def _rank_poll_interval(rank, env=None):
    ov = _poll_override(env=env)
    if ov is not None:
        return ov
    return FAST_POLL if rank < FAST_POLL_RANK else DEFAULT_POLL


def _solo_starve_sec(home=None, env=None):
    return current_solo_wait(home=home, env=env)


def _poll_interval(env=None):
    return _float_env("AGY_GATE_POLL", DEFAULT_POLL, env=env)


def _ticket_queued_at(item):
    raw = item["data"].get("queued_at")
    if raw is not None:
        try:
            val = float(raw)
            if math.isfinite(val) and val > 0:
                return val
        except (TypeError, ValueError):
            pass
    return float(item["ns"]) / 1e9


def _cpu_seconds(text):
    """把 ps time 列（[[dd-]hh:]mm:ss[.ss]）转为秒数。"""
    raw = text.strip()
    days = 0
    if "-" in raw:
        d, raw = raw.split("-", 1)
        days = int(d)
    sec = 0.0
    for part in raw.split(":"):
        sec = sec * 60.0 + float(part)
    return days * 86400.0 + sec


def _peak_footprint(pids):
    """这些进程各自用过的内存峰值之和，口径同「活动监视器」，含被压缩、换出的部分；读不到返回 None。
    不能用 ps 的 rss：内存紧时它只剩零头（实测一个占 962 MB 的 typecheck，rss 只有 170 MB），重活会被看成轻活。"""
    try:
        lib = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        info = (ctypes.c_uint64 * 64)()  # struct rusage_info_v4，下标 30 是 ri_lifetime_max_phys_footprint
        total = 0
        for pid in pids:
            if lib.proc_pid_rusage(int(pid), 4, ctypes.byref(info)) == 0:
                total += int(info[30])
            elif ctypes.get_errno() != errno.ESRCH:  # 刚退出的不算
                return None
        return total
    except (OSError, AttributeError):
        return None


def _snapshot_proc_trees(roots):
    """单次 ps 采样所有给定根 pid 的整棵进程树，返回 {root_pid_str: (cpu_sec, sorted_pids, 内存字节数或 None)}；ps 失败返回 None。"""
    root_ints = {int(p) for p in roots if str(p).isdigit()}
    if not root_ints:
        return {}
    try:
        out = subprocess.run(
            ["ps", "-axo", "pid=,ppid=,time="],
            capture_output=True, text=True, timeout=10,
        )
    except Exception:
        return None
    if out.returncode != 0 or not out.stdout.strip():
        return None
    rows, kids = {}, {}
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
            ppid = int(parts[1])
            cpu = _cpu_seconds(parts[2])
        except ValueError:
            continue
        rows[pid] = cpu
        kids.setdefault(ppid, []).append(pid)
    result = {}
    for root in root_ints:
        if root not in rows:
            continue
        seen = set()
        stack = [root]
        while stack:
            cur = stack.pop()
            if cur in seen or cur not in rows:
                continue
            seen.add(cur)
            stack.extend(kids.get(cur, ()))
        if seen:
            pids_sorted = sorted(seen)
            result[str(root)] = (sum(rows[p] for p in pids_sorted), pids_sorted, _peak_footprint(pids_sorted))
    return result


def _cpu_state_path(hdir):
    return os.path.join(hdir, ".cpu")


def _track_lite(prev, now_t, cpu, procs, mem, window):
    """看这个在跑的重活是不是其实很轻，是就不占名额：整棵进程树内存一直不到 400 MB，最近一个窗口 CPU 不到 1.5 核。
    变重了当场收回。不停起新进程的也不算：短命子进程退出后 CPU 时间就从 ps 里没了，量出来会偏低。"""
    if not prev or not isinstance(prev.get("win"), dict) or mem is None:
        return {"win": {"t": now_t, "cpu": 0.0, "new": 0}, "peak": int(mem or 0), "lite": False}
    win = prev["win"]
    peak = max(int(prev.get("peak") or 0), int(mem))
    used = float(win.get("cpu") or 0.0) + max(0.0, cpu - float(prev.get("last_cpu") or 0.0))
    new = int(win.get("new") or 0) + len(set(procs) - set(prev.get("procs") or []))
    span = now_t - float(win.get("t") or now_t)
    calm = (
        peak < LIGHT_MAX_MEM_BYTES and new <= LITE_MAX_NEW_PROCS
        and used < LIGHT_MAX_CPU_RATIO * max(span, window)
    )
    if span >= window:
        return {"win": {"t": now_t, "cpu": 0.0, "new": 0}, "peak": peak, "lite": calm}
    return {"win": {"t": win["t"], "cpu": round(used, 4), "new": new}, "peak": peak, "lite": bool(prev.get("lite")) and calm}


def update_cpu_stuck(hdir, entries, now_t, env=None, proc_trees=None, min_interval=0.0):
    """更新 heavy/.cpu 并返回 {key: state_dict}。entries 为 [(key, pid_str), ...]。"""
    cpu_path = _cpu_state_path(hdir)
    if not entries:
        if os.path.exists(cpu_path):
            try:
                os.remove(cpu_path)
            except OSError:
                pass
        return {}
    stuck_sec, stuck_cpu = _stuck_thresholds(env=env)
    prev_all = _read_json(cpu_path) if os.path.exists(cpu_path) else {}
    if proc_trees is None and min_interval > 0 and os.path.exists(cpu_path):
        has_all = all(isinstance(prev_all.get(k), dict) for k, _p in entries)
        if has_all:
            try:
                age = float(now_t) - os.path.getmtime(cpu_path)
            except OSError:
                age = float("inf")
            if 0.0 <= age < min_interval:
                return {k: prev_all[k] for k, _p in entries}
    if proc_trees is None:
        proc_trees = _snapshot_proc_trees([pid for _k, pid in entries])
    if proc_trees is None:
        return {k: prev_all[k] for k, _p in entries if isinstance(prev_all.get(k), dict)}
    next_all = {}
    for key, pid in entries:
        prev = prev_all.get(key) if isinstance(prev_all.get(key), dict) else None
        sample_tree = proc_trees.get(str(pid))
        if sample_tree is None:
            if prev is not None:
                next_all[key] = prev
            continue
        cur_cpu, cur_procs = sample_tree[:2]
        cur_cpu = round(float(cur_cpu), 4)
        lite = _track_lite(
            prev, float(now_t), cur_cpu, cur_procs, sample_tree[2] if len(sample_tree) > 2 else None,
            _float_env("AGY_GATE_LITE_SEC", LITE_WINDOW_SEC, env=env),
        )
        reset = True
        if prev is not None:
            try:
                base_t = float(prev["base_t"])
                base_cpu = float(prev["base_cpu"])
                prev_procs = list(prev.get("procs") or [])
                prev_stuck_since = prev.get("stuck_since")
                if prev_procs == cur_procs and cur_cpu >= base_cpu and (cur_cpu - base_cpu) < stuck_cpu:
                    reset = False
            except (KeyError, TypeError, ValueError):
                reset = True
        if reset:
            next_all[key] = {
                "base_t": float(now_t),
                "base_cpu": cur_cpu,
                "procs": cur_procs,
                "stuck": False,
                "stuck_since": None,
                "last_t": float(now_t),
                "last_cpu": cur_cpu,
            }
        else:
            is_stuck = (float(now_t) - base_t) >= stuck_sec
            stuck_since = (float(prev_stuck_since) if prev_stuck_since is not None else base_t) if is_stuck else None
            next_all[key] = {
                "base_t": base_t,
                "base_cpu": base_cpu,
                "procs": cur_procs,
                "stuck": is_stuck,
                "stuck_since": stuck_since,
                "last_t": float(now_t),
                "last_cpu": cur_cpu,
            }
        next_all[key].update(lite)
    try:
        _atomic_write_json(cpu_path, next_all)
    except OSError:
        pass
    return next_all


def read_cpu_states(home=None):
    """只读读取 heavy/.cpu 状态表。"""
    data = _read_json(_cpu_state_path(heavy_dir(home)))
    return data if isinstance(data, dict) else {}


def _is_entry_stuck(cpu_states, key):
    st = cpu_states.get(key)
    return isinstance(st, dict) and bool(st.get("stuck"))


def _is_entry_lite(cpu_states, key):
    st = cpu_states.get(key)
    return isinstance(st, dict) and bool(st.get("lite")) and not st.get("stuck")


def _sleep_interruptible(seconds, owner_pid, stop_box):
    end = time.monotonic() + seconds
    while True:
        if stop_box[0] or not session.alive(owner_pid):
            return
        remain = end - time.monotonic()
        if remain <= 0:
            return
        time.sleep(min(0.1, remain))


def _update_swap_state(hdir, now_t, s):
    swap_path = os.path.join(hdir, ".swap")
    prev = _read_json(swap_path) if os.path.exists(swap_path) else None
    rate, next_state = sample_swap_rate(prev, now_t, s["out_pages"], s["page_size"])
    if next_state is not prev:
        try:
            _atomic_write_json(swap_path, next_state)
        except OSError:
            pass
    return rate


def _update_cpu_idle_state(hdir, now_t, ticks):
    path = os.path.join(hdir, ".cpu_idle")
    prev = _read_json(path) if os.path.exists(path) else None
    idle, next_state = sample_cpu_idle(prev, now_t, ticks)
    if next_state is not prev:
        try:
            _atomic_write_json(path, next_state)
        except OSError:
            pass
    return idle


def _read_cpu_idle_readonly(hdir, now_t, s):
    if s and "cpu_idle" in s:
        return s["cpu_idle"]
    path = os.path.join(hdir, ".cpu_idle")
    prev = _read_json(path) if os.path.exists(path) else None
    if s and s.get("cpu_ticks") is not None:
        idle, _ = sample_cpu_idle(prev, now_t, s["cpu_ticks"])
        if idle is not None:
            return idle
    if isinstance(prev, dict):
        try:
            dt = float(now_t) - float(prev["t"])
            if 0.0 <= dt <= 120.0 and prev.get("idle") is not None:
                return float(prev["idle"])
        except (KeyError, TypeError, ValueError):
            pass
    return None


def _prepare_sample(hdir, now_wall, env):
    s = sample(env=env)
    if s is None:
        return None, None, hardware()
    if "out_mb" in s:
        rate = s["out_mb"]
        hw = (s["ncpu"], s["mem_gb"])
    else:
        rate = _update_swap_state(hdir, now_wall, s)
        hw = (s["ncpu"], s["mem_gb"])
    if "cpu_idle" not in s and s.get("cpu_ticks") is not None:
        s["cpu_idle"] = _update_cpu_idle_state(hdir, now_wall, s["cpu_ticks"])
    return s, rate, hw


def _stuck_thresholds(env=None):
    return (
        _float_env("AGY_GATE_STUCK_SEC", DEFAULT_STUCK_SEC, env=env),
        _float_env("AGY_GATE_STUCK_CPU", DEFAULT_STUCK_CPU, env=env),
    )


def enter(owner_pid, cmd_desc="", solo=False, who="", home=None, env=None, light=False, est_bytes=None):
    """建票排队并轮询直到准入放行（0）、被打断（>=128）或父进程消失（1）。"""
    spid = str(owner_pid).strip()
    if not spid.isdigit() or int(spid) <= 0:
        raise ValueError(f"Invalid pid: {owner_pid}")
    hdir = heavy_dir(home)
    os.makedirs(hdir, exist_ok=True)
    leave(spid, home=home)

    is_light = bool(light) and not bool(solo)
    est_val = 0 if is_light else (DEFAULT_EST_MEM_BYTES if est_bytes is None else max(0, int(est_bytes)))
    stuck_sec, _stuck_cpu = _stuck_thresholds(env=env)
    gate_lock = os.path.join(hdir, ".gate")
    data = {
        "who": who, "cmd": cmd_desc, "solo": bool(solo), "light": is_light,
        "est": est_val, "queued_at": time.time(), "why": "queued",
    }
    my_name, my_path = _create_wait_ticket(hdir, spid, data)
    run_name = RUN_PREFIX + my_name[len(WAIT_PREFIX):]
    run_path = os.path.join(hdir, run_name)

    stop_box = [0]
    old_handlers = {}

    def _on_signal(signum, _frame):
        stop_box[0] = signum

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            old_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _on_signal)
        except (ValueError, OSError):
            pass

    promoted = False
    printed_wait = False
    effective_solo = bool(solo) and not is_light
    printed_demote = False
    start_t = time.monotonic()

    try:
        while True:
            if stop_box[0]:
                return 128 + stop_box[0]
            if not session.alive(spid):
                return 1

            mode_key, _base_T = current_mode(home=home, env=env)
            T = effective_thresholds(mode_key, home=home, env=env)
            heavy_setting = current_heavy_setting(home=home, env=env)
            starve_sec = current_solo_wait(home=home, env=env)
            next_sleep = _rank_poll_interval(0, env=env)

            with open(gate_lock, "a+") as lk:
                fcntl.flock(lk.fileno(), fcntl.LOCK_EX)
                try:
                    waits, runs = _scan_tickets(hdir, cleanup=True)
                    heavy_runs = [item for item in runs if not bool(item["data"].get("light"))]
                    light_runs = [item for item in runs if bool(item["data"].get("light"))]
                    heavy_waits = _sort_heavy_waits([item for item in waits if not bool(item["data"].get("light"))], home=home)
                    light_waits = [item for item in waits if bool(item["data"].get("light"))]
                    now_wall = time.time()
                    waited = time.monotonic() - start_t

                    if is_light:
                        l_idx = next((i for i, item in enumerate(light_waits) if item["name"] == my_name), None)
                        if l_idx is None:
                            return 1
                        next_sleep = _rank_poll_interval(l_idx, env=env)
                        if l_idx > 0:
                            why = f"{l_idx} ahead (light)"
                            if data.get("why") != why:
                                data["why"] = why
                                _atomic_write_json(my_path, data)
                            if not printed_wait:
                                print(f"Waiting for heavy slot: {why}", flush=True)
                                printed_wait = True
                        else:
                            s, rate, hw = _prepare_sample(hdir, now_wall, env)
                            light_cap = max(1, int(hw[0]) * 3)
                            allowed, why = decide(
                                T, s, rate, 0, False, False, 0, 0.0, light_cap,
                                light=True, light_running=len(light_runs), light_cap=light_cap,
                            )
                            if allowed:
                                data["why"] = ""
                                data["started_at"] = now_wall
                                _atomic_write_json(my_path, data)
                                os.replace(my_path, run_path)
                                promoted = True
                                return 0
                            if data.get("why") != why:
                                data["why"] = why
                                _atomic_write_json(my_path, data)
                            if not printed_wait:
                                print(f"Waiting for heavy slot: {why}", flush=True)
                                printed_wait = True
                            if rate is None and why in ("swapping", "memory tight and swapping"):
                                next_sleep = min(next_sleep, 1.0)
                    else:
                        idx = next((i for i, item in enumerate(heavy_waits) if item["name"] == my_name), None)
                        if idx is None:
                            return 1
                        next_sleep = _rank_poll_interval(idx, env=env)

                        ahead = heavy_waits[:idx]
                        ahead_normal = [w for w in ahead if not bool(w["data"].get("solo"))]

                        def _demote_solo():
                            nonlocal effective_solo, printed_demote
                            if not effective_solo:
                                return
                            effective_solo = False
                            data["solo"] = False
                            data["was_solo"] = True
                            _atomic_write_json(my_path, data)
                            if not printed_demote:
                                print("没等到安静，和别的任务一起跑，计时结果可能偏慢", flush=True)
                                printed_demote = True

                        if effective_solo and waited >= starve_sec and ahead:
                            _demote_solo()

                        old_pid, old_who = _old_heavy_holder(home=home)
                        old_started = _old_heavy_started_at(home=home) if old_pid else 0.0
                        if (effective_solo and ahead) or (not effective_solo and ahead_normal):
                            ahead_list = ahead if effective_solo else ahead_normal
                            why = _blocker_summary(ahead_list, now_wall, queued_mode=True)
                            if data.get("why") != why:
                                data["why"] = why
                                _atomic_write_json(my_path, data)
                            if not printed_wait:
                                print(f"Waiting for heavy slot: {why}", flush=True)
                                printed_wait = True
                        else:
                            cpu_entries = [(item["name"], item["pid"]) for item in heavy_runs]
                            if old_pid:
                                cpu_entries.append((f"legacy.{old_pid}", old_pid))
                            cpu_states = update_cpu_stuck(
                                hdir, cpu_entries, now_wall, env=env,
                                min_interval=min(stuck_sec * 0.4, 4.0),
                            )
                            active_runs = [item for item in heavy_runs if not _is_entry_stuck(cpu_states, item["name"])]
                            old_active = bool(old_pid) and not _is_entry_stuck(cpu_states, f"legacy.{old_pid}")
                            total_running = len(active_runs) + (1 if old_active else 0)
                            # 跑起来才知道很轻的（比如单线程跑很久的脚本）不占名额；独占的计时准确要紧，照占
                            lite_n = sum(
                                1 for item in active_runs
                                if _is_entry_lite(cpu_states, item["name"]) and not bool(item["data"].get("solo"))
                            )
                            running = total_running - lite_n
                            # 独占任务在跑时，只拦到它开跑满 starve_sec 秒为止
                            active_solo_runs = [
                                item for item in active_runs
                                if bool(item["data"].get("solo")) and (now_wall - _ticket_started_at(item)) < starve_sec
                            ]
                            solo_busy = bool(active_solo_runs)

                            if effective_solo and total_running > 0 and waited >= starve_sec:
                                _demote_solo()

                            if effective_solo and total_running > 0:
                                old_holder = (old_who, old_started) if old_active else None
                                blocker = _blocker_summary(active_runs, now_wall, old_holder=old_holder)
                                why = f"exclusive job; {blocker}" if blocker else "exclusive job, waiting for running jobs"
                                if data.get("why") != why:
                                    data["why"] = why
                                    _atomic_write_json(my_path, data)
                                if not printed_wait:
                                    print(f"Waiting for heavy slot: {why}", flush=True)
                                    printed_wait = True
                            else:
                                s, rate, hw = _prepare_sample(hdir, now_wall, env)
                                cap = effective_heavy_cap(mode_key, hw, s, heavy_setting)
                                reserved_bytes = sum(
                                    _ticket_est_bytes(item)
                                    for item in active_runs
                                    if (now_wall - _ticket_started_at(item)) < MEM_RESERVE_SEC
                                )
                                if lite_n and total_running >= cap:
                                    allowed, why = False, f"at cap {cap}"  # 总数照样不超过上限
                                else:
                                    allowed, why = decide(
                                        T, s, rate, running, solo_busy, effective_solo,
                                        reserved_bytes, waited, cap, solo_wait=starve_sec,
                                    )
                                if allowed:
                                    data["why"] = ""
                                    data["started_at"] = now_wall
                                    _atomic_write_json(my_path, data)
                                    os.replace(my_path, run_path)
                                    promoted = True
                                    return 0
                                old_holder = (old_who, old_started) if old_active else None
                                if why == "exclusive job, waiting for running jobs":
                                    blocker = _blocker_summary(active_solo_runs, now_wall) if active_solo_runs else _blocker_summary(active_runs, now_wall, old_holder=old_holder)
                                    if blocker:
                                        why = f"exclusive job; {blocker}"
                                elif why.startswith("at cap ") or why.startswith("memory pressure warning (at cap "):
                                    blocker = _blocker_summary(active_runs, now_wall, old_holder=old_holder)
                                    if blocker:
                                        why = f"{why}; {blocker}"
                                if data.get("why") != why:
                                    data["why"] = why
                                    _atomic_write_json(my_path, data)
                                if not printed_wait:
                                    print(f"Waiting for heavy slot: {why}", flush=True)
                                    printed_wait = True
                                if rate is None and why in ("swapping", "memory tight and swapping"):
                                    next_sleep = min(next_sleep, 1.0)
                finally:
                    fcntl.flock(lk.fileno(), fcntl.LOCK_UN)

            _sleep_interruptible(next_sleep, spid, stop_box)
    finally:
        for sig, handler in old_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
        if not promoted:
            try:
                os.remove(my_path)
            except OSError:
                pass


def quota_path(home=None):
    return os.path.join(settings.home_dir(home), "quota")


def read_quota(home=None):
    """读取全机限流标记，没有或损坏时返回 None。"""
    data = _read_json(quota_path(home))
    if not data:
        return None
    try:
        at = float(data["at"])
        until = float(data["until"])
        n = int(data.get("n", 1))
    except (KeyError, TypeError, ValueError):
        return None
    return {"at": at, "until": until, "n": n, "what": str(data.get("what", ""))}


def clear_quota(home=None):
    """删除限流标记（幂等）。"""
    try:
        os.remove(quota_path(home))
    except FileNotFoundError:
        pass
    except OSError:
        pass


def quota_state(home=None, now=None):
    """返回限流状态：None / phase='wait'（退避中）/ phase='half'（刚恢复 30 分钟内减半）。"""
    q = read_quota(home)
    if not q:
        return None
    cur = time.time() if now is None else float(now)
    if cur < q["until"]:
        out = dict(q)
        out.update({"phase": "wait", "left": max(0, int(q["until"] - cur))})
        return out
    if cur < q["until"] + QUOTA_HALF_WINDOW:
        out = dict(q)
        out.update({"phase": "half", "left": max(0, int(q["until"] + QUOTA_HALF_WINDOW - cur))})
        return out
    return None


def parse_agy_error(log_text):
    """只取日志最后一条 AGY_ERROR: 开头的行并解析 JSON；无或坏 JSON 返回 None。"""
    last_line = ""
    for line in str(log_text).splitlines():
        s = line.lstrip()
        if s.startswith("AGY_ERROR:"):
            last_line = s
    if not last_line:
        return None
    raw = last_line.partition(":")[2].strip()
    try:
        obj = json.loads(raw)
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def is_quota_error(err):
    """判断一条解析后的 AGY_ERROR 字典是否属于限流。"""
    if not isinstance(err, dict):
        return False
    if str(err.get("status", "")).upper() == "RESOURCE_EXHAUSTED":
        return True
    code = err.get("error_code")
    if code in (8, 429) or str(code) in ("8", "429"):
        return True
    short = str(err.get("short_error", ""))
    return bool(short and QUOTA_RE.search(short))


def _parse_duration_text(text):
    """解析如 '1h30m'、'45s'、'2 hours, 15 minutes'、'5 分钟' 为秒数；解析不到返回 None。"""
    if text is None:
        return None
    if isinstance(text, (int, float)) and not isinstance(text, bool):
        return float(text) if text > 0 else None
    s = str(text).strip()
    if not s:
        return None
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", s):
        val = float(s)
        return val if val > 0 else None
    total = 0.0
    matched = False
    for num_s, unit in re.findall(r"([0-9]+(?:\.[0-9]+)?)\s*(hours?|hrs?|h|小时|minutes?|mins?|m|分钟|分|seconds?|secs?|s|秒)", s, re.I):
        val = float(num_s)
        u = unit.lower()
        if u in ("h", "hr", "hrs", "hour", "hours", "小时"):
            total += val * 3600
        elif u in ("m", "min", "mins", "minute", "minutes", "分", "分钟"):
            total += val * 60
        else:
            total += val
        matched = True
    return total if matched and total > 0 else None


def parse_reset_delay(err):
    """从 AGY_ERROR 解析恢复等待秒数（含 30 秒缓冲，封顶 6 小时）；解析不到返回 None。"""
    if not isinstance(err, dict):
        return None
    for key in ("quotaResetDelay", "retry_after", "retryAfter", "reset_delay"):
        if key in err and err[key] is not None:
            sec = _parse_duration_text(err[key])
            if sec is not None:
                return min(MAX_BACKOFF, max(30, int(sec + 30)))
    short = str(err.get("short_error", ""))
    if short:
        m = re.search(r"quotaResetDelay[\s\"':=]+([0-9a-zA-Z. ]+)", short)
        if m:
            sec = _parse_duration_text(m.group(1))
            if sec is not None:
                return min(MAX_BACKOFF, max(30, int(sec + 30)))
        m2 = re.search(r"(?:retry|reset|refresh|try again|wait)(?:\s+\w+){0,4}?\s+in\s+([0-9][0-9a-zA-Z., ]{0,32})", short, re.I)
        if m2:
            sec = _parse_duration_text(m2.group(1))
            if sec is not None:
                return min(MAX_BACKOFF, max(30, int(sec + 30)))
    return None


def _parse_iso_utc(ts):
    if not isinstance(ts, str) or not ts.strip():
        return None
    raw = ts.strip()
    if raw.endswith("Z"):
        raw = raw[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(raw)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt.timestamp()


def parse_usage_reset(json_text, model="", now=None):
    """解析 agy usage --json 输出，返回需要等待的秒数（含 30 秒缓冲，封顶 6 小时）或 None。"""
    try:
        obj = json.loads(json_text)
    except ValueError:
        return None
    if not isinstance(obj, dict):
        return None
    groups = (((obj.get("command") or {}).get("data") or {}).get("groups")) or []
    if not isinstance(groups, list):
        return None
    cur = time.time() if now is None else float(now)
    ml = str(model or "").strip().lower()
    want_gemini = any(k in ml for k in ("gemini", "orchestrator"))
    want_3p = any(k in ml for k in ("claude", "gpt", "opus", "sonnet"))

    def _group_matches(g):
        name = str(g.get("name", "")).lower()
        desc = str(g.get("description", "")).lower()
        if want_gemini:
            return "gemini" in name or "gemini" in desc
        if want_3p:
            return "claude" in name or "gpt" in name
        return True

    chosen = [g for g in groups if isinstance(g, dict) and _group_matches(g)]
    if not chosen:
        chosen = [g for g in groups if isinstance(g, dict)]
    latest_reset = None
    for g in chosen:
        for b in g.get("buckets") or []:
            if not isinstance(b, dict) or b.get("disabled"):
                continue
            rem = b.get("remaining_fraction")
            if not isinstance(rem, (int, float)) or rem > 0:
                continue
            rt = _parse_iso_utc(b.get("reset_time"))
            if rt is not None and rt > cur:
                if latest_reset is None or rt > latest_reset:
                    latest_reset = rt
    if latest_reset is None:
        return None
    return min(MAX_BACKOFF, max(30, int(latest_reset - cur + 30)))


def probe_usage_reset(model="", now=None, env=None):
    """尝试跑一次 agy usage --json 查重置时间；失败或不存在返回 None。"""
    try:
        r = subprocess.run(
            ["agy", "usage", "--json"],
            capture_output=True, text=True, timeout=10, env=env,
        )
    except Exception:
        return None
    if r.returncode != 0 or not r.stdout:
        return None
    return parse_usage_reset(r.stdout, model=model, now=now)


def backoff_seconds(prev_quota, now, parsed_delay=None):
    """计算连续限流次数与退避秒数（60 分钟内累加，2/4/8/16/30 分钟，最长 6 小时）。"""
    cur = float(now)
    if prev_quota and (cur - float(prev_quota.get("at", 0))) <= QUOTA_STREAK_WINDOW:
        n = int(prev_quota.get("n", 0)) + 1
    else:
        n = 1
    if parsed_delay is not None:
        wait_s = min(MAX_BACKOFF, max(30, int(parsed_delay)))
    else:
        wait_s = BACKOFF_STEPS[min(n - 1, len(BACKOFF_STEPS) - 1)]
    return n, int(wait_s)


def _format_hhmm(ts):
    return time.strftime("%H:%M", time.localtime(ts))


def quota_note(log_path, rec_path="", model="", home=None, env=None, now=None):
    """检查日志最后一条 AGY_ERROR；有则记 err=，命中限流则写 $AGY_HOME/quota。"""
    cur = time.time() if now is None else float(now)
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return {"is_error": False, "is_quota": False, "err": ""}
    err = parse_agy_error(text)
    if err is None:
        return {"is_error": False, "is_quota": False, "err": ""}
    st = str(err.get("status", "") or "?")
    ec = str(err.get("error_code", "") if err.get("error_code") is not None else "?")
    summary = f"{st}/{ec}"
    if rec_path:
        try:
            with open(rec_path, "a", encoding="utf-8") as f:
                f.write(f"err={summary}\n")
        except OSError:
            pass
    if not is_quota_error(err):
        return {"is_error": True, "is_quota": False, "err": summary}
    delay = parse_reset_delay(err)
    if delay is None:
        delay = probe_usage_reset(model=model, now=cur, env=env)
    n, wait_s = backoff_seconds(read_quota(home), cur, parsed_delay=delay)
    until = int(cur + wait_s)
    os.makedirs(settings.home_dir(home), exist_ok=True)
    _atomic_write_json(quota_path(home), {"at": int(cur), "until": until, "n": n, "what": summary})
    return {"is_error": True, "is_quota": True, "err": summary, "until": until, "hhmm": _format_hhmm(until), "n": n, "wait_s": wait_s}


def is_net_error(err=None, log_text=""):
    """判断错误是否属于可自动重连的网络类错误（排除限流）。"""
    if isinstance(err, dict):
        if is_quota_error(err):
            return False
        if err.get("retryable") is True:
            return True
        st = str(err.get("status", "")).upper()
        if st in ("UNAVAILABLE", "DEADLINE_EXCEEDED"):
            return True
        code = err.get("error_code")
        if code in (4, 14, 502, 503, 504) or str(code) in ("4", "14", "502", "503", "504"):
            return True
        for k in ("short_error", "error", "message", "detail"):
            val = str(err.get(k) or "")
            if val and NET_ERR_RE.search(val):
                return True
        return False
    tail_txt = "\n".join(str(log_text or "").splitlines()[-30:])
    if not tail_txt or QUOTA_RE.search(tail_txt):
        return False
    return bool(NET_RETRYABLE_RE.search(tail_txt) or NET_ERR_RE.search(tail_txt) or NET_BLIND_RE.search(tail_txt))


def net_note(log_path, rec_path=""):
    """检查日志最后一次尝试中是否命中网络类错误；命中记 err=net/...。"""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return {"is_net": False, "err": ""}
    # 只看最后一次重试/启动之后的日志，避免旧断网记录污染后续非网络错误。
    # 启动那行要整行去掉：里面的 timeout=0s 会命中断网规则，以前什么错都被当成断网重试
    parts = re.split(r"(?m)^(?:--- net retry \d+ ---|--- self check ---|start \d{4}-\d{2}-\d{2} .*)$", text)
    recent = parts[-1] if parts else text
    err = parse_agy_error(recent)
    if not is_net_error(err=err, log_text=recent):
        return {"is_net": False, "err": ""}
    if isinstance(err, dict):
        st = str(err.get("status", "") or "NET")
        ec = str(err.get("error_code", "") if err.get("error_code") is not None else "?")
        short = " ".join(str(err.get("short_error") or err.get("message") or "").split())[:80]
        summary = f"{st}/{ec}" + (f":{short}" if short else "")
    else:
        summary = "not_started" if NET_BLIND_RE.search(recent) else "network_error"
    if rec_path:
        try:
            with open(rec_path, "a", encoding="utf-8") as f:
                f.write(f"err=net/{summary}\n")
        except OSError:
            pass
    return {"is_net": True, "err": summary}


def _env_float(cur_env, key, default_val):
    raw = str(cur_env.get(key, "")).strip()
    if raw:
        try:
            val = float(raw)
            if math.isfinite(val) and val > 0:
                return val
        except ValueError:
            pass
    return float(default_val)


def net_check(env=None, timeout=3.0):
    """检测外网是否连通；支持单测注入 AGY_NET_CHECK_CMD。"""
    import socket
    cur_env = os.environ if env is None else env
    fake_cmd = str(cur_env.get("AGY_NET_CHECK_CMD", "")).strip()
    if fake_cmd:
        try:
            r = subprocess.run(["sh", "-c", fake_cmd], capture_output=True, timeout=10, env=cur_env)
            return r.returncode == 0
        except Exception:
            return False
    for host in NET_CHECK_HOSTS:
        try:
            with socket.create_connection((host, 443), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def _wait_loop_with_rec(owner_pid, rec_path, wait_tag, banner, ready_fn, poll, max_active_sec=None, env=None):
    """复用限流/断网的通用等待循环：写 wait=<tag>:<pid>，睡眠时间不计入 max_active_sec。"""
    spid = str(owner_pid).strip()
    if not spid.isdigit() or int(spid) <= 0:
        return 0
    stop_box = [0]
    old_handlers = {}

    def _on_signal(signum, _frame):
        stop_box[0] = signum

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            old_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _on_signal)
        except (ValueError, OSError):
            pass

    wrote_wait = False
    try:
        if rec_path and os.path.exists(rec_path):
            try:
                with open(rec_path, "a", encoding="utf-8") as f:
                    f.write(f"wait={wait_tag}:{spid}\n")
                wrote_wait = True
            except OSError:
                pass
        if banner:
            print(banner, flush=True)
        active_elapsed = 0.0
        prev_wall = time.time()
        sleep_cap = max(60.0, poll * 3.0)
        while True:
            if stop_box[0]:
                return 128 + stop_box[0]
            if not session.alive(spid):
                return 1
            done_rc = ready_fn()
            if done_rc is not None:
                return done_rc
            if max_active_sec is not None and active_elapsed >= max_active_sec:
                return 2
            _sleep_interruptible(poll, spid, stop_box)
            now_wall = time.time()
            dt = max(0.0, now_wall - prev_wall)
            prev_wall = now_wall
            # 若 wall clock 突然跳变超过 sleep_cap，视为电脑睡眠醒来，不计入等待上限
            if dt <= sleep_cap:
                active_elapsed += min(dt, poll + 5.0)
    finally:
        for sig, handler in old_handlers.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
        if wrote_wait and rec_path and os.path.exists(rec_path):
            try:
                with open(rec_path, "a", encoding="utf-8") as f:
                    f.write("wait=\n")
            except OSError:
                pass


def net_wait(owner_pid, rec_path="", env=None):
    """断网等待：每 15 秒探测一次，最多等 15 分钟（睡眠时间不算）。通返回 0，超时返回 2。"""
    cur_env = os.environ if env is None else env
    poll = _env_float(cur_env, "AGY_NET_POLL", NET_POLL_SEC)
    max_sec = _env_float(cur_env, "AGY_NET_WAIT_MAX", NET_WAIT_MAX_SEC)

    def _ready():
        return 0 if net_check(env=cur_env) else None

    return _wait_loop_with_rec(
        owner_pid,
        rec_path,
        "net",
        f"Network unavailable, retrying every {int(poll) if poll >= 1 else poll}s (up to {int(max_sec // 60) or 1}m excluding sleep)",
        _ready,
        poll=poll,
        max_active_sec=max_sec,
        env=cur_env,
    )


def quota_wait(owner_pid, rec_path="", home=None, env=None):
    """限流退避期间阻塞等待至 until，写 wait=quota:<pid>；被打断返回 >=128。"""
    qs = quota_state(home=home)
    if not qs or qs["phase"] != "wait":
        return 0
    cur_env = os.environ if env is None else env
    poll = _env_float(cur_env, "AGY_GATE_POLL", 30.0)

    def _ready():
        cur_qs = quota_state(home=home)
        if not cur_qs or cur_qs["phase"] != "wait":
            return 0
        return None

    return _wait_loop_with_rec(
        owner_pid,
        rec_path,
        "quota",
        f"Quota backoff active, resuming at {_format_hhmm(qs['until'])}",
        _ready,
        poll=min(poll, max(0.05, qs["until"] - time.time())),
        max_active_sec=None,
        env=cur_env,
    )


def forks(workers_val, home=None, env=None, level=None, hw=None, now=None):
    """计算当前允许的分身上限，返回 (数量, 原因)。"""
    cur_env = os.environ if env is None else env
    qs = quota_state(home=home, now=now)
    if qs and qs["phase"] == "wait":
        return 0, f"quota backoff until {_format_hhmm(qs['until'])}; handle this slice yourself"

    mode_key, T = current_mode(home=home, env=cur_env)
    fake_path = cur_env.get("AGY_GATE_FAKE", "").strip()
    cur_hw = hw
    cur_lv = level
    if cur_hw is None or cur_lv is None:
        if fake_path:
            s = _read_fake_sample(fake_path)
            if cur_hw is None:
                cur_hw = (s["ncpu"], s["mem_gb"])
            if cur_lv is None:
                cur_lv = s["level"]
        else:
            if cur_hw is None:
                cur_hw = hardware()
            if cur_lv is None:
                cur_lv = _read_pressure_level()

    if cur_lv is not None and cur_lv >= 4:
        return 0, "memory pressure critical"

    raw = str(workers_val).strip() if workers_val is not None else ""
    if not raw or raw.lower() == "auto":
        c = caps(mode_key, cur_hw[0], cur_hw[1])["forks"]
        mem_txt = f"{cur_hw[1]:g}G"
        reason = f"{T['label']} auto ({cur_hw[0]}c {mem_txt})"
    elif re.fullmatch(r"[0-9]+", raw) and int(raw) >= 1:
        c = int(raw)
        reason = "from settings"
    else:
        c = 3
        reason = "invalid setting, defaulting to 3"

    if qs and qs["phase"] == "half":
        c = max(1, c // 2)
        reason = f"quota recovery, halved ({reason})"
    return c, reason


def snapshot(home=None, env=None, include_signals=True):
    """采集当前重活队列、档位、上限与压力快照（只读）。"""
    cur_env = os.environ if env is None else env
    mode_key, T = current_mode(home=home, env=cur_env)
    heavy_setting = current_heavy_setting(home=home, env=cur_env)
    waits, runs = _scan_tickets(heavy_dir(home), cleanup=False)
    cpu_states = read_cpu_states(home)
    heavy_runs = [item for item in runs if not bool(item["data"].get("light"))]
    stuck_runs = [item for item in heavy_runs if _is_entry_stuck(cpu_states, item["name"])]
    active_heavy_runs = [item for item in heavy_runs if not _is_entry_stuck(cpu_states, item["name"])]
    light_runs = [item for item in runs if bool(item["data"].get("light"))]
    heavy_waits = [item for item in waits if not bool(item["data"].get("light"))]
    light_waits = [item for item in waits if bool(item["data"].get("light"))]
    old_pid, old_who = _old_heavy_holder(home=home)
    old_active = bool(old_pid) and not _is_entry_stuck(cpu_states, f"legacy.{old_pid}")
    running = len(active_heavy_runs) + (1 if old_active else 0)
    queued = len(heavy_waits)
    light_running = len(light_runs)
    light_queued = len(light_waits)
    now_wall = time.time()
    starve_sec = _solo_starve_sec(home=home, env=cur_env)
    solo_busy = any(
        bool(item["data"].get("solo")) and (now_wall - _ticket_started_at(item)) < starve_sec
        for item in active_heavy_runs
    )

    s = None
    if include_signals:
        try:
            s = sample(env=cur_env)
        except Exception:
            s = None
    hw = (s["ncpu"], s["mem_gb"]) if s else hardware()
    cap = effective_heavy_cap(mode_key, hw, s, heavy_setting)
    pressure = str(s["level"]) if s else "?"
    r_val = s["r"] if s else None
    load_val = s["load"] if s else None
    cpu_idle = _read_cpu_idle_readonly(heavy_dir(home), now_wall, s)
    if running == 0 and queued == 0 and light_running == 0:
        heavy_text = "idle"
    else:
        heavy_text = f"{running} running · {queued} queued"
        if light_running > 0:
            heavy_text += f" · {light_running} light running"
    return {
        "heavy": heavy_text,
        "running": running,
        "queued": queued,
        "light_running": light_running,
        "light_queued": light_queued,
        "stuck_count": len(stuck_runs),
        "mode": mode_key,
        "mode_label": T["label"],
        "cap": cap,
        "pressure": pressure,
        "r": r_val,
        "load": load_val,
        "cpu_idle": cpu_idle,
        "solo_busy": solo_busy,
        "old_heavy_who": old_who,
        "quota": quota_state(home=home),
    }


def main(argv):
    if len(argv) < 2:
        print("Usage: gate.py enter <pid> [--solo] <desc> | leave <pid> | forks <workers> | quota-note <log> | quota-wait <pid> [<rec>] | quota-clear", file=sys.stderr)
        return 2
    cmd = argv[1]
    if cmd == "enter":
        args = argv[2:]
        cmd_argv = None
        if "--" in args:
            sep_i = args.index("--")
            cmd_argv = args[sep_i + 1:]
            args = args[:sep_i]
        solo = False
        root = ""
        rest = []
        i = 0
        while i < len(args):
            a = args[i]
            if a == "--solo":
                solo = True
                i += 1
            elif a == "--root" and i + 1 < len(args):
                root = args[i + 1]
                i += 2
            else:
                rest.append(a)
                i += 1
        if not rest:
            print("Usage: gate.py enter <pid> [--solo] [--root <root>] (<desc> | -- <cmd...>)", file=sys.stderr)
            return 2
        pid = rest[0]
        if cmd_argv is not None:
            desc = clean_cmd_text(cmd_argv)[:80]
            light = is_light_job(root, cmd_argv, solo=solo)
            est_bytes = 0 if light else estimate_mem_bytes(root, cmd_argv)
        else:
            desc = " ".join(rest[1:])
            light = False
            est_bytes = DEFAULT_EST_MEM_BYTES
        who = os.environ.get("AGY_CODE") or session.caller_label()
        return enter(pid, cmd_desc=desc, solo=solo, who=who, light=light, est_bytes=est_bytes)
    if cmd == "record":
        args = argv[2:]
        cmd_argv = []
        if "--" in args:
            sep_i = args.index("--")
            cmd_argv = args[sep_i + 1:]
            args = args[:sep_i]
        root = ""
        time_file = ""
        i = 0
        while i < len(args):
            if args[i] == "--root" and i + 1 < len(args):
                root = args[i + 1]
                i += 2
            elif args[i] == "--time" and i + 1 < len(args):
                time_file = args[i + 1]
                i += 2
            else:
                i += 1
        if not time_file or not cmd_argv:
            return 0
        try:
            with open(time_file, encoding="utf-8", errors="replace") as f:
                parsed = parse_time_output(f.read())
        except OSError:
            return 0
        if parsed is not None:
            record_cost(root, cmd_argv, parsed)
        return 0
    if cmd == "leave":
        if len(argv) < 3:
            print("Usage: gate.py leave <pid>", file=sys.stderr)
            return 2
        leave(argv[2])
        return 0
    if cmd == "forks":
        val = argv[2] if len(argv) >= 3 else "auto"
        n, reason = forks(val)
        print(f"{n} {reason}" if reason else str(n))
        return 0
    if cmd == "quota-note":
        args = argv[2:]
        log_path, rec_path, model = "", "", ""
        i = 0
        while i < len(args):
            if args[i] == "--rec" and i + 1 < len(args):
                rec_path = args[i + 1]
                i += 2
            elif args[i] == "--model" and i + 1 < len(args):
                model = args[i + 1]
                i += 2
            elif not log_path:
                log_path = args[i]
                i += 1
            else:
                i += 1
        if not log_path:
            print("Usage: gate.py quota-note <log> [--rec <rec>] [--model <model>]", file=sys.stderr)
            return 2
        res = quota_note(log_path, rec_path=rec_path, model=model)
        if res.get("is_quota"):
            print(f"QUOTA\t{res['hhmm']}\t{res['err']}")
        return 0
    if cmd == "quota-wait":
        if len(argv) < 3:
            print("Usage: gate.py quota-wait <pid> [<rec>]", file=sys.stderr)
            return 2
        rec_p = argv[3] if len(argv) >= 4 else ""
        return quota_wait(argv[2], rec_path=rec_p)
    if cmd == "net-note":
        args = argv[2:]
        log_path, rec_path = "", ""
        i = 0
        while i < len(args):
            if args[i] == "--rec" and i + 1 < len(args):
                rec_path = args[i + 1]
                i += 2
            elif not log_path:
                log_path = args[i]
                i += 1
            else:
                i += 1
        if not log_path:
            print("Usage: gate.py net-note <log> [--rec <rec>]", file=sys.stderr)
            return 2
        res = net_note(log_path, rec_path=rec_path)
        if res.get("is_net"):
            print(f"NET\t{res['err']}")
        return 0
    if cmd == "net-wait":
        if len(argv) < 3:
            print("Usage: gate.py net-wait <pid> [<rec>]", file=sys.stderr)
            return 2
        rec_p = argv[3] if len(argv) >= 4 else ""
        return net_wait(argv[2], rec_path=rec_p)
    if cmd == "quota-clear":
        clear_quota()
        return 0
    print(f"Unknown subcommand: {cmd}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
