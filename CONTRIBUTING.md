# Contributing

Bug reports, ideas and pull requests are welcome, in English or 中文.

## Report a problem or an idea

From the dashboard, press `4` for the About page and pick *Report a problem* or *Suggest a feature*. From a terminal, run:

```bash
agyctl issue
```

Both open a form in your browser with your version and system filled in. Nothing is sent until you press the button on GitHub. Logs can contain private code and paths, so read what you paste.

## Send a pull request

1. Fork the repository and clone your fork. With the [GitHub CLI](https://cli.github.com):

   ```bash
   gh repo fork kittors/agyctl --clone
   cd agyctl
   git switch -c my-change
   ```

   Work in a separate folder from the one your installed `agyctl` links to. The links point at that folder, so a half-finished edit there would affect tasks that are running.

2. Look at your change with demo data. It calls no models and leaves your own tasks and settings alone:

   ```bash
   python3 -I docs/demo.py en
   python3 -I docs/demo.py zh
   ```

3. Run the tests. They use fake `agy`, `codex` and `claude` commands, so they need no account:

   ```bash
   sh tests/run.sh
   ```

   While you work, one file is quicker:

   ```bash
   python3 -W ignore -m unittest tests.test_tui
   ```

4. Commit, push and open the pull request:

   ```bash
   gh pr create -R kittors/agyctl
   ```

   The same tests run on macOS with Python 3.9 and 3.14. Both have to pass.

## Ground rules

- **Standard library only.** agyctl installs by cloning, with nothing to `pip install`.
- **Python 3.9 has to work**, because it comes with macOS. That rules out `match` and `X | Y` in annotations that are evaluated.
- **Text goes in [`scripts/i18n.py`](scripts/i18n.py)**, as an English and Chinese pair. A test fails if one of them is missing.
- **Colors go through [`scripts/palette.py`](scripts/palette.py)**, so light, dark and no-color terminals keep working.
- **Add a test for what you change.** For a bug, the test should fail without your fix.
- **Keep private data out.** Tests, demo data and screenshots use made-up projects only.

## Where things are

| Path | What it holds |
|---|---|
| `SKILL.md`, `references/` | What the boss, planner, reviewer and worker are told |
| `scripts/agy-run.sh`, `review.sh`, `plan.sh`, `ask.sh` | Start a task, a review, a plan or a question |
| `scripts/stream.py` | Reads the event stream of a run and writes its records |
| `scripts/stepstore.py` | Keeps the full content of each step, with secrets masked |
| `scripts/bin/agy-heavy`, `scripts/gate.py` | The queue for builds and tests |
| `scripts/agyctl` | The command line |
| `scripts/tui.py` | Dashboard state, keys and the task pages |
| `scripts/tui_stats.py`, `tui_step.py`, `tui_about.py` | The Stats, step and About pages |
| `scripts/stats.py`, `procs.py`, `highlight.py` | Numbers, running processes and syntax colors |
| `docs/demo.py` | The demo data behind the screenshots |

The dashboard never does work while drawing. `handle_event(state, event)` returns the new state and a list of actions, `execute_actions` carries them out, and `render(state, screen)` only draws. That is why most tests need no terminal.
