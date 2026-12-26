"""中英文界面文案与显示工具：所有给人看的文字都在 MESSAGES 表里（en、zh 两列）。

命令名、参数名、参数值一律保持英文；这里只负责显示层文本与宽字符对齐。
本模块仅导入纯标准库的 settings.py 以共享设置范围常量，无循环依赖；resolve_lang 直接轻量读取全机 settings 文件中的 AGY_LANG。
"""
import os
import re
import sys
import time
import unicodedata

import settings
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)
import cmdparse  # noqa: E402

LANG_VALUES = ("auto", "en", "zh")
DEFAULT_LANG = "auto"

# (en, zh)：每个键的占位符集合必须两边完全一致（由单测强制校验）。
MESSAGES = {
    # 通用
    "common.yes": ("Yes", "是"),
    "common.no": ("No", "否"),
    "common.cancel": ("Cancel", "取消"),
    "common.confirm": ("Confirm", "确定"),
    "common.back": ("Back", "返回"),
    "common.none": ("none", "无"),
    "common.unknown": ("unknown", "未知"),
    "common.terminal": ("terminal", "终端"),
    "common.session": ("session", "会话"),
    "common.side_chat": ("side chat", "旁聊"),
    "common.child_session": ("child session", "子会话"),
    "common.yesterday": ("yest {hm}", "昨天 {hm}"),
    "common.today": ("today {hm}", "今天 {hm}"),
    "common.ended_at": ("ended {when}", "{when} 结束"),
    "common.started_at": ("started {when}", "{when} 开始"),
    "common.more_projects": ("{shown} (of {total})", "{shown} 等 {total} 个"),

    # 语言与档位显示名（参数值本身始终保持英文）
    "lang.auto": ("Auto (now {name})", "自动（现在是{name}）"),
    "lang.auto_opt": ("Auto (follow system)", "跟随系统"),
    "lang.en": ("English", "英文"),
    "lang.zh": ("Chinese", "中文"),
    "mode.gentle": ("gentle", "温和"),
    "mode.balanced": ("balanced", "均衡"),
    "mode.extreme": ("extreme", "极限"),
    "pressure.1": ("normal", "正常"),
    "pressure.2": ("warning", "紧张"),
    "pressure.4": ("critical", "非常紧张"),
    "pressure.unknown": ("unknown", "未知"),

    # 任务状态
    "st.running": ("running", "在跑"),
    "st.queued": ("queued", "排队"),
    "st.starting": ("starting", "启动中"),
    "st.done": ("done", "做完了"),
    "st.stopped": ("stopped", "已停掉"),
    "st.stopped_by": ("stopped by {by}", "已停掉（{by} 停的）"),
    "st.failed": ("failed", "出错了"),
    "st.failed_rc": ("failed ({rc})", "出错了（{rc}）"),
    "st.interrupted": ("interrupted", "已中断"),
    "st.gone": ("gone", "进程没了"),
    "st.fail_start": ("start failed", "没启动起来"),
    "st.ask": ("needs input", "等人回答"),
    "st.reviewing": ("reviewing", "正在审核"),
    "st.subagents": ("{n} built-in subagent(s)", "用了 {n} 个自带子代理"),
    "review.pass": ("passed", "通过"),
    "review.rework": ("rework", "返工"),
    "review.rework_limit": ("rework limit", "返工到上限"),
    "review.ask": ("needs input", "问老板"),
    "review.running": ("reviewing", "正在审核"),

    # 正在干什么 / 排队 / 等待
    "doing.starting": ("starting up", "刚启动，正在看说明"),
    "doing.queued_dir": ("queued: same dir busy", "排队：同目录有另一个 agy 在跑"),
    "doing.planning": ("planning", "正在出方案"),
    "doing.planning_model": ("planning · {model}", "正在出方案 · {model}"),
    "doing.thinking": ("thinking", "正在想下一步"),
    "doing.thinking_last": ("thinking (last: {last})", "正在想下一步（上一步：{last}）"),
    "doing.running_step": ("running {step}", "正在{step}"),
    "doing.tests": ("running tests", "正在跑测试"),
    "doing.tests_done": ("ran tests", "跑测试"),
    "doing.build": ("building", "正在构建"),
    "doing.build_done": ("built", "构建"),
    "doing.cmd": ("running command", "正在跑命令"),
    "doing.cmd_done": ("ran command", "跑命令"),
    "doing.cmd_named": ("running {cmd}", "正在跑 {cmd}"),
    "doing.cmd_named_done": ("ran {cmd}", "跑 {cmd}"),
    "doing.read_file": ("reading {name}", "正在读 {name}"),
    "doing.read_file_done": ("read {name}", "读 {name}"),
    "doing.read_code": ("reading code", "正在读代码"),
    "doing.read_code_done": ("read code", "读代码"),
    "doing.edit_file": ("editing {name}", "正在改 {name}"),
    "doing.edit_file_done": ("edited {name}", "改 {name}"),
    "doing.edit_code": ("editing code", "正在改代码"),
    "doing.edit_code_done": ("edited code", "改代码"),
    "doing.search": ("searching code", "正在查代码"),
    "doing.search_done": ("searched code", "查代码"),
    "doing.work": ("working", "正在干活"),
    "doing.work_done": ("worked", "干活"),
    "doing.waiting_quota": ("quota wait, {hhmm}", "限流中，{hhmm} 恢复"),
    "doing.waiting_dir": ("queued: {who} in same dir", "排队：同目录有 {who} 在跑"),
    "doing.waiting_heavy": ("heavy queue: {why}", "等重活：{why}"),
    "doing.waiting_mem": ("waiting for memory", "等内存腾出来"),
    "doing.stuck_heavy": ("may be stalled: {cmd} idle {dur}", "可能卡住：{cmd} {dur}没动静"),
    "doing.idle": ("idle {dur}", "{dur}没动静"),
    "doing.idle_hint": ("idle {dur}, thinking?", "{dur}没动静，可能在想或跑长命令"),
    "doing.idle_stall": ("idle {dur}, stalled?", "{dur}没动静，可能卡住了"),
    "doing.step_running": ("running", "进行中"),
    "doing.step_failed": ("failed", "没成功"),
    "doing.step_sec": ("{s}s", "{s} 秒"),

    # 一步一行动作/目标/结果与走势
    "step.act.read": ("read", "读"),
    "step.act.search": ("find", "查"),
    "step.act.edit": ("edit", "改"),
    "step.act.run": ("run", "跑"),
    "step.act.note": ("note", "记"),
    "step.act.do": ("do", "做"),
    "step.target.script": ("{prog} script", "{prog} 脚本"),
    "step.target.cmd": ("command", "命令"),
    "step.target.checks": ("checks", "检查"),
    "step.target.checklist": ("checklist", "待办清单"),
    "step.target.bgtask": ("bg task", "后台任务"),
    "step.target.inbox": ("inbox", "插话"),
    "step.target.files": ("{name} ({total} files)", "{name} 等 {total} 个文件"),
    "step.target.code": ("code", "代码"),
    "step.target.task": ("task", "任务"),
    "step.res.lines": ("{n} lines", "{n} 行"),
    "step.res.matches": ("{n} matches", "{n} 处"),
    "step.res.files_changed": ("{n} files changed", "改了 {n} 个文件"),
    "step.res.tests_pass": ("{n} passed", "{n} 个通过"),
    "step.res.tests_fail": ("{n} failed", "{n} 个没通过"),
    "step.res.pass": ("passed", "通过"),
    "step.res.fail": ("failed", "没通过"),
    "step.summary.total": ("{n} steps", "共 {n} 步"),
    "step.summary.with_fail": ("{n} steps, {f} failed", "共 {n} 步，{f} 步没成功"),
    "step.res.not_found": ("not found", "文件不存在"),
    "step.res.is_dir": ("is a directory", "是目录"),
    "step.res.bad_range": ("line out of range", "行号超出范围"),
    "step.res.partial_edit": ("{done}/{total} edited", "{total} 个文件改了 {done} 个"),
    "step.res.bad_args": ("bad args", "参数不对"),
    "step.res.failed": ("failed", "没成功"),
    "step.res.running": ("● running", "● 进行中"),
    "step.thinking": ("thinking", "想下一步"),
    "tui.conc.label": ("conc", "并发"),
    "tui.conc.val": ("{n}", "{n} 个"),
    "tui.req.label": ("req", "请求"),
    "tui.req.val": ("{n}/m", "{n} 次/分"),
    "tui.conc.peak_60": ("1h peak {n}", "近 1 小时最高 {n} 个"),
    "tui.conc.peak_30": ("30m peak {n}", "近 30 分钟最高 {n} 个"),
    "tui.conc.peak_short": ("peak {n}", "最高 {n} 个"),
    "tui.req.peak": ("peak {n}", "最高 {n} 次"),
    "tui.recent_actions.title": ("{code} recent", "{code} 最近动作"),
    "tui.recent_actions.empty": ("No steps yet.", "还没有步骤记录"),

    # gate 票据原因（显示时翻译，不改运行记录）
    "why.queued": ("queued", "排队中"),
    "why.no_signals": ("no signals, single slot", "拿不到系统信息，先跑一个"),
    "why.pressure_critical": ("memory pressure critical", "内存非常紧张"),
    "why.tight_swapping": ("memory tight and swapping", "内存紧张且在换页"),
    "why.exclusive": ("exclusive job, waiting", "独占重活，等别的跑完"),
    "why.at_cap": ("at cap {n}", "已达上限 {n}"),
    "why.cooling": ("cooling down", "刚放行过，冷却中"),
    "why.pressure_warning": ("memory pressure warning", "内存紧张"),
    "why.warn_cap": ("memory pressure warning (at cap {n})", "内存紧张（已达警告上限 {n}）"),
    "why.light_cap": ("light at cap {n}", "小活已达上限 {n}"),
    "why.low_memory": ("low memory headroom", "可用内存不够"),
    "why.cpu_busy": ("CPU busy", "处理器忙"),
    "why.swapping": ("swapping", "在换页"),
    "why.ahead": ("{idx} ahead, {running} running", "前面 {idx} 个，{running} 个在跑"),
    "why.wait_solo_run": ("waiting for {who} (exclusive, {dur}){more}", "等 {who}（独占，跑了 {dur}）{more}"),
    "why.wait_run": ("waiting for {who} ({dur}){more}", "等 {who}（跑了 {dur}）{more}"),
    "why.wait_solo_queue": ("waiting for {who} (exclusive, queued {dur}){more}", "等 {who}（独占，已等 {dur}）{more}"),
    "why.wait_queue": ("waiting for {who} (queued {dur}){more}", "等 {who}（已等 {dur}）{more}"),
    "why.more_total": (", {n} total", "，共 {n} 个"),
    "why.prefix_cap": ("at cap {n}, {rest}", "已达上限 {n}，{rest}"),
    "why.prefix_warn_cap": ("warning cap {n}, {rest}", "内存警告上限 {n}，{rest}"),
    "why.prefix_exclusive": ("exclusive, {rest}", "独占重活，{rest}"),

    # 并发汇总与页脚
    "conc.agy": ("agy {n}", "agy {n}"),
    "conc.forks": ("forks {n}/{cap}", "分身 {n}/{cap}"),
    "conc.codex": ("codex {n}", "codex {n}"),
    "conc.heavy": ("heavy {run}/{cap}", "重活 {run}/{cap}"),
    "conc.heavy_idle": ("heavy {text}", "重活 {text}"),
    "conc.queued": ("queued {n}", "排队 {n}"),
    "conc.line": (
        "agy {leaders} leaders + {forks} forks (cap {fork_cap}) · codex {codex} · {heavy}",
        "agy {leaders} 负责人 + {forks} 分身（上限 {fork_cap}） · codex {codex} · {heavy}",
    ),
    "conc.line_one": (
        "agy {leaders} leader + {forks} fork (cap {fork_cap}) · codex {codex} · {heavy}",
        "agy {leaders} 负责人 + {forks} 分身（上限 {fork_cap}） · codex {codex} · {heavy}",
    ),
    "conc.mem_tight": ("memory tight", "内存紧张"),
    "conc.mem_critical": ("memory critical", "内存非常紧张"),
    "conc.quota_wait": ("quota wait, {hhmm}", "限流中，{hhmm} 恢复"),
    "conc.quota_half": ("quota recovery", "限流恢复中"),
    "footer.heavy": (
        "Heavy queue: {heavy}{mode} · memory {pressure}",
        "重活队列：{heavy}{mode} · 内存{pressure}",
    ),
    "footer.heavy_idle": ("idle", "空闲"),
    "footer.heavy_busy": ("{run} running · {q} queued", "{run} 个在跑 · {q} 个排队"),
    "footer.light_busy": ("{n} light running", "小活 {n} 个在跑"),
    "footer.cpu_idle": ("CPU idle {pct}%", "处理器空闲 {pct}%"),
    "footer.mode_cap": (" · {mode} (cap {cap})", " · {mode}（上限 {cap}）"),
    "footer.quota_wait": (
        "Quota wait: resuming at {hhmm}, forks paused{what}",
        "限流等待中：{hhmm} 恢复，暂停开分身{what}",
    ),
    "footer.quota_half": (
        "Quota recovery: fork cap halved until {hhmm}",
        "限流恢复中：{hhmm} 前分身上限减半",
    ),
    "footer.old_lock": (
        "Legacy job running: {who} (untracked)",
        "旧脚本在跑：{who}（未计入队列）",
    ),

    # 设置页分组与角色表（22 个现行设置项 + 兼容老键）
    "set.group.common": ("General", "常用"),
    "set.group.roles": ("Roles", "角色"),
    "set.group.concurrency": ("Concurrency", "并发"),
    "set.group.workmode": ("Who does the work", "干活怎么分"),
    "set.group.flow": ("Flow", "流程"),
    "set.group.ui": ("Interface", "界面"),
    "set.group.model": ("Models", "模型"),
    "set.col.tool": ("Tool", "工具"),
    "set.col.model": ("Model", "模型"),
    "set.col.effort": ("Effort", "推理强度"),
    "set.role.boss": ("Boss", "老板"),
    "set.role.planner": ("Planner", "编排"),
    "set.role.reviewer": ("Reviewer", "审核"),
    "set.role.worker": ("Worker", "干活"),
    "set.tool.auto": ("This session", "跟随会话"),
    "set.tool.boss": ("Follow boss", "老板自己做"),
    "set.role_desc.boss": (
        "Whichever session dispatches tasks and reads verdicts",
        "你在哪个会话里派活、看结论",
    ),
    "set.role_desc.planner": (
        "Breaks goals into plans and parallel briefs",
        "拆目标、出方案、写各块的任务说明",
    ),
    "set.role_desc.reviewer": (
        "Checks diffs, tests, and screenshots; boss reads the verdict",
        "看改动、测试和截图，给出通过或返工；老板只看结论",
    ),
    "set.role_desc.worker": (
        "Writes code, runs tests, and commits locally",
        "写代码、跑测试、本地提交",
    ),
    "set.label.boss": ("Boss", "老板"),
    "set.label.boss-model": ("Boss model", "老板模型"),
    "set.label.boss-effort": ("Boss effort", "老板推理强度"),
    "set.label.planner": ("Planner", "编排"),
    "set.label.planner-model": ("Planner model", "编排模型"),
    "set.label.planner-effort": ("Planner effort", "编排推理强度"),
    "set.label.reviewer": ("Reviewer", "审核"),
    "set.label.reviewer-model": ("Reviewer model", "审核模型"),
    "set.label.reviewer-effort": ("Reviewer effort", "审核推理强度"),
    "set.label.review-fast-model": ("Fast review model", "快审模型"),
    "set.label.worker": ("Worker", "干活"),
    "set.label.worker-model": ("Worker model", "干活模型"),
    "set.label.worker-effort": ("Worker effort", "干活推理强度"),
    "set.label.worker-mode": ("Worker mode", "干活模式"),
    "set.label.hard-model": ("Hard batches", "难的活用"),
    "set.label.normal-model": ("Normal batches", "普通的活用"),
    "set.label.easy-model": ("Easy batches", "简单的活用"),
    "set.label.lang": ("Language", "语言"),
    "set.label.mode": ("Mode", "档位"),
    "set.label.heavy": ("Max heavy jobs", "重活同时几个"),
    "set.label.workers": ("Forks per task", "每个任务的分身"),
    "set.label.solo-wait": ("Solo wait (s)", "独占最多等"),
    "set.label.mem-floor": ("Mem floor (%)", "内存至少留"),
    "set.label.cpu-floor": ("CPU idle floor (%)", "处理器至少留"),
    "set.label.fix-rounds": ("Auto rework", "不通过自动返工"),
    "set.label.boss-context": ("Context alert", "老板上下文提醒"),
    "set.label.worker-context": ("Worker context cap", "干活上下文封顶"),
    "set.label.worker-budget": ("Batch token limit", "单批用量上限"),
    "set.label.self-check": ("Self-check", "交活前自查"),
    "set.label.idle": ("Idle alert", "没动静多久提醒"),
    "set.label.agy-model": ("agy model", "agy 模型"),
    "set.label.agy-effort": ("agy effort", "agy 推理强度"),
    "set.label.codex-model": ("codex model", "codex 模型"),
    "set.label.codex-effort": ("codex effort", "codex 推理强度"),
    "set.label.claude-model": ("Claude model", "Claude 模型"),
    "set.label.claude-effort": ("Claude effort", "Claude 推理强度"),
    "set.desc.boss": ("Boss tool (auto|claude|codex|agy)", "老板使用的工具（跟随会话/claude/codex/agy）"),
    "set.desc.boss-model": ("Model for boss role", "老板角色使用的模型"),
    "set.desc.boss-effort": ("Reasoning effort for boss role", "老板角色的推理强度"),
    "set.desc.planner": ("Planner tool (boss|agy|codex|claude)", "出方案由老板自己做，还是交给 agy/codex/claude"),
    "set.desc.planner-model": ("Model for planner role", "编排角色使用的模型"),
    "set.desc.planner-effort": ("Reasoning effort for planner role", "编排角色的推理强度"),
    "set.desc.reviewer": ("Reviewer tool (boss|agy|codex|claude)", "审核由老板自己做，还是交给 agy/codex/claude"),
    "set.desc.reviewer-model": ("Model for reviewer role", "审核角色使用的模型"),
    "set.desc.reviewer-effort": ("Reasoning effort for reviewer role", "审核角色的推理强度"),
    "set.desc.review-fast-model": ("Model for fast review (auto = worker family high)", "快审使用的模型（auto＝干活同系列 high；其他工具沿用审核的模型和强度）"),
    "set.desc.worker": ("Worker tool (agy)", "干活使用的工具（目前仅支持 agy）"),
    "set.desc.worker-model": ("One model for all work; picking one switches Worker mode to Single", "干活全用这一个模型；选了它，干活模式就变成「自选一个」"),
    "set.desc.worker-effort": ("Reasoning effort for workers; in smart mode it sets the normal tier", "干活的推理强度；智能协同时管普通那一档"),
    "set.desc.worker-mode": (
        "Smart: the boss rates each batch and the tier picks the model and effort. Helium / Neon: one model for everything. Single: whatever Worker model says",
        "智能协同：老板给每批定难度，按档选模型和等级；只用 Helium、只用 Neon：全用这一个；自选一个：全用「干活模型」指定的",
    ),
    "set.desc.hard-model": ("Smart mode: UI interaction, concurrency, permissions, front and back end together, and work that rework did not fix", "智能协同时：界面交互、并发、权限、前后端一起改的，还有返工没好的"),
    "set.desc.normal-model": ("Smart mode: most batches, and any batch without a rating", "智能协同时：大部分活，没写难度的也算"),
    "set.desc.easy-model": ("Smart mode: copy, docs, renames, running checks; also code lookups and fast agy reviews", "智能协同时：改文案、写文档、改名、跑检查，还有查代码和 agy 快审"),
    "set.desc.lang": ("Display language (auto|en|zh)", "界面显示语言（跟随系统/英文/中文）"),
    "set.desc.mode": ("Concurrency preset (gentle|balanced|extreme)", "同时跑多少活的档位（温和/均衡/极限）"),
    "set.desc.heavy": (
        f"Max heavy commands at once (auto or {settings.HEAVY_RANGE[0]}-{settings.HEAVY_RANGE[1]})",
        "编译、测试等重活同时跑几个",
    ),
    "set.desc.solo-wait": (
        f"Max seconds solo waits/blocks (auto or {settings.SOLO_WAIT_RANGE[0]}-{settings.SOLO_WAIT_RANGE[1]})",
        "独占最多等几秒，超时变普通",
    ),
    "set.desc.mem-floor": (
        f"Min free memory headroom % (auto or {settings.MEM_FLOOR_RANGE[0]}-{settings.MEM_FLOOR_RANGE[1]})",
        "重活内存余量门槛（百分数）",
    ),
    "set.desc.cpu-floor": (
        f"Min CPU idle % past floor (auto or {settings.CPU_FLOOR_RANGE[0]}-{settings.CPU_FLOOR_RANGE[1]})",
        "超过保底数后的 CPU 空闲门槛",
    ),
    "set.desc.workers": (
        f"Max parallel forks per task (auto or {settings.WORKERS_RANGE[0]}-{settings.WORKERS_RANGE[1]})",
        "一个任务同时最多拆几个分身",
    ),
    "set.desc.fix-rounds": (
        f"Auto rework rounds on review fail; what's left opens the next batch ({settings.FIX_ROUNDS_RANGE[0]}-{settings.FIX_ROUNDS_RANGE[1]})",
        "审核不通过时自动返工几轮，还没好的带进下一批开头先补（0 表示不自动返工）",
    ),
    "set.desc.boss-context": (
        "Remind the boss to read less past this many context tokens (0 disables)",
        "老板会话上下文超过多少 token 时提醒它只看短结论（0 关闭）",
    ),
    "set.desc.worker-context": (
        f"Auto-compact worker context at tokens (0 = unlimited, max {settings.WORKER_CONTEXT_MAX})",
        f"干活会话自动压缩阈值 token（0＝不限，agy 模型上限 {settings.WORKER_CONTEXT_MAX}）",
    ),
    "set.desc.worker-budget": (
        "Tell a batch to wrap up once it has used this many tokens (0 = unlimited)",
        "一批用到多少 token 就叫它收尾、提交、写清没做的（0＝不限）",
    ),
    "set.desc.self-check": (
        "Before review, the worker re-checks its own work once and fixes what it finds",
        "送审前让干活的自己挑一遍错并改掉，少返工、少花审核",
    ),
    "set.desc.idle": ("Minutes idle before asking (> 0)", "连续多久没动静就提醒确认"),
    "set.desc.agy-model": ("Model for agy and its forks", "agy 和它的分身用的模型"),
    "set.desc.agy-effort": ("Reasoning effort for agy", "agy 想问题花多大劲"),
    "set.desc.codex-model": ("Model for codex planner", "codex 出方案用的模型"),
    "set.desc.codex-effort": ("Reasoning effort for codex", "codex 想问题花多大劲"),
    "set.desc.claude-model": ("Model for Claude planner", "Claude 出方案用的模型"),
    "set.desc.claude-effort": ("Reasoning effort for Claude", "Claude 想问题花多大劲"),
    "set.desc_cli.boss": ("Boss tool (auto, claude, codex, agy)", "老板工具（auto、claude、codex、agy）"),
    "set.desc_cli.boss-model": ("Boss model (auto or name)", "老板模型（auto 或模型名）"),
    "set.desc_cli.boss-effort": ("Boss reasoning effort", "老板推理强度"),
    "set.desc_cli.planner": ("Planner tool (boss, agy, codex, claude)", "编排工具（boss、agy、codex、claude）"),
    "set.desc_cli.planner-model": ("Planner model (auto or name)", "编排模型（auto 或模型名）"),
    "set.desc_cli.planner-effort": ("Planner reasoning effort", "编排推理强度"),
    "set.desc_cli.reviewer": ("Reviewer tool (boss, agy, codex, claude)", "审核工具（boss、agy、codex、claude）"),
    "set.desc_cli.reviewer-model": ("Reviewer model (auto or name)", "审核模型（auto 或模型名）"),
    "set.desc_cli.reviewer-effort": ("Reviewer reasoning effort", "审核推理强度"),
    "set.desc_cli.review-fast-model": ("Fast review model (auto or name)", "快审模型（auto 或模型名）"),
    "set.desc_cli.worker": ("Worker tool (agy)", "干活工具（仅 agy）"),
    "set.desc_cli.worker-model": ("Worker model (auto or name)", "干活模型（auto 或模型名）"),
    "set.desc_cli.worker-effort": ("Worker reasoning effort", "干活推理强度"),
    "set.desc_cli.worker-mode": ("How batches get a model (smart, helium, neon, single)", "干活模式（smart 智能协同，helium、neon 只用这一个，single 用 worker-model）"),
    "set.desc_cli.hard-model": ("Smart mode: model for hard batches", "智能协同：难的活用哪个模型"),
    "set.desc_cli.normal-model": ("Smart mode: model for normal batches", "智能协同：普通的活用哪个模型"),
    "set.desc_cli.easy-model": ("Smart mode: model for easy batches", "智能协同：简单的活用哪个模型"),
    "set.desc_cli.lang": ("Display language (auto, zh, en)", "界面语言（auto、zh、en）"),
    "set.desc_cli.mode": ("Concurrency mode (gentle, balanced, extreme)", "并发档位（gentle 温和、balanced 均衡、extreme 极限）"),
    "set.desc_cli.heavy": (
        f"Heavy job cap (auto or {settings.HEAVY_RANGE[0]}-{settings.HEAVY_RANGE[1]})",
        f"重活同时几个（auto 或 {settings.HEAVY_RANGE[0]}-{settings.HEAVY_RANGE[1]}）",
    ),
    "set.desc_cli.solo-wait": (
        f"Solo wait seconds (auto or {settings.SOLO_WAIT_RANGE[0]}-{settings.SOLO_WAIT_RANGE[1]})",
        f"独占等待秒数（auto 或 {settings.SOLO_WAIT_RANGE[0]}-{settings.SOLO_WAIT_RANGE[1]}）",
    ),
    "set.desc_cli.mem-floor": (
        f"Memory headroom floor % (auto or {settings.MEM_FLOOR_RANGE[0]}-{settings.MEM_FLOOR_RANGE[1]})",
        f"内存余量下限百分数（auto 或 {settings.MEM_FLOOR_RANGE[0]}-{settings.MEM_FLOOR_RANGE[1]}）",
    ),
    "set.desc_cli.cpu-floor": (
        f"CPU idle floor % (auto or {settings.CPU_FLOOR_RANGE[0]}-{settings.CPU_FLOOR_RANGE[1]})",
        f"CPU 空闲下限百分数（auto 或 {settings.CPU_FLOOR_RANGE[0]}-{settings.CPU_FLOOR_RANGE[1]}）",
    ),
    "set.desc_cli.workers": (
        f"Forks per task (auto or {settings.WORKERS_RANGE[0]}-{settings.WORKERS_RANGE[1]})",
        f"每个任务的分身上限（auto 或 {settings.WORKERS_RANGE[0]}-{settings.WORKERS_RANGE[1]}）",
    ),
    "set.desc_cli.fix-rounds": (
        f"Auto rework rounds on fail ({settings.FIX_ROUNDS_RANGE[0]}-{settings.FIX_ROUNDS_RANGE[1]})",
        f"不通过自动返工轮数（{settings.FIX_ROUNDS_RANGE[0]}-{settings.FIX_ROUNDS_RANGE[1]}）",
    ),
    "set.desc_cli.boss-context": (
        "Boss context alert threshold in tokens (0 disables)",
        "老板上下文提醒阈值 token（0 关闭）",
    ),
    "set.desc_cli.worker-context": (
        f"Worker context cap in tokens (0 = unlimited, max {settings.WORKER_CONTEXT_MAX})",
        f"干活上下文封顶 token（0＝不限，最大 {settings.WORKER_CONTEXT_MAX}）",
    ),
    "set.desc_cli.worker-budget": (
        "Tokens a batch may use before it is told to wrap up (0 = unlimited)",
        "单批用量上限 token，到了就叫它收尾（0＝不限）",
    ),
    "set.desc_cli.self-check": ("Worker checks its own work before review (on|off)", "送审前干活的先自查一遍（on|off）"),
    "set.desc_cli.idle": ("Idle alert minutes (> 0)", "没动静提醒分钟数（大于 0）"),
    "set.desc_cli.agy-model": ("agy model (shared with forks)", "agy 和分身共用的模型"),
    "set.desc_cli.agy-effort": ("agy reasoning effort", "agy 推理强度"),
    "set.desc_cli.codex-model": ("codex planner model", "codex 出方案模型"),
    "set.desc_cli.codex-effort": ("codex reasoning effort", "codex 推理强度"),
    "set.desc_cli.claude-model": ("Claude planner model", "Claude 出方案模型"),
    "set.desc_cli.claude-effort": ("Claude reasoning effort", "Claude 推理强度"),
    "set.opt.gentle": ("Fewer jobs, keep machine light", "少跑一点，电脑更流畅"),
    "set.opt.balanced": ("Recommended default", "推荐默认"),
    "set.opt.extreme": ("Push harder when memory allows", "内存够时尽量多跑"),
    "set.opt.auto_heavy": ("Follow mode and machine memory", "按档位和本机内存自动算"),
    "set.opt.auto_workers": ("Follow mode, CPU and quota", "按档位、核心数和限流自动算"),
    "set.opt.auto_boss": ("Use whichever session dispatches tasks", "在哪个会话里派活，哪个就是老板"),
    "set.opt.boss": ("Boss handles this directly", "由老板自己做"),
    "set.opt.agy": ("Run via agy CLI", "用 agy 来做"),
    "set.opt.codex": ("Run via codex CLI", "用 codex 来做"),
    "set.opt.claude": ("Run via Claude CLI", "用 Claude 来做"),
    "set.opt.lang_auto": ("Follow terminal locale", "跟随终端系统语言"),
    "set.opt.lang_zh": ("Chinese interface", "显示中文"),
    "set.opt.lang_en": ("English interface", "显示英文"),
    "set.opt.auto_value": ("default: {val}", "默认：{val}"),
    "set.opt.auto_default": ("use tool default", "使用工具默认"),
    "set.opt.switch_on": ("On", "开"),
    "set.opt.switch_off": ("Off", "关"),
    "set.opt.wm_smart": ("Smart, by difficulty", "智能协同"),
    "set.opt.wm_helium": ("Helium only", "只用 Helium"),
    "set.opt.wm_neon": ("Neon only", "只用 Neon"),
    "set.opt.wm_single": ("One model of your choice", "自选一个"),
    "set.opt.wm_smart_hint": ("The boss rates each batch; the tiers below apply", "老板给每批定难度，按下面三档选"),
    "set.opt.wm_helium_hint": ("Cheapest on quota", "最省额度"),
    "set.opt.wm_neon_hint": ("Strongest, about 2.4x the quota", "最强，额度约 2.4 倍"),
    "set.opt.wm_single_hint": ("Uses Worker model and effort", "用「干活」那行的模型和强度"),
    "set.opt.fix_rounds_0": ("No auto rework, report to boss", "不自动返工，直接报给老板"),
    "set.opt.boss_ctx_0": ("Disable reminder", "关闭提醒"),
    "set.opt.worker_ctx_0": ("Unlimited", "不限"),
    "set.ctx_cap": ("compact at {val} tokens", "到 {val} token 压缩"),
    "set.budget_cap": ("wrap up at {val} tokens", "到 {val} token 收尾"),
    "set.overridden.project": ("set in project", "项目里另外设了"),
    "set.overridden.env": ("set in env", "环境变量另外设了"),
    "set.overridden.project_note": (
        "Overridden by this project's config; changing it here won't apply here.",
        "这个项目另外设了这一项，改这里不会在当前项目生效。",
    ),
    "set.overridden.env_note": (
        "Overridden by an environment variable; changing it here won't take effect.",
        "环境变量另外设了这一项，改这里现在不会生效。",
    ),
    "set.follows_boss_readonly": (
        "Follows the active session; model and effort cannot be edited.",
        "跟随当前会话，模型和推理强度不能单独改。",
    ),
    "set.follows_role_readonly": (
        "Follows {role}; change the tool column to edit.",
        "跟着{role}走，先改工具列再单独设。",
    ),
    "set.reset_notice": (
        " (model and effort reset to auto)",
        "（模型和强度已回到自动）",
    ),
    "set.rounds": ("{val} rounds", "{val} 次"),
    "set.ctx_over": ("over {val} tokens", "超过 {val} token"),
    "set.ctx_off": ("Off", "关闭"),
    "set.auto_now": ("auto (now {val})", "自动（现在是 {val}）"),
    "set.auto_max": ("auto (up to {val})", "自动（最多 {val}）"),
    "set.minutes": ("{val}m", "{val} 分钟"),
    "set.seconds": ("{val}s", "{val} 秒"),
    "set.custom_entry": ("Custom...", "手动输入"),
    "set.reset_default": ("Reset to default ({val})", "恢复默认（{val}）"),
    "set.select_title": ("Set {label}", "修改「{label}」"),
    "set.input_title": ("Enter {label}", "输入「{label}」"),
    "set.input_prompt": ("Value: ", "新值："),
    "set.reset_confirm": ("Reset {label} to default ({val})?", "把「{label}」恢复成默认（{val}）？"),
    "set.updated_msg": ("Updated: {label} → {val}", "已改：{label} → {val}"),
    "set.reset_msg": ("Reset: {label} → {val}", "已恢复默认：{label} → {val}"),
    "set.not_global_msg": ("{label} is already at default.", "「{label}」本来就是默认值。"),
    "set.probe_fallback": (
        "Could not fetch list ({reason}); type a value.",
        "没取到可选列表（{reason}），可以直接输入。",
    ),

    # TUI 全屏界面
    "tui.tab.runs": ("Tasks", "任务"),
    "tui.tab.stats": ("Stats", "统计"),
    "tui.tab.settings": ("Settings", "设置"),
    "tui.tab.about": ("About", "关于"),
    "tui.sec.running": ("Running", "正在跑"),
    "tui.sec.recent": ("Recent", "最近完成"),
    "tui.more_forks": ("+{n} forks", "+{n} 分身"),
    "tui.more_forks_one": ("+1 fork", "+1 分身"),
    "tui.empty": (
        "No tasks yet. Ask a Claude Code, Codex, or Antigravity session \"/agy <task>\" to start one.",
        "还没有任务。到 Claude Code、Codex 或 Antigravity 的会话里说「/agy 你要做的事」，它就会出现在这里。",
    ),
    "tui.empty_short": ("No tasks yet.", "还没有任务。"),
    "tui.empty_idle_title": ("No running tasks.", "现在没有在跑的任务。"),
    "tui.empty_idle_hint": (
        "Say \"/agy <task>\" in Claude Code, Codex, or Antigravity.",
        "在 Claude Code、Codex 或 Antigravity 里说「/agy 要做的事」就能派活。",
    ),
    "tui.filter.all_shown": ("incl. recent 7d", "含近 7 天已完成"),
    "tui.detail.view_sec": ("View", "查看"),
    "tui.detail.action_sec": ("Actions", "操作"),
    "tui.detail.belongs_to": ("Belongs to {lead} {batch}", "属于 {lead} {batch}"),
    "tui.detail.brief_item": ("Task brief", "任务说明"),
    "tui.detail.log_item": ("Run log", "运行日志"),
    "tui.detail.latest_step": ("Latest step: {step}", "最近一步：{step}"),
    "tui.detail.tell_item": ("Send a note", "给它插话"),
    "tui.detail.tell_hint": ("Read after its current step", "它做完手上这一项就会看到"),
    "tui.detail.prio_up": ("Raise priority", "提高优先级"),
    "tui.detail.prio_up_hint": ("Run its heavy jobs first in queue", "排队时先跑它的重活"),
    "tui.detail.prio_cancel": ("Clear priority", "取消优先"),
    "tui.detail.prio_cancel_hint": ("Back to normal queue order", "恢复普通排队顺序"),
    "tui.detail.prio_on_msg": ("Raised priority for {code}.", "已提高 {code} 的优先级"),
    "tui.detail.prio_off_msg": ("Cleared priority for {code}.", "已取消 {code} 的优先"),
    "tui.detail.prio_not_found": ("Task {code} not found.", "找不到任务 {code}"),
    "tui.detail.review_item": ("Review", "审核结论"),
    "tui.detail.review_title": ("{code}  Review", "{code}  审核结论"),
    "tui.detail.task": ("Task", "任务"),
    "tui.detail.queued": ("Next", "接着"),
    "tui.detail.dir": ("Dir", "目录"),
    "tui.detail.boss": ("Boss", "老板"),
    "tui.detail.from": ("From", "来自"),
    "tui.detail.from_side": ("side chat, main {id}", "旁聊，主会话 {id}"),
    "tui.detail.from_child": ("child session, main {id}", "子会话，主会话 {id}"),
    "tui.detail.todo_sec": ("Todo", "待办"),
    "tui.detail.todo_more": ("... {n} more", "还有 {n} 项"),
    "tui.detail.stop_item": ("Stop task", "停掉"),
    "tui.detail.stop_hint": ("Can resume later without losing work", "之后可以接着做"),
    "tui.detail.stop_hint_forks": ("{n} fork(s) stop too; resumable", "{n} 个分身也会一起停，之后可以接着做"),
    "tui.detail.running_for": ("{dur} elapsed", "已经 {dur}"),
    "tui.detail.not_found": ("Task {code} not found.", "找不到任务 {code}。"),
    "tui.detail.report_title": ("{code}  Report", "{code}  汇报"),
    "tui.detail.plan_title": ("{code}  Plan", "{code}  方案"),
    "tui.detail.brief_title": ("{code}  Task brief", "{code}  任务说明"),
    "tui.detail.ask_item": ("Needs answer", "等人回答"),
    "tui.detail.inbox_item": ("Unread note", "未读插话"),
    "tui.detail.ask_title": ("{code}  Needs answer", "{code}  等人回答"),
    "tui.detail.inbox_title": ("{code}  Unread note", "{code}  未读插话"),
    "tui.detail.empty_doc": ("(empty)", "（空）"),
    "tui.detail.log_count": ("{n} lines", "{n} 行"),
    "tui.hints.detail_list": ("↑↓ Move   Enter Open   Esc Back", "↑↓ 选择   回车 打开   Esc 返回"),
    "tui.hints.filter": ("Enter Apply   Esc Clear", "回车 应用   Esc 清除"),
    "tui.tell.empty": ("Message is empty.", "插话内容是空的。"),
    "tui.tell.canceled": ("Canceled.", "已取消。"),
    "tui.stop.canceled": ("Canceled.", "已取消。"),
    "tui.edit.canceled": ("Canceled.", "已取消。"),
    "tui.filter.cleared": ("Filter cleared.", "已清除筛选。"),
    "tui.filter.live_on": ("Showing running only.", "只看在跑的任务。"),
    "tui.filter.live_off": ("Showing finished tasks (7d).", "已显示近 7 天做完的任务。"),
    "tui.log.follow_resumed": ("Following latest output.", "继续追最新输出。"),
    "tui.log.follow_paused": ("Paused following.", "已暂停跟随。"),
    "tui.set.auto_plain": ("auto", "自动"),
    "tui.set.err_empty": ("Value cannot be empty.", "值不能为空。"),
    "tui.set.opt_current": ("current", "当前"),
    "tui.set.overridden_env_short": ("set in env", "环境变量另外设了"),
    "tui.set.overridden_project_short": ("set in project", "项目里另外设了"),
    "tui.help.close_hint": ("↑↓ Scroll   ←→ Page   Esc Back", "↑↓ 滚动   ←→ 翻页   Esc 返回"),
    "tui.empty_filter": ("No matching tasks.", "没有找到匹配的任务。"),
    "tui.too_small": ("Window too small; make it wider.", "窗口太小，拉大一点"),
    "tui.page": ("Page {cur}/{total}", "第 {cur}/{total} 页"),
    "tui.hints.runs": (
        "↑↓ Move   Enter Open   Tab Switch   q Quit",
        "↑↓ 选择   回车 查看   Tab 切换   q 退出",
    ),
    "tui.hints.runs_paged": (
        "↑↓ Move   ←→ Page   Enter Open   Tab Switch   q Quit",
        "↑↓ 选择   ←→ 翻页   回车 查看   Tab 切换   q 退出",
    ),
    "tui.hints.settings": (
        "↑↓ Move   ←→ Column   Enter Edit   Tab Switch   q Quit",
        "↑↓ 选择   ←→ 换列   回车 修改   Tab 切换   q 退出",
    ),
    "tui.hints.stats": (
        "←→ Range   r Refresh   Tab Switch   q Quit",
        "←→ 换时间范围   r 刷新   Tab 切换   q 退出",
    ),
    "tui.hints.detail": (
        "↑↓ Scroll   ←→ Page   Enter Actions   Esc Back",
        "↑↓ 滚动   ←→ 翻页   回车 操作   Esc 返回",
    ),
    "tui.hints.about": (
        "↑↓ Move   Enter Open in browser   Tab Switch   q Quit",
        "↑↓ 选择   回车 在浏览器打开   Tab 切换   q 退出",
    ),
    "tui.hints.step": (
        "↑↓ Scroll   ←→ Previous / next step   Esc Back",
        "↑↓ 滚动   ←→ 上一步 / 下一步   Esc 返回",
    ),
    "tui.hints.procs": (
        "↑↓ Move   r Refresh   Esc Back",
        "↑↓ 选择   r 刷新   Esc 返回",
    ),
    "tui.hints.log": (
        "↑↓ Move   ←→ Page   Enter Open step   End Follow   Esc Back",
        "↑↓ 选择   ←→ 翻页   回车 看这一步   End 追最新   Esc 返回",
    ),
    "tui.hints.menu": (
        "↑↓ Move   Enter Select   Esc Close",
        "↑↓ 选择   回车 确定   Esc 取消",
    ),
    "tui.hints.confirm": (
        "←→ Move   Enter Confirm   Esc Cancel",
        "←→ 选择   回车 确定   Esc 取消",
    ),
    "tui.hints.input": (
        "Enter Send   Esc Cancel",
        "回车 发送   Esc 取消",
    ),
    "tui.hints.input_val": (
        "Enter Save   Esc Cancel",
        "回车 保存   Esc 取消",
    ),
    "tui.hints.help": (
        "↑↓ Scroll   ←→ Page   Esc Back",
        "↑↓ 滚动   ←→ 翻页   Esc 返回",
    ),
    "tui.detail.project": ("Project", "项目"),
    "tui.detail.session": ("Session", "会话"),
    "tui.detail.session_via": ("{group} (by {by})", "{group}（{by} 派的）"),
    "tui.detail.model": ("Model", "模型"),
    "tui.detail.brief": ("Brief", "说明"),
    "tui.detail.now": ("Now", "正在做"),
    "tui.detail.forks": ("Forks", "分身"),
    "tui.detail.report": ("Report", "汇报"),
    "tui.detail.plan": ("Plan", "方案"),
    "tui.detail.steps": ("Recent steps", "最近几步"),
    "tui.detail.log_tail": ("Log tail", "日志结尾"),
    "tui.detail.no_steps": ("No steps yet.", "还没有步骤。"),
    "tui.detail.no_output": ("No output yet.", "还没有输出。"),
    "tui.detail.tok_unit": ("{tok} tokens", "{tok} token"),
    "tui.detail.tok_cost": ("{tok} tokens · ~${cost}", "{tok} token · 约 ${cost}"),
    "tui.detail.ask_banner": ("Waiting for answer: {path}", "等人回答：{path}"),
    "tui.detail.inbox_banner": ("Unread note: {path}", "有未读插话：{path}"),
    "tui.menu.title": ("Actions for {code}", "{code} 操作"),
    "tui.menu.log": ("View log", "看运行日志"),
    "tui.menu.fork": ("View fork {code} {name}", "看分身 {code} {name}"),
    "tui.menu.tell": ("Send a note", "给它插话"),
    "tui.menu.stop": ("Stop task", "停掉"),
    "tui.menu.back": ("Back", "返回"),
    "tui.log.title": ("{code}  Log", "{code}  运行日志"),
    "tui.log.follow": ("following", "自动追最新"),
    "tui.log.paused": ("paused", "已暂停"),
    "tui.log.ended": ("finished", "已结束"),
    "tui.log.extra_title": ("Other output", "其他输出"),
    "tui.log.no_path": ("No log file recorded.", "没有记录日志文件。"),
    "tui.log.empty": ("No log output yet.", "还没有日志输出。"),
    "tui.tell.prompt": ("Note to {code}: ", "给 {code} 插话："),
    "tui.tell.sent": (
        "Sent, not read yet. It will see this after its current step or before its next heavy job.",
        "已发送，还没读到；它做完手上这一项、或跑重活前会看到",
    ),
    "tui.tell.sent_queued": (
        "Sent (queued). It will read this once it starts and finishes its first step.",
        "已发送，它开始干活并做完第一项就会看到",
    ),
    "tui.tell.only_running_agy": (
        "Only running agy tasks accept notes.",
        "只有正在跑的 agy 才能插话。",
    ),
    "tui.stop.confirm_no_fork": (
        "Stop {code} \"{title}\"? Work is kept; you can resume later.",
        "停掉 {code}「{title}」？已经做的不白费，之后可以接着做。",
    ),
    "tui.stop.confirm_forks": (
        "Stop {code} \"{title}\" and its {n} fork(s)? Work is kept; you can resume later.",
        "停掉 {code}「{title}」和它的 {n} 个分身？已经做的不白费，之后可以接着做。",
    ),
    "tui.stop.btn_cancel": ("Cancel", "取消"),
    "tui.stop.btn_stop": ("Stop", "停掉"),
    "tui.stop.done": ("Stopped {code}.", "已停掉 {code}。"),
    "tui.stop.done_forks": ("Stopped {code} and {n} fork(s).", "已停掉 {code} 和 {n} 个分身。"),
    "tui.filter.prompt": ("Filter: ", "筛选："),
    "tui.filter.active": ("Filter: {q}", "筛选：{q}"),
    "tui.filter.live_only": ("running only", "只看在跑"),
    "tui.refreshed": ("Refreshed.", "已刷新。"),
    "tui.help.title": ("Help", "帮助"),
    "stats.weekdays": ("Mon Tue Wed Thu Fri Sat Sun", "周一 周二 周三 周四 周五 周六 周日"),
    "stats.range.today": ("Today", "今天"),
    "stats.range.yesterday": ("Yesterday", "昨天"),
    "stats.range.week": ("Last 7 days", "近 7 天"),
    "stats.asof": ("{day}, as of {hhmm}", "{day}，截至 {hhmm}"),
    "stats.loading": ("Reading the last 7 days ...", "正在读近 7 天的记录…"),
    "stats.none": ("Nothing yet", "还没有数据"),
    "stats.kpi.tokens": ("Tokens", "用量"),
    "stats.kpi.tasks": ("Tasks", "任务"),
    "stats.kpi.first": ("First-pass", "一次过审"),
    "stats.kpi.work": ("Work time", "干活时长"),
    "stats.kpi.cost": ("Review cost", "审核费用"),
    "stats.kpi.review_n": ("Reviews", "审核次数"),
    "stats.kpi.reviews": ("{n} reviews", "{n} 次审核"),
    "stats.kpi.review_one": ("{n} review", "{n} 次审核"),
    "stats.kpi.used": ("used {n}", "用量 {n}"),
    "stats.kpi.per_day": ("{n} a day", "平均每天 {n}"),
    "stats.kpi.vs_same.times": ("{n}x vs yesterday", "昨天此时的 {n} 倍"),
    "stats.kpi.vs_same.more": ("+{n}% vs yesterday", "比昨天此时多 {n}%"),
    "stats.kpi.vs_same.less": ("-{n}% vs yesterday", "比昨天此时少 {n}%"),
    "stats.kpi.vs_day.times": ("{n}x the day before", "前一天的 {n} 倍"),
    "stats.kpi.vs_day.more": ("+{n}% vs day before", "比前一天多 {n}%"),
    "stats.kpi.vs_day.less": ("-{n}% vs day before", "比前一天少 {n}%"),
    "stats.kpi.live": ("{n} running", "{n} 个在跑"),
    "stats.kpi.fixes": ("+ {n} reworked", "另有返工 {n} 次"),
    "stats.kpi.of": ("{a} of {b}", "{b} 个里 {a} 个"),
    "stats.kpi.no_review": ("no reviews yet", "还没有审核"),
    "stats.kpi.peak": ("up to {n} at once", "最多同时 {n} 个"),
    "stats.chart.hour": ("Tokens by hour", "每小时用量"),
    "stats.chart.day": ("Tokens by day", "每天用量"),
    "stats.legend.work": ("Work", "干活"),
    "stats.legend.review": ("Review and planning", "审核与方案"),
    "stats.rank.models": ("Models", "模型"),
    "stats.rank.projects": ("Projects", "项目"),
    "stats.time.title": ("Where the time went", "时间花在哪"),
    "stats.time.think": ("Thinking", "思考"),
    "stats.time.run": ("Commands", "跑命令"),
    "stats.time.files": ("Files", "读写文件"),
    "stats.time.wait": ("Queued", "排队"),
    "stats.cmds.title": ("Slowest commands", "最耗时的命令"),
    "stats.cmds.count": ("{n}x", "{n} 次"),
    "step.sec.cmd": ("Command", "命令"),
    "step.sec.cmds": ("Commands ({n})", "{n} 条命令"),
    "step.sec.what": ("Step", "做了什么"),
    "step.sec.out": ("Output", "输出"),
    "step.sec.found": ("Results", "找到的"),
    "step.sec.last": ("Last line", "最后一行"),
    "step.sec.err": ("Error", "报错"),
    "step.sec.query": ("Looking for", "在找什么"),
    "step.sec.file": ("File", "文件"),
    "step.sec.diff": ("Changed", "改动"),
    "step.sec.todo": ("Checklist", "待办清单"),
    "step.sec.params": ("Parameters", "参数"),
    "step.meta.start": ("Started", "开始"),
    "step.meta.dur": ("Took", "用时"),
    "step.meta.live": ("Running for", "已跑"),
    "step.meta.exit": ("Exit code", "退出码"),
    "step.meta.cwd": ("Folder", "目录"),
    "step.lines": ("{n} lines", "{n} 行"),
    "step.cut": ("... {n} lines left out ...", "… 中间省略 {n} 行 …"),
    "step.no_out": ("No output", "没有输出"),
    "step.too_big": ("This run already recorded too much, so the output was not kept.", "这一批记录得太多了，这一步的输出没有留下。"),
    "step.no_diff": ("No recorded change", "没有记录到改动"),
    "step.new_file": ("new file", "新文件"),
    "step.file_now": ("{n} lines, as the file is now", "共 {n} 行，显示的是文件现在的内容"),
    "step.file_range": (", showing {a}-{b}", "，这里是第 {a}–{b} 行"),
    "step.file_gone": ("The file is gone or too large to show.", "文件已经不在，或者太大不便显示。"),
    "step.old": ("This step ran on an older version that only kept a summary.", "这一步是旧版本跑的，当时只留了摘要，没有完整内容。"),
    "step.pos": ("step {a} of {b}", "第 {a} / {b} 步"),
    "step.first": ("Already at the first step.", "已经是第一步。"),
    "step.last": ("Already at the last step.", "已经是最后一步。"),
    "procs.title": ("Processes", "进程"),
    "procs.hint": ("What it is running right now", "看它现在跑着哪些程序"),
    "procs.count": ("{n} running", "{n} 个"),
    "procs.loading": ("Looking at running processes ...", "正在看有哪些进程…"),
    "procs.none": ("No program is running right now; the model is thinking.", "现在没有在跑的程序，模型在思考。"),
    "procs.col.mem": ("Memory", "内存"),
    "procs.col.dur": ("Time", "已跑"),
    "procs.col.port": ("Port", "端口"),
    "procs.col.cmd": ("Command", "命令"),
    "procs.pid": ("PID", "进程号"),
    "procs.listen": ("Listening on", "监听"),
    "about.tagline": (
        "Hand coding work to background agents, with review and rework built in.",
        "把活派给后台的模型，审核和返工自动做完，你只看结论。",
    ),
    "about.star": ("Star the project", "给项目点星"),
    "about.star.desc": ("Opens the project page; the Star button is at the top right", "打开项目页，右上角就是 Star 按钮"),
    "about.issue": ("Report a problem", "报告问题"),
    "about.issue.desc": ("Opens a bug report with your version and system filled in", "打开问题表单，版本和系统信息已经填好"),
    "about.issue.note": ("you can edit everything before sending", "内容都能改，点提交才会发出"),
    "about.idea": ("Suggest a feature", "提个建议"),
    "about.idea.desc": ("Tell us what is missing or what gets in your way", "想要什么功能、哪里不顺手，都可以写"),
    "about.pr": ("Open a pull request", "提交代码"),
    "about.pr.desc": ("How to fork, test a change and send it in", "怎么复制一份、怎么测、怎么提 PR"),
    "about.releases": ("Release notes", "发布说明"),
    "about.releases.desc": ("What changed in each version", "每一版改了什么"),
    "about.sec.machine": ("This computer", "这台电脑"),
    "about.info.version": ("Version", "版本"),
    "about.info.system": ("System", "系统"),
    "about.info.python": ("Python", "Python"),
    "about.info.agy": ("agy", "agy"),
    "about.info.terminal": ("Terminal", "终端"),
    "about.info.home": ("Data folder", "数据目录"),
    "about.opened": ("Opened {url} in your browser.", "已在浏览器打开 {url}"),
    "about.no_browser": ("No browser here. Open this address: {url}", "这里打不开浏览器，请手动打开：{url}"),
    "tui.help.keys_title": ("Keys", "常用按键"),
    "tui.help.keys": (
        "  ↑↓ / ←→      Move / turn page (also j/k, PgUp/PgDn, g/G)\n"
        "  Enter        Open details, item, or edit setting\n"
        "  Tab          Next tab (also 1-4)\n"
        "  Esc          Go back one level (won't quit home)\n"
        "  q            Quit    ?  Help    r  Refresh\n"
        "  Extras       l Log  t Note  s Stop  a Show finished  / Filter\n"
        "  Mouse        Click to select, wheel to scroll",
        "  ↑↓ / ←→      移动 / 翻页（也支持 j/k、PgUp/PgDn、g/G）\n"
        "  回车         查看详情、打开选中项或修改设置\n"
        "  Tab          切换页签（也支持 1–4）\n"
        "  Esc          返回上一层（首页按 Esc 不退出）\n"
        "  q            退出    ?  帮助    r  刷新\n"
        "  其他快捷键   l 看日志  t 插话  s 停掉  a 含已完成  / 筛选\n"
        "  鼠标         点击选中，滚轮滚动",
    ),
    "tui.help.concepts_title": ("Quick guide", "几句话看懂"),
    "tui.help.concepts": (
        "  Forks: When a task is big, agy splits it into parallel forks in separate branches.\n"
        "  Heavy: Builds, tests, and similar heavy jobs queue automatically by free memory.\n"
        "  Mode: gentle / balanced / extreme control how many heavy jobs and forks run together.\n"
        "  Start: Say \"/agy <what you need>\" in Claude Code, Codex, or Antigravity.",
        "  分身：活大时 agy 会拆成几个分身并行做，各有独立分支，做完合在一起。\n"
        "  重活：编译、测试这类费内存的命令自动排队，内存够就一起跑，紧的时候先等。\n"
        "  档位：温和、均衡、极限控制同时跑几个重活和分身，在「设置」里改。\n"
        "  派活：在 Claude Code、Codex 或 Antigravity 会话里说「/agy 你要做的事」。",
    ),

    # CLI status / list / overview
    "cli.status.group_head": (
        "group {label}{tag} · {active} running · {count} in 7d · {tok} tokens",
        "组 {label}{tag} · {active} 在跑 · 近 7 天 {count} 次 · {tok} token",
    ),
    "cli.status.list_group_head": (
        "{label}{tag}  {projs}  {active} running · {count} in 7d · {tok} tokens",
        "{label}{tag}  {projs}  {active} 在跑 · 近 7 天 {count} 次 · {tok} token",
    ),
    "cli.status.group_empty": (
        "group {label}{tag} has no runs yet.",
        "组 {label}{tag} 还没有运行记录。",
    ),
    "cli.status.group_empty_7d": (
        "group {label}{tag} has no runs in the last 7 days.",
        "组 {label}{tag} 近 7 天没有运行记录。",
    ),
    "cli.status.tag_this_session": (" (this session)", "（当前会话）"),
    "cli.status.tag_this_group": (" (this group)", "（当前组）"),
    "cli.status.tag_this_group_kind": (" (this group: {kind})", "（当前组：{kind}）"),
    "cli.status.via": (" · started by {who}{here}", " · {who} 派的{here}"),
    "cli.status.here": (" (this session)", "（本会话）"),
    "cli.status.fork_line": ("{code} fork {name}", "{code} 分身 {name}"),
    "cli.status.earlier": ("... {n} earlier", "… 还有 {n} 条更早的"),
    "cli.status.running_count": ("Running ({n}):", "正在跑（{n}）："),
    "cli.status.running_none": ("Running: none", "正在跑：无"),
    "cli.status.recent_by_group": ("Recent by group:", "各组最近记录："),
    "cli.status.listed_above": ("(listed under Running above)", "（见上方正在跑）"),
    "cli.status.no_runs_7d": ("No runs in the last 7 days.", "近 7 天没有运行记录。"),
    "cli.status.other_sessions": (
        "Other sessions ({n} running): {parts}{more}",
        "其他会话（{n} 个在跑）：{parts}{more}",
    ),
    "cli.status.project": ("Project {name} · mode: {mode}", "项目 {name} · 模式：{mode}"),
    "cli.status.project_auto": ("full-auto ({info})", "完全放权（{info}）"),
    "cli.status.project_normal": ("normal (approval needed to merge/release)", "普通（合并、发版需点头）"),
    "cli.status.recent_commits": ("Recent commits:", "最近提交："),
    "cli.status.goal": ("Checklist: {done}/{total} done", "总进度：{done}/{total}"),
    "cli.status.goal_left": (", next: {text}", "，还剩：{text}"),
    "cli.status.uncommitted": ("Uncommitted changes: {n}", "未提交改动：{n}"),
    "cli.status.detail_head": (
        "{code} ({kind}) {batch} · group {group}{tag} · project {proj}{via}",
        "{code}（{kind}）{batch} · 组 {group}{tag} · 项目 {proj}{via}",
    ),
    "cli.status.detail_fork": (
        "Fork {name}: lead {lead}, branch {branch}, dir {wt}",
        "分身 {name}：负责人 {lead}，分支 {branch}，目录 {wt}",
    ),
    "cli.status.detail_title": ("Title: {title}", "任务：{title}"),
    "cli.status.detail_queued": ("Next: {batches}", "接着：{batches}"),
    "cli.status.detail_boss": ("Boss: {boss}", "老板：{boss}"),
    "cli.status.detail_prio": ("Priority: high", "优先级：高"),
    "cli.status.detail_review": ("Review: {verdict}", "审核：{verdict}"),
    "cli.status.detail_review_file": ("Review file: {path}", "审核结论：{path}"),
    "cli.status.detail_todo": ("Todo ({done}/{total}):", "待办（{done}/{total}）："),
    "cli.status.detail_status": ("Status: {status} ({started})", "状态：{status}（{started}）"),
    "cli.status.detail_now": ("Now: {doing}", "正在做：{doing}"),
    "cli.status.detail_last_active": (
        "Last active: {hm} ({ago} ago)",
        "上次动静：{hm}（{ago}前）",
    ),
    "cli.status.detail_model": (
        "Model: {model} / {effort} · session {conv}",
        "模型：{model} / {effort} · 会话 {conv}",
    ),
    "cli.status.detail_usage": (
        "Usage: {tok} tokens · cache read {cache} · about ${cost}",
        "用量：{tok} token · 缓存读 {cache} · 约 ${cost}",
    ),
    "cli.status.detail_steps": ("Recent steps:", "最近几步："),
    "cli.status.detail_forks": ("Forks:", "分身："),
    "cli.status.detail_plan": ("Plan: {path}", "方案：{path}"),
    "cli.status.detail_report": ("Report: {path}", "汇报：{path}"),
    "cli.status.detail_ask": ("Waiting for answer: {path}", "等人回答：{path}"),
    "cli.status.detail_inbox": ("Unread notes: {n}, waiting {age}: {path}", "未读插话：{n} 段，已经 {age}没读：{path}"),
    "cli.status.gone_at": ("process gone, started {hm}", "进程没了，{hm} 启动"),
    "cli.status.kind_fork": ("agy fork", "agy 分身"),
    "cli.status.not_found": (
        "{target} not found (records older than 7 days are pruned; run agyctl list).",
        "找不到 {target}（超过 7 天的记录会自动清掉，可查 agyctl list）。",
    ),
    "cli.status.bad_group_len": (
        "Group ID must be at least 4 characters; run agyctl list.",
        "组编号至少要 4 位，可查 agyctl list。",
    ),
    "cli.status.group_not_found": (
        "Group {target} not found (run agyctl list).",
        "找不到组 {target}（可查 agyctl list）。",
    ),
    "cli.status.group_ambiguous": (
        "Ambiguous group prefix, add more characters: {list}",
        "好几个组都匹配，再多输几位：{list}",
    ),

    # CLI help
    "cli.help.title": ("agyctl — view and manage agy & codex tasks", "agyctl — 查看和管理 agy、codex 任务"),
    "cli.help.sec_view": ("View", "看"),
    "cli.help.sec_manage": ("Manage", "管"),
    "cli.help.sec_config": ("Settings", "设置"),
    "cli.help.sec_env": ("Setting keys (env var)", "设置项（环境变量名）"),
    "cli.help.cmd_none": ("Open full-screen UI (or overview in pipe)", "打开全屏界面（非终端时打印概览）"),
    "cli.help.cmd_tui": ("Open full-screen UI", "打开全屏界面"),
    "cli.help.cmd_status": ("Overview, or one task / group", "看概览，或某一个任务 / 组"),
    "cli.help.cmd_list": ("List all session groups", "列出所有组"),
    "cli.help.cmd_log": ("Steps and log tail (-f to follow)", "看步骤和日志结尾（-f 实时追看）"),
    "cli.help.cmd_tell": ("Send a note to a running agy", "给在跑的 agy 插话"),
    "cli.help.cmd_stop": ("Stop a running task (-y skips prompt)", "停掉在跑的任务（-y 跳过确认）"),
    "cli.help.cmd_wait": ("Keep waiting until a task finishes", "接着等到任务结束"),
    "cli.help.cmd_prio": ("Raise or clear task priority", "提高或取消任务优先级"),
    "cli.help.cmd_boss": ("Open the configured boss CLI", "按老板设置打开对应工具"),
    "cli.help.cmd_config": ("Show current settings", "看当前各项设置"),
    "cli.help.cmd_set": ("Open settings UI, or change a global setting", "打开设置页，或改一项全机设置"),
    "cli.help.cmd_unset": ("Reset a global setting to default", "移除一项全机设置"),
    "cli.help.sec_project": ("Project on GitHub", "项目主页"),
    "cli.help.cmd_stats": ("Tokens, tasks and time for the last 7 days", "近 7 天的用量、任务和时长"),
    "cli.help.cmd_star": ("Open the project page to star it", "打开项目页去点星"),
    "cli.help.cmd_issue": ("Report a problem, version filled in", "报告问题，版本信息自动填好"),
    "cli.help.cmd_pr": ("How to send a pull request", "看怎么提交代码"),
    "cli.help.cmd_version": ("Show the version", "看版本号"),
    "cli.help.cmd_help": ("Show this help", "显示帮助"),

    # CLI config / set / unset
    "cli.config.outside": (
        "Not in a git repo; showing global settings only.",
        "当前不在仓库目录里，只显示全机设置。",
    ),
    "cli.config.hdr_key": ("Setting", "项"),
    "cli.config.hdr_val": ("Value", "值"),
    "cli.config.hdr_desc": ("Description", "说明"),
    "cli.config.footnote_repo": (
        "* changed from default · order: project > env > global > default",
        "* 表示改过默认 · 生效顺序：项目 > 环境变量 > 全机 > 默认",
    ),
    "cli.config.footnote_global": (
        "* changed from default · order: env > global > default",
        "* 表示改过默认 · 生效顺序：环境变量 > 全机 > 默认",
    ),
    "cli.config.src_project": ("project", "项目另外设了"),
    "cli.config.src_env": ("env", "环境变量另外设了"),
    "cli.config.warn": ("Warning: {msg}", "提醒：{msg}"),
    "cli.set.unset_default": ("unset (default {val})", "未设（默认 {val}）"),
    "cli.set.updated": (
        "Updated {alias}: {before} -> {after}",
        "已改 {alias}：{before} → {after}",
    ),
    "cli.set.effect_now": (
        "Takes effect within seconds (including queued tasks).",
        "几秒内生效，排队的也会跟着变。",
    ),
    "cli.set.effect_next": (
        "Takes effect on the next run; running tasks stay unchanged.",
        "下一次派活起生效，正在跑的不受影响。",
    ),
    "cli.unset.not_set": (
        "{alias} is not set globally.",
        "{alias} 没有设过全机值。",
    ),
    "cli.unset.done": (
        "Unset {alias}: {before} -> default ({val}).",
        "已移除 {alias}：{before} → 默认（{val}）。",
    ),
    "cli.err.unknown_cmd": ("Unknown command: {cmd}", "不认识这个命令：{cmd}"),
    "cli.err.unknown_opt": ("Unknown option: {opt}", "不认识这个选项：{opt}"),
    "cli.err.usage": ("Usage: {usage}", "用法：{usage}"),
    "cli.err.options": ("Options: {opts}", "可选值：{opts}"),
    "cli.err.bad_id": (
        "Invalid ID: {id} (expected e.g. a12 or c3)",
        "编号格式不对：{id}（应像 a12 或 c3）",
    ),
    "cli.err.need_tty_tui": (
        "Open agyctl tui in an interactive terminal.",
        "请在交互终端里运行 agyctl tui。",
    ),
    "cli.err.need_yes": (
        "Not a terminal; add -y to confirm stop.",
        "当前不是交互终端，请加上 -y 确认停掉。",
    ),
    "cli.err.unknown_setting": ("Unknown setting: {name}", "没有这个设置项：{name}"),
    "cli.err.empty_setting": ("{alias} cannot be empty.", "{alias} 不能为空。"),
    "cli.err.bad_chars": ("{alias} cannot contain newlines or null bytes.", "{alias} 不能有换行或空字符。"),
    "cli.err.invalid_enum": (
        "Invalid {alias}: {val} (expected {expected})",
        "{alias} 值不对：{val}（可选 {expected}）",
    ),
    "cli.err.range_cap": (
        f"{{alias}} must be auto or {settings.HEAVY_RANGE[0]}-{settings.HEAVY_RANGE[1]}.",
        f"{{alias}} 只能填 auto 或 {settings.HEAVY_RANGE[0]} 到 {settings.HEAVY_RANGE[1]} 的整数。",
    ),
    "cli.err.range_workers": (
        f"{{alias}} must be auto or {settings.WORKERS_RANGE[0]}-{settings.WORKERS_RANGE[1]}.",
        f"{{alias}} 只能填 auto 或 {settings.WORKERS_RANGE[0]} 到 {settings.WORKERS_RANGE[1]} 的整数。",
    ),
    "cli.err.range_idle": (
        "{alias} must be minutes > 0 (decimals ok).",
        "{alias} 必须是大于 0 的分钟数（可带小数）。",
    ),
    "cli.err.range_solo_wait": (
        f"{{alias}} must be auto or {settings.SOLO_WAIT_RANGE[0]}-{settings.SOLO_WAIT_RANGE[1]}.",
        f"{{alias}} 只能填 auto 或 {settings.SOLO_WAIT_RANGE[0]} 到 {settings.SOLO_WAIT_RANGE[1]} 的整数。",
    ),
    "cli.err.range_mem_floor": (
        f"{{alias}} must be auto or {settings.MEM_FLOOR_RANGE[0]}-{settings.MEM_FLOOR_RANGE[1]}.",
        f"{{alias}} 只能填 auto 或 {settings.MEM_FLOOR_RANGE[0]} 到 {settings.MEM_FLOOR_RANGE[1]} 的整数。",
    ),
    "cli.err.range_cpu_floor": (
        f"{{alias}} must be auto or {settings.CPU_FLOOR_RANGE[0]}-{settings.CPU_FLOOR_RANGE[1]}.",
        f"{{alias}} 只能填 auto 或 {settings.CPU_FLOOR_RANGE[0]} 到 {settings.CPU_FLOOR_RANGE[1]} 的整数。",
    ),
    "cli.config.auto_val": ("auto ({val})", "自动（{val}）"),
    "cli.err.unsupported": (
        "Unsupported {alias}: {val}",
        "{alias} 不支持这个值：{val}",
    ),
    "cli.err.unverified": (
        "Could not verify {label} ({reason}); accepted as-is.",
        "没法核对{label}（{reason}），已按原值保存。",
    ),
    "cli.err.probe_agy_models": ("available models", "可用模型"),
    "cli.err.probe_agy_efforts": ("reasoning efforts", "推理强度"),
    "cli.err.probe_codex_efforts": ("codex reasoning efforts", "codex 推理强度"),
    "cli.err.follows_session": (
        "{alias} follows the active session when {role}={tool}; only auto is allowed",
        "{role} 设为 {tool} 时 {alias} 跟着当前会话走，只能填 auto",
    ),
    "cli.prio.updated": ("Priority for {code}: {prio}", "{code} 优先级已设为 {prio}"),
    "cli.prio.with_forks": ("Applied to {n} fork(s) as well.", "已同步给 {n} 个分身。"),
    "cli.prio.high": ("high", "高"),
    "cli.prio.normal": ("normal", "普通"),
    "cli.prio.bad_val": ("Invalid priority: {val} (use high or normal)", "优先级不对：{val}（只能用 high 或 normal）"),
    "cli.prio.not_found": ("{code} not found.", "找不到 {code}。"),
    "cli.boss.auto": (
        "Boss is set to auto: whichever session dispatches tasks is the boss.",
        "老板设为自动：在哪个会话里派活，哪个就是老板。",
    ),
    "cli.boss.missing": ("Command not found: {cmd}", "找不到命令：{cmd}"),
    "cli.boss.opening": ("Opening boss ({tool})...", "正在打开老板工具（{tool}）…"),

    # CLI stop / tell / log / wait
    "cli.stop.summary": (
        "{code} ({batch}, {proj}, elapsed {elapsed})",
        "{code}（{batch}，{proj}，已跑 {elapsed}）",
    ),
    "cli.stop.with_forks": ("With forks: {names}", "连同分身：{names}"),
    "cli.stop.prompt": ("Stop this task? [y/N] ", "停掉这个任务？[y/N] "),
    "cli.stop.canceled": ("Canceled.", "已取消。"),
    "cli.stop.done": ("Stopped {code}.", "已停掉 {code}。"),
    "cli.stop.done_forks": ("Stopped {code} and forks {names}.", "已停掉 {code} 和分身 {names}。"),
    "cli.stop.resume": ("Resume: {hint}", "续接：{hint}"),
    "cli.stop.forks_kept": (
        "Fork branches and worktrees were kept for resume.",
        "分身的工作目录和分支都留着，方便接着做。",
    ),
    "cli.stop.already": ("{code} is already stopped.", "{code} 已经停掉了。"),
    "cli.stop.not_found": ("{code} not found (run agyctl list).", "找不到 {code}（可查 agyctl list）。"),
    "cli.tell.empty": ("Message is empty.", "插话内容是空的。"),
    "cli.tell.readonly": (
        "{code} is a read-only planner and does not take notes.",
        "{code} 是只读出方案的，不能插话。",
    ),
    "cli.tell.not_found": (
        "{code} not found (records older than 7 days are pruned; run agyctl list).",
        "找不到 {code}（超过 7 天的记录会自动清掉，可查 agyctl list）。",
    ),
    "cli.tell.finished": (
        "{code} has already finished; resume it to continue.",
        "{code} 已经做完了，插话不会再看到。",
    ),
    "cli.tell.gone": ("{code} process is gone; note will not be read.", "{code} 进程没了，插话不会被读到。"),
    "cli.tell.incomplete": ("{code} record is incomplete; inbox not found.", "{code} 记录不完整，找不到插话文件。"),
    "cli.tell.sent": (
        "Sent to {code}: saved, not read yet. It will see this after its current item or before its next heavy job. "
        "The command it is running now will not stop.",
        "已写进 {code} 的插话文件，还没读到。它做完手上这一项、或者下次跑重活前会看到；正在跑的那条命令不会因此停下。",
    ),
    "cli.tell.sent_queued": (
        "Sent to {code} (queued): saved, not read yet. Once started, it will see this after its first item or before its first heavy job.",
        "已写进 {code} 的插话文件，它还在排队，还没读到。开始干活后，做完第一项、或者第一次跑重活前会看到。",
    ),
    "cli.log.head": ("{code} ({batch}, {proj})", "{code}（{batch}，{proj}）"),
    "cli.log.steps": ("Recent steps:", "最近几步："),
    "cli.log.steps_none": ("Recent steps: (none)", "最近几步：无"),
    "cli.log.path": ("Log: {path}", "日志：{path}"),
    "cli.log.empty": ("(no log output yet)", "（还没有日志输出）"),
    "cli.log.no_path": ("Log: (none recorded)", "日志：（没有记录路径）"),
    "cli.log.extra": ("Other output:", "其他输出："),
    "cli.log.not_found": ("{code} not found (run agyctl list).", "找不到 {code}（可查 agyctl list）。"),
    "cli.wait.already_done": ("{code} already finished. Last output:", "{code} 已经结束了，最后输出："),
    "cli.wait.waiting": (
        "Waiting for {code} ({batch}) until done or idle.",
        "正在等 {code}（{batch}），直到结束或没动静。",
    ),
    "cli.wait.gone": (
        "{code} process is gone; no result recorded.",
        "{code} 进程没了，没有记下结果。",
    ),
    "cli.wait.confirm_title": (
        "-- Needs check: {code} may be stalled --",
        "-- 需要确认：{code} 可能卡住了 --",
    ),
    "cli.wait.confirm_body": (
        "{kind} {code} ({batch}) ran {elapsed}, idle {quiet}, still running.",
        "{kind} {code}（{batch}）已跑 {elapsed}，{quiet} 没动静，仍在运行。",
    ),
    "cli.wait.confirm_step": ("Last step: {step}", "上一步：{step}"),
    "cli.wait.confirm_next": (
        "Still working: agy-wait.sh {code} · Stalled: agy-stop.sh {code}",
        "还在干活就运行 agy-wait.sh {code}；卡住了就运行 agy-stop.sh {code}",
    ),

    # 安装脚本 install.sh / install.py
    "inst.title": ("选择语言 / Choose language", "选择语言 / Choose language"),
    "inst.lang_hint": ("↑↓ Move   Enter Confirm   Esc Cancel", "↑↓ 选择   回车 确定   Esc 取消"),
    "inst.lang_saved": ("Language set to English.", "界面语言已设为中文。"),
    "inst.lang_bad": ("Invalid --lang value: {val} (use zh or en).", "--lang 参数不对：{val}（只能用 zh 或 en）。"),
    "inst.bin_linked": ("Linked agyctl to {dest}", "已把 agyctl 链接到 {dest}"),
    "inst.bin_ok": ("{dest} already ready", "{dest} 已就位"),
    "inst.bin_skip": ("Skipped {dest} (something else exists)", "跳过 {dest}（已有别的文件，未覆盖）"),
    "inst.path_hint": ("Add {dir} to PATH: {line}", "要把 {dir} 加进 PATH，请在终端配置里加上：{line}"),
    "inst.skill_linked": ("Linked skill to {dest}", "已把技能链接到 {dest}"),
    "inst.skill_ok": ("{dest} already ready", "{dest} 已就位"),
    "inst.skill_skip_host": ("Skipped {dest} (host not installed)", "跳过 {dest}（没装这个宿主）"),
    "inst.skill_skip_other": ("Skipped {dest} (something else exists)", "跳过 {dest}（已有别的文件，未覆盖）"),
    "inst.cmd_ok": ("Found {cmd}", "已找到 {cmd}"),
    "inst.cmd_missing_agy": (
        "Missing agy: cannot run tasks until installed.",
        "没找到 agy：装好前派不了活。",
    ),
    "inst.cmd_missing_codex": (
        "Missing codex: codex planning unavailable (can switch planner to Claude).",
        "没找到 codex：不能用 codex 出方案（可把「方案谁来出」改成 Claude）。",
    ),
    "inst.cmd_missing_claude": (
        "Missing claude: Claude Code host and Claude planner unavailable.",
        "没找到 claude：不能用 Claude Code 或 Claude 出方案。",
    ),
    "inst.done_open": ("Run `agyctl` to open the interface.", "输入 agyctl 打开界面。"),
    "inst.done_start": (
        "Say \"/agy <what you need>\" in a session to start a task.",
        "在会话里说「/agy 你要做的事」开始派活。",
    ),
    "inst.font_installed": (
        "Installed bar chart font to {dest} (delete that file to revert)",
        "已把走势图小字体放到 {dest}（删掉这个文件就还原）",
    ),
    "inst.font_ok": ("Bar chart font {dest} already ready", "走势图小字体 {dest} 已就位"),
    "inst.font_skip_os": ("Skipped bar chart font (macOS only)", "跳过走势图小字体（仅 macOS 需要）"),
    "inst.font_missing": ("Bar chart font asset not found", "未找到走势图小字体文件，已跳过"),
    "inst.canceled": ("Canceled.", "已取消。"),

    # 只读查询（ask.sh）
    "st.asking": ("asking", "正在查"),
    "doing.queued_ask": ("queued: waiting for ask slot", "排队：等待查询名额"),
    "conc.ask": ("ask {n}", "查 {n}"),
    "set.label.ask-effort": ("Ask effort", "查询推理强度"),
    "set.desc.ask-effort": ("Reasoning effort for ask queries (auto = high)", "查命令的推理强度（自动为 high）"),
    "set.desc_cli.ask-effort": ("Ask query reasoning effort (auto = high)", "查命令推理强度（自动为 high）"),
    "cli.status.kind_ask": ("ask", "查"),
    "cli.status.detail_question": ("Question: {question}", "问题：{question}"),
    "cli.status.detail_ask_answer": ("Answer: {path}", "答案：{path}"),
    "tui.detail.qa_item": ("Q&A", "问答"),
    "tui.detail.qa_title": ("{code}  Q&A", "{code}  问答"),
}

_HOME_DIR = os.path.expanduser("~")
_PLACEHOLDER_RE = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")

def _fmt_zh_dur_token(tok):
    m = re.fullmatch(r"(\d+)s", tok)
    if m:
        return f"{int(m.group(1))} 秒"
    m = re.fullmatch(r"(\d+)m", tok)
    if m:
        return f"{int(m.group(1))} 分钟"
    m = re.fullmatch(r"(\d+)h(?:(\d+)m)?", tok)
    if m:
        h = int(m.group(1))
        mins = int(m.group(2)) if m.group(2) else 0
        return f"{h} 小时 {mins} 分" if mins else f"{h} 小时"
    return tok


def _format_zh_target(who, cmd):
    if cmd == "heavy job":
        return f"{who} 的重活"
    if cmd:
        return f"{who} 的 {cmd}"
    return who


def _translate_wait_blocker(m, lang):
    raw_who = m.group(1).strip()
    is_solo = bool(m.group(2))
    is_queued = bool(m.group(3))
    dur_txt = _fmt_zh_dur_token(m.group(4))
    total = m.group(5)
    if lang == "zh":
        if "'s " in raw_who:
            w, _, c = raw_who.partition("'s ")
            who_zh = _format_zh_target(w.strip(), c.strip())
        else:
            who_zh = raw_who
    else:
        who_zh = raw_who
    more = t("why.more_total", lang, n=total) if total else ""
    if is_solo and is_queued:
        return t("why.wait_solo_queue", lang, who=who_zh, dur=dur_txt, more=more)
    if is_solo:
        return t("why.wait_solo_run", lang, who=who_zh, dur=dur_txt, more=more)
    if is_queued:
        return t("why.wait_queue", lang, who=who_zh, dur=dur_txt, more=more)
    return t("why.wait_run", lang, who=who_zh, dur=dur_txt, more=more)


_WHY_PATTERNS = (
    (re.compile(r"^queued$"), lambda m, l: t("why.queued", l)),
    (re.compile(r"^no signals, single slot$"), lambda m, l: t("why.no_signals", l)),
    (re.compile(r"^memory pressure critical$"), lambda m, l: t("why.pressure_critical", l)),
    (re.compile(r"^memory tight and swapping$"), lambda m, l: t("why.tight_swapping", l)),
    (re.compile(r"^exclusive job, waiting for running jobs$"), lambda m, l: t("why.exclusive", l)),
    (re.compile(r"^at cap (\d+)$"), lambda m, l: t("why.at_cap", l, n=m.group(1))),
    (re.compile(r"^cooling down after last launch$"), lambda m, l: t("why.cooling", l)),
    (re.compile(r"^memory pressure warning$"), lambda m, l: t("why.pressure_warning", l)),
    (re.compile(r"^memory pressure warning \(at cap (\d+)\)$"), lambda m, l: t("why.warn_cap", l, n=m.group(1))),
    (re.compile(r"^light at cap (\d+)$"), lambda m, l: t("why.light_cap", l, n=m.group(1))),
    (re.compile(r"^low memory headroom$"), lambda m, l: t("why.low_memory", l)),
    (re.compile(r"^CPU busy$"), lambda m, l: t("why.cpu_busy", l)),
    (re.compile(r"^swapping$"), lambda m, l: t("why.swapping", l)),
    (re.compile(r"^(\d+) ahead, (\d+) running$"), lambda m, l: t("why.ahead", l, idx=m.group(1), running=m.group(2))),
    (re.compile(r"^waiting for (.+?) \((exclusive, )?(queued )?(\d+[smh](?:\d+m)?)\)(?:, (\d+) total)?$"), _translate_wait_blocker),
)

_TEST_CMD_RE = re.compile(r"\b(pytest|unittest|go\s+test|npm\s+test|pnpm\s+test|cargo\s+test|jest|vitest|ctest|make\s+test|make\s+check)\b", re.I)
_BUILD_CMD_RE = re.compile(r"\b(make\s+build|go\s+build|npm\s+run\s+build|pnpm\s+build|cargo\s+build|tsc|vite\s+build|webpack)\b", re.I)
_TOOL_READ_FILE = ("read_file", "view_file", "read_resource")
_TOOL_EDIT_FILE = ("edit_file", "write_file", "apply_edits", "replace_file_content", "multi_replace_file_content", "write_to_file")
_TOOL_SEARCH = ("batch_search", "grep_search", "find_by_name", "search", "search_web")
_TOOL_OUTLINE = ("quick_outline", "read_slices", "view_file_outline", "view_code_item")


def placeholders(template):
    return set(_PLACEHOLDER_RE.findall(template))


def detect_system_lang(env=None):
    cur = os.environ if env is None else env
    for key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        val = (cur.get(key) or "").strip()
        if val:
            return "zh" if val.lower().startswith("zh") else "en"
    return "en"


def _read_saved_lang(home=None, env=None):
    cur = os.environ if env is None else env
    default_home = os.path.join(cur.get("HOME") or os.path.expanduser("~"), ".local/state/agy")
    base = str(home) if home is not None else (cur.get("AGY_HOME") or default_home)
    path = os.path.join(base, "settings")
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                s = line.strip()
                if not s or s.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                if k.strip() == "AGY_LANG":
                    return v.strip().lower()
    except OSError:
        return ""
    return ""


def resolve_lang(lang=None, env=None, home=None):
    """计算生效界面语言：返回 'en' 或 'zh'。"""
    if lang in ("en", "zh"):
        return lang
    cur = os.environ if env is None else env
    env_val = (cur.get("AGY_LANG") or "").strip().lower()
    if env_val in ("en", "zh"):
        return env_val
    if env_val == "auto":
        return detect_system_lang(cur)
    saved = _read_saved_lang(home=home, env=cur)
    if saved in ("en", "zh"):
        return saved
    return detect_system_lang(cur)


def t(key, lang=None, **kwargs):
    """按键取对应语言的文案并用 kwargs 格式化。"""
    cur_lang = resolve_lang(lang)
    pair = MESSAGES[key]
    tpl = pair[1] if cur_lang == "zh" else pair[0]
    if kwargs:
        return tpl.format(**kwargs)
    return tpl


def char_width(ch):
    """返回单个字符在终端中的显示宽度（ASCII=1，CJK 全角/宽字符=2，组合字符=0）。"""
    if not ch:
        return 0
    if ord(ch) < 32 or ord(ch) == 127:
        return 0
    if unicodedata.combining(ch):
        return 0
    if unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def display_width(text):
    return sum(char_width(ch) for ch in str(text))


def sanitize_line(text):
    s = str(text).replace("\r", " ").replace("\n", " ").replace("\t", "  ")
    out = []
    for ch in s:
        if ord(ch) < 32 or ord(ch) == 127:
            continue
        out.append(ch)
    return "".join(out)


def truncate_width(text, max_w):
    """按终端显示宽度截断，超出时末尾放 '…'，保证不切开双宽字符。"""
    s = sanitize_line(text)
    max_w = max(0, int(max_w))
    if max_w == 0:
        return ""
    if display_width(s) <= max_w:
        return s
    ell = "…"
    ell_w = 1
    if max_w <= ell_w:
        return ell[:max_w]
    limit = max_w - ell_w
    acc, w = [], 0
    for ch in s:
        cw = char_width(ch)
        if w + cw > limit:
            break
        acc.append(ch)
        w += cw
    return "".join(acc) + ell


def pad_width(text, target_w, align="left"):
    s = truncate_width(text, target_w)
    pad = max(0, int(target_w) - display_width(s))
    if align == "right":
        return (" " * pad) + s
    if align == "center":
        left = pad // 2
        return (" " * left) + s + (" " * (pad - left))
    return s + (" " * pad)


def dur(sec, lang=None):
    cur_lang = resolve_lang(lang)
    sec = max(0, int(sec))
    if cur_lang == "zh":
        if sec < 60:
            return f"{sec} 秒"
        m = sec // 60
        if m < 60:
            return f"{m} 分钟"
        h, m = divmod(m, 60)
        return f"{h} 小时 {m} 分" if m else f"{h} 小时"
    if sec < 60:
        return f"{sec}s"
    m = sec // 60
    if m < 60:
        return f"{m}m"
    h, m = divmod(m, 60)
    return f"{h}h {m}m" if m else f"{h}h"


def dur_hms(sec, lang=None):
    """执行时间专用（精确到秒）：最高位不补零，后续位补两位，避免每秒跳动抖宽。"""
    cur_lang = resolve_lang(lang)
    sec = max(0, int(sec))
    if sec < 60:
        return f"{sec} 秒" if cur_lang == "zh" else f"{sec}s"
    m, s = divmod(sec, 60)
    if m < 60:
        return f"{m} 分 {s:02d} 秒" if cur_lang == "zh" else f"{m}m {s:02d}s"
    h, m = divmod(m, 60)
    if cur_lang == "zh":
        return f"{h} 小时 {m:02d} 分 {s:02d} 秒"
    return f"{h}h {m:02d}m {s:02d}s"


def fit_candidates(cands, max_w):
    """按从完整到最简的候选顺序挑选第一个能放进 max_w 列的文案，避免截出半句。"""
    max_w = max(0, int(max_w))
    if max_w == 0 or not cands:
        return ""
    for cand in cands:
        s = sanitize_line(cand)
        if display_width(s) <= max_w:
            return s
    return truncate_width(cands[-1], max_w)


def fit_doing(parts, max_w):
    """在 max_w 列内排布 (body, suffix, tail)；优先保留完整秒数 suffix，连秒数都放不下才只写动作。"""
    max_w = max(0, int(max_w))
    if max_w == 0:
        return ""
    body, suffix, tail = parts
    b = sanitize_line(body)
    sfx = sanitize_line(suffix)
    tl = sanitize_line(tail)
    if not sfx:
        return truncate_width(b + tl, max_w)
    full = b + sfx + tl
    if display_width(full) <= max_w:
        return full
    if tl:
        head = b + sfx
        head_w = display_width(head)
        if head_w <= max_w:
            rem = max_w - head_w
            if rem >= 4:
                return head + truncate_width(tl, rem)
            return head
        return truncate_width(b, max_w)
    sfx_w = display_width(sfx)
    if sfx_w < max_w:
        head = truncate_width(b, max_w - sfx_w)
        if head and head != "…":
            return head + sfx
    return truncate_width(b, max_w)


def tokens_fmt(v, lang=None):
    """格式化用量：中文用万（34 万、1.2 万、8432），英文用 K/M，无值用 '—'。"""
    if v is None or v == "" or v == "?":
        return "—"
    try:
        n = int(float(v))
    except (TypeError, ValueError):
        return "—"
    if n < 0:
        return "—"
    cur_lang = resolve_lang(lang)
    if cur_lang == "zh":
        if n < 10000:
            return str(n)
        if n >= 100_000_000:
            yi = n / 100_000_000.0
            if abs(yi - round(yi)) < 0.05:
                return f"{int(round(yi))} 亿"
            return f"{yi:.1f} 亿"
        wan = n / 10000.0
        if wan >= 10 or abs(wan - round(wan)) < 0.05:
            return f"{int(round(wan))} 万"
        return f"{wan:.1f} 万"
    if n < 1000:
        return str(n)
    if n < 1000000:
        k = n / 1000.0
        if k >= 100 or abs(k - round(k)) < 0.05:
            return f"{int(round(k))}K"
        return f"{k:.1f}K"
    m = n / 1000000.0
    if abs(m - round(m)) < 0.05:
        return f"{int(round(m))}M"
    return f"{m:.1f}M"


def _day_relation(ts, now):
    lt = time.localtime(ts)
    ln = time.localtime(now)
    if (lt.tm_year, lt.tm_mon, lt.tm_mday) == (ln.tm_year, ln.tm_mon, ln.tm_mday):
        return "today", lt
    y_ts = time.localtime(now - 86400)
    if (lt.tm_year, lt.tm_mon, lt.tm_mday) == (y_ts.tm_year, y_ts.tm_mon, y_ts.tm_mday):
        return "yesterday", lt
    return "older", lt


def rel_time(ts, now=None, lang=None):
    """列表用时间：今天 09:07，昨天 昨天 22:19，更早 12-20。"""
    if not ts:
        return "—"
    cur_now = time.time() if now is None else now
    rel, lt = _day_relation(ts, cur_now)
    hm = time.strftime("%H:%M", lt)
    if rel == "today":
        return hm
    if rel == "yesterday":
        return t("common.yesterday", lang, hm=hm)
    return time.strftime("%m-%d", lt)


def rel_time_full(ts, now=None, lang=None):
    """详情用时间：今天 09:07、昨天 22:19、12-20 09:07。"""
    if not ts:
        return "—"
    cur_now = time.time() if now is None else now
    rel, lt = _day_relation(ts, cur_now)
    hm = time.strftime("%H:%M", lt)
    if rel == "today":
        return t("common.today", lang, hm=hm)
    if rel == "yesterday":
        return t("common.yesterday", lang, hm=hm)
    return time.strftime("%m-%d %H:%M", lt)


def mode_label(mode_key, lang=None):
    key = (mode_key or "").strip().lower()
    if key in ("gentle", "balanced", "extreme"):
        return t(f"mode.{key}", lang)
    return mode_key or "—"


def lang_value_label(code, lang=None):
    cur_lang = resolve_lang(lang)
    c = (code or "auto").strip().lower()
    if c == "zh":
        return t("lang.zh", cur_lang)
    if c == "en":
        return t("lang.en", cur_lang)
    sys_name = t(f"lang.{detect_system_lang()}", cur_lang)
    return t("lang.auto", cur_lang, name=sys_name)


def pressure_label(level, lang=None):
    s = str(level or "").strip()
    if s in ("1", "2", "4"):
        return t(f"pressure.{s}", lang)
    return t("pressure.unknown", lang)


def kind_word(kind, lang=None):
    if kind == "side":
        return t("common.side_chat", lang)
    if kind == "child":
        return t("common.child_session", lang)
    return t("common.session", lang)


def format_group_label(gid, sessions=None, client="", lang=None):
    """显示层组名（保留英文原值的 session.py 不动）。"""
    cur_lang = resolve_lang(lang)
    if not gid or gid == "terminal":
        return t("common.terminal", cur_lang)
    s = (sessions or {}).get(gid, {}) if sessions is not None else {}
    short_id = (s.get("host") or gid)[:8]
    c = client or s.get("client", "")
    if c == "claude":
        return f"Claude {short_id}" if cur_lang == "zh" else f"claude {short_id}"
    if c == "codex":
        return f"codex {short_id}"
    if c == "antigravity":
        return f"Antigravity {short_id}" if cur_lang == "zh" else f"antigravity {short_id}"
    return short_id


def format_sender_label(sid, kind="", sessions=None, client="", lang=None):
    """显示层派活人名称（如 旁聊 2f8b4c61）。"""
    cur_lang = resolve_lang(lang)
    if not sid or sid == "terminal":
        return t("common.terminal", cur_lang)
    s = (sessions or {}).get(sid, {}) if sessions is not None else {}
    short_id = (s.get("host") or sid)[:8]
    c = client or s.get("client", "")
    if c in ("codex", "antigravity"):
        host = "Antigravity" if (cur_lang == "zh" and c == "antigravity") else c
        return f"{host} {short_id}"
    where = kind_word(kind or s.get("kind", ""), cur_lang)
    if cur_lang == "zh":
        return f"{where} {short_id}"
    if c == "claude":
        return f"{where} {short_id} (claude)"
    return f"{where} {short_id}"


def translate_gate_why(why, lang=None):
    cur_lang = resolve_lang(lang)
    raw = (why or "").strip()
    if not raw:
        return t("why.queued", cur_lang)
    if cur_lang != "zh":
        return raw
    m_comp = re.match(r"^(at cap \d+|memory pressure warning \(at cap \d+\)|exclusive job); (.+)$", raw)
    if m_comp:
        head, tail = m_comp.group(1), m_comp.group(2)
        rest_zh = translate_gate_why(tail, cur_lang)
        if head == "exclusive job" and "(exclusive," in tail:
            return rest_zh
        m_cap = re.fullmatch(r"at cap (\d+)", head)
        if m_cap:
            return t("why.prefix_cap", cur_lang, n=m_cap.group(1), rest=rest_zh)
        m_wcap = re.fullmatch(r"memory pressure warning \(at cap (\d+)\)", head)
        if m_wcap:
            return t("why.prefix_warn_cap", cur_lang, n=m_wcap.group(1), rest=rest_zh)
        return t("why.prefix_exclusive", cur_lang, rest=rest_zh)
    for pat, fn in _WHY_PATTERNS:
        m = pat.match(raw)
        if m:
            return fn(m, cur_lang)
    return raw


_WAIT_BLOCKER_RE = re.compile(
    r"^waiting for (.+?) \((exclusive, )?(queued )?(\d+[smh](?:\d+m)?)\)(?:, (\d+) total)?$"
)


def _extract_wait_blocker_raw(raw_why):
    """从重活等待原因中提取核心的 'waiting for ...' 片段（含复合形式如 'at cap 1; waiting for ...'）。"""
    s = (raw_why or "").strip()
    if _WAIT_BLOCKER_RE.match(s):
        return s
    m_comp = re.match(r"^(?:at cap \d+|memory pressure warning \(at cap \d+\)|exclusive job); (.+)$", s)
    if m_comp and _WAIT_BLOCKER_RE.match(m_comp.group(1).strip()):
        return m_comp.group(1).strip()
    return ""


def waiting_candidates(text, lang=None):
    """等具体任务时返回从完整到最简的候选文案：先省括号时长，再省命令名，最后只剩「等 a79」。"""
    cur_lang = resolve_lang(lang)
    raw = (text or "").strip()
    m_heavy = re.match(r"^waiting for heavy queue: (.+)$", raw)
    if not m_heavy:
        return None
    core = _extract_wait_blocker_raw(m_heavy.group(1))
    if not core:
        return None
    m = _WAIT_BLOCKER_RE.match(core)
    if not m:
        return None
    raw_target = m.group(1).strip()
    is_solo = bool(m.group(2))
    is_queued = bool(m.group(3))
    dur_en = m.group(4)
    total = m.group(5)
    if "'s " in raw_target:
        who, _, cmd = raw_target.partition("'s ")
    else:
        who, cmd = raw_target, ""
    who = who.strip()
    cmd = cmd.strip()

    cands = []
    def _add(s):
        if s and s not in cands:
            cands.append(s)

    if cur_lang == "zh":
        dur_zh = _fmt_zh_dur_token(dur_en)
        target_zh = _format_zh_target(who, cmd)
        more_zh = t("why.more_total", "zh", n=total) if total else ""
        if is_solo and is_queued:
            _add(t("why.wait_solo_queue", "zh", who=target_zh, dur=dur_zh, more=more_zh))
        elif is_solo:
            _add(t("why.wait_solo_run", "zh", who=target_zh, dur=dur_zh, more=more_zh))
        elif is_queued:
            _add(t("why.wait_queue", "zh", who=target_zh, dur=dur_zh, more=more_zh))
        else:
            _add(t("why.wait_run", "zh", who=target_zh, dur=dur_zh, more=more_zh))
        if is_solo:
            _add(f"等 {target_zh}（独占）{more_zh}")
            _add(f"等 {target_zh}（独占）")
        elif more_zh:
            _add(f"等 {target_zh}{more_zh}")
        if cmd:
            _add(f"等 {target_zh}")
        _add(f"等 {who}")
        return cands

    # en
    more_en = f", {total} total" if total else ""
    _add(core)
    if is_solo:
        _add(f"waiting for {raw_target} (exclusive){more_en}")
        _add(f"waiting for {raw_target} (exclusive)")
    elif more_en:
        _add(f"waiting for {raw_target}{more_en}")
    if cmd:
        _add(f"waiting for {raw_target}")
    _add(f"waiting for {who}")
    return cands


def translate_waiting(text, lang=None):
    """翻译 activity.waiting_for 返回的描述；等具体任务时去掉「等重活：」前缀直接写「等 a79 …」。"""
    cur_lang = resolve_lang(lang)
    raw = (text or "").strip()
    if not raw:
        return raw
    cands = waiting_candidates(raw, cur_lang)
    if cands:
        return cands[0]
    if cur_lang != "zh":
        return raw
    m = re.match(r"^quota backoff, resuming at (\d\d:\d\d)$", raw)
    if m:
        return t("doing.waiting_quota", cur_lang, hhmm=m.group(1))
    m = re.match(r"^queued: (.+) running in same directory$", raw)
    if m:
        who = m.group(1).strip()
        if who == "another agy":
            return t("doing.queued_dir", cur_lang)
        return t("doing.waiting_dir", cur_lang, who=who)
    m = re.match(r"^waiting for heavy queue: (.+)$", raw)
    if m:
        why_zh = translate_gate_why(m.group(1), cur_lang)
        return t("doing.waiting_heavy", cur_lang, why=why_zh)
    if raw == "waiting for memory":
        return t("doing.waiting_mem", cur_lang)
    if raw == "queued: waiting for ask slot":
        return t("doing.queued_ask", cur_lang)
    return raw


def _short_target(arg, max_w=28):
    arg = (arg or "").strip().strip("'\"")
    if not arg:
        return ""
    # 取路径最后一段，避免把本机长路径露出来
    base = os.path.basename(arg.rstrip("/")) or arg
    return base if len(base) <= max_w else truncate_width(base, max_w)


import shlex


_WRAPPER_CMDS = ("agy-heavy", "nohup", "time", "exec", "sudo", "command")
_SKIP_CMDS = ("cd", "export", "set", "unset", "source", ".", "true", "umask", "mkdir", "sleep")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=.*$")
_CMD_SPLIT_RE = re.compile(r"(?:&&|\|\||;|\|)")


def _split_shell_tokens(seg):
    try:
        return shlex.split(seg)
    except ValueError:
        return seg.split()


def _extract_cmd_summary(cmd, depth=0, lang=None, max_w=48):
    """剥掉 cd/环境变量/agy-heavy/sh -c 等外壳，挑出最关键的短命令名。"""
    cur_lang = resolve_lang(lang)
    summary, is_script = cmdparse.pick_command(cmd)
    if not summary:
        return ""
    if is_script:
        prog = summary.split()[0]
        return t("step.target.script", cur_lang, prog=prog)
    return summary if display_width(summary) <= max_w else truncate_width(summary, max_w)


_MULTI_FILE_RE = re.compile(r"^(.+?)\s+\(\+(\d+)\)$")
_OUT_LINES_BYTES_RE = re.compile(r"^(\d+)\s+lines?,\s+\d+\s+bytes?", re.I)
_OUT_MATCHES_RE = re.compile(r"(\d+)\s+matching\s+lines?", re.I)
_OUT_DIFF_STAT_RE = re.compile(r"\b(\d+)\s+files?\s+changed\b", re.I)
_OUT_PARTIAL_EDIT_RE = re.compile(r"Partial edit applied \((\d+)/(\d+)", re.I)
_HEAD_PASS_RE = re.compile(r"^(?:\[PASS\]|ok\s|OK(?:\b|$)|PASS(?:\b|$))")
_HEAD_FAIL_RE = re.compile(r"^(?:\[FAIL\]|FAIL(?:\b|$)|\[ELIFECYCLE\]|make:\s*\*\*\*|×\s+.*failed\b)")
_ZH_FAIL_RE = re.compile(r"未通过|不通过|没通过")
_ZH_PASS_RE = re.compile(r"通过")
_TESTS_FAIL_CNT_RE = re.compile(r"\b([1-9]\d*)\s+failed\b", re.I)
_TESTS_PASS_CNT_RE = re.compile(r"\b(\d+)\s+passed\b", re.I)
_RAN_TESTS_OK_RE = re.compile(r"^Ran\s+(\d+)\s+tests?\b.*\bOK\b", re.I)
_EXIT_OK_RE = re.compile(r"^Command exited with code 0\b")
_EXIT_FAIL_RE = re.compile(r"^Command exited with code [1-9]\d*\b")


def _format_multi_target(rest, cur_lang, is_files=False, max_w=48):
    m = _MULTI_FILE_RE.match(rest)
    if m:
        name = m.group(1).strip()
        total = int(m.group(2)) + 1
        return t("step.target.files", cur_lang, name=name, total=total) if is_files else f"{name} (+{m.group(2)})"
    if is_files:
        return _short_target(rest, max_w=max_w)
    # 搜索目标保留原始查询词（不要把查询词里的 / 当路径截断）
    s = " ".join(str(rest or "").split())
    return s if display_width(s) <= max_w else truncate_width(s, max_w)


def _is_abs_only_dir(rest):
    r = str(rest or "").strip().strip("'\"")
    return r.startswith(("/", "~")) and " " not in r and "(+" not in r


def classify_step(desc, lang=None):
    """返回 (action_kind, target_text, target_style)。kind ∈ read/search/edit/run/note/do。"""
    cur_lang = resolve_lang(lang)
    raw = " ".join(str(desc or "").split())
    if not raw:
        return "do", t("step.target.task", cur_lang), "normal"
    if raw.startswith("[子代理]"):
        raw = raw[len("[子代理]"):].strip()
    if raw.startswith("$ "):
        cmd = raw[2:]
        label = _extract_cmd_summary(cmd, lang=cur_lang, max_w=100)
        if label == "read-inbox":
            return "read", t("step.target.inbox", cur_lang), "normal"
        return "run", label or t("step.target.cmd", cur_lang), "violet"
    parts = raw.split(" ", 1)
    tool = parts[0].strip()
    rest = parts[1].strip() if len(parts) > 1 else ""
    low = tool.lower()
    tool_low = low
    if tool_low.startswith("mcp_") and "_" in tool_low:
        tool_low = tool_low.split("_")[-1]
    if tool_low == "run_command":
        label = _extract_cmd_summary(rest, lang=cur_lang, max_w=100)
        if label == "read-inbox":
            return "read", t("step.target.inbox", cur_lang), "normal"
        return "run", label or t("step.target.cmd", cur_lang), "violet"
    if tool_low == "run_checks" or low.endswith("_run_checks"):
        if rest and not _is_abs_only_dir(rest):
            return "run", _format_multi_target(rest, cur_lang, is_files=False, max_w=100), "violet"
        return "run", t("step.target.checks", cur_lang), "violet"
    if tool_low == "update_steps":
        return "note", t("step.target.checklist", cur_lang), "normal"
    if tool_low == "manage_task":
        return "do", t("step.target.bgtask", cur_lang), "normal"
    if tool_low in _TOOL_READ_FILE or tool_low in ("read",):
        name = _short_target(rest, max_w=100)
        return "read", name or t("step.target.code", cur_lang), "normal"
    if tool_low in _TOOL_OUTLINE or tool_low in ("outline", "slices"):
        if rest and not _is_abs_only_dir(rest):
            return "read", _format_multi_target(rest, cur_lang, is_files=True, max_w=100), "normal"
        return "read", t("step.target.code", cur_lang), "normal"
    if tool_low in _TOOL_EDIT_FILE or tool_low in ("edit", "write", "edits"):
        if tool_low in ("apply_edits", "edits") and _is_abs_only_dir(rest):
            return "edit", t("step.target.code", cur_lang), "cyan"
        name = _format_multi_target(rest, cur_lang, is_files=True, max_w=100) if rest else ""
        return "edit", name or t("step.target.code", cur_lang), "cyan"
    if tool_low in _TOOL_SEARCH or "search" in tool_low:
        if not rest or _is_abs_only_dir(rest):
            return "search", t("step.target.code", cur_lang), "normal"
        return "search", _format_multi_target(rest, cur_lang, is_files=False, max_w=100), "normal"
    if any("\u4e00" <= ch <= "\u9fff" for ch in raw):
        return "do", truncate_width(raw, 36), "normal"
    # 认不出的工具写工具名本身，不再写「任务」
    return "do", truncate_width(tool_low or tool, 36), "normal"


def translate_step_output(step_dict, action_kind="do", lang=None):
    """把步骤结果或报错翻译成短人话，返回 (text, style)。认不准一律留空，不贴原始输出。"""
    cur_lang = resolve_lang(lang)
    is_active = ("e" not in step_dict) and ("s" not in step_dict)
    if is_active:
        return t("step.res.running", cur_lang), "accent"
    o = " ".join(str(step_dict.get("o") or "").split())
    if step_dict.get("x"):
        low = o.lower()
        if "file does not exist" in low:
            reason = t("step.res.not_found", cur_lang)
        elif "path is a directory, not a file" in low:
            reason = t("step.res.is_dir", cur_lang)
        elif "invalid line range" in low:
            reason = t("step.res.bad_range", cur_lang)
        elif _OUT_PARTIAL_EDIT_RE.search(o):
            m = _OUT_PARTIAL_EDIT_RE.search(o)
            reason = t("step.res.partial_edit", cur_lang, done=m.group(1), total=m.group(2))
        elif "invalid arguments" in low or "declaring permissions: failed to parse path" in low:
            reason = t("step.res.bad_args", cur_lang)
        else:
            reason = t("step.res.failed", cur_lang)
        return f"✗ {reason}", "failed"
    if action_kind == "run" and str(step_dict.get("c") or "0") != "0":
        # 退出码比最后一行输出可靠；测试写了几项没过的，照样写项数
        m = _TESTS_FAIL_CNT_RE.search(o)
        return "✗ " + (t("step.res.tests_fail", cur_lang, n=m.group(1)) if m else t("step.res.fail", cur_lang)), "failed"
    if not o:
        return "", "dim"
    m = _OUT_LINES_BYTES_RE.match(o)
    if m:
        return t("step.res.lines", cur_lang, n=m.group(1)), "dim"
    m = _OUT_MATCHES_RE.search(o)
    if m:
        return t("step.res.matches", cur_lang, n=m.group(1)), "dim"
    m = _OUT_DIFF_STAT_RE.search(o)
    if m:
        return t("step.res.files_changed", cur_lang, n=m.group(1)), "dim"
    if action_kind == "search":
        return "", "dim"
    if action_kind == "run":
        # 1. 行首标记优先
        if _HEAD_PASS_RE.match(o):
            return t("step.res.pass", cur_lang), "done"
        if _HEAD_FAIL_RE.match(o):
            return "✗ " + t("step.res.fail", cur_lang), "failed"
        # 2. 中文「未通过/不通过/没通过」
        if _ZH_FAIL_RE.search(o):
            return "✗ " + t("step.res.fail", cur_lang), "failed"
        # 3. 中文「通过」
        if _ZH_PASS_RE.search(o):
            return t("step.res.pass", cur_lang), "done"
        # 4. 测试项数（0 failed 不算没通过）
        m = _TESTS_FAIL_CNT_RE.search(o)
        if m:
            return "✗ " + t("step.res.tests_fail", cur_lang, n=m.group(1)), "failed"
        m = _TESTS_PASS_CNT_RE.search(o)
        if m:
            return t("step.res.tests_pass", cur_lang, n=m.group(1)), "done"
        m = _RAN_TESTS_OK_RE.match(o)
        if m:
            return t("step.res.tests_pass", cur_lang, n=m.group(1)), "done"
        if _EXIT_OK_RE.match(o):
            return t("step.res.pass", cur_lang), "done"
        if _EXIT_FAIL_RE.match(o):
            return "✗ " + t("step.res.fail", cur_lang), "failed"
        # 认不准一律留空，不再原样截断原始输出
        return "", "dim"
    return "", "dim"


def count_steps_and_fails(steps, lang=None):
    """共用统计：没成功的步数严格等于结果列为红色（failed）的行数。"""
    cur_lang = resolve_lang(lang)
    total = len(steps or [])
    fails = 0
    for s in steps or []:
        kind, _, _ = classify_step(s.get("d", ""), cur_lang)
        _, rstyle = translate_step_output(s, action_kind=kind, lang=cur_lang)
        if rstyle == "failed":
            fails += 1
    return total, fails


def step_summary_text(steps, lang=None):
    cur_lang = resolve_lang(lang)
    total, fails = count_steps_and_fails(steps, cur_lang)
    if fails > 0:
        return t("step.summary.with_fail", cur_lang, n=total, f=fails)
    return t("step.summary.total", cur_lang, n=total)


def step_dur_style(sec):
    sec = max(0, int(sec))
    if sec >= 60:
        return "warn"
    if sec >= 10:
        return "normal"
    return "dim"


def parse_step_row(step_dict, now=None, lang=None):
    """解析单条步骤为「一步一行」组件需要的结构。"""
    cur_lang = resolve_lang(lang)
    cur_now = time.time() if now is None else now
    is_live = ("e" not in step_dict) and ("s" not in step_dict)
    t_val = int(step_dict.get("t") or 0)
    e_val = int(step_dict.get("e") or 0)
    try:
        s_val = int(round(float(step_dict["s"]))) if "s" in step_dict else 0
    except (TypeError, ValueError):
        s_val = 0
    # 写文件等步骤 agy 写完才报，开始和结束落在同一秒：结束时刻减 s 若比记录的开始时刻早则采用它
    if e_val > 0 and s_val > 0 and (t_val <= 0 or e_val - s_val < t_val):
        ts_val = max(0, e_val - s_val)
    else:
        ts_val = t_val or e_val
    ts_txt = time.strftime("%H:%M:%S", time.localtime(ts_val)) if ts_val else "??:??:??"
    kind, target, target_style = classify_step(step_dict.get("d", ""), cur_lang)
    action = t(f"step.act.{kind}", cur_lang)
    act_style = "violet" if kind == "run" else ("cyan" if kind == "edit" else "dim")
    res_txt, res_style = translate_step_output(step_dict, action_kind=kind, lang=cur_lang)
    dur_sec = None
    if is_live:
        t0 = step_dict.get("t")
        if t0:
            try:
                dur_sec = max(0, int(cur_now - float(t0)))
            except (TypeError, ValueError):
                dur_sec = None
    elif "s" in step_dict:
        try:
            dur_sec = max(0, int(round(float(step_dict["s"]))))
        except (TypeError, ValueError):
            dur_sec = None
    elif step_dict.get("t") and step_dict.get("e"):
        try:
            dur_sec = max(0, int(float(step_dict["e"]) - float(step_dict["t"])))
        except (TypeError, ValueError):
            dur_sec = None
    dur_txt = dur_hms(dur_sec, cur_lang) if dur_sec is not None else ""
    d_style = "accent" if is_live else (step_dur_style(dur_sec) if dur_sec is not None else "dim")
    return {
        "ts": ts_txt,
        "ts_style": "dim",
        "kind": kind,
        "action": action,
        "action_style": act_style,
        "target": target,
        "target_style": "normal",
        "accent_target_style": target_style,
        "result": res_txt,
        "result_style": res_style,
        "dur_sec": dur_sec,
        "dur_text": dur_txt,
        "dur_style": d_style,
        "is_live": is_live,
        "is_thinking": False,
    }


def thinking_step_row(since_ts, now=None, lang=None):
    """两步之间的「想下一步」行。"""
    cur_lang = resolve_lang(lang)
    cur_now = time.time() if now is None else now
    try:
        t0 = int(float(since_ts))
    except (TypeError, ValueError):
        t0 = 0
    dur_sec = max(0, int(cur_now - t0)) if t0 > 0 else None
    return {
        "ts": "●",
        "ts_style": "accent",
        "kind": "think",
        "action": "",
        "action_style": "accent",
        "target": t("step.thinking", cur_lang),
        "target_style": "accent",
        "accent_target_style": "accent",
        "result": "",
        "result_style": "dim",
        "dur_sec": dur_sec,
        "dur_text": dur_hms(dur_sec, cur_lang) if dur_sec is not None else "",
        "dur_style": "accent",
        "is_live": True,
        "is_thinking": True,
    }


def doing_display_spans(raw_d, lang=None):
    """给任务页「正在干什么」返回 (prefix_spans, plain_body) 以支持命令紫/文件名青高亮。"""
    cur_lang = resolve_lang(lang)
    raw = " ".join(str(raw_d or "").split())
    if not raw:
        txt = t("doing.work", cur_lang)
        return [(txt, "dim")], txt
    if raw.startswith("[子代理]"):
        raw = raw[len("[子代理]"):].strip()
    kind, target, t_style = classify_step(raw, cur_lang)
    if kind == "run":
        if cur_lang == "zh":
            return [("正在跑 ", "normal"), (target, "violet")], f"正在跑 {target}"
        return [("running ", "normal"), (target, "violet")], f"running {target}"
    if kind == "edit":
        if cur_lang == "zh":
            return [("正在改 ", "normal"), (target, "cyan")], f"正在改 {target}"
        return [("editing ", "normal"), (target, "cyan")], f"editing {target}"
    if kind == "read":
        if cur_lang == "zh":
            return [("正在读 ", "normal"), (target, "normal")], f"正在读 {target}"
        return [("reading ", "normal"), (target, "normal")], f"reading {target}"
    if kind == "search":
        if cur_lang == "zh":
            return [("正在查 ", "normal"), (target, "normal")], f"正在查 {target}"
        return [("searching ", "normal"), (target, "normal")], f"searching {target}"
    txt = humanize_step(raw, cur_lang, active=True)
    return [(txt, "dim")], txt


def humanize_step(desc, lang=None, active=True):
    """把步骤记录里的英文工具名翻译成短小的动作描述（active=False 时不写「正在」）。"""
    cur_lang = resolve_lang(lang)
    sfx = "" if active else "_done"
    raw = " ".join(str(desc or "").split())
    if not raw:
        return t("doing.work" + sfx, cur_lang)
    if raw.startswith("[子代理]"):
        raw = raw[len("[子代理]"):].strip()
    if raw.startswith("$ "):
        cmd = raw[2:]
        if _TEST_CMD_RE.search(cmd):
            return t("doing.tests" + sfx, cur_lang)
        if _BUILD_CMD_RE.search(cmd):
            return t("doing.build" + sfx, cur_lang)
        short_cmd = _extract_cmd_summary(cmd, lang=cur_lang)
        if short_cmd:
            return t("doing.cmd_named" + sfx, cur_lang, cmd=short_cmd)
        return t("doing.cmd" + sfx, cur_lang)
    parts = raw.split(" ", 1)
    tool = parts[0].strip()
    rest = parts[1].strip() if len(parts) > 1 else ""
    tool_low = tool.lower()
    if tool_low.startswith("mcp_") and "_" in tool_low:
        tool_low = tool_low.split("_")[-1]
    if tool_low == "run_command":
        if _TEST_CMD_RE.search(rest):
            return t("doing.tests" + sfx, cur_lang)
        if _BUILD_CMD_RE.search(rest):
            return t("doing.build" + sfx, cur_lang)
        short_cmd = _extract_cmd_summary(rest, lang=cur_lang)
        if short_cmd:
            return t("doing.cmd_named" + sfx, cur_lang, cmd=short_cmd)
        return t("doing.cmd" + sfx, cur_lang)
    if tool_low in _TOOL_READ_FILE or tool_low in ("read",):
        name = _short_target(rest)
        return t("doing.read_file" + sfx, cur_lang, name=name) if name else t("doing.read_code" + sfx, cur_lang)
    if tool_low in _TOOL_OUTLINE or tool_low in ("outline", "slices"):
        return t("doing.read_code" + sfx, cur_lang)
    if tool_low in _TOOL_EDIT_FILE or tool_low in ("edit", "write", "edits"):
        name = _short_target(rest)
        return t("doing.edit_file" + sfx, cur_lang, name=name) if name else t("doing.edit_code" + sfx, cur_lang)
    if tool_low in _TOOL_SEARCH or "search" in tool_low:
        return t("doing.search" + sfx, cur_lang)
    # 中文说明（历史记录可能已有）原样保留
    if any("\u4e00" <= ch <= "\u9fff" for ch in raw):
        return truncate_width(raw, 36)
    return t("doing.work" + sfx, cur_lang)


def humanize_step_detail(step_dict, lang=None):
    """格式化单条步骤（用于详情页和 log）：已完成的步骤不写「正在」，写实际动作。"""
    cur_lang = resolve_lang(lang)
    ts_val = int(step_dict.get("t") or step_dict.get("e") or 0)
    ts = time.strftime("%H:%M:%S", time.localtime(ts_val)) if ts_val else "??:??:??"
    raw_d = step_dict.get("d", "?")
    is_active = ("e" not in step_dict) and ("s" not in step_dict)
    desc = humanize_step(raw_d, cur_lang, active=is_active)
    failed = t("doing.step_failed", cur_lang) if step_dict.get("x") else ""
    if cur_lang == "zh":
        if "s" in step_dict:
            sec = t("doing.step_sec", cur_lang, s=step_dict["s"])
            extra = f"（{failed}，{sec}）" if failed else f"（{sec}）"
        elif failed:
            extra = f"（{failed}）"
        elif is_active:
            extra = f"（{t('doing.step_running', cur_lang)}）"
        else:
            extra = ""
        out = f" → {step_dict['o']}" if step_dict.get("o") else ""
    else:
        if "s" in step_dict:
            sec = t("doing.step_sec", cur_lang, s=step_dict["s"])
            extra = f" ({failed}, {sec})" if failed else f" ({sec})"
        elif failed:
            extra = f" ({failed})"
        elif is_active:
            extra = f" ({t('doing.step_running', cur_lang)})"
        else:
            extra = ""
        out = f" -> {step_dict['o']}" if step_dict.get("o") else ""
    return f"  {ts} {desc}{extra}{out}"


def translate_setting_error(res, lang=None):
    """把 settings.validate / set_value / unset_value 的报错按语言翻译。"""
    cur_lang = resolve_lang(lang)
    ek = res.get("error_key")
    if cur_lang != "zh" or not ek:
        return res.get("error") or ""
    args = res.get("error_args") or {}
    return t(ek, cur_lang, **args)


def translate_setting_warning(res, lang=None):
    cur_lang = resolve_lang(lang)
    wk = res.get("warning_key")
    if cur_lang != "zh" or not wk:
        return res.get("warning") or ""
    args = dict(res.get("warning_args") or {})
    if "label_key" in args:
        args["label"] = t(args.pop("label_key"), cur_lang)
    return t(wk, cur_lang, **args)


def shorten_home(path):
    """显示路径时把家目录替换成 ~。"""
    p = str(path or "")
    home = (os.environ.get("HOME") or os.path.expanduser("~")).rstrip("/")
    if home and (p == home or p.startswith(home + "/")):
        return "~" + p[len(home):]
    return p


def format_projects(projs, max_items=2, lang=None):
    """项目列表最多写 max_items 个，多的写「等 N 个」/「+N more」。"""
    items = [p for p in (projs or []) if p]
    if not items:
        return "—"
    if len(items) <= max_items:
        return ", ".join(items)
    shown = ", ".join(items[:max_items])
    return t("common.more_projects", lang, shown=shown, total=len(items))
