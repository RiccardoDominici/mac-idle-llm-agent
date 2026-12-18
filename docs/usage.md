# Usage

Contents: [Command reference](#command-reference) · [Task types](#task-types) ·
[Proactive tasks](#proactive-tasks) · [States and lifecycle](#task-states-and-lifecycle) ·
[Menu bar app and screen saver](#the-menu-bar-app-and-the-screen-saver) ·
[Start working now, Stop working, Skip tonight](#start-now-stop-now-dont-start-tonight) ·
[Journal](#the-journal) · [Morning report](#the-morning-report) ·
[Where results land](#where-results-land) · [Reviewing a branch](#reviewing-and-merging-a-branch)

## Command reference

```
idle-agent [-h] COMMAND ...
```

| Command | What it does |
|---|---|
| `add` | add a task to the queue and print its id |
| `list` | list the tasks |
| `show` | show every field of a task |
| `cancel` | cancel a task that is still `Queued` |
| `review` | close a task that is `Needs review`: accept it (`Done`) or reject it (`Cancelled`) |
| `lessons` | the agent's own memory: list the lessons (with whether they helped) or remove one |
| `run` | run the main loop (used by launchd; it keeps running) |
| `run-task` | run one task now, ignoring the guard (rehearsal) |
| `sensors` | show what the guard sees and whether the agent could start now |
| `freeze --dry-run` | list the apps the agent would freeze while it works, and why the others are left alone |
| `thaw` | start every app the agent left frozen again (safe at any time) |
| `doctor` | check the installation and the configuration, with hints for what is wrong |
| `notion-setup` | create the queue database in Notion and print the ids for the configuration |
| `journal` | read the agent's journal back (what it did and why) |
| `api` | the JSON interface the menu bar app uses to manage everything (one JSON object out) |

Every command accepts `-h` / `--help`.

### `idle-agent add`

```
idle-agent add [-h] --type {memory,cleanup,self_improvement,tests,docs,research,generic}
               --instructions INSTRUCTIONS [--folder FOLDER]
               [--priority {high,normal,low}] [--by NAME] title
```

| Argument | Meaning |
|---|---|
| `title` | short title of the task. For code tasks it also names the branch |
| `--type` | the task type (required), see [Task types](#task-types) |
| `--instructions` | detailed instructions for the model (required) |
| `--folder` | the project folder or the input path; what it means depends on the type |
| `--priority` | `high`, `normal` (default) or `low` |
| `--by` | who asks for the task (default `user`); informative |

It prints the id of the new task, eight characters such as `3f9a1c2e`. With Notion configured the
row is created there at once.

```sh
idle-agent add "Tests for the parser" --type tests --folder ~/code/myproject \
    --instructions "Write the missing unit tests for myproject/parser.py"
```

### `idle-agent list`

```
idle-agent list [-h] [--state STATE [STATE ...]] [--all]
```

Without options it lists the `Queued` and `Running` tasks. `--state` filters by one or more states
(case-insensitive; quote the two-word one: `--state Done "Needs review"`). `--all` shows every
state. Columns: id, state, type, priority, title.

The list is read from the local file. Rows added directly in Notion appear after the agent's next
sync, which happens when it looks for work.

### `idle-agent show ID`

Prints every field of the task: title, type, instructions, folder, priority, requested_by, state,
**outcome** (what the check said), **result** (the branch or the file), duration_min, attempts,
proactive, ids and dates.

### `idle-agent cancel ID`

Sets a `Queued` task to `Cancelled`. A task in any other state cannot be cancelled this way; to stop
a running one use **Stop working**, then cancel it.

### `idle-agent run`

The main loop. It never returns. The LaunchAgent `io.github.mac-idle-llm-agent.agent` runs it for
you; run it by hand only for debugging, and never while the LaunchAgent is loaded.

### `idle-agent review ID --accept | --reject [--note TEXT]`

Closes a task that is `Needs review`, once you have looked at its result: `--accept` makes it `Done`,
`--reject` makes it `Cancelled`. The note, if any, is appended to the task's outcome. Only the state
changes: the branch or the file is left where it is, and **nothing is ever merged or deleted** by
this command. It refuses tasks in any other state.

One exception to "only the state changes": accepting a `self_improvement` task saves each of its
proposals as a **lesson** (see [Lessons](#lessons-the-agents-own-memory)). Rejecting it saves
nothing. The acceptance must go through this command: a state changed by hand in Notion is not
seen, because the agent only reads `Queued` rows back from Notion.

### `idle-agent lessons [list | remove ID]`

`list` (the default) prints every lesson with its type, when and from which task it was created, its
text, and how tasks of that type did at their first attempt before and after it. `remove ID`
deletes one lesson. See [Lessons](#lessons-the-agents-own-memory).

### `idle-agent run-task ID`

Runs one task immediately: starts the model, runs the task and its check, stops the model. It
**skips the whole guard** — not only presence but also power, lid, thermal and swap checks — so it
is for rehearsals. It accepts tasks that are `Queued` or `Failed`. An interrupted task resumes here exactly as in the
background agent, KV checkpoint included. It stops only if `STOP_NOW` appears
(the menu's **Stop working**); your presence does not stop it. While it runs it holds
`<data_dir>/run-task.lock`: the background agent stands aside and the menu bar dot shows the manual
run. It refuses to start while the background agent is in the middle of a task, or while another
`run-task` is running. Exit status: 0 if the task ended
`Done` or `Needs review`, 2 if it ended in any other state, 1 if it could not run (unknown id, wrong
state, the model did not start).

### `idle-agent sensors`

Prints the sensor readings (`idle_s`, `on_ac_power`, `low_power_mode`, `lid_closed`,
`thermal_alarm`, `free_pct`, `swap_mb`, `llama_running`) and then
`Could start now: yes` or `no — <reasons>`. Use it to understand why the agent is not working.

### `idle-agent freeze --dry-run`

Only with `freeze_apps` ([configuration.md](configuration.md#freezing-apps-while-the-model-works))
does the agent pause your apps while the model works; this command shows what it would do right
now, without touching anything:

```
freeze_apps is on.

Would be frozen (2 apps, 31 processes, 1840 MB resident):
  Browser                       29 processes   1650 MB  com.example.browser
  Chat                           2 processes    190 MB  com.example.chat

Left running (5 apps):
  Docker                        16 processes    290 MB  never-freeze list (builtin: Docker, containers and virtual machines)
  Music                          3 processes    210 MB  holds a power assertion (audio, a call, a download…): it is doing something
  Notes                          1 processes     60 MB  never-freeze list (app list: Notes)
  Spotify                        6 processes    300 MB  never-freeze list (config: Spotify)
  Tray Tool                      1 processes     12 MB  menu bar or background app (no Dock icon); name it in freeze_also to freeze it
  everything outside /Applications, ~/Applications and /System/Applications is never a candidate

Never-freeze list:
  built in:
    …
  configuration (freeze_never):
    Spotify
  menu bar app (freeze-never.json):
    Notes
```

Each excluded app names the rule that spares it, and for a list entry its source: `builtin`,
`config` (`freeze_never`) or `app list` (the menu bar app's window). There is no `freeze` without
`--dry-run`: only the agent freezes, right before it loads the model, with its watchdog running.

When apps are frozen: once per model load, unless you touched the Mac in the last 15 seconds. They
come back at your first key press or mouse move (within about two seconds), when the work ends, and
whenever the agent stops for any reason. With **Start working now** and `run-task` the first input thaws
them while the work goes on.

### `idle-agent thaw`

Continues every process recorded in `<data_dir>/frozen.json` and removes the record. Safe at any
time, any number of times, also while the agent works (it then goes on without frozen apps) and
with a configuration file that does not load. Prints `Nothing is frozen.` when there is nothing to
do.

### `idle-agent doctor`

Checks Python, the configuration file, the OpenHands SDK (the harness), `sandbox-exec`, the model server command and port, the
compaction thresholds, Notion (token, queue schema, report columns) when configured, app freezing
(it fails when processes are recorded as frozen while the agent is idle), the menu bar
app and the two LaunchAgents. Exit status 0 when everything passes, 1 otherwise. It never starts the
model.

### `idle-agent notion-setup`

```
idle-agent notion-setup [-h] --parent-page PAGE_ID [--title TITLE]
```

Creates the queue database under a Notion page shared with your integration and prints the
`database_id` and `data_source_id` to paste into the configuration. `--parent-page` takes the page
id or its URL; `--title` defaults to "Idle agent queue". See
[setup.md](setup.md#10-optional-the-queue-in-notion).

### `idle-agent journal`

```
idle-agent journal [-h] [--day DAY] [--task TASK]
```

Prints the journal of one day (`--day YYYY-MM-DD`, default today) in time order, optionally only the
events of one task. See [The journal](#the-journal).

### `idle-agent api COMMAND`

What the menu bar app runs to manage the agent from its window: the queue (`tasks`, `task ID`, `add`,
`cancel ID`, `review ID`, `types`), the configuration (`config`, `config-set`), Notion
(`notion-token-set`, `notion-test`), the lessons (`lessons`, `lessons-remove ID`), the freezing of
apps (`freeze-plan`, `thaw`) and the agent itself (`status`, `restart`, `control`, `journal`).
Every command prints exactly one JSON object and exits 0, or 1 with `{"error": "…"}`; input, where a
command takes any, is one JSON object on stdin. It does what the commands above do, through the same
code, so it is also handy in scripts:

```sh
idle-agent api tasks | python3 -m json.tool
echo '{"changes": {"idle_min": 20}}' | idle-agent api config-set    # validated, then written; a backup is kept
echo '{"force": false}' | idle-agent api restart                    # only when the agent is idle
```

`config-set` changes only the keys it is given, checks the whole result as the agent would, and keeps
the previous file as `config.json.bak-app`; its answer says whether the agent must be restarted for
the change to count. The full contract is in [contract.md](contract.md#json-api-for-the-app).

## Task types

Each type defines what the model is asked and a **deterministic check** that decides whether the
result counts (for `generic` the check is minimal on purpose, see [below](#generic)). There is no time limit unless you set `task_limit_min`: a task may take the whole
night, and it is stopped only when it loops, when generation gets too slow, when memory runs short
or when you come back (it then resumes later from where it stopped). The model's own claim of success is never used.

| Type | `--folder` | Output | State when the check passes |
|---|---|---|---|
| `research` | not used | `RESEARCH.md` | Done |
| `tests` | a git repository (required) | a branch | Needs review |
| `docs` | a git repository (required) | a branch | Needs review |
| `memory` | a folder of Markdown notes, or one Markdown file (required) | `MEMORY_PROPOSAL.md` | Needs review |
| `cleanup` | the folder to inspect (required) | `CLEANUP.md` | Done |
| `self_improvement` | (created by the agent only) | `PROPOSALS.md` | Needs review |
| `generic` | optional: a folder to start from, which is **copied** | a workspace folder with `REPORT.md` | Done |

A task whose type is not in this table — a type removed in a later version, such as the former
`summary`, or a Type option added by hand in Notion — is never run: when its turn comes it ends as
`Failed` with the outcome `Task type '…' is no longer supported.` Old tasks of such a type that
already ended are still listed and shown as they were.

### `generic`

A complete implementation, with full freedom. The model gets a folder of its own, the **workspace**
(`<work_dir>/<id>/work`), and inside it may do whatever the job needs: write any file, install
dependencies, build, run programs, write and run tests, use git, for as long as it takes. It is
asked to implement everything in `--instructions`, to test it and iterate until the tests pass, and
to finish by writing `REPORT.md`: what was built, how to run it, how it was tested (the exact test
command and its last result), what is missing or uncertain.

```sh
# from nothing
idle-agent add "Markdown link checker" --type generic \
    --instructions "Build a command line tool in Python that checks every link of the Markdown
files of a folder (relative files and http links), with unit tests and a README."

# from a copy of an existing project
idle-agent add "CSV export" --type generic --folder ~/code/myproject \
    --instructions "Add a --csv option to the report command, with tests. Keep the existing tests green."
```

**Where it starts.** Without `--folder`, in an empty workspace. With `--folder`, in a **copy** of
that folder: not a worktree and never the folder itself, which is not modified (the outcome says
whether it changed while the task ran). In the copy:

- these directories are left out, at any depth, because the model can reinstall or rebuild them:
  `node_modules`, `.venv`, `venv`, `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`,
  `.tox`, `build`, `dist`, `target`, `.next`, `.gradle`, `.build`, `DerivedData`. In a git
  repository, one of them that holds tracked files (a `build/` of scripts, a committed `dist/`) is
  source and is copied;
- a `.git` directory is copied whole, uncommitted changes included, so the model can commit and
  branch **in its copy**. The copy's remotes and credential helpers are removed, and the prompt
  forbids pushing. (A folder that is itself a git worktree or a submodule is copied without git.);
- symbolic links stay links;
- if what remains is larger than **2 GB** the task fails at once and nothing is copied. A folder
  that is inside, or contains, a path the sandbox hides (`~/.ssh`, `~/.config`, …, so also your
  whole home folder) or the agent's own directories is refused in the same way.

**What works inside.** The sandbox is the same as for every task (see
[security.md](security.md)); to make package managers work in it, their caches and per-user
configuration are pointed at a hidden folder of the workspace, `.idle-agent-tools` (ignored by
git). `python3 -m venv .venv` + `pip install`, `npm install` and `uv` then work in the workspace, and git
commits with the identity `idle-agent` (all tested under the real sandbox); the homes of Cargo and
Go are redirected in the same way, untested. What does **not** work: `sudo`,
`brew install`, Docker, global installs (`npm -g`, `pip --user`), and **connections to localhost**:
a server the model writes cannot be reached over a socket, not even by its own tests, so it is
told to test in-process.

Check, minimal by design: `REPORT.md` exists in the workspace root, is not blank and was written
during the task (the one of the copied folder does not count); at least one other file was created,
changed or deleted (`.git`, `.idle-agent-tools` and the directories of the list above do not count:
an installed dependency is not work). **Nothing else is verified**: the agent does not run the
model's tests and does not judge the code. `Done` means "the model said it finished and left a
report", not "it works": read `REPORT.md` and run its test command yourself, inside the workspace.

Loops, slow generation, memory and your return stop it as with every type; an interrupted task
resumes later in the same workspace and the same conversation. Because edit–test cycles repeat the
same command, the same call may come back 60 times in all before it counts as a loop (5 for the
other types, 12 for `tests`); three identical calls in a row still stop it. 

**A failed check does not throw the work away.** When an attempt ends without passing the check
(no `REPORT.md` yet, stopped as a loop, a harness error) and the task is retried, the next attempt
**continues in the same workspace**: no new copy, no `work-2`. It gets a new conversation (the old
one may be what went wrong, or close to the context limit) whose prompt starts by saying that a
previous attempt worked in this folder, why it did not pass, and to continue from what is there and
bring `REPORT.md` up to date. The check still compares with how the workspace was before the first
attempt: files built by the first attempt count, a `REPORT.md` written by either attempt counts,
the one of the copied folder never does. The outcome says "Will retry in the same workspace" and
later "continued in the workspace of the previous attempt"; the journal has a `continuation` event.
Only `generic` does this: every other type retries on a fresh copy. If you delete the workspace
between the attempts, the retry starts from a new copy.

Nothing is merged back: to keep the result, copy it out of the workspace, or, when you started from
a repository, fetch the model's commits from it (`git fetch <work_dir>/<id>/work <branch>`) after
reading them.

### `research`

Answers the question in `--instructions` using the web.

Check: `RESEARCH.md` exists; first line is a title; the answer is 150 to 2500 words; there is a
`## Sources` section with at least 2 distinct URLs; every URL is `http(s)` with a public host name
(no localhost, no IP address, no credentials); the first 5 URLs are probed and none answers 400 or
more. Answers that sites give to robots (401, 403, 429, any 5xx) and no answer at all do not fail
the check. The check cannot tell whether the answer is *right*: read it with that in mind.

### `tests`

Writes missing tests for a module of a git repository. Say which module in `--instructions`.

Check: something changed and nothing was deleted; every changed file is a test file (a directory of
its path starts with `test`, or its name matches `*test*.py`); there is at least one new `def test…`
and none that existed has disappeared; the project's test command passes **inside the sandbox** and
reports at least one test run, with every new test name in its output.

The test command is, in order: a line `test_command: …` in the instructions; `pytest -v` from the
project's own virtualenv (`.venv` or `venv`) if it has pytest; otherwise
`python3 -m unittest discover -v`. Example:

```sh
idle-agent add "Tests for the queue" --type tests --folder ~/code/myproject \
    --instructions "Write the missing tests for myproject/queue.py
test_command: python3 -m unittest discover -s tests -v"
```

### `docs`

Adds missing docstrings and README sections in a git repository. Say which module or folder in
`--instructions`.

Check (the code is parsed, never run): something changed, nothing deleted, no file became a symlink
or changed its executable bit; only `.py` and `.md` files changed; every changed `.py` file still
parses and its syntax tree without docstrings is identical to the original, so the behaviour cannot
have changed; no existing docstring was removed; at least one new docstring or five new Markdown
lines.

### `memory`

Tests what memory notes claim, then proposes what to merge, what looks outdated and which links
between notes are missing. **A proposal only**: the notes are never modified.

The source (`--folder`) is a folder of Markdown notes — for example a coding assistant's memory
folder, with its `MEMORY.md` index — or a **single Markdown file**, such as a project's `AGENTS.md`
or `CLAUDE.md`. With a single note there is nothing to merge: "To merge" is "none", and a proposal
with no items is valid if nothing is wrong.

**Fact check.** Before the model starts, the agent's own code reads every note and verifies, offline,
what can be verified on this Mac:

| Claim | Found as | Verified by |
|---|---|---|
| path | an absolute or `~/` path, in backticks or in plain text. For a single-file source also a relative path in backticks whose first part is a folder of the project the file lives in | does it exist? |
| link | `[[name]]`; a relative Markdown link `[text](file)` | `[[name]]` must match a note's file name or the `name:` of its front matter (case, `-`, `_` and spaces do not matter); the linked file must exist |
| command | a command line in backticks: `tool --flag`, `tool subcommand`, `$ tool` | is the tool on the `PATH` or in a usual install folder (`/opt/homebrew/bin`, `/usr/local/bin`, `~/.local/bin`, …)? |
| age | the file's modification time; the newest `YYYY-MM-DD` date written in the note | older than `memory_stale_days` (default 90)? |

The model reads the notes in place. When they are inside a folder the sandbox hides (such as
`~/.claude/projects/<project>/memory`), the task's sandbox profile lets it read that source and
only that, never write it ([security.md](security.md#reading)). A source that is itself a hidden
path or contains one (`~/.claude`, your home folder) is refused: the task fails at once with
`Cannot run: … which the model must not read`.

Each claim gets a result: `ok`, `failed` or `unverifiable`. The results are written to `FACTCHECK.md`
in the working copy, which the model is told to read and explain. Age is information only — an old
note is not a wrong note — and is not counted among the checked claims.

The extractor prefers missing a claim to raising a false alarm, because every failed claim becomes
an item the model *must* report. So: fenced code blocks and front matter are not read; an absolute
path counts only if it starts in a folder that exists at the top of the disk (`/v1/chat` and `/help`
are not paths); anything with wildcards or placeholders (`*`, `<name>`, `$VAR`, `YYYY`) is skipped;
a file missing from a temporary folder (`/tmp`, `/private/tmp`, `/var/folders`), from a volume that
is not mounted, or from a place the agent may not read is `unverifiable`, not `failed`; a tool that
is not installed counts only when the text is clearly a command line (it has a flag or starts with
`$ `), so an identifier in backticks is never a "missing command".

Check: `MEMORY_PROPOSAL.md` has the sections `## To merge`, `## Possibly outdated`,
`## Missing links` and `## Fact check`; a folder of two or more notes needs at least one item naming
a note; a merge item names at least two notes; every note named exists; **every note with a failed
claim has an item under "Possibly outdated" that names the note and quotes the failing claim**;
"Fact check" states the numbers of checked and failed claims, **equal to the ones the code
counted** (the model's copy of `FACTCHECK.md` is not trusted: the numbers are kept outside the
working copy); the model did not change the source. For a single file only that file is compared,
not the project around it.

The notes are yours and you go on editing them while a task waits (an attempt can be interrupted and
resumed over days), so the comparison follows the runs of the harness: the source is snapshotted when each
run starts and when it ends. A change **between** the runs was not made by the model and never
fails the check. A change **during** a run fails it (`the notes were modified: …`) only where the
sandbox would let the model write the source, that is under the temporary folders; anywhere else the
sandbox denies the write, so that change was not the model's either. In both cases the outcome says
`the notes changed meanwhile, not by the model (…)`: read the proposal knowing that it may describe
an older version of those notes. Without a snapshot to compare with, the check fails.

### `cleanup`

Reports what could be cleaned up in a folder. The agent's own code first writes an inventory
(largest files, files untouched for 180 days, TODO/FIXME lines, empty folders, `*.bak`/`*.tmp`
leftovers, merged or stale git branches); the model reads it and writes a prioritised list. **A list
only**: nothing is moved or deleted.

Check: `CLEANUP.md` exists; every path it mentions exists in the inspected folder (a bare file name, the tail of a path, an extension such as `.bak`, a wildcard that matches something, or a local or remote git branch also count, as small models often write them so); at least 3
suggestions, each with a real path and a reason; the inspected folder is unchanged.

### `self_improvement`

Created only by the agent. Its code collects the tasks of the last 14 days that failed or needed
more than one attempt; the model reads that file and proposes better instructions or limits.
**Nothing is applied**: you read `PROPOSALS.md` and decide. Each proposal is a block

```
## Proposal 1
- Type: research
- Change: Before writing, list the sources you will cite and check that each URL answers.
- Why: `ab12cd34` failed because two sources did not exist
```

where `Change:` is written as a direct instruction to the model that will do the next task of that
type. If you accept the task (`idle-agent review ID --accept`), each proposal becomes a lesson.

Check: at least one proposal with `Type:`, `Change:` and `Why:`; every type is a real task type;
every `Why:` cites task ids that really are in the list of failures.

## Lessons: the agent's own memory

A **lesson** is a self-improvement proposal you accepted. Lessons are how the agent remembers, from
one night to the next, what made a type of task fail.

- **Created** only by `idle-agent review ID --accept` on a `self_improvement` task: one Markdown
  note per proposal in `<data_dir>/lessons/`, named `<task id>-<n>.md`, with a front matter (`id`,
  `type`, `created`, `source_task`), the `Change:` text and the `Why:` line. A proposal about a task
  type that no longer exists is not saved. Rejected tasks leave nothing.
- **Used** in every prompt of that task type: the texts of its lessons are appended in a block
  between `===== LESSONS FROM EARLIER TASKS OF THIS TYPE =====` and `===== END OF THE LESSONS =====`,
  introduced as advice that never overrides the task or the mandatory rules. A note with `type: all`
  (write one by hand if you want) goes into the prompts of every type.
- **Capped**: at most `lessons_max_chars` characters of lessons per prompt (default 2000). Going
  from the newest to the oldest, each lesson that still fits is taken. What was included and what
  was left out is in the journal (event `lessons`), in the morning report, and at the end of
  `idle-agent lessons`. `0` switches the lessons off.
- **Never edited by the agent.** You remove a lesson with `idle-agent lessons remove ID`, or edit
  or delete its file. The lessons folder is automatically one of the sources of the proactive
  `memory` task, so it is fact-checked and you get a *proposal* of what to merge or drop.
- A lesson whose type was removed in a later version stays on disk, is listed as `inactive`, and is
  never put in a prompt.

**Did it help?** For each lesson `idle-agent lessons` and the morning report give the tasks of its
type that passed their check **at the first attempt**, before and after the lesson was created,
from the journal:

```
ab12cd34-1  [research]  created 2026-12-11, from task ab12cd34
    Before writing, list the sources you will cite and check that each URL answers.
    first-attempt passes before 2/6 (33%), after 5/7 (71%) — better
```

With fewer than 3 first attempts on either side it says "too few tasks to tell" instead of a
verdict. It is a before/after count, not an experiment: other things change between nights too.

## Proactive tasks

When the queue is empty **and** the local hour is inside the night window (`night_start` to
`night_end`), or during a **Start working now** run, the agent may give itself tasks:

| Type | When | Condition |
|---|---|---|
| `self_improvement` | once per night | something failed or needed a retry in the last 14 days |
| `memory` | at most once a week for each source | the source matches an entry of `proactive_memory_dirs`, or is the agent's own lessons folder |
| `cleanup` | at most once a week for each folder | the folder matches an entry of `proactive_cleanup_dirs` |

**Sources.** The entries of the two lists are paths or **glob patterns**, expanded again every time
(a project created today is a source tonight):

| Pattern | Means |
|---|---|
| `*`, `?`, `[abc]` | as in the shell, inside one path segment |
| `**` | zero to three folders |

A wildcard never enters a hidden folder, a dependency, build or virtual-environment folder
(`node_modules`, `venv`, `build`, `dist`, `target`, …) or a link to a folder; a segment written out
(`.claude`) is taken as it is. For `memory`, a match counts if it is a folder with at least two
notes (the `MEMORY.md` index not counted) or a single Markdown file; for `cleanup`, if it is a
folder. Two names for the same file (a link) are one source.

```json
"proactive_memory_dirs": ["~/notes", "~/.claude/projects/*/memory", "~/code/**/AGENTS.md"],
"proactive_cleanup_dirs": ["~/code/*"]
```

**Rotation.** A source is *due* when no proactive task was created for it in the last 7 days — a
task in any state counts, also a failed or cancelled one. Among the due sources, those never
checked come first, then the one checked longest ago; memory sources and cleanup folders of the
same age take turns. So with more sources than a week of nights can hold nothing is skipped: every
source gets its turn and the rotation simply takes longer than a week.

- Proactive tasks are created **one at a time**, each when the queue is empty again, so a night
  that ends early leaves no backlog.
- A "night" is the date 12 hours before the current time, so 23:00 and 02:00 of the next day are the
  same night, and Monday 02:00 still belongs to Sunday night.
- `proactive_max_per_night` caps how many are created per night. The default, `0`, means **no
  cap**: the agent goes on as long as there are due sources and it is allowed to work. What limits
  it then is everything else: the night window, your presence, power, swap and thermal checks, the
  slow-generation stop.
- They have low priority and the requester `mac-idle-llm-agent`, and always run after every queued
  task that is not proactive.
- A **Start working now** run lasts until nothing is left to do, which without a cap means until every due
  source has had its task. Press **Stop working** to end it earlier.

## Task states and lifecycle

```
            add
             │
             ▼
   ┌──── Queued ◄──────────────────────────────┐
   │         │ the agent takes it              │
 cancel      ▼                                 │
   │      Running ── interrupted ──────────────┤ (not an attempt; resumes)
   ▼         │                                 │
Cancelled    │ the harness ended, the check ran │
             ├── check failed, attempts left ──┘ (new copy, new session;
             │                                    generic: same copy, new session)
             ├── check failed, no attempts left ──► Failed
             └── check passed ──► Done  or  Needs review
```

| State | Meaning |
|---|---|
| `Queued` | waiting; also a task put back after an interruption or a failed attempt |
| `Running` | the agent is working on it |
| `Done` | the check passed and the result is a file to read |
| `Needs review` | the check passed and the result needs a decision from you: a branch to merge or a proposal |
| `Failed` | the check failed `max_attempts` times, or the task could not start. The outcome says why |
| `Cancelled` | cancelled while queued |

**Order.** Tasks that are not proactive first; then by priority (high, normal, low); then the oldest.

**Attempts.** One attempt is everything from "working copy prepared" to "check done". The check runs
however the harness ended: normally, at the time limit, stopped as a loop, or with an error. So a model that
wrote a good result and then looped still passes, and the outcome notes the abnormal ending. When
the check fails the task goes back to `Queued` and the next attempt starts from a **fresh copy and a
fresh conversation**; after `max_attempts` (default 2) it is `Failed`. Exception: a `generic` task
keeps its workspace, and the next attempt continues in it with a fresh conversation that is told
why the check failed (see [`generic`](#generic)).

**Tasks that cannot start** (the folder does not exist, it is not a git repository, the repository
has no commits or has a merge or rebase in progress, the instructions are empty) fail at once with
the reason; the harness is not run for them.

**Interruptions are not attempts.** When you come back, press **Stop working**, the swap limit is
exceeded, the model becomes too slow (under `min_generation_tps` tokens per second: a sign of memory
pressure), the agent crashes or the Mac reboots, the task goes back to `Queued` with its attempts
unchanged, and the next run **resumes**: the same working copy with the files already written, the
same conversation (the SDK reloads it from its saved files, and the model is told to continue from where it left off), and the time
limit reduced by the time already spent, but never less than a third of the limit or 5 minutes (whichever is larger, capped at the limit): a resumed run must re-read its conversation first. With llama.cpp the model's
state is restored from a checkpoint saved as the conversation grows, so it does not have to read the whole
conversation again ([configuration.md](configuration.md#kv-checkpoints)). If the model had finished and
only the check was missing, the resume runs only the check. If you deleted the working copy in the
meantime, the task starts over.

`Done`, `Needs review`, `Failed` and `Cancelled` are final: the agent does not touch such a task
again, with one exception that is yours to make: `idle-agent review ID --accept` turns a
`Needs review` task into `Done`, and `--reject` into `Cancelled`. A `Failed` task can be run again
by hand with `idle-agent run-task ID`.

## The menu bar app and the screen saver

`IdleAgent.app` starts at login and shows a **dot in the menu bar**:

| Colour | Phase |
|---|---|
| grey (no dot) | idle: waiting, with the reasons under the menu headline |
| blue | starting or stopping the model |
| green | working |

The menu (click the moon):

- a **headline**: "Idle Agent · Ready", "· Waiting", "· Starting…", "· Working", "· Stopping…";
- under it, in smaller grey text, **what is going on**: the task and how long it has been running,
  or one plain line per reason the agent is waiting ("You are using the Mac: it starts after 30 min
  without input", "Resting after memory ran short, until 19:12", "On battery: plug in the charger"…),
  and how many apps are frozen. Hovering over the moon shows the same lines;
- **Start working now** (with a checkmark while a manual run is requested; greyed out while working);
- **Stop working** (greyed out when there is nothing to stop);
- **Skip tonight** (with a checkmark while active);
- **Open task queue in Notion**, shown only when `notion.database_id` is set;
- **Apps that are never frozen…**: the list of apps that are never paused;
- **Settings…** (⌘,): the Idle Agent window with every setting (queue, model, schedule and limits,
  Notion, freezing, lessons, journal);
- **Quit Idle Agent**: quits the app only. The agent keeps running; you just lose the moon and the
  screen saver until the next login (or `open /Applications/IdleAgent.app`).

The **screen saver**: when the agent is starting or working and you have not touched mouse or
keyboard for 60 seconds, the app covers every screen with "Idle agent at work", the task and how
long it has been running, the session's done and failed counts, free memory and swap, and the
agent's last message. The text drifts slowly to avoid burn-in.

**When you come back** (any mouse or keyboard input), it shows "Stopping the agent and freeing
memory…" for 4 seconds, asks the agent to stop, and disappears. The model's memory is freed within a
few seconds and the interrupted task will resume next time. The agent also detects your return by
itself, within about 2 seconds, so this works even if the app is not running.

If the run was started with **Start working now**, the screen saver disappears without stopping anything.

The app needs no permissions (no Accessibility, no Input Monitoring). It is not a macOS screen
saver module and does not replace the screen lock: if the display turns off or the Mac locks, you
simply do not see it. If the agent stops updating its status for 3 minutes the app treats it as not
running.

## Start working now, Stop working, Skip tonight

### Start working now

Makes the agent work **now**, with you at the Mac and at any hour.

- It ignores presence and the night window, and it overrides **Skip tonight**.
- The safety conditions still apply: AC power, no Low Power Mode, no thermal warning, swap
  under the limit, no other `llama-server`. `idle-agent sensors` tells you which one blocks.
- It works through the queue; when the queue is empty it may create the proactive tasks that are
  due, and when nothing is left it stops the model and ends by itself.
- Your activity does not stop it. **Stop working** does, and cancels it.
- If it cannot start within 10 minutes (on battery, for example) the request **expires**, so that
  the model never starts by surprise much later.
- Choosing it clears a pending **Stop working**.

Expect the Mac to be slow while a large model is loaded.

### Stop working

Stops the model immediately (within a few seconds), frees the memory, and puts the running task back
in the queue to be resumed.

The agent then **stays stopped until you have been back at the keyboard**: the stop is cleared only
when the agent sees input within the last 60 seconds. This is deliberate. If you press it and walk
away, the agent does not restart a minute later; once you have used the Mac again, the normal rules
apply (so it may start again after `idle_min` minutes without input).

### Skip tonight

A toggle. While it is on the agent does not start by itself. It means tonight: it lapses at the end
of the next night window (the first `night_end` after you ticked it; the journal records
`dont_start_expired`), or earlier if you untick it. **Start working now** still works while it is on.

It does not interrupt a task that is already running: the agent finishes that task and then stops.
Use **Stop working** to stop at once.

### Without the app

The three controls are plain files in the data directory (`~/.local/share/mac-idle-llm-agent` by
default), so they also work from a terminal or over SSH:

```sh
cd ~/.local/share/mac-idle-llm-agent
touch START_NOW        # start now
touch STOP_NOW         # stop now (also cancels a Start working now)
touch DONT_START       # don't start
rm DONT_START          # …start again as usual
```

## The journal

Everything the agent does is written to `<data_dir>/journal/`
(`~/.local/share/mac-idle-llm-agent/journal/`):

| Path | Content |
|---|---|
| `YYYY-MM-DD.jsonl` | one JSON event per line: `{"time": "…", "event": "…", …}` |
| `tasks/<id>/prompt-N.txt` | the prompt of attempt N (`prompt-N-resume-K.txt` for a resume) |
| `tasks/<id>/harness-N.jsonl`, `harness-N.err` | the harness's complete JSON event stream and its stderr, one file per run |
| `tasks/<id>/check-N.txt` | how the harness ended and what the check said for attempt N |
| `tasks/reports/YYYY-MM-DD.md` | the morning reports |
| `server/YYYY-MM-DD.log` | the model server's output |
| `agent.log` | the Python log (warnings, Notion sync problems) |
| `launchd.out.log`, `launchd.err.log` | output of the LaunchAgent |

Read it with:

```sh
idle-agent journal                      # today
idle-agent journal --day 2026-12-08     # another day
idle-agent journal --task 3f9a1c2e      # one task (today's events)
```

One line per event: the time, the event name, then `key=value` fields. Errors are followed by their
traceback. With `--task` the last line gives the folder with all the material of that task.

The main events:

| Event | Meaning |
|---|---|
| `agent_started`, `agent_stopping` | the main loop started or is exiting |
| `guard` | a guard decision: `can_start`, the reasons, the sensor values. Written when the decision changes and every 30 minutes |
| `model_start`, `model_loaded` (seconds, swap at that point: the baseline of `swap_growth_max_mb`), `model_start_failed` (seconds, `reason`: the stop seen during the load, or a pointer to the server log), `model_stopping`, `model_stopped` | the model server |
| `task_taken`, `task_finished` | a task started; a task ended, with its new state, outcome and result |
| `check` | the automatic check: passed or not, why, how the harness ended, steps, tokens, seconds |
| `resume` | an interrupted attempt is being resumed |
| `continuation` | a `generic` attempt starts in the workspace of the previous one, which failed its check: the `attempt` number, the `work` folder, the new `session`, the `reason` given to the model |
| `kv_saved`, `kv_save_failed`, `kv_save_skipped` | a KV checkpoint of the running task was written (tokens, MB, seconds including the wait for the model to finish its answer, `write_ms` for the save alone); the save failed and was ignored; it was skipped because of `model.kv_max_disk_mb` |
| `kv_restored`, `kv_restore_failed` | on resume, the checkpoint was loaded back into the server (tokens, seconds); or could not be, and the harness reads the conversation again |
| `kv_removed` | checkpoints of tasks that will not resume were deleted (at startup and before a model start) |
| `compaction` | the harness compacted the conversation during the run |
| `tool_call` | the model started a tool call: the tool and the (shortened) command. A call that hangs is the last of these |
| `tool_call_timeout` | a tool call ran for longer than `tool_call_max_min`: the tool, the command, the seconds, and how many processes were killed (`killed`; 0 = it runs inside the harness, which is ended five minutes later if the call is still there) |
| `stop_detected` | the moment the stop was seen (the model server gets SIGTERM right then), with the reason taken from the very reading that triggered it |
| `interruption` | work was stopped, with the reason (user back, `STOP_NOW`, swap too high, slow generation). A swap reason gives the reading, and for a growth stop how much it grew since the model loaded |
| `slow_generation` | a task was stopped and requeued because the model wrote fewer than `min_generation_tps` tokens per second (measured rate, window) |
| `memory_pause` | after a swap stop or a slow-generation stop the agent stays off for 30 minutes |
| `memory_backoff`, `memory_backoff_lifted` | `memory_stops_max` memory stops in a row (default 3) with no task finished in between: the agent stops trying for the night (`stops`, the `last` reason); and what ended that (`reason`: the user has used the Mac since, Start now, a day later) |
| `memory_top` | a diagnostic with no effect on the work: the 12 processes holding the most memory `when` the model has loaded and when it is being stopped, as `[command, memory MB, compressed MB]` from `top -o mem` (compressed memory is what goes to swap next). `top` is slow on a Mac that is swapping, so the line can come up to 30 seconds after its `model_loaded` or `model_stopping`, and `top` is `[]` when it gave no answer |
| `freeze` | apps were frozen before a model load: `count` of processes, `apps`, `rss_mb` (their resident memory at that moment), how many apps were `excluded` |
| `freeze_memory` | how much of that memory is still resident once the model has loaded (`rss_mb` against `rss_mb_at_freeze`) |
| `thaw` | the apps were continued: `reason` (user input, queue empty, `watchdog: …`, `idle-agent thaw`…), `count`, `frozen_s`, `rss_mb_at_freeze` and `rss_mb_at_thaw`, `still_stopped` (0 unless a process did not respond) |
| `freeze_skipped`, `freeze_failed`, `freeze_error`, `thaw_error` | nothing was frozen and why (the user was at the Mac, nothing to freeze, a probe could not be read, the watchdog did not start); errors never stop the work |
| `proactive_created` | the agent gave itself a task |
| `lessons` | lessons were looked up for a task's prompt: the ids included and the ids left out by `lessons_max_chars` |
| `queue_empty` | nothing left to do; the model is stopped |
| `start_now_requested`, `start_now_finished`, `start_now_expired`, `start_now_cancelled`, `stop_now_consumed`, `dont_start_expired` | the manual controls |
| `leftovers_killed`, `task_requeued` | recovery after a crash |
| `manual_run`, `run_task_in_progress` | a `run-task` started; the loop found one in progress and is waiting for it |
| `report`, `report_error`, `report_notion_failed` | the morning report |
| `loop_error` | an unexpected error in the main loop, with traceback |
| `shutdown_error` | after a `loop_error`, stopping the model failed too; the apps were thawed anyway and the loop goes on |

Values that look like credentials are masked before they are written. The journal is never rotated
or deleted by the agent; remove old days by hand when you want.

## The morning report

Once per morning — at the first check at or after the end of the night window (`night_end`, 07:00
by default), and only if the agent did
something since the previous report — the agent writes a short report built from the journal and the
queue (no model involved):

```markdown
# Night report 2026-12-09 (mac-idle-llm-agent)

Last night: 3 tasks done, 1 to review, 1 failed; model running for 1 h 42 min.

## Needs review
- Tests for the parser: branch idle-agent/3f9a1c2e-tests-for-the-parser in ~/code/myproject

## Failed
- Research on SQLite WAL: Check failed: only 1 URL in the sources section…

## Interruptions
- user back (idle for 1.2 s)

## Memory
- peak swap 5120 MB
- apps frozen 2 times while the model worked: Browser, Chat; each time their resident memory went from about 1840 MB (at most 2100 MB) to about 205 MB; thawed 2 times (1 by the watchdog)
```

The line about frozen apps appears only when `freeze_apps` did something that night. Its memory
figures are per freeze (the average and the largest), not a total: the same apps are frozen again at
every model load. A line "stopped trying for the night at 02:38: memory ran short 3 times in a row…"
is added when the agent gave up after repeated memory stops (`memory_stops_max`).

It is saved as `<data_dir>/journal/tasks/reports/YYYY-MM-DD.md`. If the `report` section of the
configuration names a Notion data source, it is also published there as a new row
([setup.md](setup.md#11-optional-the-morning-report-in-notion)). If Notion fails, the local copy is
still written.

The hour is `night_end`. The report is produced by the main loop, so the Mac must be awake at some
point after that hour (and before the next night window starts).

## Where results land

`idle-agent show ID` gives the place in its `result` field.

**File results** (`research`, `memory`, `cleanup`, `self_improvement`):

```
<work_dir>/<id>/work/RESEARCH.md         e.g. ~/idle-agent-work/3f9a1c2e/work/RESEARCH.md
```

**Workspaces** (`generic`): the whole folder `<work_dir>/<id>/work` is the result; `result` points
to its `REPORT.md`. Next to it, `work.start.json` records what the workspace contained at the start.

**Code results** (`tests`, `docs`): a new branch **in your repository**,

```
idle-agent/<id>-<slug-of-the-title>      e.g. idle-agent/3f9a1c2e-tests-for-the-parser
```

checked out as a git worktree in `<work_dir>/<id>/work`. The branch starts from the commit that was
`HEAD` when the task began; uncommitted changes of your working tree are not included. If the check
passed, the agent committed exactly the files the check saw, with the author `idle-agent` and a
message that names the task and the model. Your own checkout, your current branch and your remote
are untouched.

A second attempt of the same task gets `work-2` and a branch ending in `-2`, and so on (except a
`generic` task, whose attempts all work in the same `work` folder).

**Nothing is ever deleted** by the agent: failed copies, old worktrees and branches stay until you
remove them.

## Reviewing and merging a branch

The check proves that the change has the right *shape* (only tests changed and they pass; only
docstrings changed). It does not prove that the tests are meaningful or the documentation correct.
Read the diff.

```sh
cd ~/code/myproject
git branch --list 'idle-agent/*'                            # what is waiting
git log --stat main..idle-agent/3f9a1c2e-tests-for-the-parser
git diff main...idle-agent/3f9a1c2e-tests-for-the-parser      # read it

# accept
git merge idle-agent/3f9a1c2e-tests-for-the-parser          # or cherry-pick, or open a PR yourself
idle-agent review 3f9a1c2e --accept --note "merged"         # close the task: Needs review -> Done

# or reject
idle-agent review 3f9a1c2e --reject --note "tests too shallow"   # Needs review -> Cancelled

# clean up, whether accepted or not
git worktree remove ~/idle-agent-work/3f9a1c2e/work          # the worktree must go first (--force if it has uncommitted files)
git branch -d idle-agent/3f9a1c2e-tests-for-the-parser      # -D if you did not merge it
```

If a worktree folder was deleted by hand, `git worktree prune` in the repository tidies git's
records. Folders of file results can simply be deleted from `work_dir` once read.
