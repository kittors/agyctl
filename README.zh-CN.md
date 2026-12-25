<p align="center">
  <img src="https://img.shields.io/badge/macOS-zsh-111827?style=for-the-badge&logo=apple&logoColor=white" alt="macOS 和 zsh" />
  <img src="https://img.shields.io/badge/Python-3.9+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.9 或更新" />
  <a href="https://github.com/kittors/agyctl/actions/workflows/tests.yml"><img src="https://img.shields.io/github/actions/workflow/status/kittors/agyctl/tests.yml?branch=main&style=for-the-badge&label=Tests" alt="测试状态" /></a>
  <a href="https://github.com/kittors/agyctl/releases"><img src="https://img.shields.io/github/v/release/kittors/agyctl?style=for-the-badge&label=Release&color=8b5cf6" alt="最新版本" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22c55e?style=for-the-badge" alt="MIT 许可证" /></a>
</p>

<h1 align="center">agyctl</h1>

<p align="center">
  <strong>把写代码的活派给后台智能体，你只看一段简短的结论。</strong>
</p>

<p align="center">
  你只和 Claude Code、Codex 或 Antigravity 里的一个会话说话，由它写任务说明。<br/>
  写代码、测试、审核和返工都在后台完成，进度在终端里用 agyctl 看。
</p>

<p align="center">
  <a href="./README.md">English</a> | <strong>简体中文</strong>
</p>

<p align="center">
  <a href="#安装">安装</a> ·
  <a href="#快速上手">快速上手</a> ·
  <a href="#界面">界面</a> ·
  <a href="#工作原理">工作原理</a> ·
  <a href="#命令">命令</a> ·
  <a href="#设置">设置</a> ·
  <a href="#常见问题">常见问题</a> ·
  <a href="#参与进来">参与进来</a>
</p>

<p align="center">
  <img src="docs/images/tasks-zh.png" width="100%" alt="agyctl 任务列表：几个项目里正在跑的任务、最近一小时的走势，以及选中任务的最近动作" />
</p>

## 这是什么

agyctl 由两部分组成：

- **`/agy` 技能**，给 Claude Code、Codex 和 Antigravity 用。正在和你对话的会话会变成「老板」：先和你定好目标和验收标准，再把活派出去。
- **`agyctl` 终端界面**，列出这台电脑上所有派出去的任务，不分会话和项目。每一步都能点进去看，也能看它现在跑着哪些程序，给它留话，或者停掉它。

真正干活的是 Antigravity 的 `agy` 命令行，在独立进程里跑。任务结束后，老板只看不超过 20 行的结论，不逐行读 diff。贵的模型用来拿主意，写代码交给便宜的模型。

## 特点

**派活**

- **四个角色。** 老板、编排、审核、干活，各自可以选工具、模型和推理强度。
- **审核会讲清楚怎么改。** 每个必须改的问题都写明原因、改法、同一个原因还影响哪里、怎么算改好。只有建议时不返工。
- **没有证据不算做完。** 用例由老板或编排先写好，每条都要对上一个测试、数字或截图，用户用得到的功能还要真的跑起来走一遍。脚本会核对测试是不是真跑过、截图是不是真有，缺了先补，再送审。
- **返工有尽头。** 审核只退大问题，自动返工一轮；还没好的写进下一批开头先补，多的、严重的单独排一批清理，任务不停。小毛病攒成一份清单，你看得见的交付前改完。
- **交付前总验收。** 你的原话一字不改地存下来，每一句都要对上清单，漏一句都不开工。全部做完后，干活的像你一样把成品从头用一遍，审核拿证据逐句对照你说过的话，不合格就改好再验一次。还差什么、哪些要真机或真实账号才能试，照实告诉你。
- **同样的错不再犯。** 审核退回时写一句教训，记进这个项目的错题本，下一批开工前先看一遍。最多 16 条，不再犯的自动删掉。
- **太大的活自动切小。** 一批约 1200 行封顶，放不下的部分自动排到后面接着做。
- **不停下来等你。** 干活的有疑问，按自己的建议定，写进汇报。只有删数据、改门禁或 CI 上限、放宽白名单这类事才留给你点头，其余照跑，最后一起问。
- **看得到总进度。** 分几批做的事先列一份总清单，做完一条勾一条。连着三批没往前就换办法。
- **大活拆开并行。** 一个任务可以拆给几个分身，每个分身用自己的 git worktree，做完再合并。
- **随时提问。** `/agy 查` 把代码或日志的问题交给便宜的模型去查，只读，返回一段短答案。

**运行**

- **重活统一排队。** 所有任务的编译和测试共用一个全机队列，先看内存和 CPU 还有没有余量，再放行。
- **不怕中断。** 关掉会话，任务照常跑完；Claude Code 重启或更新把任务带停了，它会自己接着做；断网恢复后自动接着做；遇到限流，新任务等额度恢复再开始。
- **省着用额度。** 审核材料一次备齐，主要源码直接附上，不让审核自己去翻。干活会话到 20 万 token 自动压缩；压缩了 3 次还一处没改，就提醒它别再通读、先动手；一批用过 300 万就叫它收尾。

**查看**

- **每一步都有完整内容。** 点进一步，能看到整条命令和它的输出、改了哪几行、读了文件的哪一段，代码带语法颜色。
- **现在跑着什么。** 进程页列出任务启动的每个程序：占多少内存、跑了多久、监听哪个端口。
- **统计。** 每小时或每天的用量、一次过审的比例、时间花在哪，以及哪些模型、项目和命令用得最多。

## 环境要求

- macOS 和 zsh，目前只在这个环境测过
- git，以及 Python 3.9 或更新版本（只用标准库，不需要 `pip install`）
- [Antigravity 命令行](https://antigravity.google/docs/cli-overview)（`agy`），已经登录
- Claude Code、Codex 或 Antigravity，用来当老板
- 可选：`PATH` 里有 `codex` 或 `claude`，就能让它们出方案或审核。`claude` 要支持 `--safe-mode`（在 2.1.332 上验证过）

## 安装

```bash
git clone https://github.com/kittors/agyctl.git
cd agyctl
./install.sh
```

安装时先选界面语言，然后会：

- 把 `agyctl` 链接到 `~/.local/bin`
- 把技能链接到 `~/.claude/skills/agy`、`~/.codex/skills/agy` 和 `~/.gemini/skills/agy`，没装的工具会跳过
- 把走势图用的小字体放到 `~/Library/Fonts/agyctl-bars.ttf`
- 告诉你有没有找到 `agy`、`codex` 和 `claude`

要放链接的位置如果已经有别的东西，会原样保留。安装脚本不改你的终端配置，可以反复运行。

**更新。** 克隆下来的目录要留着，链接都指向它。在里面运行 `git pull` 就是更新。正在跑的任务不会停，它后面的环节（比如审核）会用新版本。

**卸载。** 删掉这些链接、字体和 `~/.local/state/agy`。

## 快速上手

1. 在 git 仓库里，告诉会话你要做什么：

   ```text
   /agy 给结账页加上 Apple Pay
   ```

   老板先看需要看的，真有该你定的事才来问你，然后写好任务说明。你会拿到一个编号，例如 `a142`。

2. 随便开一个终端看进度：

   ```bash
   agyctl
   ```

3. 会话可以接着聊，也可以关掉。审核通过后，老板会推送功能分支，用几行话告诉你改了什么。合并和发版要等你点头。

想先看看界面，可以在克隆下来的目录里打开演示数据。它不调用模型，也不碰你自己的任务记录：

```bash
python3 -I docs/demo.py zh
```

## 界面

输入 `agyctl` 会看到四个页面：**任务**、**统计**、**设置**、**关于**，用 `Tab` 或数字键切换。下面的图来自真实运行的程序，里面的任务是演示数据。

### 任务

就是最上面那张图：所有会话里正在跑的任务、最近一小时的忙闲、选中任务的最近动作。按 `a` 显示近 7 天做完的，按 `/` 筛选。

### 任务详情

按 `回车` 打开一个任务，能看到它正在做什么、待办清单、分身、审核，以及你可以对它做的操作。

<p align="center">
  <img src="docs/images/detail-zh.png" width="100%" alt="任务详情：正在跑的命令、待办清单、两个分身、可用操作和最近动作" />
</p>

### 每一步

运行日志里一行是一步。选中一步按 `回车` 看完整内容，再用 `←` `→` 看前后的步骤。

<p align="center">
  <img src="docs/images/step-zh.png" width="100%" alt="一次改动：文件、时间，以及带行号和语法颜色的红绿差异" />
</p>

| 哪种步骤 | 能看到什么 |
|---|---|
| 跑命令 | 整条命令、目录、退出码、用时和输出；还在跑的，会列出它的进程和端口 |
| 改文件 | 改了哪几行，带行号，像一份小 diff |
| 读文件 | 读的是文件的哪一段 |
| 搜索 | 在找什么、找到了哪些，命中的词会标出来 |

常见格式的 token、密码和私钥在保存之前就会遮掉。特别长的输出只留开头和结尾。

### 进程

在跑的任务里打开「进程」，能看到它启动了哪些程序。开着没关的开发服务，看端口就能认出来。

<p align="center">
  <img src="docs/images/procs-zh.png" width="100%" alt="一个任务的进程：监听 5173 端口的开发服务和正在跑的测试，带内存、时长和目录" />
</p>

### 统计

今天、昨天、近 7 天，用 `←` `→` 切换。数字来自这台电脑上的任务记录，不会往外发任何东西。

<p align="center">
  <img src="docs/images/stats-zh.png" width="100%" alt="统计页：用量、任务数、一次过审、干活时长和审核费用，用量走势图，模型和项目排行，最耗时的命令" />
</p>

| 数字 | 怎么算的 |
|---|---|
| 用量 | 所有干活、分身、审核和出方案的输入、输出和思考 token，不含缓存读取 |
| 一次过审 | 审核过的任务里，一次返工都没有的 |
| 干活时长 | 所有任务和分身的干活时间加起来，以及最多同时跑了几个 |
| 审核费用 | `claude` 审核和出方案时报的费用，按官方 API 价格算；用订阅时只看相对高低 |
| 时间花在哪 | 模型思考、跑命令、读写文件，以及排队 |

### 设置

每个角色用的工具、模型和推理强度，以及任务最多占用多少机器资源。蓝色的是改过默认值的项。

<p align="center">
  <img src="docs/images/settings-zh.png" width="100%" alt="设置页：角色、并发、流程和界面语言" />
</p>

### 关于

当前版本，以及几个入口：给项目点星、报告问题、提建议、提交代码。报告问题会在浏览器里打开表单，版本和系统信息已经填好，你在网页上点提交才会发出。

<p align="center">
  <img src="docs/images/about-zh.png" width="100%" alt="关于页：点星、报告问题、提建议、提交代码、看发布说明，下面是版本和系统信息" />
</p>

### 按键

| 按键 | 作用 |
|---|---|
| `↑` `↓` | 移动，或滚动正文 |
| `←` `→` | 翻页、换时间范围，或看上一步、下一步 |
| `回车` | 打开选中的，或修改设置 |
| `Esc` | 返回上一层 |
| `Tab`、`1`–`4` | 切换四个页面 |
| `l`、`t`、`s` | 对选中的任务：看日志、留话、停掉 |
| `a`、`/` | 显示做完的任务、筛选 |
| `End` | 在日志里：跟着看最新一步 |
| `r`、`?`、`q` | 刷新、帮助、退出 |

`j` `k` `g` `G`、`PgUp` `PgDn` 和鼠标也能用。

## 工作原理

<p align="center">
  <img src="docs/images/flow-zh.svg" width="100%" alt="你把目标告诉老板，老板写好任务说明交给干活的，大活可以拆给几个分身。做完先过静态检查，再由审核把关：要返工就带着原因和改法交回去，结论简短地报给老板。遇到难题，或者做到最后还有没修好的，就由编排出方案。" />
</p>

| 角色 | 默认 | 做什么 |
|---|---|---|
| 老板 | 你正在用的会话 | 定目标、写说明、看结论、推送和发版 |
| 编排 | `agy`<br/>`gemini-4-carbon-high` | 给难题出方案并写好任务说明，需要时才用 |
| 审核 | `agy`<br/>`gemini-4-carbon-high` | 拿改动、测试结果和截图对照验收标准 |
| 干活 | `agy`<br/>按难度选 `gemini-4-neon` 或 `gemini-helium` | 写代码、跑测试、截图、提交 |

编排和审核也可以换成 `codex` 或 `claude`，或者由老板自己来；干活固定用 `agy`。

1. **写说明。** 老板写清目标、范围和验收标准。
2. **干活。** 写代码、测试，提交到本地，送审前再对着验收标准自查一遍，有问题当场改掉。运行期间 `git push` 会被拦住。
3. **检查。** 脚本列出事实，例如没提交的文件、被删掉的断言、新跳过的测试。
4. **审核。** 源码改动不超过 200 行，而且没动界面、CI、权限和数据的走快审，用 `agy` 审核时会换轻一些的模型；其余细审。
5. **出结论。** 通过、返工，或者有问题要问老板。需要返工就直接交回去改，默认自动返工一轮。

### 审核结论长什么样

要返工的结论必须具体到能照着改：每个问题都写原因、改法、同因和怎么验证。

<p align="center">
  <img src="docs/images/review-zh.png" width="100%" alt="一份审核结论：返工，列出问题、原因、改法、同因和验证方法" />
</p>

### 占用多少机器资源

任务的编译和测试都通过 `agy-heavy` 跑，全机共用一个队列。有空位，内存和 CPU 也够，才会开始；没开始的，任务列表里会写明在等什么。同时跑几个由 `mode` 决定：

| 档位 | 同时跑几个重活 | 10 核、16 GB 的机器 | 每个任务的分身 |
|---|---|---|---|
| `gentle` 温和 | 每 4 核、8 GB 一个 | 2 | 2 |
| `balanced` 均衡 | 每 2 核、3 GB 一个 | 5 | 最多 4 |
| `extreme` 极限 | 每 1 核、1.5 GB 一个 | 10 | 最多 16 |

这是上限。内存紧的时候，就算有空位，新的重活也会先等着。

## 命令

在会话里：

| 命令 | 作用 |
|---|---|
| `/agy <要做的事>` | 开始一个任务 |
| `/agy 查 <问题>` | 只读查代码、日志或故障 |
| `/agy 状态 [编号]` | 看当前会话的任务，或某一个任务 |
| `/agy 列表` | 看所有会话和项目 |
| `/agy 插话 <编号> <内容>` | 给任务留话，它做完手上这一步就会看到 |
| `/agy 停 <编号>` | 停掉任务和它的分身，之后可以接着做 |
| `/agy 继续` | 中断后接着做 |
| `/agy 放权` | 一路做到合并和发版，不再问你，只对当前任务有效 |
| `/agy 帮助` | 显示使用手册 |

在终端里：

| 命令 | 作用 |
|---|---|
| `agyctl` | 打开界面 |
| `agyctl status [编号]` | 打印概览，或某一个任务 |
| `agyctl list` | 列出所有会话和它们的任务 |
| `agyctl log <编号> -f` | 逐步跟着看一个任务 |
| `agyctl stats` | 打开统计页；接到管道里就只打印数字 |
| `agyctl tell <编号> <内容>` | 给在跑的任务留话 |
| `agyctl stop <编号>` | 停掉任务和它的分身 |
| `agyctl wait <编号>` | 等到任务结束，包括审核和返工 |
| `agyctl prio <编号> high` | 让这个任务的重活排到队伍前面 |
| `agyctl set` | 打开设置页 |
| `agyctl star`、`issue`、`pr` | 打开项目页、问题表单、贡献说明 |
| `agyctl version` | 打印版本号 |
| `agyctl help` | 列出全部命令和设置项 |

## 设置

在设置页里改，或者用命令：

```bash
agyctl set reviewer codex
agyctl set mode gentle
agyctl unset reviewer
```

最常改的几项：

| 设置 | 默认 | 管什么 |
|---|---|---|
| `planner`、`reviewer` | `agy` | 这个角色用的工具：`boss`、`agy`、`codex` 或 `claude` |
| `planner-model`、`reviewer-model`、`worker-model` | `auto` | 这个角色用的模型 |
| `planner-effort`、`reviewer-effort`、`worker-effort` | `auto` | 这个角色的推理强度 |
| `worker-mode` | `smart` | 干活怎么选模型：`smart` 按每批的难度选，`helium`、`neon` 只用这一个，`single` 用 `worker-model` 指定的 |
| `hard-model`、`normal-model`、`easy-model` | `auto` | `smart` 时三档各用哪个：默认 neon high、neon high、helium high |
| `mode` | `balanced` | 任务最多占用多少机器资源：`gentle`、`balanced` 或 `extreme` |
| `self-check` | `on` | 干活的送审前自查一遍；`off` 不查 |
| `fix-rounds` | `1` | 自动返工几轮，还没好的带进下一批；`0` 表示不自动返工 |
| `worker-budget` | `3000000` | 一批用过多少 token 就叫它收尾；`0` 表示不限 |
| `lang` | `auto` | 界面语言：`en`、`zh`，或跟随系统 |

### 干活用哪个模型

老板写说明时给每批定一个难度，脚本按难度选模型和推理强度。难的和普通的用更强的 Neon，简单的（改文案、写文档、改名）用更省的 Helium。简单的被退回，返工时自动换成 Neon。Gemini 额度快不够时，新开工的、不动界面的批会自动改用 Helium xhigh，结论里会写明。实测同样的 token，Neon 扣的额度大约是 Helium 的 2.4 倍。

```bash
agyctl set worker-mode helium
agyctl set worker-mode neon
agyctl set easy-model gemini-4-neon-medium
```

只想给某一批换模型，在它的说明开头加一行 `干活模型：neon xhigh`。改完从下一批开始生效。`agyctl stats` 能看到每个模型的一次过审率。

<details>
<summary>其余设置</summary>

<br/>

| 设置 | 默认 | 管什么 |
|---|---|---|
| `boss` | `auto` | `agyctl boss` 打开哪个工具：`claude`、`codex` 或 `agy`；`auto` 跟随你的会话 |
| `boss-model`、`boss-effort` | `auto` | `agyctl boss` 用的模型和推理强度 |
| `review-fast-model` | `auto` | 快审用的模型 |
| `worker` | `agy` | 干活用的工具，目前只能是 `agy` |
| `heavy` | `auto` | 同时跑几个重活，`1` 到 `32`；`auto` 跟着 `mode` 走 |
| `workers` | `auto` | 一个任务同时最多几个分身，`1` 到 `32`；`auto` 跟着 `mode` 走 |
| `solo-wait` | `auto` | 想独占机器的重活最多等别人几秒 |
| `mem-floor` | `auto` | 剩多少内存才放行重活，百分数 |
| `cpu-floor` | `auto` | CPU 空闲多少才在保底数之外多放几个，百分数 |
| `boss-context` | `150000` | 老板会话超过多少 token 就提醒它少读；`0` 关闭 |
| `worker-context` | `200000` | 干活会话到多少 token 自动压缩；`0` 表示不限 |
| `idle` | `30` | 多少分钟没动静就请老板看一眼 |
| `ask-effort` | `auto` | `/agy 查` 的推理强度 |

</details>

只想给某个项目换角色或流程设置，就在 `.agy/config.zsh` 里写对应的变量，例如 `AGY_REVIEWER=codex`，变量名在 `agyctl help` 里。`mode`、`lang` 这类整机设置不能按项目改。更细的说明见[使用手册](references/manual.md)。

## 文件位置

| 位置 | 内容 |
|---|---|
| 仓库里的 `.agy/` | 任务说明、汇报、日志和审核结论。它自带忽略规则，不会进提交。如果 `notes/` 本来就被 git 忽略，则改用 `notes/agy/`。 |
| `~/.local/state/agy/` | 设置、会话记录和分身的工作目录 |
| `~/.local/state/agy/runs/` | 每次运行的记录，包括每一步和它的输出。步骤内容只有你这个账号能读，任务结束 7 天后删掉。 |

## 安全

- **任务运行时不再逐项请你授权。** 没人守着点确认，所以 `agy` 启动时带了 `--dangerously-skip-permissions`。它能执行你这个账号能执行的任何命令，只在你能接受这一点的地方用。
- **拦推送只防手滑。** `agy` 运行期间，`git push` 会被转给一个必定失败的程序。模型要是存心绕，是绕得过去的。
- **`agy` 的只读运行靠检查，没有沙箱。** 出方案、审核和提问时会要求它不动仓库，脚本事后比对，只要可能是它改的就报出来。用 `codex` 和 `claude` 时，走的是它们自己的只读模式。
- **没有用 `agy --sandbox`。** 实测它会让 Go 编译和本地网络测试失败，却拦不住往家目录里写。
- **遮口令只认常见格式。** 步骤的输出存在你自己的硬盘上，认得出来的口令会先遮掉；格式少见的仍可能留在里面。
- **有些事一定要你亲口同意：** 删数据、放宽 CI 或质量检查、扩大白名单。这是写在提示词里的规矩，没有用代码强制。

## 已知局限

- 队列只管通过它启动的任务，你手动跑的编译和测试不算在内。
- 会话之间不会互相协调。同一个目录里的任务会排队；不同目录里的，要你自己避开同一批文件。
- 「没动静」是根据日志、CPU 和网络判断的。连续 30 分钟没动静会请老板看一眼，不会自动停掉。
- 每一步的完整内容从 v0.2.0 开始记录，更早的步骤只有摘要。

## 常见问题

<details>
<summary>提示 <code>agyctl: command not found</code></summary>

<br/>

`~/.local/bin` 不在 `PATH` 里。安装时会打印要加进 `~/.zshrc` 的那一行，加完重新开一个终端。

</details>

<details>
<summary>任务一直写着「排队」，不开始</summary>

<br/>

同一个目录里有别的任务在跑，或者它的编译在等内存，任务列表里会写明是哪种。想让某个先跑，用 `agyctl prio <编号> high`。想让任务多占些机器，把 `mode` 改成 `extreme`；想给自己多留些，改成 `gentle`。

</details>

<details>
<summary>任务还在跑，我重启或更新了 Claude Code</summary>

<br/>

会话恢复后，它们会用原来的编号自己接着做。重新派活之前，先用 `agyctl` 看一眼。

</details>

<details>
<summary>Antigravity 老是要我重新登录</summary>

<br/>

`agy` 和 Antigravity 桌面端共用 macOS 钥匙串里的同一条登录。好几个 `agy` 同时刷新时会抢着写，偶尔会把它弄丢。从 v0.2.1 起，agyctl 启动的任务改用 `agy` 自己另存的那份登录文件，不再写钥匙串。你什么都不用设置。

agyctl 不会替你登录，也不读登录内容，只是打开 `agy` 自带的一个开关，剩下的都由 `agy` 自己做。那份文件失效了，或者桌面端换了账号，就和以前一样用钥匙串。你自己在终端里开的 `agy` 仍然用钥匙串。不想要的话，设 `AGY_OWN_LOGIN=0`。

</details>

<details>
<summary>同一个地方老是返工</summary>

<br/>

不会没完没了：默认只返工一轮，还没好的写进下一批开头再补一次，或者单独排一批清理，然后接着做后面的任务。还没解决的写在任务目录的 `leftover.md` 和最后的汇报里，不影响使用的小毛病在 `minor.md`。如果经常这样，多半是验收标准写得太含糊，任务的审核结论里能看到缺了什么。

</details>

<details>
<summary>怎么少用点 token？</summary>

<br/>

先打开统计页，看看用在哪了。然后别让老板自己读代码：查代码、看日志用 `/agy 查`，让它只看结论、不看 diff。几件小事放在同一个会话里做，比每件开一个新会话省。单批能用多少，由 `worker-budget` 和 `worker-context` 限制。

</details>

<details>
<summary>走势图显示成方框或问号</summary>

<br/>

终端还没认到走势图的字体，退出终端重新打开就好。通过 SSH 登录，或者没装这个字体时，会改用普通的方块字符。

</details>

<details>
<summary>能在 Linux 上用吗？</summary>

<br/>

还不行。脚本要用 zsh，还要用几个 macOS 自带的工具来看内存和进程。欢迎来提 PR。

</details>

其他问题，用 `agyctl issue` 打开问题表单，版本和系统信息会自动填好。

## 参与进来

觉得好用的话，[点个星](https://github.com/kittors/agyctl)能让更多人看到它，`agyctl star` 直接带你过去。

欢迎报告问题、提建议、提交代码，中英文都行。[CONTRIBUTING.md](CONTRIBUTING.md)（英文）写了怎么用演示数据看改动、怎么跑测试，以及代码都在哪。测试用的是假的 `agy`、`codex` 和 `claude`，不需要账号：

```bash
sh tests/run.sh
```

## 许可证

[MIT](LICENSE)

agyctl 是独立项目，与 Google、OpenAI、Anthropic 没有关联，也未获其认可。
