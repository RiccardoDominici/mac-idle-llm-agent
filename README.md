<p align="center"><img src="docs/images/icon.png" width="128" alt="Idle Agent icon"></p>

# mac-idle-llm-agent

Put your Mac to work while you are away from it. **mac-idle-llm-agent** runs a *local* LLM coding
agent — the [OpenHands Software Agent SDK](https://docs.openhands.dev/sdk) harness talking to a
[llama.cpp](https://github.com/ggml-org/llama.cpp) server — only when you are not using the machine:
at night, or after a stretch without keyboard and mouse input. It takes small tasks from a queue
(write the missing tests for that module, research a question, report what could be tidied in a
folder), runs each one in a
sandboxed copy, and accepts the result only if a deterministic check passes. The moment you come
back it unloads the model and gives you your memory back; the interrupted task resumes later where
it stopped. The model runs entirely on your Mac — no cloud LLM API is involved — and nothing is
ever pushed or merged for you.

A model that fits on a laptop is slow and often wrong. The project is built around that fact: the
model is given time nobody else wants, on work that code can verify, in a place where its mistakes
cost nothing.

## Screenshots

The app, Idle Agent, shown here on demo data (`IdleAgent --demo-api`).

| | |
|---|---|
| ![Overview: what the agent is doing, speed, memory and the controls](docs/images/overview.png) | ![Queue: tasks, their state and the result of the selected one](docs/images/queue.png) |
| **Overview**: phase, current task, speed, memory, controls | **Queue**: tasks, results to review, accept or reject |
| ![New Task: a step-by-step wizard, here the choice of the task type](docs/images/new-task.png) | ![Schedule & Limits: settings generated from the agent's own description](docs/images/schedule.png) |
| **New Task**: a guided set-up, step by step | **Settings**: idle thresholds, night window, limits |
| ![Freezing: which apps would be paused and which keep running](docs/images/freezing.png) | ![Screen saver: what the agent is doing while you are away](docs/images/screen-saver.png) |
| **Freezing**: what would be paused, and why the rest is not | **Screen saver**: shown while the agent works |

## How it works

1. **Guard.** A background agent checks once a minute whether you are away (no input for 30
   minutes, or 5 minutes during the night window) and whether the Mac can afford it: on AC power,
   no thermal warning, swap under a limit, no other model already running.
2. **Queue.** It takes the next task from a local SQLite queue, optionally mirrored to a Notion
   database so you can add tasks from anywhere. With an empty queue at night it gives itself a few
   maintenance tasks.
3. **Model.** It starts your `llama-server` command, waits until it is ready, and keeps the Mac
   awake only while the model is loaded.
4. **Sandboxed run.** The task gets its own working copy — a git worktree on a new branch, or an
   empty folder — and the harness runs there under macOS `sandbox-exec`, with loop detection
   and no time limit by default (a task may take the whole night).
5. **Check.** Code, not the model, decides whether the result counts: only test files changed and
   the tests pass; only docstrings changed; the suggestions name paths that really exist; the
   cited URLs answer.
6. **Result.** A file to read, or a branch to review. Everything is recorded in a journal, and a
   short report is waiting in the morning.
7. **You come back.** The model is stopped within seconds, the task goes back to the queue, and
   next time it continues from where it was.

## Features

- **Idle and night detection** with configurable thresholds, plus power, lid, thermal and swap
  safeguards. Sensors that cannot be read count as "do not start".
- **Task queue** in local SQLite, with an optional two-way **Notion** mirror that tolerates
  outages and rate limits. Column names and languages are configurable.
- **Seven task types**. Six have a narrow deterministic check: `research`, `tests`, `docs`,
  `memory`, `cleanup`, `self_improvement`. The seventh, `generic`, gives the model a workspace of
  its own to build, install, run and test whatever the instructions ask for, limited only by the
  sandbox.
- **Sandboxed working copies**: writes only in the copy, secrets unreadable, local services and
  Docker unreachable, system tools blocked.
- **Automatic resume** of interrupted tasks: same working copy, same conversation, remaining time.
  Survives crashes and reboots.
- **KV checkpoints** (llama.cpp): the model's state is saved while it works and restored on resume,
  so a resumed task does not read its whole conversation again.
- **Memory protection**: swap limits and a slow-generation stop unload a model that is thrashing,
  requeue the task and pause.
- **Optional app freezing**: while the model works, your open apps are paused so that their memory
  stays out of its way, and resumed exactly as they were at your first key press. A never-freeze
  list (Docker, terminals, editors, password managers and your own additions) and a watchdog make
  sure nothing important is paused and nothing stays paused.
- **Automatic context compaction**, sized from the model's context window.
- **Loop detection** (and an optional time limit), and cleanup of leftover processes after a crash: the model never stays
  loaded behind your back.
- **Proactive maintenance** when the queue is empty at night: memory notes are fact-checked (do the
  paths, links and commands they name still exist?) and consolidation is proposed, folders get
  clean-up reports, and its own failures become proposals. Sources are paths or glob patterns, each
  visited once a week in rotation. Proposals only.
- **Its own memory**: the proposals you accept become *lessons*, added to the prompts of that task
  type within a size cap; `idle-agent lessons` shows whether they helped.
- **Journal** of every decision, prompt, tool call and check, readable with `idle-agent journal`.
- **Morning report**, saved locally and optionally posted to a Notion database.
- **One app** (Idle Agent) that manages everything from a window: the queue (new tasks, results,
  accept or reject), the model, the schedule and limits, Notion, the freezing of apps, the lessons and
  the journal. It also puts a status dot in the menu bar with **Start working now / Stop working / Don't start
  tonight**, and shows a **screen saver** that tells what the agent is doing. In English, Italian,
  Spanish and German.
- **`idle-agent doctor`** to check the installation and `idle-agent notion-setup` to create the
  Notion database.
- Python standard library only for the agent; the app is plain Swift and AppKit. The one large
  dependency, the OpenHands SDK, is installed by `install.sh` in a private environment of its own.

## Requirements

| | |
|---|---|
| Mac | Apple Silicon laptop. The menu bar app targets **macOS 13 (Ventura) or newer** |
| RAM | 16 GB is the practical minimum; with more memory you can run a better model. The model's GGUF file plus its context should fit in RAM for reasonable speed |
| Python | 3.10 or newer |
| Python 3.12 or newer | for the OpenHands SDK only. `install.sh` creates its environment (about 530 MB) with [uv](https://docs.astral.sh/uv/) when it is installed (uv downloads Python 3.12 if needed), otherwise with a Python 3.12+ found on the `PATH` |
| llama.cpp | `llama-server` (`brew install llama.cpp`), or any server that answers `GET /health` and serves an OpenAI-compatible `/v1` API |
| A model | a GGUF chat model with tool-calling support |
| Xcode Command Line Tools | `swiftc`, to build the menu bar app, and `git` (`xcode-select --install`) |

Notion is optional: see [Why connect Notion](#why-connect-notion).

## Quick start

If you already have `llama-server` and a GGUF model:

```sh
git clone <repository-url> mac-idle-llm-agent
cd mac-idle-llm-agent
./install.sh
```

Edit `~/.config/mac-idle-llm-agent/config.json` and set the one required key, the command that
starts your model server (absolute paths, one argument per element):

```json
{
  "model": {
    "server_cmd": ["/opt/homebrew/bin/llama-server", "-m", "/absolute/path/to/model.gguf",
                   "-c", "65536", "--port", "8099", "-ngl", "99", "-fa", "on", "-np", "1", "--jinja"]
  }
}
```

Then:

```sh
launchctl kickstart -k gui/$(id -u)/io.github.mac-idle-llm-agent.agent   # reload the configuration
idle-agent doctor                                                         # until every line is ✓

idle-agent add "What can be tidied here" --type cleanup --folder "$PWD" \
    --instructions "Report what looks old, duplicated or temporary."
idle-agent run-task <id printed by add>                                   # a rehearsal, right now
```

After that there is nothing to run: leave the Mac plugged in and awake (lid open, or closed if you keep it awake on purpose), and add tasks
whenever you like with `idle-agent add`. For a full rehearsal choose **Start working now** from the moon in
the menu bar.

Starting from a clean Mac, or want Notion? Follow **[docs/setup.md](docs/setup.md)**.

## Why connect Notion

Without Notion the queue lives in a SQLite file on the Mac: you add tasks from the app (**New
Task…**) or with `idle-agent add`, and you can only do it while you are at that Mac. Connecting a
Notion database turns the queue into something you, and other programs, can reach from anywhere:

- **Add a task at any moment, from any device.** A new row with State `Queued` is a new task: write
  it from your phone on the train, and the agent picks it up the next time the Mac is free (it looks
  at most once a minute, and only works while you are away).
- **Other agents can give it work.** Anything that can write to Notion — another AI agent with the
  Notion API or a Notion MCP server, a script, an automation — can queue a task by creating a row,
  and read the outcome later in the same row. The idle Mac becomes a shared worker for them.
- **Results where you already look.** State, outcome, duration, attempts and the path of the result
  are written back to the row; tasks that need your review show up as `Needs review`.
- **A morning report**, optionally posted as a row of a second database (the `report` section of
  the configuration).
- **Nothing breaks when Notion does not answer.** The local SQLite queue stays the source of truth:
  changes are kept and sent later, and the agent keeps working on what it already has.

Setting it up takes about five minutes:

1. Create an *internal* integration at <https://www.notion.so/my-integrations> (read, update and
   insert content) and copy its token.
2. Save the token, readable only by you: `pbpaste > ~/.config/mac-idle-llm-agent/notion_token` and
   `chmod 600` on it (or **Notion › Replace Token…** in the app).
3. In Notion, open the page that will contain the queue and add the integration under **•••** →
   **Connections**.
4. Run `idle-agent notion-setup --parent-page "<url of that page>"`: it creates the database and
   prints its `database_id` and `data_source_id`.
5. Put the two ids in the `notion` section of the configuration (or in the app's **Notion** pane),
   restart the agent, and check with `idle-agent doctor` or **Test Connection** in the app.

Columns in another language, an existing database, and the report database are covered in
[docs/setup.md](docs/setup.md#10-optional-the-queue-in-notion). The token stays in its file on the
Mac: it is never written to Notion, the journal or the model's environment. Do not put secrets in
task instructions: the model reads them.

## Documentation

| | |
|---|---|
| [docs/setup.md](docs/setup.md) | step-by-step installation: llama.cpp, a model, the harness (OpenHands SDK), the agent, power settings, Notion, first task |
| [docs/usage.md](docs/usage.md) | command reference, task types, task lifecycle, the menu bar app, journal, report, reviewing results |
| [docs/configuration.md](docs/configuration.md) | every configuration key and environment variable |
| [docs/architecture.md](docs/architecture.md) | components, data flow, resume, compaction, Notion sync, file layout |
| [docs/security.md](docs/security.md) | threat model, the sandbox, residual risks |
| [docs/performance.md](docs/performance.md) | measured speeds, recommended server flags and why, KV checkpoints, other model servers |
| [docs/troubleshooting.md](docs/troubleshooting.md) | common failures and their fixes |
| [docs/design.md](docs/design.md) | goals, constraints and the reasons behind the decisions |
| [docs/contract.md](docs/contract.md) | the status file and control files shared by the agent and the app |
| [screensaver/README.md](screensaver/README.md) | the app: its window, building and trying it on its own |
| [CONTRIBUTING.md](CONTRIBUTING.md) | running the tests, project layout |

## Safety model

The agent hands a weak model a shell, unattended. It is built on the assumption that the model
*will* sometimes do the wrong thing:

- **It works on a copy.** A new git branch in a separate worktree, or an empty folder. Never your
  checkout.
- **It is sandboxed.** Under `sandbox-exec` the model can write only in its copy and temporary
  folders. It cannot read SSH and cloud keys, keychains, `~/.config`, shell startup files, `.env`
  files, browser and mail data, or the Notion token. It cannot reach other services on localhost
  (only the model's port) or the Docker socket, and cannot run `sudo`, `osascript`, `launchctl`,
  `docker` and similar tools.
- **Its environment is clean.** No API keys or tokens are passed to the harness, and it runs with a
  private home folder; your own `~/.openhands` is never read.
- **Success is decided by code.** Each task type has a deterministic check. What the model says
  about its own work is ignored.
- **Nothing is pushed, merged or deleted.** Code results wait on a branch named
  `idle-agent/<id>-<title>` for you to review.

Two things to know: **the network is allowed** (research tasks need it, and `generic` tasks
download their dependencies), and most of your home
folder outside the deny list is readable. Read [docs/security.md](docs/security.md) for the
residual risks, and always read a branch before merging it.

## Uninstall

```sh
./install.sh --remove
```

This unloads the two LaunchAgents and removes the `idle-agent` command, the app and the plists. It
keeps your data. To remove that too:

```sh
rm -rf ~/.config/mac-idle-llm-agent          # configuration and Notion token
rm -rf ~/.local/share/mac-idle-llm-agent     # queue, journal, harness sessions and its SDK environment
rm -rf ~/idle-agent-work                     # working copies and results
```

Branches named `idle-agent/*` and their worktrees remain in the repositories the agent worked on;
remove them with `git worktree prune` and `git branch -D`. The Notion database, if any, is yours to
delete.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). In short: `python3 -m unittest discover -s tests` runs the
whole suite without a model.

## License

[MIT](LICENSE).
