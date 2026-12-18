# Troubleshooting

Start with these three commands; most problems are explained by one of them.

```sh
idle-agent doctor            # is the installation complete and the configuration valid?
idle-agent sensors           # what does the guard see, and why would it not start?
idle-agent journal           # what did the agent do today, and why?
```

Logs are in `~/.local/share/mac-idle-llm-agent/journal/` (or under your `data_dir`):
`agent.log` (Python warnings, Notion), `launchd.err.log` (crashes at start),
`server/YYYY-MM-DD.log` (the model server), `tasks/<id>/` (everything about one task).

To restart the agent after any change:

```sh
launchctl kickstart -k gui/$(id -u)/io.github.mac-idle-llm-agent.agent
```

## `idle-agent doctor` lines

| Line | Cause and fix |
|---|---|
| `✗ Python: 3.9.x` | The interpreter in the `idle-agent` wrapper is too old. Install Python 3.10+ (`brew install python`) and run `PYTHON=/path/to/python3 ./install.sh` |
| `✗ configuration: … is not valid JSON` | A syntax error: a trailing comma, a missing quote. `python3 -m json.tool ~/.config/mac-idle-llm-agent/config.json` shows the line |
| `✗ configuration: … unknown configuration key 'x'` | A typo or a key in the wrong place (`context_window` belongs inside `model`, for example). The message lists the valid keys. While the file is invalid the agent's main loop cannot start |
| `✗ configuration: … must be a number / a list / a string` | Wrong type. `server_cmd` is a list of strings; numbers are not quoted elsewhere |
| `✗ OpenHands SDK: … not found` | The SDK's private environment (`<data_dir>/openhands/venv`) is missing: run `./install.sh`. If the line says the SDK cannot be imported, or a version other than the one expected, see [The OpenHands SDK is missing or broken](#the-openhands-sdk-is-missing-or-broken) |
| `✗ sandbox-exec: not found` | Not a Mac, or a damaged system: `/usr/bin/sandbox-exec` ships with macOS |
| `✗ model server command: model.server_cmd is not set` | Set it: [setup.md](setup.md#7-edit-the-configuration) |
| `✗ model server command: '…' not found` | The first element of `server_cmd` is not an existing file or a program on `PATH`. Use the absolute path printed by `which llama-server` |
| `✗ model server URL: … is not an http(s) URL` | `model.server_url` must look like `http://127.0.0.1:8099` |
| `✗ model server port: … is in use by something that does not answer /health` | Another program has the port: [Port busy](#port-busy) |
| `✓ model server port: a model server already answers on …` | Not an error for the doctor, but a model server is running *now*. If it is one you started by hand, stop it: the agent will not start while another `llama-server` runs |
| `✓ compaction: warning: compaction reserve … is below …` | The context window is small for the defaults. Set `compaction_reserve`: [configuration.md](configuration.md#compaction) |
| `✓ KV checkpoints: off (model.kv_resume is "auto" and the server executable is '…', not llama-server)` | Not an error: KV checkpoints exist only for llama.cpp. If that executable is your own script around llama-server, set `"kv_resume": true` in the `model` section |
| `✓ KV checkpoints: warning: off, the server command has -np N …` | Checkpoints need a single slot. Use `-np 1` in `server_cmd` (the agent sends one request at a time anyway) |
| `✓ KV checkpoints: … warning: the server command has no -np 1 …` | Add `-np 1` to `server_cmd`: without it a recent llama-server chooses its own number of slots, and only slot 0 is saved |
| `✗ Notion token: no token in …` | Save the integration token in that file and `chmod 600` it |
| `✗ Notion queue: cannot read the data source: HTTP 404 …` | [Notion 404](#notion-404-object_not_found) |
| `✗ Notion queue: cannot read the data source: HTTP 401 …` | The token is wrong or was revoked. Copy it again from the integration's page |
| `✗ Notion queue: property '…' (…) is missing` / `is of type …, expected …` / `lacks the options: …` | The database does not match the mapping. Add or rename the columns and select options in Notion, or adapt `notion.mapping` |
| `✗ Notion mapping: …` | `notion.mapping` contains an unknown field, state or type name |
| `✗ Notion report: missing properties: …` | `report.mapping` names columns that the report database does not have |
| `✗ menu bar app: … not found` | Run `./install.sh`. Expected if you installed with `IDLE_AGENT_SKIP_APP=1` |
| `✗ LaunchAgent …: not loaded` | Run `./install.sh`. The `.app` one is expected to be missing with `IDLE_AGENT_SKIP_APP=1`. If it will not stay loaded, read `launchd.err.log` |

A green doctor does not prove the model starts: it checks that the executable exists, not that the
whole command works. Test with `idle-agent run-task` ([setup.md](setup.md#12-first-task)).

## The agent never starts working

Run `idle-agent sensors` and read the last line.

| Reason | Meaning |
|---|---|
| `user active: last input N min ago (30 min needed)` | Normal while you use the Mac. It starts after `idle_min` minutes without input, or `idle_night_min` inside the night window |
| `on battery power` | Plug the charger in |
| `Low Power Mode is on` | System Settings → Battery → Low Power Mode: "Never" or "Only on battery" |
| `thermal alarm active` | macOS recorded a thermal or performance warning (`pmset -g therm`). Let the Mac cool; check that vents are free |
| `swap too high (N MB, maximum M MB)` | Other programs are using a lot of memory. Close some, or raise `swap_max_mb` knowingly |
| `another llama-server is already running` | A model server not started by the agent is running — often one you started for a test. `pgrep -fl llama-server` shows it; stop it |
| `'don't start tonight' is active` | Untick it in the menu, or `rm ~/.local/share/mac-idle-llm-agent/DONT_START`. It lapses by itself at the end of the next night window (`night_end`) |
| `… unknown` (idle time, power source, thermal state, swap) | A system command failed or printed something unexpected; the guard then refuses to start. Run the command named in [architecture.md](architecture.md#the-guard) by hand to see |

If `sensors` says `Could start now: yes` and still nothing happens:

- **the queue is empty** (`idle-agent list`). Outside the night window an empty queue means there is
  nothing to do;
- **the main loop is not running**: `idle-agent doctor` shows the LaunchAgent as not loaded, or
  `launchd.err.log` shows a crash at start (typically an invalid configuration);
- **Stop working is pending**: the file `STOP_NOW` exists in the data directory. It is cleared when the
  agent sees you at the keyboard; you can also delete it;
- **an `idle-agent run-task` is in progress** (journal event `run_task_in_progress`): the loop waits
  until it ends. A lock left by a process that no longer exists is removed automatically.

## The model server does not start

Symptoms: the dot stays blue for a long time and then goes grey; the journal has
`model_start_failed`; `run-task` prints "The model did not start".

1. Read the end of `journal/server/YYYY-MM-DD.log`: llama-server says what is wrong (file not found,
   unknown argument, out of memory, port in use).
2. Run the exact command from `model.server_cmd` by hand in a terminal. Remember the differences
   between your terminal and the agent:
   - **no shell**: a leading `~` and `$VARIABLES` in each element are expanded, but quotes and
     wildcards are not interpreted, and a `~` in the middle of an argument (`--model=~/x.gguf`) is
     left as it is: write `"--model", "~/x.gguf"` or an absolute path;
   - **a short `PATH`**: a bare `llama-server` is found only if it is in `/opt/homebrew/bin`,
     `/usr/local/bin` or the system folders. A build in another place needs its full path;
   - each argument must be its own list element: `"-c", "65536"`, not `"-c 65536"`.
3. **Unknown argument**: flags change between llama.cpp versions (`-fa` with or without a value, for
   instance). Check `llama-server --help`.
4. **It starts but too slowly**: a large model read from a cold disk can take minutes. The agent
   waits `model.start_timeout_s` (default 900 s) for `/health`; raise it if the log shows the model
   still loading at the end.
5. **It starts, then the agent stops it at once**: you came back to the Mac during the load, or
   `STOP_NOW` exists. The journal shows the reason.
6. **`model_start_failed` after about a minute, far from the timeout**: read its `reason`. The
   stop conditions are checked during the load too, the memory ones once a minute, so a load that
   takes swap above `swap_max_mb` is abandoned at the 60-second check with
   `swap too high (… MB)`. That is a memory stop, not a failed start: the agent pauses 30 minutes
   as after any swap stop (see "Out of memory, heavy swap, a slow Mac in the morning"). A reason that points
   to the server log means the server exited or never answered `/health`.

### The server exits at once after adding the agent's flag

When the executable of `model.server_cmd` is called `llama-server` (or `model.kv_resume` is `true`)
the agent appends `--slot-save-path <data_dir>/kv` to the command (KV checkpoints,
[configuration.md](configuration.md#kv-checkpoints)). A very old build of llama-server, or another
program under that name or behind `kv_resume: true`, does not know the flag and exits with a usage
error (visible in `journal/server/YYYY-MM-DD.log`). Set `"kv_resume": false` in the `model` section.

### Port busy

```sh
lsof -nP -iTCP:8099 -sTCP:LISTEN
```

shows who holds the port. Stop that program, or choose another port and change it in **both**
`model.server_url` and the `--port` argument of `model.server_cmd`. If the holder is a `llama-server`
left over from a test, stop it (`pkill -f llama-server` stops all of them, the agent's own included). A server left behind by a
crashed agent is killed automatically the next time the agent starts.

## My apps are frozen (not responding, spinning cursor)

With `freeze_apps` on, the agent pauses your apps while the model works. They come back by
themselves at the first key press or mouse move. If one does not:

```sh
idle-agent thaw
```

It continues everything the agent recorded as frozen and can be run at any time. Then:

- `idle-agent doctor` — the "app freezing" line fails if something is still recorded as frozen
  while the agent is idle.
- `idle-agent journal` — look for `freeze` and `thaw` events and their `reason`. A `thaw` with
  `still_stopped` above 0 names a process that did not respond to `SIGCONT`: quit and reopen that
  app.
- An app that still does not respond although nothing is recorded was not frozen by the agent (or
  was started again by hand): `ps -axo pid,stat,comm | awk '$2 ~ /^T/'` lists stopped processes,
  `kill -CONT <pid>` continues one.
- An app misbehaves after a night (a tab reloaded, a chat client offline for a while, a hotkey
  utility that stopped reacting): it does not take being paused well. Add it to `freeze_never`, or
  to the Never freeze window of the menu bar app, and check with `idle-agent freeze --dry-run`.
- To switch the feature off: `"freeze_apps": false` in the configuration, then restart the agent.

Why apps cannot stay frozen for long even if the agent crashes is explained in
[design.md §4-bis](design.md#4-bis-freezing-the-users-apps). The watchdog's own output, if any, is
in `journal/freeze-watchdog.log`.

**Nothing gets frozen.** `idle-agent freeze --dry-run` says why for each app. Common reasons: the
app is on a never-freeze list, it is a menu bar app (`freeze_also`), it plays audio, or one of its
own processes carries a protected name. In the journal, `freeze_skipped` gives the reason when a whole freeze was
skipped (for example because you had touched the Mac a few seconds earlier).

## Out of memory, heavy swap, a slow Mac in the morning

- **The model is too big for the Mac.** Signs: several GB of swap as soon as it loads, a few tokens
  per second, `interruption` events with `swap too high` in the journal, a high "peak swap" in the
  morning report. Use a smaller model or a smaller quantisation, lower `-ngl`, or reduce the context
  (`-c` together with `model.context_window`; see
  [configuration.md](configuration.md#compaction)).
- **The agent keeps stopping for swap.** That is the protection working. If your Mac is normally
  deep in swap because of other programs, the limits are `swap_max_mb` (absolute) and
  `swap_growth_max_mb` (growth since the model finished loading); raising them trades your other programs'
  responsiveness for the agent's work. A model whose weights are memory-mapped is paged out first
  under pressure: generation then drops to well under one token per second, which is what these
  limits catch.
- **"Stopped for tonight: memory ran short 3 times in a row"** in the menu, `memory_backoff` in
  the journal, a line in the Memory section of the morning report. After each memory stop the agent
  waits 30 minutes and tries again; when that has happened `memory_stops_max` times in a row
  (default 3) and no task got to its end in between, trying again only loads the model, pushes your
  programs to swap and stops a minute later, so it stops trying. It starts again by itself after you
  have used the Mac (and left it again), at once with **Start working now** if the usual checks
  allow it, or after 18 hours on a Mac nobody touches. What to do about the cause is in the two
  points above; the journal event `memory_top`, written when the model has loaded and when it is
  stopped, lists the processes holding the most memory at that moment.
- **"Model too slow (likely memory pressure): requeued"** in a task's outcome, `slow_generation` and
  `interruption … slow generation (0.7 tok/s)` in the journal. The model was writing fewer than
  `min_generation_tps` tokens per second (default 1) for `slow_window_s` seconds (default 120): it
  was thrashing. The task was put back without counting an attempt and will resume; the agent
  unloaded the model and waits 30 minutes. If it happens every night, the model does not fit next to
  what else is running: close the heavy programs before leaving, or let the agent pause them while it
  works (`freeze_apps`, [configuration.md](configuration.md#freezing-apps-while-the-model-works)), add `-cram 0` to the server command
  (see [performance.md](performance.md)), or use a smaller model or context. If your model is simply
  slow by nature (a large model on a small Mac), lower `min_generation_tps`, or set it to `0` to
  switch the check off.
- **The Mac is slow just after you return.** Unloading the model takes a few seconds, and macOS then
  needs some time to bring your programs back from swap. This passes in a minute or so.
- **The model seems to stay loaded.** Check `pgrep -fl llama-server`. The agent kills its server on
  stop and cleans up leftovers at start; a process still there was probably started by something
  else. `pkill -f llama-server` stops it; if the agent was in the middle of a task, that run ends
  with a harness error and counts as one attempt (use **Stop working** first to avoid that).

## Notion

### Notion 404 (`object_not_found`)

```
✗ Notion queue: cannot read the data source: HTTP 404 object_not_found: Could not find …
   Make sure the relevant pages and databases are shared with your integration.
```

Notion answers 404 both when the id is wrong and when the object exists but **is not shared with the
integration**. Check, in this order:

1. the page that contains the database is connected to the integration: open it in Notion → **•••**
   → **Connections** → your integration must be listed. Sharing a parent page covers what is inside
   it;
2. `notion.data_source_id` is the **data source** id printed by `notion-setup`, not the database id
   and not a page id. If you are using an existing database: open it → **•••** → **Manage data
   sources** → copy the data source id;
3. the token belongs to the integration you shared the page with (several integrations, several
   workspaces: easy to mix up).

The same applies to `notion-setup` answering "Notion refused: HTTP 404": the `--parent-page` is not
shared with the integration.

### Other Notion problems

- **`notion-setup` says the unique-id column was not accepted.** The database was created without
  the `Code` column. Add a property of type **ID** named `Code` (or whatever `mapping.properties.code`
  says) by hand; otherwise rows typed directly in Notion are skipped.
- **A row I added in Notion is not picked up.** It needs a valid **Type** and **State** = `Queued`
  (exactly the option names of the mapping). Rows that cannot be read are logged in `agent.log` as
  "Notion page ignored". Also remember that the agent syncs only when it is looking for work.
- **Results do not appear in Notion.** Notion was unreachable when the task ended; the change is
  kept in `notion-pending.json` and sent at the next sync. `agent.log` has the reason.
- **"The Notion token file … is readable by group or others"** in `agent.log`: `chmod 600` the file.
- **HTTP 429.** The client waits as Notion asks and retries by itself. It should be rare: the agent
  makes about one query a minute.

## Tasks

### A task is `Failed`: how to see why

```sh
idle-agent show ID                 # the outcome field has the reason
idle-agent journal --task ID --day YYYY-MM-DD
```

and in `journal/tasks/ID/`: `check-N.txt` (the verdict of each attempt), `prompt-N.txt` (what the
model was asked), `harness-N.jsonl` (everything the model did). After fixing the cause, run it again with
`idle-agent run-task ID`, or add a new task.

### "Cannot run: …"

The task failed before the model was asked anything. The message says what is missing: the folder
does not exist; the folder is not a git repository or has no commits (`tests` and `docs` need one);
the repository has a merge or rebase in progress; the instructions do not say which module.

### "Cannot run: … which the model must not read"

A `memory` task was pointed at a path the sandbox hides, or at a folder that contains one
(`~/.claude`, `~/.config`, your home folder). The agent opens for reading only the folder of notes
itself: give that folder (`~/.claude/projects/<project>/memory`), not one above it.

### "Task type '…' is no longer supported"

The task names a type this version of the agent does not have: one that was removed after the task
was queued (`summary` was removed, for instance), or a Type option added by hand in Notion. Nothing
was run. Queue the work again as one of the [current types](usage.md#task-types), or do it by hand.
Tasks of a removed type that already ended stay in `idle-agent list --all` and in Notion as they
were. If the configuration itself is refused with `notion.mapping is not valid: not task types: …`,
delete the line of that type from `notion.mapping.types`.

### "stopped because it was looping"

The model made the same tool call (same tool, same arguments) 3 times in a row or 5 times in all,
and the run was stopped. The check still ran on what was written. Small models do this, more often
when:

- **the task is too big or too vague.** Ask for one module, one document, one question. This is the
  most effective fix;
- **the sampling is too deterministic.** Set the values recommended for your model in
  `model.sampling` (for example `{"temperature": 0.7, "top_p": 0.8}`);
- **the tool-calling template is wrong.** If the model's tool calls arrive as plain text, it will
  repeat them forever. Make sure the server runs with `--jinja` and that the GGUF has a tool-calling
  chat template; test with a tools request against `/v1/chat/completions`;
- **the context is too small**, so the model forgets what it has just done: see the `compaction`
  events in the journal.

Raising `loop_in_a_row` / `loop_total` rarely helps: a loop is a loop.

### `kv_save_failed` or `kv_restore_failed` in the journal

Harmless: the task goes on, and a resume reads the conversation again instead of loading the
checkpoint. Common causes: the server was being stopped while a save was pending; an HTTP 501 or 404
from a server without slot save support (set `model.kv_resume` to `false`); "saved 0 tokens" when
the conversation is not in slot 0 (start the server with `-np 1`); a restore refused after you
changed the model (the stale file is deleted). `kv_save_skipped` means the
checkpoint folder would exceed `model.kv_max_disk_mb`. No `kv_saved` at all for a task is normal
while its conversation is shorter than `model.kv_min_new_tokens` (default 8000 tokens).

### The disk fills up

KV checkpoints are large (up to about 5 GB each for a full 64K context) and live in
`<data_dir>/kv`. They are deleted when a task's attempt ends or the task is cancelled, and before
each model start for tasks that are no longer queued. The folder is capped by `model.kv_max_disk_mb` (default 8000). Lower it, or set
`model.kv_resume` to `false` and delete the folder.

### "time limit exceeded"

Only with `task_limit_min` set (by default there is no limit): that many minutes of model time
passed. Either the task is too large for the speed of your model, or the model wandered. Look at the last steps in `harness-N.jsonl`. Split the task.

### `tool_call_timeout` in the journal, or "stopped because a tool call never returned"

One command of the model ran for longer than `tool_call_max_min` minutes (default 20) and its
processes were killed; the model saw the command fail and went on in a new shell. The event
gives the command. The usual culprit is a search over the whole home folder (`find ~ …`): folders
of cloud storage under `~/Library` and network volumes can make such a command wait without end,
all the more while the apps that serve them are frozen (`freeze_apps`). If a legitimate command of
yours needs longer (a slow test suite), raise the limit.

"stopped because a tool call never returned" in an outcome is the rare second step: five minutes
after the kill the call was still running, so it had no process to kill (a tool inside the harness), and the
run of the harness was ended. It counts as an attempt; the last `tool_call` event of the task says which
call it was.

### "harness error"

The harness exited with an error or without finishing. Look at `journal/tasks/ID/harness-N.err` and at the server
log. Common causes: the server died (out of memory), the context overflowed despite compaction
(check the `compaction` line of the doctor), or the SDK's environment is broken (see
[The OpenHands SDK is missing or broken](#the-openhands-sdk-is-missing-or-broken)).

### "Check failed: …"

The model finished but the result did not meet the type's rules; the message says which one. The
rules of each type are in [usage.md](usage.md#task-types). Typical cases:

| Message | What happened |
|---|---|
| `the file RESEARCH.md was not created` (or another result file) | The model answered in the chat instead of writing the file, or wrote it elsewhere (the sandbox refuses writes outside the working folder) |
| (tests) a non-test file was changed | The model "fixed" the code to make its tests pass. This is exactly what the check is for |
| (tests) the test command failed | The new tests do not pass. If the project needs a special command, give it with a `test_command:` line in the instructions. Remember that the tests run **inside the sandbox**: tests that need a local database or another localhost service cannot pass |
| (docs) the code changed | The model touched something other than docstrings and comments |
| (research) too few sources, or a URL answers 404 | Invented or mistyped sources |
| (generic) `REPORT.md was not written` | The model stopped (or was stopped: loop, error) before the last step. What it built is still in the workspace named in the outcome, and the retry continues there, told why the check failed |
| (generic) `Cannot run: the folder to start from is larger than 2 GB…` / `…which the model must not read` | The `--folder` is too big to copy even without dependencies and build outputs, or it is (or contains) a path the sandbox hides, such as your home folder. Point the task at the project folder itself |
| (memory) `the notes were modified: …` | A note changed while the model was working, in a place the sandbox lets it write (a source under a temporary folder). Changes you make between two runs of a resumed task never fail the check: the outcome then says `the notes changed meanwhile, not by the model` |
| `running the tests created or modified other files` | The test run left files behind (reports, caches not in the ignore list). Use a `test_command` that does not write into the tree |

A task that fails its check is retried once on a fresh copy (a `generic` task: in the same
workspace, continuing from what is there); the same failure twice usually means the task is beyond
the model. `self_improvement` tasks then collect these failures and propose
changes.

### A task stays `Running`

It should not: at start the agent puts every `Running` task back to `Queued`. If the main loop is
not running at all, restart it (command at the top).

## The menu bar app

### No dot in the menu bar

1. Is it running? `pgrep -fl IdleAgent`. If not: `open /Applications/IdleAgent.app`, and check
   `idle-agent doctor` for the `.app` LaunchAgent.
2. Was it installed? `ls /Applications/IdleAgent.app` (or `~/Applications`). If `./install.sh` failed while building it,
   `swiftc` is missing: `xcode-select --install`, then run `./install.sh` again.
3. Did you choose **Quit** in its menu? It then stays closed until the next login or until you open
   it again.
4. On a crowded menu bar, especially on a Mac with a notch, macOS hides the icons that do not fit.
   Quit some menu bar apps or use a smaller display scaling to check.
5. macOS 13 or newer is required.

### The dot is always grey, though the agent works

The app is reading another data directory. This happens after changing `data_dir` in the
configuration: run `./install.sh` again, which passes the new location to the app. Also: a status
file not updated for 3 minutes is shown as idle, so a grey dot with a stale message can mean the
main loop is not running.

### Two dots

Two copies of the app are running (there is no single-instance check). Quit one from its menu.

### The screen saver does not appear

It appears only when the agent is starting or working **and** there has been no input for 60
seconds. It is an ordinary window, not a system screen saver: if the display has turned off or the
Mac has locked, there is nothing to see, and the agent works all the same.

## The Mac sleeps and nothing happens at night

The journal shows no `guard` events during the night, and `pmset -g log | grep -i sleep` shows the
Mac sleeping.

- The agent keeps the Mac awake only **while the model is loaded**. For it to start in the first
  place the Mac must be awake when the idle threshold is reached: turn on **System Settings →
  Battery → Options → Prevent automatic sleeping on power adapter when the display is off**.
- Closing the lid puts a laptop to sleep (and the guard refuses a closed lid anyway). Leave it open.
- On battery the agent does not work, and the Mac will sleep. Check the charger and the cable.
- The display turning off and the screen locking are fine.

## The OpenHands SDK is missing or broken

The harness is the OpenHands Software Agent SDK, and it lives in a private environment,
`<data_dir>/openhands/venv` (about 530 MB, Python 3.12 or newer). Symptoms: `idle-agent doctor` says
`✗ OpenHands SDK: … not found`, or that the SDK cannot be imported or has another version than the one
expected (`idle_agent/runner/requirements.txt` says which), or tasks fail at once with a harness error
and `harness-N.err` says that the SDK cannot be loaded.

`install.sh` creates the environment and does not rebuild it while the requirements are unchanged, so
a broken environment has to be deleted first:

```sh
rm -rf ~/.local/share/mac-idle-llm-agent/openhands/venv   # your data_dir, if you changed it
./install.sh                                              # builds the environment again
idle-agent doctor
```

`install.sh` needs either [uv](https://docs.astral.sh/uv/) (`brew install uv`; it downloads Python 3.12
when none is there) or a Python 3.12 or newer on the `PATH` (`brew install python@3.12`). If neither
is there, it says so and stops.

## After moving or updating the clone

The `idle-agent` command and the LaunchAgent point at the folder of the clone. After moving it, run
`./install.sh` from the new location. After `git pull`, run `./install.sh` again as well, to rebuild
the app and restart the agent with the new code.

## Starting from scratch

```sh
./install.sh --remove                              # stop everything
rm -rf ~/.local/share/mac-idle-llm-agent           # queue, journal, sessions  (irreversible)
rm -rf ~/idle-agent-work                           # working copies and results (irreversible)
./install.sh
```

Before deleting the work directory, remove the git worktrees it contains from their repositories
(`git worktree remove …`, or `git worktree prune` afterwards). Your configuration in
`~/.config/mac-idle-llm-agent` is kept unless you delete it too.
