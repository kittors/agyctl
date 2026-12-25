<p align="center">
  <img src="https://img.shields.io/badge/macOS-zsh-111827?style=for-the-badge&logo=apple&logoColor=white" alt="macOS with zsh" />
  <img src="https://img.shields.io/badge/Python-3.9+-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.9 or newer" />
  <a href="https://github.com/kittors/agyctl/actions/workflows/tests.yml"><img src="https://img.shields.io/github/actions/workflow/status/kittors/agyctl/tests.yml?branch=main&style=for-the-badge&label=Tests" alt="Test status" /></a>
  <a href="https://github.com/kittors/agyctl/releases"><img src="https://img.shields.io/github/v/release/kittors/agyctl?style=for-the-badge&label=Release&color=8b5cf6" alt="Latest release" /></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-22c55e?style=for-the-badge" alt="MIT license" /></a>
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
  <a href="#install">Install</a> ·
  <a href="#quick-start">Quick start</a> ·
  <a href="#the-dashboard">Dashboard</a> ·
  <a href="#how-it-works">How it works</a> ·
  <a href="#commands">Commands</a> ·
  <a href="#settings">Settings</a> ·
  <a href="#questions-and-problems">Questions</a> ·
  <a href="#contributing">Contributing</a>
</p>

<p align="center">
  <img src="docs/images/tasks-en.png" width="100%" alt="The agyctl task list: running tasks from several projects, activity charts for the last hour, and the latest steps of the selected task" />
</p>

## What it is

agyctl has two parts:

- **The `/agy` skill** for Claude Code, Codex and Antigravity. It turns the session you're talking to into the *boss*, which agrees on the goal and acceptance criteria with you and then delegates the work.
- **The `agyctl` dashboard**, which lists every delegated task on your machine across sessions and projects. You can open any single step, see which programs a task is running, leave it a note or stop it.

The work itself is done by Antigravity's `agy` command line in detached processes. When a task ends, the boss reads a result of at most 20 lines, not the diff. The expensive model spends its tokens on decisions, and a cheaper one writes the code.

> [!NOTE]
> The interface is available in English and Chinese. The prompts behind it, and the reports and verdicts the agents write, are in Chinese for now.

## Highlights

**Delegating**

- **Four roles.** Boss, planner, reviewer and worker each have their own tool, model and reasoning effort.
- **Reviews that explain the fix.** Every blocking issue comes with its cause, how to fix it, where else the same cause applies, and how to tell it's fixed. Suggestions alone never trigger rework.
- **No evidence, not done.** The boss or the planner writes the test cases first. Every case has to point to a test, a number or a screenshot, and anything users touch is run for real. A script checks that the tests really ran and the screenshots exist, and gaps are filled in before the review starts.
- **Rework that ends.** Reviews only send work back for serious problems, and the worker gets one round to fix them. Whatever is still open goes to the top of the next batch, or into a cleanup batch of its own if there is a lot of it or it's serious, so the task keeps moving. Small flaws are collected in a list, and the ones you could notice are fixed before delivery.
- **The whole thing is checked before you get it.** Your own words are saved unchanged, and every sentence has to match an item on the checklist before work starts. When the list is done, the worker uses the finished product from start to finish the way you would, and the reviewer holds the evidence against what you said. Anything off is fixed and checked once more. What's still missing, or needs a real device or account to test, is reported as it is.
- **Mistakes are remembered.** When a review sends work back, it adds a one-line lesson to the project's list. The next batch starts with that list, which holds at most 16 lessons and drops the ones that stop coming up.
- **Large work is cut down.** A batch is capped at about 1,200 changed lines. What doesn't fit is queued as the next batch automatically.
- **No waiting for you.** When the worker has a question, it goes with its own recommendation and says so in the report. Only things like deleting data, changing gates or CI limits, or loosening an allowlist are left for you to approve. The rest carries on, and you're asked once at the end.
- **Overall progress.** Work that takes several batches starts with a checklist, ticked off as batches pass. Three batches without progress means a change of approach.
- **Parallel forks.** A worker can split a large task between several forks, each in its own git worktree, and merge the results.
- **Read-only questions.** `/agy ask` sends a question about code or logs to a cheaper model and returns a short answer.

**Running**

- **One queue for heavy jobs.** Builds and tests from every task go through a machine-wide queue that checks memory and CPU headroom first.
- **Detached runs.** Closing the session doesn't stop a task, and a task that goes down with a Claude Code restart or update picks up where it left off. Runs resume after a network drop, and new ones wait until a rate limit resets.
- **Careful with tokens.** Reviews get everything up front, with the main source changes attached, so the reviewer doesn't go looking for them. Worker sessions compact at 200K tokens. A worker that has compacted three times without changing anything is told to stop reading and start on the first item, and a batch that passes 3M is told to wrap up.

**Watching**

- **Every step, in full.** Open a step to read the whole command with its output, the lines an edit changed, or the part of a file that was read, with syntax colors.
- **What's running right now.** The process page shows each program a task has started, with its memory, running time and the port it listens on.
- **Statistics.** Tokens by hour or day, tasks that passed review the first time, where the time went, and which models, projects and commands used the most.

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

**Update.** Keep the cloned folder, because the links point to it. Run `git pull` there to update. Running tasks keep going, and their next stage, such as the review, uses the new version.

**Uninstall.** Delete the links, the font and `~/.local/state/agy`.

## Quick start

1. In a git repository, tell your session what you want:

   ```text
   /agy Add Apple Pay to the checkout page
   ```

   The boss reads what it needs, asks if a decision is really yours, and writes the brief. You get a task number such as `a142`.

2. Watch it from any terminal:

   ```bash
   agyctl
   ```

3. Keep talking to your session, or close it. When the work has passed review, the boss pushes the feature branch and tells you in a few lines what changed. Merging and releasing wait for your go-ahead.

To look around first, open the interface with demo data from the cloned folder. It calls no models and leaves your own state alone:

```bash
python3 -I docs/demo.py en
```

## The dashboard

`agyctl` opens four pages: **Tasks**, **Stats**, **Settings** and **About**. Switch with `Tab` or the number keys. The pictures show the real program with demo data.

### Tasks

The page at the top of this README. It shows what's running across all sessions, how busy the last hour was, and the latest steps of the selected task. Press `a` to include tasks finished in the last 7 days and `/` to filter.

### Task details

`Enter` opens a task: what it's doing right now, its to-do list, its forks, its review, and what you can do with it.

<p align="center">
  <img src="docs/images/detail-en.png" width="100%" alt="Task details: current command, to-do list, two forks, available actions and recent steps" />
</p>

### Steps

The log has one line per step. Move to one and press `Enter` to read all of it, then use `←` `→` to walk through the others.

<p align="center">
  <img src="docs/images/step-en.png" width="100%" alt="An edit step: the file, when it ran, and the changed lines in red and green with line numbers and syntax colors" />
</p>

| Kind of step | What you see |
|---|---|
| Command | The full command, folder, exit code, time taken and output. While it's running, also its processes and ports |
| Edit | The changed lines with line numbers, like a small diff |
| Read | The part of the file that was read |
| Search | What it looked for, and the matches with the search text marked |

Tokens, passwords and private keys in common formats are masked before anything is stored. Very long output keeps its beginning and end.

### Processes

Pick **Processes** in a running task to see the programs it has started. A dev server left running is easy to spot by its port.

<p align="center">
  <img src="docs/images/procs-en.png" width="100%" alt="The processes of a task: a dev server listening on port 5173 and a test run, with memory, time and folder" />
</p>

### Stats

Today, yesterday or the last 7 days; `←` `→` switches between them. It reads the records on your own machine and sends nothing anywhere.

<p align="center">
  <img src="docs/images/stats-en.png" width="100%" alt="The stats page: tokens, tasks, first-pass rate, work time and review cost, a token chart, rankings of models and projects, and the slowest commands" />
</p>

| Number | How it's counted |
|---|---|
| Tokens | Input, output and reasoning of every worker, fork, review and plan. Cache reads aren't included |
| First-pass | Reviewed tasks that passed without any rework |
| Work time | The working time of all tasks and forks added up, and the most that ran at once |
| Review cost | What `claude` reports for reviews and plans, at API prices. On a subscription, use it only for comparison |
| Where the time went | Model thinking, commands, reading and writing files, and waiting in the queue |

### Settings

The tool, model and effort of each role, and how much of the machine tasks may use. Values changed from the default are shown in blue.

<p align="center">
  <img src="docs/images/settings-en.png" width="100%" alt="The settings page with roles, concurrency, flow and interface language" />
</p>

### About

Your version, and shortcuts to star the project, report a problem, suggest a feature or send a pull request. A problem report opens in your browser with your version and system already filled in, and nothing is sent until you submit it there.

<p align="center">
  <img src="docs/images/about-en.png" width="100%" alt="The About page: star the project, report a problem, suggest a feature, open a pull request and read the release notes, with version and system information below" />
</p>

### Keys

| Key | What it does |
|---|---|
| `↑` `↓` | Move, or scroll text |
| `←` `→` | Turn the page, change the time range, or go to the previous or next step |
| `Enter` | Open what's selected, or change a setting |
| `Esc` | Go back one level |
| `Tab`, `1`–`4` | Switch between the four pages |
| `l`, `t`, `s` | On a task: open its log, leave a note, stop it |
| `a`, `/` | Include finished tasks, filter |
| `End` | In a log: follow the latest step |
| `r`, `?`, `q` | Refresh, help, quit |

`j` `k` `g` `G`, `PgUp` `PgDn` and the mouse work too.

## How it works

<p align="center">
  <img src="docs/images/flow-en.svg" width="100%" alt="You give the boss a goal. The boss sends a brief to the worker, which can split the work between forks. A static check and the reviewer follow. The reviewer sends rework back to the worker and a short verdict to the boss. The planner steps in for hard problems, and for whatever is still open at the end." />
</p>

| Role | Default | What it does |
|---|---|---|
| Boss | The session you're in | Sets goals, writes briefs, reads verdicts, pushes and releases |
| Planner | `agy`<br/>`gemini-4-carbon-high` | Plans hard problems and writes the briefs, only when needed |
| Reviewer | `agy`<br/>`gemini-4-carbon-high` | Checks the diff, test results and screenshots against the criteria |
| Worker | `agy`<br/>`gemini-4-neon` or `gemini-helium`, by difficulty | Writes code, runs tests, takes screenshots and commits |

The planner and reviewer can also run on `codex` or `claude`, or be handled by the boss. The worker always runs on `agy`.

1. **Brief.** The boss writes down the goal, the scope and the acceptance criteria.
2. **Work.** The worker codes, tests and commits locally, then goes over its own work once against the criteria and fixes what it finds. `git push` is blocked while it runs.
3. **Check.** A script lists facts such as uncommitted files, deleted assertions and newly skipped tests.
4. **Review.** Changes of up to 200 source lines that don't touch the UI, CI, permissions or data get a quick review, with a lighter model when the reviewer is `agy`. Everything else gets a full one.
5. **Verdict.** The result is a pass, rework, or a question for the boss. Rework goes straight back to the worker, for one automatic round by default.

### What a review says

A verdict that asks for rework has to be specific enough to act on. This is one, translated from Chinese:

```text
Verdict: rework
Level: full review (UI changed, 412 source lines)

Must fix
[1] Two edits made offline leave only the second one after reconnecting (src/sync/queue.ts:64)
    Cause:      enqueue uses the note ID alone as its key, so the second edit replaces the first one before it is sent.
    Fix:        Use note ID + baseRev as the key, and sort by baseRev before sending. Keep the whole batch if flush fails.
    Same cause: The attachment queue in src/sync/attachments.ts:31 is written the same way. Change both.
    Check:      Add a test for "edit twice offline, then reconnect". Both edits must still be there.

For the boss
None

Suggestions (no rework)
- The conflict notice could say which device made the change.
```

### Machine load

Tasks run their builds and tests through `agy-heavy`, a queue shared by the whole machine. A job starts when there's a free place and enough memory and CPU. Until then the task list says what it's waiting for. The `mode` setting decides how many run together:

| Mode | Heavy jobs at once | On 10 cores and 16 GB | Forks per task |
|---|---|---|---|
| `gentle` | One per 4 cores and 8 GB | 2 | 2 |
| `balanced` | One per 2 cores and 3 GB | 5 | Up to 4 |
| `extreme` | One per core and 1.5 GB | 10 | Up to 16 |

These are upper limits. When memory runs short, new jobs wait even if a place is free.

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
| `/agy help` | Show the manual |

In the terminal:

| Command | What it does |
|---|---|
| `agyctl` | Open the dashboard |
| `agyctl status [id]` | Print an overview, or one task |
| `agyctl list` | List all sessions with their tasks |
| `agyctl log <id> -f` | Follow a task step by step |
| `agyctl stats` | Open the stats page, or print the totals when piped |
| `agyctl tell <id> <message>` | Leave a note for a running task |
| `agyctl stop <id>` | Stop a task and its forks |
| `agyctl wait <id>` | Wait until a task is finished, including its review and rework |
| `agyctl prio <id> high` | Move a task's heavy jobs to the front of the queue |
| `agyctl set` | Open the settings page |
| `agyctl star`, `issue`, `pr` | Open the project page, a problem report, or the contributing guide |
| `agyctl version` | Print the version |
| `agyctl help` | List all commands and setting names |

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
| `worker-mode` | `smart` | How the worker's model is picked: `smart` goes by each batch's difficulty, `helium` or `neon` uses only that one, `single` uses `worker-model` |
| `hard-model`, `normal-model`, `easy-model` | `auto` | The model for each tier in `smart` mode: Neon high, Neon high and Helium high by default |
| `mode` | `balanced` | How much of the machine tasks may use: `gentle`, `balanced` or `extreme` |
| `self-check` | `on` | The worker goes over its own work once before review; `off` skips this |
| `fix-rounds` | `1` | Rework rounds before what's left moves to the next batch; `0` turns automatic rework off |
| `worker-budget` | `3000000` | Tokens a batch may use before it is told to wrap up; `0` means no limit |
| `lang` | `auto` | Interface language: `en`, `zh` or the system language |

### Which model does the work

The boss rates each batch when it writes the brief, and the rating picks the model and reasoning effort. Hard and normal batches go to Neon, the stronger model. Easy ones, such as copy, docs and renames, go to Helium, which is cheaper. An easy batch that fails review is reworked by Neon. When your Gemini quota runs low, new batches that don't touch the interface switch to Helium at xhigh, and the result says so. For the same tokens, Neon used about 2.4 times the quota of Helium when we measured it.

```bash
agyctl set worker-mode helium
agyctl set worker-mode neon
agyctl set easy-model gemini-4-neon-medium
```

To change the model for a single batch, add a line such as `Worker model: neon xhigh` at the top of its brief. Changes apply from the next batch. `agyctl stats` shows how often each model passes its first review.

<details>
<summary>The other settings</summary>

<br/>

| Setting | Default | What it controls |
|---|---|---|
| `boss` | `auto` | The tool `agyctl boss` opens: `claude`, `codex` or `agy`; `auto` follows your session |
| `boss-model`, `boss-effort` | `auto` | Model and effort for `agyctl boss` |
| `review-fast-model` | `auto` | The model for quick reviews |
| `worker` | `agy` | The tool for the worker; `agy` is the only choice for now |
| `heavy` | `auto` | How many heavy jobs run at once, `1` to `32`; `auto` follows `mode` |
| `workers` | `auto` | How many forks a task may have at once, `1` to `32`; `auto` follows `mode` |
| `solo-wait` | `auto` | The longest a job that wants the machine to itself waits for others, in seconds |
| `mem-floor` | `auto` | Free memory a heavy job needs before it starts, in percent |
| `cpu-floor` | `auto` | Idle CPU needed to start more than the minimum number of jobs, in percent |
| `boss-context` | `150000` | Remind the boss to read less once its session passes this many tokens; `0` turns it off |
| `worker-context` | `200000` | Compact worker sessions at this many tokens; `0` means no limit |
| `idle` | `30` | Minutes without activity before the boss is asked to look |
| `ask-effort` | `auto` | The reasoning effort for `/agy ask` |

</details>

To override a role or flow setting for one project, put its variable in `.agy/config.zsh`, for example `AGY_REVIEWER=codex`. `agyctl help` lists the variable names. Machine-wide settings such as `mode` and `lang` can't be set per project. The [manual](references/manual.md) (in Chinese) goes into more detail.

## Files

| Location | Contents |
|---|---|
| `.agy/` in your repository | Briefs, reports, logs and reviews. It ignores itself, so nothing gets committed. If `notes/` is already git-ignored, `notes/agy/` is used instead. |
| `~/.local/state/agy/` | Settings, session records and fork worktrees |
| `~/.local/state/agy/runs/` | One record per run, with its steps and their output. Only your user account can read the step contents. Deleted 7 days after the run ends. |

## Safety

- **Tasks run without permission prompts.** `agy` is started with `--dangerously-skip-permissions`, because nobody is there to answer. It can run any command your user account can, so only use it where you accept that.
- **The push block prevents accidents, not intent.** While `agy` runs, `git push` is redirected to a helper that always fails. A model that tries to get around it could.
- **Read-only runs on `agy` are checked, not sandboxed.** Plans, reviews and questions are told to leave the repository alone, and the script reports any change they might have made. On `codex` and `claude` they use those tools' own read-only modes.
- **`agy --sandbox` is not used.** In our tests it broke Go builds and local network tests, and still allowed writes to the home directory.
- **Masking catches common formats only.** Step output is stored on your disk with recognizable secrets removed. A secret in an unusual format can still end up there.
- **Some things always need your approval:** deleting data, loosening CI or quality checks, and widening allowlists. This is a rule in the prompts and isn't enforced by code.

## Limitations

- The queue only knows about jobs started through it. Builds you run by hand aren't counted.
- Sessions don't coordinate with each other. Tasks in the same directory wait their turn, but in different directories it's up to you to keep them off the same files.
- "Idle" is judged from logs, CPU and network activity. After 30 idle minutes the boss is asked to take a look; the task isn't stopped automatically.
- Full step contents are recorded from v0.2.0 on. Older steps show their summary only.

## Questions and problems

<details>
<summary><code>agyctl: command not found</code></summary>

<br/>

`~/.local/bin` isn't on your `PATH`. The installer prints the line to add to your `~/.zshrc`. Open a new terminal afterwards.

</details>

<details>
<summary>A task says "queued" and doesn't start</summary>

<br/>

Another task is working in the same directory, or its builds are waiting for memory. The task list says which. To let one go first, run `agyctl prio <id> high`. To leave more of the machine to your tasks, set `mode` to `extreme`; to keep it free for yourself, use `gentle`.

</details>

<details>
<summary>I restarted or updated Claude Code while tasks were running</summary>

<br/>

They carry on by themselves with the same number once the session is back. Check with `agyctl` before starting a task again.

</details>

<details>
<summary>Antigravity keeps asking me to sign in again</summary>

<br/>

`agy` and the Antigravity app share one login in the macOS keychain. When several `agy` processes refresh it at the same moment, they compete to write it, and the login can get lost. Since v0.2.1, tasks started by agyctl use the login file that `agy` already keeps for itself, so they no longer write to the keychain. There is nothing to set up.

agyctl never signs in for you and never reads the login. It only turns on a switch built into `agy`, and `agy` does the rest. If the file is no longer valid, or the app is signed in to another account, the keychain is used as before. An `agy` you start yourself in a terminal still uses the keychain. To turn this off, set `AGY_OWN_LOGIN=0`.

</details>

<details>
<summary>The same thing keeps being reworked</summary>

<br/>

It can't go on forever: by default there is one round of rework. What's still open gets one more try, at the top of the next batch or in a cleanup batch of its own, and then the task moves on. Anything left is in `leftover.md` in the task folder and in the final summary, and flaws that don't affect use are in `minor.md`. If this happens often, the acceptance criteria are usually too vague. The review page of the task shows what the reviewer was missing.

</details>

<details>
<summary>How do I spend fewer tokens?</summary>

<br/>

Open the stats page first to see what uses them. Then keep the boss out of the code: use `/agy ask` for questions about code and logs, and let it read verdicts instead of diffs. Several small tasks in one session cost less than a new session for each. `worker-budget` and `worker-context` limit how large a single batch can get.

</details>

<details>
<summary>The charts show boxes or question marks</summary>

<br/>

The terminal hasn't picked up the chart font yet. Quit and reopen it. Over SSH or without the font, agyctl uses ordinary block characters instead.

</details>

<details>
<summary>Can I use it on Linux?</summary>

<br/>

Not yet. The scripts need zsh and a few macOS tools for memory and process information. A pull request is welcome.

</details>

Something else? `agyctl issue` opens a report with your version and system filled in.

## Contributing

If agyctl is useful to you, [a star](https://github.com/kittors/agyctl) helps others find it. `agyctl star` takes you there.

Bug reports, ideas and pull requests are welcome in English or Chinese. [CONTRIBUTING.md](CONTRIBUTING.md) explains how to preview a change with demo data, run the tests and find your way around the code. The tests use fake `agy`, `codex` and `claude` commands, so they need no account:

```bash
sh tests/run.sh
```

## License

[MIT](LICENSE)

agyctl is an independent project. It is not affiliated with or endorsed by Google, OpenAI or Anthropic.
