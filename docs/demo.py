#!/usr/bin/env python3
"""造一份演示用的任务登记，再用真实的 agyctl 打开它。README 的截图就是这样拍的。

不连模型、不跑任务，也不碰 ~/.local/state/agy；退出后临时目录自动删掉。

用法：python3 -I docs/demo.py [en|zh] [agyctl 的参数…]
  python3 -I docs/demo.py en          打开任务页
  python3 -I docs/demo.py en stats    打开统计页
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
    ("read_file src/checkout/CheckoutPage.tsx", "26 lines, 803 bytes", 1),
    ("mcp_agy-fast_fast_batch_search PaymentRequest", "31: if (!window.PaymentRequest) return false;", 1),
    ("edit_file src/checkout/paymentSession.ts", "OK", 1),
    ("$ pnpm typecheck", "Command exited with code 0", 21),
    ("update_steps", "OK", 1),
    ("$ pnpm test checkout", "!2 failed, 39 passed", 34),
    ("read_file src/checkout/useApplePay.ts", "38 lines, 1196 bytes", 1),
    ("edit_file src/checkout/useApplePay.ts", "OK", 1),
    ("$ pnpm test checkout", None, 26),
]
API = [("grep_search merchantSession", "7 matching lines", 1), ("edit_file api/payments/session.ts", None, 3)]
UI = [("edit_file src/checkout/ApplePayButton.tsx", "OK", 1), ("$ pnpm vitest run ApplePayButton", None, 14)]
SEARCH = [("edit_file internal/search/typo.go", "OK", 1), ("$ go test ./internal/search/...", None, 72)]
SYNC = [("$ pnpm test sync", "58 passed", 31), ("$ git commit -m 'fix: keep every offline edit'", "OK", 1)]

# 编号、类型、老板、上级、项目、批次、英文名、中文名、几分钟前开始、几分钟前结束、token、最后几步
TASKS = [
    ("a130", "lead", "claude", "", "storefront", "checkout-1", "Validate the checkout form", "结账表单校验", 58, 38, 412300, []),
    ("a131", "worker", "claude", "a130", "storefront", "checkout-1-api", "Server-side validation", "服务端校验", 55, 43, 168200, []),
    ("a132", "worker", "claude", "a130", "storefront", "checkout-1-ui", "Inline field errors", "字段错误提示", 55, 41, 197400, []),
    ("a133", "lead", "codex", "", "search/api", "search-1", "Backfill the product index", "补建商品索引", 52, 29, 523800, []),
    ("a134", "lead", "agy", "", "billing", "invoices-2", "Export invoices as PDF", "发票导出 PDF", 47, 26, 388100, []),
    ("q5", "ask", "claude", "", "notes-app", "q5", "Where is the offline cache cleared?", "离线缓存在哪里清掉的？", 36, 34, 61200, []),
    ("a136", "lead", "claude", "", "storefront", "images-1", "Lazy-load product images", "商品图片懒加载", 33, 20, 274900, []),
    ("a137", "lead", "claude", "", "notes-app", "sync-1", "Resolve offline sync conflicts", "离线同步冲突处理", 31, 12, 601500, []),
    ("a142", "lead", "claude", "", "storefront", "checkout-2", "Add Apple Pay to checkout", "结账页支持 Apple Pay", 18, 0, 0, CHECKOUT),
    ("a143", "worker", "claude", "a142", "storefront", "checkout-2-api", "Payment session endpoint", "支付会话接口", 11, 0, 0, API),
    ("a144", "worker", "claude", "a142", "storefront", "checkout-2-ui", "Apple Pay button and sheet", "支付按钮和弹层", 11, 0, 0, UI),
    ("a146", "lead", "claude", "", "notes-app", "sync-1-fix1", "Keep every offline edit", "返工第 1 轮：离线同步冲突处理", 10, 0, 0, SYNC),
    ("a147", "lead", "codex", "", "search/api", "search-2", "Typo-tolerant product search", "商品搜索支持错别字", 9, 0, 0, SEARCH),
    ("a148", "lead", "claude", "", "storefront", "docs-1", "Refresh the API docs", "更新接口文档", 2, 0, 0, None),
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
PAGE_TSX = """import { useState } from "react";
import { ApplePayButton } from "./ApplePayButton";
import { useApplePay } from "./useApplePay";
import { formatPrice } from "../lib/format";

type Props = { cartId: string; total: number; currency: string };

/** The last step of checkout: pay with a card or with Apple Pay. */
export function CheckoutPage({ cartId, total, currency }: Props) {
  const [error, setError] = useState<string | null>(null);
  const applePay = useApplePay({ cartId, total, currency, onError: setError });

  return (
    <section aria-labelledby="pay-title">
      <h1 id="pay-title">Pay {formatPrice(total, currency)}</h1>
      {applePay.available && (
        <ApplePayButton busy={applePay.busy} onClick={applePay.start} />
      )}
      {error && (
        <p role="alert" className="form-error">
          {error}
        </p>
      )}
    </section>
  );
}
"""
HOOK_TS = """import { useCallback, useMemo, useState } from "react";
import { createSession } from "./paymentSession";

type Options = {
  cartId: string;
  total: number;
  currency: string;
  onError: (message: string) => void;
};

export function useApplePay(options: Options) {
  const { cartId, total, onError } = options;
  const [busy, setBusy] = useState(false);

  const start = useCallback(async () => {
    if (busy) return;
    setBusy(true);
    try {
      const session = await createSession(cartId, total);
      const sheet = new PaymentRequest(METHODS, session.details);
      const response = await sheet.show();
      await response.complete("success");
    } catch (err) {
      // Closing the sheet is not an error, the shopper just changed their mind
      if ((err as DOMException).name !== "AbortError") onError("Payment failed");
    } finally {
      setBusy(false);
    }
  }, [busy, cartId, total, onError]);

  const available = useMemo(() => {
    if (!window.PaymentRequest) return false;
    return window.isSecureContext && total > 0;
  }, [total]);

  return { available, busy, start };
}

const METHODS = [{ supportedMethods: "https://apple.com/apple-pay" }];
"""
HOOK_DIFF = """--- a
+++ b
@@ -12,14 +12,20 @@ export function useApplePay(options: Options) {
   const [busy, setBusy] = useState(false);
 
   const start = useCallback(async () => {
+    if (busy) return;
     setBusy(true);
-    const session = await createSession(cartId, total);
-    const sheet = new PaymentRequest(METHODS, session.details);
-    const response = await sheet.show();
-    await response.complete("success");
-    setBusy(false);
-  }, [cartId, total]);
+    try {
+      const session = await createSession(cartId, total);
+      const sheet = new PaymentRequest(METHODS, session.details);
+      const response = await sheet.show();
+      await response.complete("success");
+    } catch (err) {
+      // Closing the sheet is not an error, the shopper just changed their mind
+      if ((err as DOMException).name !== "AbortError") onError("Payment failed");
+    } finally {
+      setBusy(false);
+    }
+  }, [busy, cartId, total, onError]);
 
   return { available, busy, start };
"""
SESSION_DIFF = """--- a
+++ b
@@ -1,5 +1,17 @@
 import { api } from "../api/client";
 
+export type PaymentSession = { id: string; details: PaymentDetailsInit };
+
+/** Asks the server for a merchant session that is valid for five minutes. */
+export async function createSession(cartId: string, total: number): Promise<PaymentSession> {
+  const res = await api.post(`/payments/sessions`, { cartId, total });
+  if (!res.ok) {
+    throw new Error(`Could not start the payment (${res.status})`);
+  }
+  return res.json();
+}
+
 export async function capture(sessionId: string) {
   return api.post(`/payments/${sessionId}/capture`);
 }
"""
TEST_OUT = """> storefront@4.2.0 test
> vitest run checkout

 RUN  v3.2.4 ~/work/storefront

 ✓ src/checkout/CheckoutPage.test.tsx (14 tests) 412ms
 ✓ src/checkout/paymentSession.test.ts (9 tests) 86ms
 ✓ src/checkout/ApplePayButton.test.tsx (6 tests) 158ms
 ✗ src/checkout/useApplePay.test.ts (12 tests | 2 failed) 634ms
   ✓ creates one session per attempt 41ms
   ✗ re-enables the button when the sheet is closed 212ms
   ✗ does not show an error when the shopper cancels 187ms

FAIL src/checkout/useApplePay.test.ts > re-enables the button when the sheet is closed
AssertionError: expected true to be false
 ❯ src/checkout/useApplePay.test.ts:58:31

FAIL src/checkout/useApplePay.test.ts > does not show an error when the shopper cancels
Error: Unhandled rejection: AbortError: The user closed the sheet
 ❯ src/checkout/useApplePay.ts:19:34

 Test Files  1 failed | 3 passed (4)
      Tests  2 failed | 39 passed (41)
   Duration  2.91s
"""
SEARCH_OUT = """## Query 1 [text] PaymentRequest
src/checkout/useApplePay.ts
  18: const sheet = new PaymentRequest(METHODS, session.details);
  31: if (!window.PaymentRequest) return false;
src/types/payment.d.ts
   4: interface PaymentRequestInit {
   9: declare class PaymentRequest extends EventTarget {
## Query 2 [text] merchantSession
api/payments/session.ts
  12: export async function merchantSession(cart: Cart) {
"""
# 步骤详情页看的完整内容；没写到的步骤按动作现编一段短的
DETAILS = {
    "mcp_agy-fast_fast_batch_search PaymentRequest": {"n": "mcp_agy-fast_fast_batch_search", "p": {"queries": [{"pattern": "PaymentRequest", "type": "text", "path": "src"}, {"pattern": "merchantSession", "type": "text", "path": "api"}]}, "o": SEARCH_OUT},
    "$ pnpm typecheck": {"n": "run_command", "p": {"CommandLine": "pnpm typecheck"}, "c": 0, "o": "> storefront@4.2.0 typecheck\n> tsc --noEmit\n"},
    "$ pnpm test checkout": {"n": "run_command", "p": {"CommandLine": "agy-heavy pnpm test checkout -- --reporter=verbose 2>&1 | tail -n 40; echo \"exit ${pipestatus[1]}\""}, "c": 1, "o": TEST_OUT},
    "edit_file src/checkout/useApplePay.ts": {"n": "edit_file", "p": {"Path": "src/checkout/useApplePay.ts"}, "f": [("src/checkout/useApplePay.ts", HOOK_DIFF)]},
    "edit_file src/checkout/paymentSession.ts": {"n": "edit_file", "p": {"Path": "src/checkout/paymentSession.ts"}, "f": [("src/checkout/paymentSession.ts", SESSION_DIFF)]},
}
# 正在跑的那步底下的进程：(层级, 程序, 参数)；端口写在 --port 后面，真的会监听
PROCS = [
    (0, "node", ".bin/pnpm test checkout"),
    (1, "node", ".bin/vitest run checkout --reporter=verbose"),
    (2, "node", "vitest/worker.js --pool forks --id 1"),
    (2, "node", "vitest/worker.js --pool forks --id 2"),
    (0, "node", ".bin/vite preview --port 5173"),
]
# 演示进程用 perl 假扮：占一点内存、监听端口，改掉 argv[0] 让 ps 里看起来像 node
FAKE_NODE = """use IO::Socket::INET; my ($port) = "@ARGV" =~ /--port (\\d+)/;
my $s = IO::Socket::INET->new(LocalAddr => "127.0.0.1", LocalPort => $port, Listen => 1, ReuseAddr => 1) if $port;
my $mb = "$0 @ARGV" =~ /worker.*(\\d)$/ ? 48 + 5 * $1 : $0 =~ /vitest/ ? 42 : $0 =~ /vite/ ? 37 : 24;
my $mem = "a" x ($mb << 20);
while (1) { $mem =~ tr/a/a/; select(undef, undef, undef, $mb > 50 ? 0.2 : 0.5); }
"""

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
            rows.append({**row, "c": 1} if out.startswith("!") else row)
    return rows


def dump(rows):
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def detail_rows(rows, root, lang="en"):
    """给每个步骤配上完整内容，格式和 stepstore.py 写的一样。"""
    ended = {r["i"]: r for r in rows if "e" in r}
    out = []
    for r in rows:
        if "d" not in r:
            continue
        desc, end = r["d"], ended.get(r["i"])
        d = dict(DETAILS.get(desc) or {})
        if not d:
            tool, _, arg = desc.partition(" ")
            if tool == "$":
                d = {"n": "run_command", "p": {"CommandLine": arg}, "c": 0, "o": f"> storefront@4.2.0 {arg.split()[-1]}\n\nDone in {(end or {}).get('s', 1)}.2s\n"}
            elif tool == "update_steps":
                d = {"n": tool, "p": {"steps": [{"title": x, "status": "completed" if i < 4 else "in_progress" if i == 4 else "pending"} for i, x in enumerate(TODO[lang])]}}
            elif tool == "grep_search":
                d = {"n": tool, "p": {"Query": arg}, "o": f"src/lib/format.ts:12:  const {arg} = value;\n"}
            else:
                d = {"n": tool, "p": {"Path": arg}, "o": (end or {}).get("o", "")}
        if d.get("f"):
            d["f"] = [{"path": os.path.join(root, path), "diff": diff} for path, diff in d["f"]]
        if end is None:
            d = {k: d[k] for k in ("n", "p")}
        out.append({"i": r["i"], **d})
    return dump(out)


def history(runs, home, now, rng):
    """前七天跑完的任务和审核，给统计页看的。"""
    n = 0
    midnight = now - (now - time.timezone) % 86400
    for day, tasks in zip(range(6, -1, -1), (8, 13, 17, 11, 21, 27, 32)):
        for _ in range(tasks):
            hour = rng.choice((0, 1, 8, 9, 10, 10, 11, 11, 13, 14, 14, 15, 16, 16, 17, 20, 21, 21, 22, 23))
            if day == 0:  # 今天只能排到现在为止
                hour = rng.randint(0, max(0, (now - midnight) // 3600 - 1))
            start = midnight - day * 86400 + hour * 3600 + rng.randint(0, 3400)
            took = rng.randint(6, 55) * 60
            if start + took > now - 3600 or n >= 129:
                continue
            n += 1
            proj = rng.choice(("storefront", "storefront", "search/api", "billing", "notes-app"))
            fix = rng.random() < 0.2
            tokens = took * rng.randint(260, 620)
            root = os.path.join(home, "work", proj)
            base = {"proj": proj, "root": root, "state": os.path.join(root, ".agy"), "group": "history", "by": "history"}
            rec = {"kind": "agy", "role": "lead", "batch": f"done-{n}", "title": f"done-{n}", "model": WORKER, "effort": "xhigh", "start": start - rng.randint(0, 90),
                   "run": start, "end": start + took, "rc": 0, "tokens": tokens, "review_verdict": "pass" if rng.random() < 0.72 else "rework", **base}
            if fix:
                rec["fix_of"] = "done"
            write(os.path.join(runs, f"a{n}.rec"), dump_rec(rec))
            write(os.path.join(runs, f"a{n}.steps"), dump(step_rows(start, start + took, [], rng)))
            sec = rng.randint(90, 260)
            rev = {"kind": "review", "role": "review", "parent": f"a{n}", "batch": f"done-{n}-review", "model": REVIEWER, "effort": "xhigh", "start": start + took, "run": start + took,
                   "end": start + took + sec, "rc": 0, "tokens": sec * rng.randint(500, 900), "cost": round(rng.uniform(0.2, 0.9), 4), "review_verdict": rec["review_verdict"], **base}
            write(os.path.join(runs, f"r{n}.rec"), dump_rec(rev))


def dump_rec(rec):
    return "".join(f"{k}={v}\n" for k, v in rec.items())


def fake_procs(home):
    """起一组演示进程，返回 (最上层进程, 全部进程)。没有 perl 就不起，进程页会写没有在跑的程序。"""
    perl, root = shutil.which("perl"), os.path.join(home, "work", "storefront")
    os.makedirs(root, exist_ok=True)
    if not perl:
        return None
    script = ["use POSIX;", "setpgrp(0, 0);"]
    for name in {a.split()[0] for _, _, a in PROCS}:
        write(os.path.join(root, "node_modules", name), FAKE_NODE)

    def spawn(i):
        depth, prog, args = PROCS[i]
        argv = [prog, os.path.join(root, "node_modules", args.split()[0]), *args.split()[1:]]
        kids = []
        for j in range(i + 1, len(PROCS)):
            if PROCS[j][0] <= depth:
                break
            if PROCS[j][0] == depth + 1:
                kids.append(j)
        body = "".join(spawn(j) for j in kids)
        # 先放出子进程，再把自己换成假的 node；父子关系就和真的一样
        return "if (!fork()) { " + body + "exec { '" + perl + "' } " + ", ".join("'" + a + "'" for a in argv) + "; }\n"

    for i, (depth, _, _) in enumerate(PROCS):
        if depth == 0:
            script.append(spawn(i))
    script.append("sleep 86400;")
    return subprocess.Popen([perl, "-e", "\n".join(script)], cwd=root)


def build(home, lang, pids, agy_pid=0):
    """在演示用的家目录里写好登记；pids 是几个 sleep 进程，让任务看起来在跑。"""
    now, rng = int(time.time()), random.Random(7)
    base = os.path.join(home, ".local", "state", "agy")
    runs = os.path.join(base, "runs")
    write(os.path.join(base, "settings"), f"AGY_LANG={lang}\nAGY_PLANNER=claude\nAGY_PLANNER_MODEL=claude-opus-5-6\nAGY_PLANNER_EFFORT=xhigh\n")
    for sid, client, *_ in BOSSES.values():
        write(os.path.join(base, "sessions", sid), f"group={sid}\nhost={sid[:8]}\nkind=\nclient={client}\n")
    _, _, app, ver, model, effort = BOSSES["claude"]
    write(os.path.join(base, "boss.last"), f"boss_tool=claude\nboss_app={app}\nboss_ver={ver}\nboss_model={model}\nboss_effort={effort}\n")
    for n, (who, cmd) in enumerate((("a142", "pnpm test"), ("a147", "go test"))):
        write(os.path.join(base, "heavy", f"r.{time.time_ns():020d}.{pids[n + 1]}"),
              json.dumps({"who": who, "cmd": cmd, "solo": False, "light": False, "est": 0, "started_at": now - 30}))

    history(runs, home, now, rng)
    checkout = os.path.join(home, "work", "storefront", "src", "checkout")
    write(os.path.join(checkout, "CheckoutPage.tsx"), PAGE_TSX)
    write(os.path.join(checkout, "useApplePay.ts"), HOOK_TS)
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
        if code != "a148":  # 同目录已有任务在跑，这一条在排队
            rec["run"] = start
        if not live:
            rec.update(end=end, rc=0, tokens=tokens)
        if code == "a146":
            rec["review_state"] = "running"
        if code == "a137":
            review = os.path.join(state, batch + ".review.md")
            write(review, REVIEW)
            rec.update(review_file=review, review_verdict="rework", review_state="done", next="a146")
        if code == "a142" and agy_pid:
            rec["agy_pid"] = agy_pid
        write(os.path.join(runs, code + ".rec"), dump_rec(rec))
        if tail is not None:
            rows = step_rows(start, end, tail, rng)
            write(os.path.join(runs, code + ".steps"), dump(rows))
            write(os.path.join(runs, code + ".detail"), detail_rows(rows, root, lang))
            if live:
                write(os.path.join(runs, code + ".use"), dump({"t": r["t"], "k": rng.randint(4000, 22000)} for r in rows if "t" in r))
    todo = [{"text": x, "state": "done" if i < 4 else "doing" if i == 4 else "todo"} for i, x in enumerate(TODO[lang])]
    write(os.path.join(runs, "a142.todo"), json.dumps({"t": now, "items": todo}, ensure_ascii=False))
    en, zh = next((x[6], x[7]) for x in TASKS if x[0] == "a142")
    write(os.path.join(home, "work", "storefront", ".agy", "checkout-2.md"), BRIEF[lang].format(title=zh if lang == "zh" else en))


def main():
    args = sys.argv[1:]
    lang = args.pop(0) if args and args[0] in ("en", "zh") else "en"
    real_home = os.path.expanduser("~")
    home = os.path.realpath(tempfile.mkdtemp(prefix="agyctl-demo-"))
    signal.signal(signal.SIGHUP, lambda *_: sys.exit(1))  # 直接关掉终端窗口时也要清理
    sleepers = [subprocess.Popen(["sleep", "86400"]) for _ in range(3)]
    agy = fake_procs(home)
    try:
        build(home, lang, [p.pid for p in sleepers], agy.pid if agy else 0)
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
        if agy:
            os.killpg(agy.pid, signal.SIGKILL)
            agy.wait()
        for p in sleepers:
            p.kill()
        shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
