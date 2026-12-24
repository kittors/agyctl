<p align="center">
  <img src="https://img.shields.io/badge/macOS-zsh-111827?style=for-the-badge&logo=apple&logoColor=white" alt="macOS with zsh" />
  <img src="https://img.shields.io/badge/Python-3.9+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.9 or newer" />
  <a href="https://github.com/kittors/agyctl/actions/workflows/tests.yml"><img src="https://img.shields.io/github/actions/workflow/status/kittors/agyctl/tests.yml?branch=main&style=for-the-badge&label=Tests" alt="Test status" /></a>
  <img src="https://img.shields.io/badge/License-MIT-22c55e?style=for-the-badge" alt="MIT license" />
</p>

<h1 align="center">agyctl</h1>

<p align="center">
  <strong>Hand coding work to background agents and get back a short verdict instead of a diff.</strong>
</p>

<p align="center">
  You talk to one session in Claude Code, Codex or Antigravity, and it writes the brief.<br/>
  Coding, testing, review and rework run in the background. agyctl shows all of it in your terminal.
</p>

<p align="center">
  <strong>English</strong> | <a href="./README.zh-CN.md">简体中文</a>
</p>

<p align="center">
  <img src="docs/images/tasks-en.png" width="100%" alt="The agyctl task list: running tasks from several projects, activity charts for the last hour, and the latest steps of the selected task" />
</p>

## What it is

agyctl has two parts:

- **The `/agy` skill** for Claude Code, Codex and Antigravity. It turns the session you're talking to into the *boss*, which agrees on the goal and acceptance criteria with you and then delegates the work.
- **The `agyctl` dashboard**, which lists every delegated task on your machine across sessions and projects. You can read logs, leave a note for a running task, change its priority or stop it.

The work itself is done by Antigravity's `agy` command line in detached processes. When a task ends, the boss reads a result of at most 20 lines, not the diff. The expensive model spends its tokens on decisions, and a cheaper one writes the code.

> [!NOTE]
> The interface is available in English and Chinese. The prompts behind it, and the reports and verdicts the agents write, are in Chinese for now.

## Highlights

- **Four roles.** Boss, planner, reviewer and worker each have their own tool, model and reasoning effort.
- **Reviews that explain the fix.** Every blocking issue comes with its cause, how to fix it, where else the same cause applies, and how to tell it's fixed. Suggestions alone never trigger rework.
- **Rework that ends.** The worker gets two rounds to apply the review. If that isn't enough, the planner looks for the cause again and the work is redone a different way. Anything still broken goes on a leftover list, and the next task starts.
- **Parallel forks.** A worker can split a large task between several forks, each in its own git worktree, and merge the results.
- **One queue for heavy jobs.** Builds and tests from every task go through a machine-wide queue that checks memory and CPU headroom first.
- **Careful with tokens.** Reviews get everything up front, with the main source changes attached, so the reviewer doesn't go looking for them. Worker sessions compact at 200K tokens, and a batch that passes 3M is told to wrap up. Token use is logged for every run.
- **Detached runs.** Closing the session doesn't stop a task, and a task that goes down with a Claude Code restart or update picks up where it left off. Runs resume after a network drop, and new ones wait until a rate limit resets.
- **Read-only questions.** `/agy ask` sends a question about code or logs to a cheaper model and returns a short answer.

## Screenshots

Open a task to see what it's doing right now, its to-do list, its forks and its log.

<p align="center">
  <img src="docs/images/detail-en.png" width="100%" alt="Task details: current command, to-do list, two forks, available actions and recent steps" />
</p>

Settings cover the tool, model and effort of each role, and how much of the machine tasks may use. Values changed from the default are shown in blue.

<p align="center">
  <img src="docs/images/settings-en.png" width="100%" alt="The settings page with roles, concurrency, flow and interface language" />
</p>

The screenshots show the real program with demo data. [`docs/demo.py`](docs/demo.py) creates that data, and you can [run it yourself](#quick-start).

## How it works

<p align="center">
  <img src="docs/images/flow-en.svg" width="100%" alt="You give the boss a goal. The boss sends a brief to the worker, which can split the work between forks. A static check and the reviewer follow. The reviewer sends rework back to the worker and a short verdict to the boss. The planner steps in for hard problems, or when two rounds of rework were not enough." />
</p>

| Role | Default | What it does |
|---|---|---|
| Boss | The session you're in | Sets goals, writes briefs, reads verdicts, pushes and releases |
| Planner | `agy`<br/>`gemini-4-carbon-high` | Plans hard problems and writes the briefs, only when needed |
| Reviewer | `agy`<br/>`gemini-4-carbon-high` | Checks the diff, test results and screenshots against the criteria |
| Worker | `agy`<br/>`gemini-helium-xhigh` | Writes code, runs tests, takes screenshots and commits |

The planner and reviewer can also run on `codex` or `claude`, or be handled by the boss. The worker always runs on `agy`.

1. **Brief.** The boss writes down the goal, the scope and the acceptance criteria.
2. **Work.** The worker codes, tests and commits locally, then goes over its own work once against the criteria and fixes what it finds. `git push` is blocked while it runs.
3. **Check.** A script lists facts such as uncommitted files, deleted assertions and newly skipped tests.
4. **Review.** Changes of up to 200 source lines that don't touch the UI, CI, permissions or data get a quick review, with a lighter model when the reviewer is `agy`. Everything else gets a full one.
5. **Verdict.** The result is a pass, rework, or a question for the boss. Rework goes straight back to the worker, up to four rounds per task.

## Requirements

- macOS with zsh, the only setup it has been tested on
- git, and Python 3.9 or newer (standard library only, nothing to `pip install`)
- [Antigravity CLI](https://antigravity.google/docs/cli-overview) (`agy`), signed in
- Claude Code, Codex or Antigravity as the boss
- Optional: `codex` or `claude` on your `PATH`, if you want them to plan or review. `claude` needs to support `--safe-mode` (tested with 2.1.332)

## Install

```bash
git clone https://github.com/kittors/agyctl.git
cd agyctl
./install.sh
```

The installer asks for a language, and then it:

- links `agyctl` into `~/.local/bin`
- links the skill into `~/.claude/skills/agy`, `~/.codex/skills/agy` and `~/.gemini/skills/agy`, skipping tools you don't have
- copies the small font used by the activity charts to `~/Library/Fonts/agyctl-bars.ttf`
- tells you whether `agy`, `codex` and `claude` were found

If something else already exists where a link should go, it's left alone. Your shell config isn't changed, and you can run the installer again at any time.

Keep the cloned folder, because the links point to it. Run `git pull` there to update. To uninstall, delete the links, the font and `~/.local/state/agy`.

## Quick start

In a git repository, tell your session what you want:

```text
/agy Add Apple Pay to the checkout page
```

Then watch it from any terminal:

```bash
agyctl
```

When the work has passed review, the boss pushes the feature branch. Merging and releasing wait for your go-ahead.

To look around first, open the interface with demo data from the cloned folder. It calls no models and leaves your own state alone:

```bash
python3 -I docs/demo.py en
```

## Commands

In your session:

| Command | What it does |
|---|---|
| `/agy <task>` | Start a task |
| `/agy ask <question>` | Ask a read-only question about code, logs or a failure |
| `/agy status [id]` | Show this session's tasks, or one task |
| `/agy list` | Show every session and project |
| `/agy tell <id> <message>` | Leave a note, which the task reads after its current step |
| `/agy stop <id>` | Stop a task and its forks; it can be resumed later |
| `/agy continue` | Pick up after an interruption |
| `/agy auto` | Go all the way to merge and release without asking, for this task only |

In the terminal:

| Command | What it does |
|---|---|
| `agyctl` | Open the dashboard |
| `agyctl status [id]` | Print an overview, or one task |
| `agyctl log <id> -f` | Follow a task step by step |
| `agyctl tell <id> <message>` | Leave a note for a running task |
| `agyctl stop <id>` | Stop a task and its forks |
| `agyctl prio <id> high` | Move a task's heavy jobs to the front of the queue |
| `agyctl set` | Open the settings page |
| `agyctl help` | List all commands and setting names |

In the dashboard, use `↑` `↓` to move, `Enter` to open, `Esc` to go back and `Tab` to switch between tasks and settings. Press `a` to include tasks finished in the last 7 days, and `?` for help.

## Settings

Change settings on the settings page or from the command line:

```bash
agyctl set reviewer codex
agyctl set mode gentle
agyctl unset reviewer
```

These are the ones you're most likely to change:

| Setting | Default | What it controls |
|---|---|---|
| `planner`, `reviewer` | `agy` | The tool for that role: `boss`, `agy`, `codex` or `claude` |
| `planner-model`, `reviewer-model`, `worker-model` | `auto` | The model for that role |
| `planner-effort`, `reviewer-effort`, `worker-effort` | `auto` | The reasoning effort for that role |
| `mode` | `balanced` | How much of the machine tasks may use: `gentle`, `balanced` or `extreme` |
| `workers` | `auto` | How many forks a task may have at once |
| `self-check` | `on` | The worker goes over its own work once before review; `off` skips this |
| `fix-rounds` | `2` | Rework rounds before trying a different approach; `0` turns automatic rework off |
| `worker-budget` | `3000000` | Tokens a batch may use before it is told to wrap up; `0` means no limit |
| `lang` | `auto` | Interface language: `en`, `zh` or the system language |

To override a role or flow setting for one project, put its variable in `.agy/config.zsh`, for example `AGY_REVIEWER=codex`. Machine-wide settings such as `mode` and `lang` can't be set per project. The [manual](references/manual.md) (in Chinese) covers all 27 settings.

## Files

| Location | Contents |
|---|---|
| `.agy/` in your repository | Briefs, reports, logs and reviews. It ignores itself, so nothing gets committed. If `notes/` is already git-ignored, `notes/agy/` is used instead. |
| `~/.local/state/agy/` | Settings, session records and fork worktrees. Run records are deleted after 7 days. |

## Safety

- **Tasks run without permission prompts.** `agy` is started with `--dangerously-skip-permissions`, because nobody is there to answer. It can run any command your user account can, so only use it where you accept that.
- **The push block prevents accidents, not intent.** While `agy` runs, `git push` is redirected to a helper that always fails. A model that tries to get around it could.
- **Read-only runs on `agy` are checked, not sandboxed.** Plans, reviews and questions are told to leave the repository alone, and the script reports any change they might have made. On `codex` and `claude` they use those tools' own read-only modes.
- **`agy --sandbox` is not used.** In our tests it broke Go builds and local network tests, and still allowed writes to the home directory.
- **Some things always need your approval:** deleting data, loosening CI or quality checks, and widening allowlists. This is a rule in the prompts and isn't enforced by code.

## Limitations

- The queue only knows about jobs started through it. Builds you run by hand aren't counted.
- Sessions don't coordinate with each other. Tasks in the same directory wait their turn, but in different directories it's up to you to keep them off the same files.
- "Idle" is judged from logs, CPU and network activity. After 30 idle minutes the boss is asked to take a look; the task isn't stopped automatically.

## Development

The tests use fake `agy`, `codex` and `claude` commands, so they need no account:

```bash
sh tests/run.sh
```

Found a bug? [Open an issue](https://github.com/kittors/agyctl/issues).

## License

[MIT](LICENSE)

agyctl is an independent project. It is not affiliated with or endorsed by Google, OpenAI or Anthropic.
