# 命令、分组、中途沟通与省 token 参考

## 指令与脚本大全（中英文都认）

下文 `<skill>` 指本 skill 目录，`<状态目录>` 用 `<skill>/scripts/agy-run.sh path` 查（仓库的 `notes/` 被 git 忽略时是 `notes/agy/`，否则是自带忽略规则的 `.agy/`）。

| 用法 | 命令 | 说明 |
|---|---|---|
| 出方案并拆批 | `<skill>/scripts/plan.sh <名> [--resume]` | 按 `planner` 设置（默认 `agy`）只读出方案，保存 `<名>.plan.md` 和 `<名>-1.md`、`<名>-2.md`，打印不超过 15 行摘要；`codex-plan.sh` 为转发兼容 |
| 派活（支持连续派批） | `<skill>/scripts/agy-run.sh <批次> [批次2 …] [--resume <上一批\|会话ID>] [--no-review] [--more-fix]` / `<批次> --answer` / `--accept` | 连续多批通过后自动续接同一会话，停下或全完只叫醒一次（≤ 30 行）；有总清单的做完后自动收尾、做总验收，老板自己打完勾的用 `--accept`；`--no-review` 对每批生效，`--answer` 仅单批；干完自动跑 `check.py` 和 `review.sh`；断网报错或无动静超 6 分钟自动等网通续接（最多 3 次）；审核不过先返工 `fix-rounds` 轮（默认 1），还没好的少而不严重就写进下一批说明开头先补，其余自动排一批 `<批次>-rest` 清理，都接着跑，清理过还不行才记进 `leftover.md` 收口；说明缺用例或真实环境验收的不派；干活的切出来的 `<批次>-cut2`、`-cut3`… 自动排在这一批后面；用户专门要求接着改同一批时加 `--more-fix` 重新数 |
| 单独审核 | `<skill>/scripts/review.sh <批次> [--prev-review-rev <rev>] [--prev-review <file>]` | 按 `check.py` 自动分快审/细审，查到的事实交给审核一起判断；复审只看上轮必须改与增量 diff；结论写 `<批次>.review.md` |
| 静态检查 | `python3 -I <skill>/scripts/check.py --repo <root> [--base <rev>] [--parent-code <编号>] [--runs <dir>] [--out <diff>] [--json]` | 不花 token 判审核档位，列出未提交、AI 署名、本批残留的分身分支、作者、CI/门禁、删断言、新跳过，生成 `-W`（过大退回 `-U15`）diff |
| 状态与列表 | `<skill>/scripts/status.sh [编号 \| 组编号 \| list]` | 查本组、某次运行、某组或所有组 |
| 等整条链 | `<skill>/scripts/agy-wait.sh <编号>` | 顺着 `next` 一直等到整条审核/返工链结束 |
| 插话 | `<skill>/scripts/tell.sh <编号> '<内容>'` | 哪个会话都能给任何正在跑的 agy 留话 |
| 停掉 | `<skill>/scripts/agy-stop.sh <编号>` | 停掉运行（连同分身），打印续接命令 |
| 优先级 | `agyctl prio <编号> high\|normal` | 切换任务优先级，分身跟着负责人，返工、清理、切出来的批跟着原来那批（单独设过的除外） |
| 打开老板 | `agyctl boss` | 按 `boss` 设置在当前目录打开 `claude`/`codex`/`agy`；设 `auto` 时说明跟随当前会话 |
| 查代码/日志 | `<skill>/scripts/ask.sh '<问题>' [...]` / `-f <文件>` / `--resume <编号> '<追问>'` | 只读查询，不占目录锁，同时最多 3 个；强度默认 `high`（`ask-effort`），打印不超过 15 行短结论并存全文到 `<状态目录>/ask/<编号>.md` |
| 配置与界面 | `agyctl config` / `agyctl set [<项> <值>]` / `agyctl unset <项>` / `agyctl` | 查看或修改 31 项设置；不带参数打开全屏 TUI |
| 统计 | `agyctl stats` | 近 7 天的 token、任务数、时长、费用；全屏界面按 `2` 看图表 |
| 项目主页 | `agyctl star` / `agyctl issue` / `agyctl pr` / `agyctl version` | 点星 / 报问题 / 提 PR / 看版本 |
| 手册 | 读 `<skill>/references/manual.md` | `/agy help` 或用户问用法时原样发送 |

## 编号和组

每次运行都登记编号：干活的 agy 是 `a` 开头，编排和审核是 `c` 开头（审核记录 `kind=review`、`parent=<被审编号>`），只读查询是 `q` 开头（`kind=ask`，不占目录锁，全机同时最多 3 个，多的排队），全机递增。组就是主会话，按宿主识别：
- Claude Code：`CLAUDE_CODE_SESSION_ID`（侧边聊天、带着对话开出的子会话都算进主会话那组，并标明是谁派的；全新子会话自成一组；显示应用会话编号前 8 位）
- Codex：`CODEX_THREAD_ID`（显示 `codex <前8位>`）
- Antigravity：`ANTIGRAVITY_CONVERSATION_ID`（显示 `antigravity <前8位>`）
- 都没有则记为 `terminal`；分身算在负责人那一组。

哪个会话都能查、能插话、调优先级；回答提问、续接下一批、最终验收拍板，只由派它的会话做。

## 确认请求（exit 75）

连续 `idle` 分钟（默认 30）没动静、又不在等别的任务，脚本才打印现场并以 75 退出；任务还在跑，没停。跑着的命令 CPU 不涨、进程也没增减，同样算没动静。
- 像在干活（长测试/长构建、CPU 在动、网络在收）或说不准：跑 `agy-wait.sh <编号>` 接着等（见 `references/hosts.md`）。
- 确认卡死：跑 `agy-stop.sh <编号>` 停掉，再按提示续接（先写新批次说明一两句交代卡在哪）。
- 拿不准就先接着等；第二次仍无变化就停掉续接；续接后再卡住，先用 `ask.sh` 查清卡在哪，再换个做法派。

## 中途沟通

- **任务提问：** 干活的提了问，脚本先让它按自己的建议定。必须用户点头的（删用户数据、改门禁或 CI 上限、放宽白名单、说明写明要用户定的）不做，写到 `<批次>.ask.md`，不受影响的批接着跑，跑完在结论里列出来；要等答案才能做的批会先拿下来。用户的回答写到 `<批次>.answer.md`，跑 `agy-run.sh <批次> --answer`。
- **插话：** 跑 `tell.sh <编号> '<内容>'`（不直接写文件），它做完手上这一项、提交后会看；没看过就去跑重活的，`agy-heavy` 先把插话给它看、不跑命令。照做了什么写进汇报。发出去只是写进了插话文件，它正在跑的命令不会停；读没读到、等了多久看 `status <编号>`。派这批活的会话说的算说明的补充，审核也照着判，不用再改说明；要挪到别的分支去做的，写清挪去哪。别的会话说的不改变范围。

## 设置项（友好名 / 环境变量 / 默认）

- **角色（工具 / 模型 / 推理强度）：**
  - `boss` / `AGY_BOSS` / `auto`（`auto|claude|codex|agy`）；`boss-model`、`boss-effort` / `auto`
  - `planner` / `AGY_PLANNER` / `agy`（`boss|agy|codex|claude`）；`planner-model`、`planner-effort` / `auto`
  - `reviewer` / `AGY_REVIEWER` / `agy`（`boss|agy|codex|claude`）；`reviewer-model`、`reviewer-effort` / `auto`；`review-fast-model` / `AGY_REVIEW_FAST_MODEL` / `auto`（agy 下同干活系列 `high`，其他工具沿用审核的模型和强度）
  - `worker` / `AGY_WORKER` / `agy`（`agy`）；`worker-model`、`worker-effort` / `auto`
  - `worker-mode` / `AGY_WORKER_MODE` / `smart`（`smart|helium|neon|single`）；`hard-model`、`normal-model`、`easy-model`（`AGY_HARD_MODEL` 等）/ `auto`，值写成 `neon xhigh` 或 `gemini-4-neon-xhigh` 都行。`smart` 按说明里的「难度」选，没写按普通；默认难和普通都是 `gemini-4-neon-high`，简单是 `gemini-helium-high`；返工时简单升普通，换做法和 `-rest` 清理用难的那档；切出来的批跟原批，分身没写难度就跟负责人。`helium`、`neon` 全用这一个，强度跟 `worker-effort`（`auto` 时 helium 是 `xhigh`，neon 是 `high`）。`single` 全用 `worker-model`；没选过模式、但设过 `worker-model` 的也算 `single`。说明开头写「干活模型：neon xhigh」的，哪种模式都照它
  - 额度紧时自动省：`smart` 下，5 小时额度剩不到 20%，或者本周额度剩不到一半而且剩的比例比剩的时间还少，新开工的非界面批（说明没有「截图」一节）改用 `gemini-helium-xhigh`，登记写 `saved=原因`，结论里也写。界面批、返工、点名的批不换。每次派批前查 `agy usage`，十分钟内用上次的结果；不想要就设环境变量 `AGY_QUOTA_CHECK=off`
  - 模型 `auto`：agy 的 planner/reviewer 用 `gemini-4-carbon-high`，worker 看 `worker-mode`；claude/codex 不传模型参数。强度 `auto`：agy 跟模型后缀，claude 用 `xhigh`，codex 不传。换工具时，该角色的模型和强度自动回 `auto`。
- **并发：** `mode`（整机 `gentle|balanced|extreme`，默认 `balanced`）、`heavy`（整机 `auto` 或 `1–32`）、`workers`（`auto` 或 `1–32`）、`solo-wait`（整机 `auto` 默认 60s 或 `0–600`）、`mem-floor`（整机 `auto` 或 `10–90`）、`cpu-floor`（整机 `auto` 或 `0–90`）。
- **流程：** `self-check`（`AGY_SELF_CHECK`，`on|off`，默认 `on`，首批干完先自查一遍再送审；关掉以后，汇报缺证据时仍会先补上）、`fix-rounds`（照审核意见自动返工几轮，还没好的带进下一批开头先补，`0–3`，默认 `1`，`0` 不自动返工）、返工上限 `AGY_FIX_TOTAL`（每批，默认和 `fix-rounds` 一样，`fix-rounds` 是 `0` 时为 `4`；设得更大时，返工没好会先重新出方案、开新会话换个做法再改一轮；不在设置界面，只认环境变量和 `config.zsh`）、`boss-context`（默认 `150000`，超过只提醒，`0` 关闭）、`worker-context`（`AGY_WORKER_CONTEXT`，默认 `200000`，`0` 不限，最大 `500000`）、`worker-budget`（`AGY_WORKER_BUDGET`，默认 `3000000`，`0` 不限）、`idle`（默认 `30` 分钟）、`ask-effort`（`auto` = `high`，或探针支持的推理强度）。
- **界面：** `lang`（整机 `auto|en|zh`）。
- **兼容：** `agy-model`、`agy-effort` 等于 worker；`claude-model`、`codex-model` 及对应强度在 `planner` 正好是那个工具时等于 planner。老设置文件、老环境变量、`config.zsh` 继续有效。

## 省 token 要点

- 老板会话最贵：要了解代码、日志、故障时先用 `ask.sh` 交给干活模型去查，每批目标不超过 6 次调用（写说明、跑命令、看结论）。不写代码、不逐个读 diff、不跑测试、不开子代理。
- 实测：新开 agy 会话光系统提示约 2.9 万全价输入 token；参数不变、隔一两分钟续接主要走缓存（新增约 2 千）；模型或强度一变，内容还接得上，但缓存作废，要重付整个上下文（实测 6 万，新开只要 3 万），所以换了档脚本就新开会话。额度：同样的输入 token，neon 扣的约是 helium 的 2.4 倍（两次实测的粗估）。
- 干活会话的钱主要花在「带着多大的上下文、来回多少次」。按 123 个会话、1.5 万次调用统计：缓存读占一半以上；间隔 1 分钟内命中 98%，1–3 分钟 81%，3–5 分钟 55%，10 分钟以上不到三分之一。丢一次缓存要把整个上下文重付一遍，这类调用只占 3%，却占了六成的全价输入。所以上下文封顶定在 20 万：用这些记录模拟，比 40 万少花 19–26%；再低到 12 万以下，压缩和重读反而吃掉省下的。
- 用 `claude` 审核或出方案时，会话只带读文件的工具（出方案再加查资料），不加载 CLAUDE.md、技能、插件、MCP 和钩子，开头从 4 万多 token 降到约 3500；缓存用 5 分钟档。摘要和账本里的 token 都不含缓存读，缓存读、请求次数和折合费用另写在括号里（费用按官方 API 价格算，用订阅时只看相对高低）。用 Opus 5.6、`xhigh` 真实复跑三批：3340 行源码的首审 4 次请求约 $1.1，1024 行的复审 8 次约 $1.8，小的复审 4 次约 $0.4。同一道难题出方案，以前整份读了约 60 个源文件，请求 23 次、约 $7.8；现在先搜索、只读需要的行段，请求 9 次、约 $2.0，主要结论一致。
- 老板会话按两天的真实记录统计：每批要 10–40 次请求，每次约 $0.18，一批就是 $2–8，比审核贵。花得最多的是自己读代码、重看干活汇报和截图，所以审核看过的（结论里「审核核对过」那行）不要再看一遍。
- 超过 `boss-context`（默认 15 万）时，结论末尾会提醒老板后面只看短结论，查代码、看日志交给 `ask.sh`。不用换会话：按 2026-12-22 的 15 个老板会话模拟，换会话最多省 7%，换得勤反而多花一到四成。
