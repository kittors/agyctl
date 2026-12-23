# 宿主差异（Claude Code / Codex / Antigravity）

老板会话运行在不同宿主里时，按下面做法处理等待、防睡眠和权限。

## 等结果

- **Claude Code**：用后台运行（`run_in_background`），然后结束本轮、不轮询，等完成通知（完成通知只回到派它的会话）。只有用户说要出门很久时，才用 `CronCreate` 每 2 小时跑一次 `status.sh` 并续期防睡眠，全部做完后删掉巡检。
- **Antigravity**：`run_command` 的 `WaitMsBeforeAsync` 最多 10 秒，超时自动进后台，结束会自动唤醒；长等待或排队等重活时先做别的事，没别的可做就结束本轮等完成通知，中途不看进度（等待上限设 30 分钟只用来防卡死）。没有老板完成通知时：前台运行 `agy-run.sh`（支持 `a b c` 连续派批，全完或中途停下只结束一次）或 `plan.sh`；工具超时打断也没关系，脚本在脱离进程里跑，之后用 `agy-wait.sh <编号>` 接着等，或用 `agyctl status <编号>` 查。
- **Codex**：没有完成通知。前台运行 `agy-run.sh`（多批同样只在全完或停下时退出）或 `plan.sh`；工具超时把等待打断也没关系，脚本是在脱离出去的进程里跑的（包括自动审核和返工整条链）；之后用 `agy-wait.sh <编号>` 接着等（会顺着 `next` 追到链尾），或用 `agyctl status <编号>` 查，直到结束。

## 防睡眠

脚本已自动处理：`agy-run.sh`、`plan.sh`、`review.sh`、`ask.sh` 及分身的运行进程启动时，有 `caffeinate` 就后台运行 `caffeinate -i -w <运行进程pid>`，进程结束自动退出；没有则跳过不报错。合上笔记本盖子照样会睡眠，`caffeinate` 拦不住；睡着的时间不算没动静，醒来重新计时。Claude 桌面版的 `request_keep_awake`（`until: session_idle`）变成可选。

## 权限

- **Codex 当老板时**：这些脚本要写 `~/.local/state/agy` 还要联网，在沙箱里会失败，要用完全访问，或批准提权运行。
- **Antigravity 当老板时**：命令默认在沙箱里跑，执行不了技能脚本（报 `operation not permitted`），会改为请求在沙箱外运行，批准即可；无界面模式（`agy -p`）弹不出批准，会直接拒，要在 `settings.json` 的 `permissions.allow` 里给用到的脚本逐条加 `command(<脚本绝对路径>)`（按前缀匹配，不支持通配）。

## 不加 `--sandbox`

在一个 Go 项目上实测（agy 1.6.1），结果是代价大、防不住：

- **构建测试会坏。** Go 编译全部失败，因为外接的 Go 构建缓存程序读不到 `~/.config` 下的配置。本机回环和 GPU 也被禁，63 个用本地网络的测试文件跑不了。
- **要防的事拦不住。** 整个家目录照样能写，终端命令和它自带的写文件工具都能写。外网照样能连；push 没单独测过，不能指望它拦。

防越界靠：长期规则、agy 运行期间的 push 拦截、审核时 `check.py` 与只读 `review.sh` 查 git 记录。

## 用户长时间不在时

只有用户说要出门很久，才加兜底巡检（在支持的宿主里每 2 小时跑一次 `status.sh`，并续期防睡眠；全部做完后删掉巡检）。平时不加。
