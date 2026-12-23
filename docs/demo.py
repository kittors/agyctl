#!/usr/bin/env python3
"""造一份演示用的任务登记，再用真实的 agyctl 打开它。README 的截图就是这样拍的。

不连模型、不跑任务，也不碰 ~/.local/state/agy；退出后临时目录自动删掉。

用法：python3 -I docs/demo.py [en|zh] [agyctl 的参数…]
  python3 -I docs/demo.py en          打开任务页
  python3 -I docs/demo.py zh set      打开设置页
  python3 -I docs/demo.py en list     只打印
"""
import json
import os
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WORKER, REVIEWER = "gemini-helium-xhigh", "gemini-4-carbon-high"

# 会话编号、宿主、名称、版本、模型、强度
BOSSES = {
    "claude": ("3f7a91c4-5b0e-4d21-9c6a-71e2d8b40f13", "claude", "Claude Code", "2.1.354", "claude-opus-5-6", "high"),
    "codex": ("b8206e5d-19c7-4f3a-8e52-0a6d4c93b7e1", "codex", "Codex", "", "gpt-6.3-astra", "high"),
    "agy": ("e41c7d92-6a35-4b08-b1f7-95d2c80e3a64", "antigravity", "Antigravity", "", "gemini-4-carbon-high", "high"),
}

# 前面的步骤从这里随机挑
FILES = ("src/app/routes.tsx", "src/api/client.ts", "src/lib/format.ts", "src/components/Form.tsx", "src/i18n/en.json")
WORDS = ("useQuery", "formatPrice", "onSubmit", "retryDelay", "baseRev")
CHECKS = ("$ pnpm lint", "$ pnpm typecheck", "$ pnpm vitest run Form", "$ pnpm build")

# 最后几步：(动作, 结果, 秒数)；结果是 None 表示还在跑，以 ! 开头表示没成功
CHECKOUT = [
    ("read_file src/checkout/CheckoutPage.tsx", "214 lines, 8123 bytes", 1),
    ("grep_search PaymentRequest", "12 matching lines", 1),
    ("edit_file src/checkout/paymentSession.ts", "OK", 1),
    ("$ pnpm typecheck", "Command exited with code 0", 21),
    ("update_steps", "OK", 1),
    ("$ pnpm test checkout", "!2 failed, 39 passed", 34),
    ("read_file src/checkout/useApplePay.ts", "96 lines, 3310 bytes", 1),
    ("edit_file src/checkout/useApplePay.ts", "OK", 1),
    ("$ pnpm test checkout", None, 26),
]
API = [("grep_search merchantSession", "7 matching lines", 1), ("edit_file api/payments/session.ts", None, 3)]
UI = [("edit_file src/checkout/ApplePayButton.tsx", "OK", 1), ("$ pnpm vitest run ApplePayButton", None, 14)]
SEARCH = [("edit_file internal/search/typo.go", "OK", 1), ("$ go test ./internal/search/...", None, 72)]
SYNC = [("$ pnpm test sync", "58 passed", 31), ("$ git commit -m 'fix: keep every offline edit'", "OK", 1)]

# 编号、类型、老板、上级、项目、批次、英文名、中文名、几分钟前开始、几分钟前结束、token、最后几步
TASKS = [
    ("a30", "lead", "claude", "", "storefront", "checkout-1", "Validate the checkout form", "结账表单校验", 58, 38, 412300, []),
    ("a31", "worker", "claude", "a30", "storefront", "checkout-1-api", "Server-side validation", "服务端校验", 55, 43, 168200, []),
    ("a32", "worker", "claude", "a30", "storefront", "checkout-1-ui", "Inline field errors", "字段错误提示", 55, 41, 197400, []),
    ("a33", "lead", "codex", "", "search/api", "search-1", "Backfill the product index", "补建商品索引", 52, 29, 523800, []),
    ("a34", "lead", "agy", "", "billing", "invoices-2", "Export invoices as PDF", "发票导出 PDF", 47, 26, 388100, []),
    ("q5", "ask", "claude", "", "notes-app", "q5", "Where is the offline cache cleared?", "离线缓存在哪里清掉的？", 36, 34, 61200, []),
    ("a36", "lead", "claude", "", "storefront", "images-1", "Lazy-load product images", "商品图片懒加载", 33, 20, 274900, []),
    ("a37", "lead", "claude", "", "notes-app", "sync-1", "Resolve offline sync conflicts", "离线同步冲突处理", 31, 12, 601500, []),
    ("a42", "lead", "claude", "", "storefront", "checkout-2", "Add Apple Pay to checkout", "结账页支持 Apple Pay", 18, 0, 0, CHECKOUT),
    ("a43", "worker", "claude", "a42", "storefront", "checkout-2-api", "Payment session endpoint", "支付会话接口", 11, 0, 0, API),
    ("a44", "worker", "claude", "a42", "storefront", "checkout-2-ui", "Apple Pay button and sheet", "支付按钮和弹层", 11, 0, 0, UI),
    ("a46", "lead", "claude", "", "notes-app", "sync-1-fix1", "Keep every offline edit", "返工第 1 轮：离线同步冲突处理", 10, 0, 0, SYNC),
    ("a47", "lead", "codex", "", "search/api", "search-2", "Typo-tolerant product search", "商品搜索支持错别字", 9, 0, 0, SEARCH),
    ("a48", "lead", "claude", "", "storefront", "docs-1", "Refresh the API docs", "更新接口文档", 2, 0, 0, None),
    ("c19", "codex", "agy", "", "billing", "usage-billing", "Usage-based billing", "按用量计费", 4, 0, 0, None),
    ("q7", "ask", "codex", "", "search/api", "q7", "Why do webhooks retry twice?", "回调为什么会重试两次？", 1, 0, 0, None),
]
TODO = {
    "en": ["Read the brief and the checkout code", "Split off the API and UI workers", "Create the payment session",
           "Hook up the payment sheet", "Fix the cancel flow", "Capture the 4 key screens", "Commit and write the report"],
    "zh": ["读说明和结账代码", "拆出接口和界面两个分身", "建支付会话", "接上支付弹层", "修取消支付的流程", "截 4 张关键图", "提交并写汇报"],
}
BRIEF = {
    "en": "# {title}\n\n## Goal\nShoppers on Safari can pay with Apple Pay without leaving the checkout page.\n",
    "zh": "# {title}\n\n## 目标\nSafari 用户不离开结账页就能用 Apple Pay 付款。\n",
}
REVIEW = """结论：返工
档位：细审（动了界面，源码改动 412 行）
必须改：
- [1] 断网时连改两次，联网后只剩第二次（`src/sync/queue.ts:64`）
  - 原因：`enqueue` 只拿笔记编号当键，第二次修改覆盖了还没发出的第一次；服务端发现缺一版，把后面的也丢了。
  - 改法：键改成「笔记编号 + baseRev」，发送前按 `baseRev` 排序；`flush` 失败时整批留在队列里。
  - 同因：`src/sync/attachments.ts:31` 的附件队列是同样写法，一起改。
  - 验证：给「断网改两次再联网」补用例，`pnpm test sync` 全过；手动断网重放一次，两处修改都在。
需要老板看：
- 无
建议（不返工）：
- 冲突提示可以写明是哪台设备改的。
"""


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def step_rows(start, end, tail, rng):
    """一次运行的步骤记录：前面随机铺满，最后几步照 tail 写。编号跳一格代表模型又回复了一次。"""
    spans, cur = [], end
    for desc, out, sec in reversed(tail):
        spans.insert(0, (cur - sec, desc, out, sec))
        cur -= sec + rng.randint(3, 9)
    t, filler = start + 4, []
    while t < cur - 40:
        for _ in range(rng.randint(1, 3)):
            desc, out, sec = rng.choice([
                (f"read_file {rng.choice(FILES)}", f"{rng.randint(40, 400)} lines, 5200 bytes", 1),
                (f"grep_search {rng.choice(WORDS)}", f"{rng.randint(2, 30)} matching lines", 1),
                (f"edit_file {rng.choice(FILES)}", "OK", 1),
                (rng.choice(CHECKS), "Command exited with code 0", rng.randint(8, 30)),
            ])
            filler.append((t, desc, out, sec))
            t += sec + 1
        t += rng.randint(6, 45)
    rows, i = [], 0
    for t, desc, out, sec in filler + spans:
        i += 2
        rows.append({"i": str(i), "t": int(t), "d": desc})
        if out is not None:
            row = {"i": str(i), "e": int(t + sec), "o": out.lstrip("!"), "s": sec}
            rows.append({**row, "x": 1} if out.startswith("!") else row)
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def build(home, lang, pids):
    """在演示用的家目录里写好登记；pids 是几个 sleep 进程，让任务看起来在跑。"""
    now, rng = int(time.time()), random.Random(7)
    base = os.path.join(home, ".local", "state", "agy")
    runs = os.path.join(base, "runs")
    write(os.path.join(base, "settings"), f"AGY_LANG={lang}\nAGY_PLANNER=claude\nAGY_PLANNER_MODEL=claude-opus-5-6\nAGY_PLANNER_EFFORT=xhigh\n")
    for sid, client, *_ in BOSSES.values():
        write(os.path.join(base, "sessions", sid), f"group={sid}\nhost={sid[:8]}\nkind=\nclient={client}\n")
    _, _, app, ver, model, effort = BOSSES["claude"]
    write(os.path.join(base, "boss.last"), f"boss_tool=claude\nboss_app={app}\nboss_ver={ver}\nboss_model={model}\nboss_effort={effort}\n")
    for n, (who, cmd) in enumerate((("a42", "pnpm test"), ("a47", "go test"))):
        write(os.path.join(base, "heavy", f"r.{time.time_ns():020d}.{pids[n + 1]}"),
              json.dumps({"who": who, "cmd": cmd, "solo": False, "light": False, "est": 0, "started_at": now - 30}))

    for code, role, boss, parent, proj, batch, en, zh, t0, t1, tokens, tail in TASKS:
        sid, client, app, ver, bmodel, beffort = BOSSES[boss]
        title, live = (zh if lang == "zh" else en), t1 == 0
        root = os.path.join(home, "work", proj)
        state = os.path.join(root, ".agy")
        start, end = now - t0 * 60, now - t1 * 60
        ask, plan = role == "ask", role == "codex"
        rec = {
            "kind": role if (ask or plan) else "agy", "role": role, "client": client, "group": sid, "by": sid,
            "host": sid[:8], "parent": parent, "batch": batch, "proj": proj, "root": root, "state": state,
            "title": title, "start": start, "pid": pids[0], "boss_tool": boss, "boss_app": app, "boss_ver": ver,
            "boss_model": bmodel, "boss_effort": beffort, "model": WORKER, "effort": "xhigh",
        }
        if parent:
            rec["name"] = batch.rsplit("-", 1)[1]
        if plan:
            rec.update(planner="claude", model="claude-opus-5-6")
        if ask:
            rec.update(model="gemini-helium-high", effort="high")
        if code != "a48":  # 同目录已有任务在跑，这一条在排队
            rec["run"] = start
        if not live:
            rec.update(end=end, rc=0, tokens=tokens)
        if code == "a46":
            rec["review_state"] = "running"
        if code == "a37":
            review = os.path.join(state, batch + ".review.md")
            write(review, REVIEW)
            rec.update(review_file=review, review_verdict="rework", review_state="done", next="a46")
        write(os.path.join(runs, code + ".rec"), "".join(f"{k}={v}\n" for k, v in rec.items()))
        if tail is not None:
            write(os.path.join(runs, code + ".steps"), step_rows(start, end, tail, rng))
    todo = [{"text": x, "state": "done" if i < 4 else "doing" if i == 4 else "todo"} for i, x in enumerate(TODO[lang])]
    write(os.path.join(runs, "a42.todo"), json.dumps({"t": now, "items": todo}, ensure_ascii=False))
    en, zh = next((x[6], x[7]) for x in TASKS if x[0] == "a42")
    write(os.path.join(home, "work", "storefront", ".agy", "checkout-2.md"), BRIEF[lang].format(title=zh if lang == "zh" else en))


def main():
    args = sys.argv[1:]
    lang = args.pop(0) if args and args[0] in ("en", "zh") else "en"
    real_home = os.path.expanduser("~")
    home = os.path.realpath(tempfile.mkdtemp(prefix="agyctl-demo-"))
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(1))  # 直接关掉终端窗口时也要清理
    sleepers = [subprocess.Popen(["sleep", "86400"]) for _ in range(3)]
    try:
        build(home, lang, [p.pid for p in sleepers])
        bars = os.path.join("Library", "Fonts", "agyctl-bars.ttf")
        if os.path.isfile(os.path.join(real_home, bars)):  # 装过柱图字体才用它画走势
            os.makedirs(os.path.dirname(os.path.join(home, bars)))
            shutil.copy(os.path.join(real_home, bars), os.path.join(home, bars))
        env = {k: v for k, v in os.environ.items() if not k.startswith("AGY_")}
        machine = os.path.join(home, "machine.json")  # 固定机器信号，截图不受本机忙闲影响
        write(machine, json.dumps({"level": 1, "r": 0.68, "cpu_idle": 0.57, "ncpu": 10, "mem_gb": 32}))
        env.update(HOME=home, AGY_HOME=os.path.join(home, ".local", "state", "agy"), AGY_GATE_FAKE=machine)
        return subprocess.run([sys.executable, os.path.join(REPO, "scripts", "agyctl"), *args], env=env, cwd=home).returncode
    finally:
        for p in sleepers:
            p.kill()
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
