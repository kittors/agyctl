<p align="center">
  <img src="https://img.shields.io/badge/macOS-zsh-111827?style=for-the-badge&logo=apple&logoColor=white" alt="macOS 和 zsh" />
  <img src="https://img.shields.io/badge/Python-3.9+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.9 或更新" />
  <a href="https://github.com/kittors/agyctl/actions/workflows/tests.yml"><img src="https://img.shields.io/github/actions/workflow/status/kittors/agyctl/tests.yml?branch=main&style=for-the-badge&label=Tests" alt="测试状态" /></a>
  <img src="https://img.shields.io/badge/License-MIT-22c55e?style=for-the-badge" alt="MIT 许可证" />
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
  <img src="docs/images/tasks-zh.png" width="100%" alt="agyctl 任务列表：几个项目里正在跑的任务、最近一小时的走势，以及选中任务的最近动作" />
</p>

## 这是什么

agyctl 由两部分组成：

- **`/agy` 技能**，给 Claude Code、Codex 和 Antigravity 用。正在和你对话的会话会变成「老板」：先和你定好目标和验收标准，再把活派出去。
- **`agyctl` 终端界面**，列出这台电脑上所有派出去的任务，不分会话和项目。可以看日志、给在跑的任务留话、调优先级，或者停掉它。

真正干活的是 Antigravity 的 `agy` 命令行，在独立进程里跑。任务结束后，老板只看不超过 20 行的结论，不逐行读 diff。贵的模型用来拿主意，写代码交给便宜的模型。

## 特点

- **四个角色。** 老板、编排、审核、干活，各自可以选工具、模型和推理强度。
- **审核会讲清楚怎么改。** 每个必须改的问题都写明原因、改法、同一个原因还影响哪里、怎么算改好。只有建议时不返工。
- **返工有尽头。** 先照审核意见改，最多两轮；还没好，就重新查原因、换个做法再改一轮。仍没修好的记进遗留清单，接着做后面的任务。
- **大活拆开并行。** 一个任务可以拆给几个分身，每个分身用自己的 git worktree，做完再合并。
- **重活统一排队。** 所有任务的编译和测试共用一个全机队列，先看内存和 CPU 还有没有余量，再放行。
- **省着用额度。** 审核材料一次备齐，主要源码直接附上，不让审核自己去翻。干活会话到 20 万 token 自动压缩，一批用过 300 万就叫它收尾。每次运行用了多少 token 都记在账上。
- **不怕中断。** 关掉会话，任务照常跑完；Claude Code 重启或更新把任务带停了，它会自己接着做；断网恢复后自动接着做；遇到限流，新任务等额度恢复再开始。
- **随时提问。** `/agy 查` 把代码或日志的问题交给便宜的模型去查，只读，返回一段短答案。

## 界面

打开一个任务，能看到它正在做什么、待办清单、分身和日志。

<p align="center">
  <img src="docs/images/detail-zh.png" width="100%" alt="任务详情：正在跑的命令、待办清单、两个分身、可用操作和最近动作" />
</p>

审核结论会写明每个问题的原因和改法，返工照着改。

<p align="center">
  <img src="docs/images/review-zh.png" width="100%" alt="一份审核结论：返工，列出问题、原因、改法、同因和验证方法" />
</p>

设置页可以改每个角色用的工具、模型和推理强度，以及任务最多占用多少机器资源。蓝色的是改过默认值的项。

<p align="center">
  <img src="docs/images/settings-zh.png" width="100%" alt="设置页：角色、并发、流程和界面语言" />
</p>

截图来自真实运行的程序，里面的任务是演示数据，由 [`docs/demo.py`](docs/demo.py) 生成，你也可以[自己打开看看](#快速上手)。

## 工作原理

<p align="center">
  <img src="docs/images/flow-zh.svg" width="100%" alt="你把目标告诉老板，老板写好任务说明交给干活的，大活可以拆给几个分身。做完先过静态检查，再由审核把关：要返工就带着原因和改法交回去，结论简短地报给老板。遇到难题，或者返工两轮还没改好，就由编排重新出方案。" />
</p>

| 角色 | 默认 | 做什么 |
|---|---|---|
| 老板 | 你正在用的会话 | 定目标、写说明、看结论、推送和发版 |
| 编排 | `agy`<br/>`gemini-4-carbon-high` | 给难题出方案并写好任务说明，需要时才用 |
| 审核 | `agy`<br/>`gemini-4-carbon-high` | 拿改动、测试结果和截图对照验收标准 |
| 干活 | `agy`<br/>`gemini-helium-xhigh` | 写代码、跑测试、截图、提交 |

编排和审核也可以换成 `codex` 或 `claude`，或者由老板自己来；干活固定用 `agy`。

1. **写说明。** 老板写清目标、范围和验收标准。
2. **干活。** 写代码、测试，提交到本地，送审前再对着验收标准自查一遍，有问题当场改掉。运行期间 `git push` 会被拦住。
3. **检查。** 脚本列出事实，例如没提交的文件、被删掉的断言、新跳过的测试。
4. **审核。** 源码改动不超过 200 行，而且没动界面、CI、权限和数据的走快审，用 `agy` 审核时会换轻一些的模型；其余细审。
5. **出结论。** 通过、返工，或者有问题要问老板。需要返工就直接交回去改，同一个任务最多返工 4 轮。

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

克隆下来的目录要留着，链接都指向它。更新时在里面运行 `git pull`；卸载时删掉这些链接、字体和 `~/.local/state/agy`。

## 快速上手

在 git 仓库里，告诉会话你要做什么：

```text
/agy 给结账页加上 Apple Pay
```

然后随便开一个终端看进度：

```bash
agyctl
```

审核通过后，老板会推送功能分支；合并和发版要等你点头。

想先看看界面，可以在克隆下来的目录里打开演示数据。它不调用模型，也不碰你自己的任务记录：

```bash
python3 -I docs/demo.py zh
```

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

在终端里：

| 命令 | 作用 |
|---|---|
| `agyctl` | 打开界面 |
| `agyctl status [编号]` | 打印概览，或某一个任务 |
| `agyctl log <编号> -f` | 逐步跟着看一个任务 |
| `agyctl tell <编号> <内容>` | 给在跑的任务留话 |
| `agyctl stop <编号>` | 停掉任务和它的分身 |
| `agyctl prio <编号> high` | 让这个任务的重活排到队伍前面 |
| `agyctl set` | 打开设置页 |
| `agyctl help` | 列出全部命令和设置项 |

在界面里，`↑` `↓` 移动，`回车` 打开，`Esc` 返回，`Tab` 在任务和设置之间切换。按 `a` 显示近 7 天做完的任务，按 `?` 看帮助。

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
| `mode` | `balanced` | 任务最多占用多少机器资源：`gentle`、`balanced` 或 `extreme` |
| `workers` | `auto` | 一个任务同时最多几个分身 |
| `self-check` | `on` | 干活的送审前自查一遍；`off` 不查 |
| `fix-rounds` | `2` | 先返工几轮，再换做法；`0` 表示不自动返工 |
| `worker-budget` | `3000000` | 一批用过多少 token 就叫它收尾；`0` 表示不限 |
| `lang` | `auto` | 界面语言：`en`、`zh`，或跟随系统 |

只想给某个项目换角色或流程设置，就在 `.agy/config.zsh` 里写对应的变量，例如 `AGY_REVIEWER=codex`。`mode`、`lang` 这类整机设置不能按项目改。全部 27 项见[使用手册](references/manual.md)。

## 文件位置

| 位置 | 内容 |
|---|---|
| 仓库里的 `.agy/` | 任务说明、汇报、日志和审核结论。它自带忽略规则，不会进提交。如果 `notes/` 本来就被 git 忽略，则改用 `notes/agy/`。 |
| `~/.local/state/agy/` | 设置、会话记录和分身的工作目录。任务记录保留 7 天。 |

## 安全

- **任务运行时不再逐项请你授权。** 没人守着点确认，所以 `agy` 启动时带了 `--dangerously-skip-permissions`。它能执行你这个账号能执行的任何命令，只在你能接受这一点的地方用。
- **拦推送只防手滑。** `agy` 运行期间，`git push` 会被转给一个必定失败的程序。模型要是存心绕，是绕得过去的。
- **`agy` 的只读运行靠检查，没有沙箱。** 出方案、审核和提问时会要求它不动仓库，脚本事后比对，只要可能是它改的就报出来。用 `codex` 和 `claude` 时，走的是它们自己的只读模式。
- **没有用 `agy --sandbox`。** 实测它会让 Go 编译和本地网络测试失败，却拦不住往家目录里写。
- **有些事一定要你亲口同意：** 删数据、放宽 CI 或质量检查、扩大白名单。这是写在提示词里的规矩，没有用代码强制。

## 已知局限

- 队列只管通过它启动的任务，你手动跑的编译和测试不算在内。
- 会话之间不会互相协调。同一个目录里的任务会排队；不同目录里的，要你自己避开同一批文件。
- 「没动静」是根据日志、CPU 和网络判断的。连续 30 分钟没动静会请老板看一眼，不会自动停掉。

## 开发

测试用的是假的 `agy`、`codex` 和 `claude`，不需要账号：

```bash
sh tests/run.sh
```

发现问题请[提 issue](https://github.com/kittors/agyctl/issues)。

## 许可证

[MIT](LICENSE)

agyctl 是独立项目，与 Google、OpenAI、Anthropic 没有关联，也未获其认可。
