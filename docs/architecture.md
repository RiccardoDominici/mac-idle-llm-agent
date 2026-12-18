# Architecture

How the pieces fit together. The reasons behind the decisions are in [design.md](design.md).

## Components

```
                         ┌────────────────────────── launchd (user session) ───────────────────────────┐
                         │                                                                             │
                         │   io.github.mac-idle-llm-agent.agent           io.github.mac-idle-llm-agent.app
                         │   `idle-agent run`  (Python, kept alive)       IdleAgent.app (Swift)        │
                         └──────────┬──────────────────────────────────────────────┬───────────────────┘
                                    │                                              │
   sensors (ioreg, pmset,           ▼                                              │
   memory_pressure, sysctl,   ┌───────────┐   may it start?                        │
   pgrep) ───────────────────►│   guard   │                                        │
                              └─────┬─────┘                                        │
                                    │ yes                                          │
                                    ▼                                              │
   Notion database  ◄──sync──► ┌───────────┐   next task                           │
   (optional)                  │   queue   │   (SQLite; proactive tasks            │
                               │           │    are generated when it is empty)    │
                               └─────┬─────┘                                       │
                                     ▼                                             │
                               ┌──────────────┐  starts / stops                    │
                               │ model server │  `model.server_cmd` + caffeinate   │
                               └─────┬────────┘  waits for GET /health             │
                                     ▼                                             │
                               ┌──────────────┐  working copy (worktree or folder) │
                               │   executor   │  resume record, sandbox profile    │
                               └─────┬────────┘                                    │
                                     ▼                                             │
                  ┌─────────── sandbox-exec ───────────┐                           │
                  │  harness ──HTTP──► model server /v1│  watched live:            │
                  │  (tools: shell, files, finish)     │  time limit, loops,       │
                  └──────────────────┬─────────────────┘  "should I stop?"         │
                                     ▼                                             │
                               ┌──────────────┐                                    │
                               │    check     │  deterministic, per task type      │
                               └─────┬────────┘                                    │
                                     ▼                                             │
              queue (new state, outcome, result) · journal · morning report        │
                                                                                   │
                               status.json ───────────────────────────────────────►│ dot, menu, screen saver
                               STOP_NOW / START_NOW / DONT_START ◄─────────────────┘
```

| Component | Code | Role |
|---|---|---|
| CLI | `idle_agent/cli.py` | the `idle-agent` command |
| App API | `idle_agent/api/` | `idle-agent api`: the JSON interface of the menu bar app ([contract.md](contract.md#json-api-for-the-app)); `idle_agent/actions.py` holds the cancel and review rules it shares with the CLI |
| Wiring | `idle_agent/wiring.py` | builds the real queue, sensors, server and executor for `run` and `run-task` |
| Main loop | `idle_agent/agent.py` | one decision per step; every side effect is injected, so it is tested without a model |
| Sensors | `idle_agent/presence.py` | reads the Mac's state; never raises, returns "unknown" instead |
| Guard | `idle_agent/guard.py` | pure functions: may a task start? is the user back? |
| Queue | `idle_agent/queue/` | `local.py` (SQLite), `notion.py` (REST client and mirror sync) |
| Proactive tasks | `idle_agent/proactive.py` | what to enqueue when the queue is empty at night: the weekly rotation of the sources |
| Sources | `idle_agent/sources.py` | expands the configured paths and glob patterns into folders of notes, single files, folders to inspect |
| Lessons | `idle_agent/lessons.py` | the agent's own memory: stores accepted proposals, builds the block added to prompts, before/after statistics |
| Model server | `idle_agent/server.py` | start, health wait, stop, keep-awake |
| Executor | `idle_agent/execution/` | `run_task.py` (one task end to end), `workcopy.py`, `sandbox.py`, `harness.py` (runs the harness once), `stream.py` (live parser), `toolwatch.py` (the time limit of one tool call), `resume.py`, `processes.py` |
| Harness runner | `idle_agent/runner/` | `openhands_runner.py` runs one conversation of the OpenHands Software Agent SDK and prints its events as JSON lines; it runs in the SDK's own Python 3.12 environment. `requirements.txt` pins the SDK |
| Task types | `idle_agent/tasks/` | one module per type: prompt, loop limit, check; `inventory.py` (cleanup) and `factcheck.py` (memory) are the code that prepares facts for the model |
| Journal | `idle_agent/journal.py` | append-only events and per-task files, with secret masking |
| Report | `idle_agent/report.py` | the morning report |
| Status | `idle_agent/status.py` | `status.json` (read, write, "is a live agent at work?"), the control files and the four requests made through them |
| Files | `idle_agent/atomic.py` | the one temp-file-and-rename write, used for every file another process reads |
| launchd | `idle_agent/launchd.py` | the two LaunchAgents as launchd sees them: loaded, pid, restart |
| Leftovers | `idle_agent/leftovers.py` | pid files and cleanup after a crash |
| App freezing | `idle_agent/freeze/` | `snapshot.py` (what runs: ps, lsappinfo, event taps, power assertions), `never.py` (the never-freeze lists), `select.py` (pure decision), `state.py` (state file and lock), `freezer.py` (SIGSTOP / SIGCONT), `watchdog.py` (the detached process that thaws when the agent cannot) |
| Doctor | `idle_agent/doctor.py` | installation checks |
| App | `screensaver/Sources/` | menu bar icon and menu, the window that manages everything, screen saver |

Everything in Python uses the standard library only.

## The main loop

`idle-agent run` does this forever:

1. **Morning report**, if it is time (see below). An error here never stops the loop.
2. **Read the sensors** and the control files.
3. **Ask the guard.** If the answer is no: stop the model if it is running, publish the reason in
   `status.json`, sleep 60 seconds, start again from 1.
4. **Take the next task** from the queue (this is also when the Notion sync happens). If there is
   none and it is night, or a "Start working now" run, generate the proactive tasks that are due and try
   again. Still none: stop the model, sleep 60 seconds.
5. **Start the model server** if it is not running, and wait for `/health` (up to
   `model.start_timeout_s`, 900 s by default). The wait is abandoned on any stop condition of the
   next section (user back, `STOP_NOW`, swap above `swap_max_mb`): `model_start_failed` carries the
   reason, and a memory reason starts the 30-minute memory pause like a stop during work.
6. **Run the task** (next section). Mark it `Running` before, store the result after.
7. If the run was interrupted, stop the model and sleep; otherwise go straight to the next step,
   keeping the model loaded between tasks.

Any unexpected exception is logged with its traceback (`loop_error`), the model is stopped, and the
loop continues after a pause. Frozen apps are resumed on every way out of a session, also when
stopping the model itself fails (`shutdown_error`): the thaw does not depend on the stop. Stopping
the server never raises: when macOS refuses to signal its process group (EPERM, which is what it
answers once the group leader has exited), the process itself is signalled instead. On `SIGTERM` or `SIGINT` (logout, `launchctl bootout`, Ctrl+C) the loop
stops the harness and the model before exiting; the LaunchAgent gives it 40 seconds to do so.

While a task runs, the executor asks the loop "should I stop?" every 2 seconds. The answer is yes if
the `STOP_NOW` file exists; if the idle time is under 5 seconds (the user is back), unless this is a
"Start working now" run; or — checked once a minute with the full sensor sweep — if swap exceeds
`swap_max_mb` or has grown by more than `swap_growth_max_mb` since the model finished loading (after a swap
stop the agent pauses 30 minutes). The first positive answer sends SIGTERM to the model server at
once (journal event `stop_detected`), so memory is freed while the harness and the queue are still being
tidied up. The reason is recorded by the check that said yes, from the reading it used: swap that
sits right at the limit is under it again a second later, and a second reading would find nothing
to report and skip the memory pause.

Memory stops (swap, slow generation, a load abandoned for swap) are counted. A task that reaches
Done, Needs review or Failed resets the count; at `memory_stops_max` in a row (default 3) the loop
writes `memory_backoff` and the guard's answer becomes "stopped for tonight: memory ran short N
times in a row" until the sensors show input more recent than that moment, a "Start working now"
request arrives, or 18 hours pass. The count lives in the process: an agent restart clears it.

To see afterwards whose memory was in the way, the loop journals `memory_top` (the processes with
the largest footprint and how much of it is compressed) once the model has loaded and as soon as a
stop is known. `idle_agent/memtop.py` starts `top` and a thread reads it, so neither the task nor
the freeing of memory waits; a failure only means an empty list. The same poll refreshes `status.json` every 30 seconds as a heartbeat.

## The guard

`guard.can_start()` returns yes only when there is no reason against. The reasons:

| Condition | Source | When unknown |
|---|---|---|
| the user is active: last input less than `idle_min` minutes ago (`idle_night_min` inside the night window) | `ioreg -c IOHIDSystem` → `HIDIdleTime` | no start |
| on battery power | `pmset -g batt` | no start |
| Low Power Mode is on | `pmset -g` → `lowpowermode` | allowed |
| lid closed | `ioreg -r -k AppleClamshellState` | informational only: does not block (a closed Mac that stays awake was kept awake on purpose) |
| thermal alarm: a thermal or performance warning is recorded, or the CPU speed limit is below 100 | `pmset -g therm` | no start |
| swap above `swap_max_mb` | `sysctl -n vm.swapusage` | no start |
| another `llama-server` is running (any process matching that name which is not the agent's own running server) | `pgrep -f llama-server` | no start |
| "Skip tonight" is active | the file `DONT_START`, until the end of the next night window | — |

Unknown values fail safe, with the one exception noted. For the lid, "unknown" means that `ioreg`
itself could not be run or exited with an error. A Mac that reports no clamshell state at all (a
desktop: there is no lid) counts as open.

The night window (`night_start`–`night_end`) may cross midnight. "Skip tonight" lapses by
itself at the first `night_end` after it was set: the agent removes the file and writes
`dont_start_expired` in the journal.

While an `idle-agent run-task` is in progress it holds `<data_dir>/run-task.lock` (its pid). The loop
checks the lock before anything else at every step: if a live process holds it, the loop does not
start work and does not write `status.json`, which the manual run keeps up to date itself. A lock
whose process is gone is removed. `run-task` in turn refuses to start while the loop is in the
middle of a task.

Free memory (`memory_pressure`) is read and shown but does not decide anything; swap does.

With "Start working now" the first condition is skipped and `DONT_START` is ignored; all the others still
apply. "Stop working" overrides everything with "stopped by hand" until the agent sees user input less
than 60 seconds old.

## One task, end to end

`execution/run_task.py`:

1. **Can it start?** The task type's `problems()` (folder missing, instructions empty…) → `Failed`
   at once.
2. **Working copy.** If a resume record exists and its copy is still there, reuse it. Otherwise
   create one under `<work_dir>/<id>/`:
   - code types (`tests`, `docs`): `git worktree add -b idle-agent/<id>-<slug> <work_dir>/<id>/work
     <HEAD commit>` in the original repository. Refused if the folder is not a repository, has no
     commits, or has a merge, rebase, cherry-pick or revert in progress;
   - other types: an empty folder `<work_dir>/<id>/work`. Inputs are only read, in place.
   - `generic`: the same folder is the model's **workspace**. The type's `populate()` hook fills it
     once per attempt with a copy of `--folder`, if given (`execution/seed.py`: heavy directories
     skipped, `.git` copied without remotes, 2 GB cap), and records the starting state in
     `<work_dir>/<id>/work.start.json`, outside what the model can write. At every run of the harness its
     `environment()` hook adds the variables of `execution/toolenv.py` to the clean environment, so
     package managers keep caches and configuration in `work/.idle-agent-tools`.

   The first free name is used (`work`, `work-2`, …), so nothing is overwritten. A resume record is
   saved immediately. A `generic` attempt that follows a failed check skips this step: it finds the
   record left by the previous attempt and works in the same copy, with a new session
   (`continuation` journal event).
3. **Sandbox profile**, written next to the copy (`<work_dir>/<id>/work.sb`): writable are the
   copy, the harness's home folder (`<data_dir>/openhands/home`) and this task's session folder
   (`<data_dir>/openhands/sessions/<id>`); denied are the secrets and the Notion token; the only
   reachable localhost port is the model's. See [security.md](security.md).
4. **Prompt** from the task type (saved in the journal), or the fixed "continue from where you left
   off" prompt on a resume. When the attempt continues in the copy of a failed one, the type's
   prompt is preceded by why that attempt did not pass and "continue from what is there".
5. **The harness**, inside `sandbox-exec`, with a clean environment:

   ```
   sandbox-exec -f <profile> <data_dir>/openhands/venv/bin/python -I idle_agent/runner/openhands_runner.py
   ```

   No flags are passed. The request (prompt, session id, working folder, model settings, compaction
   threshold) is one JSON object on the runner's stdin; the events come back as JSON lines on its
   stdout. The tools given to the model are a persistent `terminal` (a bash shell), `file_editor` and
   `finish`, with a short system prompt of ours.

   On a resume, before the harness starts, the KV checkpoint of the task is restored into the server (below).
   Its JSON event stream is copied to the journal and parsed live: tool calls (steps), tokens, the
   context size, compactions, the last text. The run is ended from outside when `task_limit_min` (if set)
   passes, when a loop is detected (same tool call `loop_in_a_row` times in a row or `loop_total`
   times in all), when the loop says stop, when the model generates too slowly (below), or when a tool call
   outlived both `tool_call_max_min` and the kill of its own processes (`toolwatch.py`: normally only the
   tool's processes are killed and the harness goes on). Ending means killing the whole process group and any
   descendant that left it, with SIGTERM and then SIGKILL after 5 seconds.
6. **Stopped from outside** → the task goes back to `Queued`, attempts unchanged, the record keeps
   the seconds spent. End of this run. **Stopped for slow generation** → exactly the same, plus a
   `slow_generation` journal event and a call back to the loop, which unloads the model and pauses.
7. Otherwise the record moves to phase `check`, and — unless the user has come back in the
   meantime — the attempt is counted and the **check** of the task type runs. Checks that execute
   model-written code (the test command) run it inside the same sandbox.
8. For code types a passed check is followed by a **commit** on the task branch, made by the
   executor (the model cannot: the repository's `.git` is read-only in the sandbox). Exactly the files the
   check saw are committed; if running the check changed the set of files, the task does not pass.
   Git is always called with hooks and fsmonitor disabled and with explicit `--git-dir` and
   `--work-tree`, because the `.git` file inside the worktree is writable by the model and is not
   trusted.
9. **New state**: passed → `Done` or `Needs review`; failed with attempts left → `Queued`; failed
   otherwise → `Failed`. The outcome text and the result (branch or file) are stored in the queue.

## The slow-generation stop

A model under memory pressure does not fail: its weights are memory-mapped, macOS pages them out,
and generation drops from 10–16 tokens per second to well under one. The swap limits catch most of
these cases, but not all (swap can stay flat while pages are simply dropped and re-read from the
file), so the speed itself is watched.

The stream parser (`execution/stream.py`) timestamps every generation delta of the assistant message
being written: the runner's `delta` events (`kind` `text`, `thinking` or `tool`), one per streamed
chunk, about one per token. `run_harness` polls the parser ten times a
second with the clock — a stalled model sends no line at all, so the check cannot be driven by the
events. The run ends with reason `slow` when, for the message in progress, at least `slow_window_s`
seconds have passed since its first delta and fewer than `min_generation_tps × slow_window_s`
deltas arrived in the last `slow_window_s` seconds.

What never counts: prefill (between the start of a message and its first delta there is nothing to
measure, however long it lasts), tools running (the counters are cleared at each `message` and
`tool_start` event), and the first `slow_window_s` seconds of a message.

`run_task` treats `slow` like a stop from outside: `Queued`, attempts unchanged, resume record kept.
The loop gets SIGTERM to the model server at once, writes `interruption` with the reason
`slow generation (X tok/s)`, and applies the same 30-minute pause as after a swap stop. With
`idle-agent run-task` the task is requeued and the command ends (the model is always stopped at the
end of a manual run).

## Resume records

`<data_dir>/resume/<task id>.json` describes the attempt in progress:

| Field | Meaning |
|---|---|
| `task` | the task id |
| `session` | the harness session id (a UUID) of this attempt |
| `workcopy` | where the copy is, and for git copies the repository, branch and base commit |
| `phase` | `work` while the model works, `check` once the harness has ended and the check has not run |
| `seconds` | model time already spent in this attempt |
| `interruptions` | how many times it was interrupted |
| `harness_end` | how the harness ended, kept for the check when `phase` is `check` |

It is written as soon as the working copy exists and removed when the attempt is counted or the task
turns out not to be runnable. Because it is on disk, a crash or a reboot resumes exactly like "the
user came back". On resume:

- copy still there and saved conversation found → same copy, same session, the resume prompt, time limit
  (only if `task_limit_min` is set) = the limit minus `seconds`, with a floor; the KV checkpoint, if there is one, is
  restored first. Completed steps are kept. A tool call that was running when the task was interrupted
  has no result, and it is not run again by itself: the runner closes it as failed, and the model
  decides what to do next;
- copy there but saved conversation missing → the original prompt again, on the same copy;
- copy gone → a new attempt from scratch;
- record left by a failed check of a `generic` task (`pending`) → same copy, a new session, the
  type's prompt preceded by the reason of the failure; not counted as an interruption;
- `phase` = `check` → the harness is not run, only the check.

At startup the loop also puts back to `Queued` every task it finds `Running`: that state can only be
left over from a run that died.

## KV checkpoints

`execution/kv.py`, llama.cpp only; `model.kv_resume` is `"auto"` by default: on when the
executable of `server_cmd` is called `llama-server`. A resumed conversation is
replayed by the SDK from its saved files, and a model that was just started has an empty KV cache: it would
process the whole conversation again before writing its first new token. llama-server can save and
restore the state of a slot:

```
POST <server_url>/slots/0?action=save      {"filename": "<id>.tmp.bin"}   → {"n_saved": tokens, …}
POST <server_url>/slots/0?action=restore   {"filename": "<id>.bin"}       → {"n_restored": tokens, …}
```

Files live in the server's `--slot-save-path`, which `wiring.py` appends to `model.server_cmd` as
`<data_dir>/kv` (unless the command already names one, which is then used).

- **Save.** `run_harness` owns a `Checkpointer` and ticks it at each 2-second stop poll that answered
  "go on" — so a save is never started once a stop was seen. A save is due when
  `kv_save_interval_s` has passed since the last one (or since the harness started) **and** the conversation
  — its size at the last model call, from the usage the runner reports; llama-server's `GET /slots` reports no token
  count — has grown by `kv_min_new_tokens` since the last successful save (`n_saved`, or the
  `n_restored` of the checkpoint this run started from). Reading 8,000 tokens takes the model about
  a minute; writing a large checkpoint takes as long and wears the SSD, so smaller steps are not
  worth saving. The request runs in a background thread, one at a time: the
  server defers a save while the slot is generating and performs it when the slot is free, so the
  request can stay open for a whole model answer, and the stop poll must not wait for it. The server
  writes `<id>.tmp.bin`; only after a 2xx answer with `n_saved` > 0 is the file renamed to
  `<id>.bin` (`os.replace`, atomic), so the real name never holds a half-written file — a server
  killed mid-save leaves at most a `.tmp.bin`, which is deleted. When the harness ends, a save still in
  flight is discarded on completion. Journal: `kv_saved` (tokens, MB, seconds of the whole request, `write_ms` of the save
  alone), `kv_save_failed`,
  `kv_save_skipped` (disk limit, once per run).
- **Restore.** In `run_task`, when the attempt is resumed in phase `work`, the saved conversation exists
  and `<id>.bin` exists: one restore request before the harness starts. Journal: `kv_restored` (tokens,
  seconds) or `kv_restore_failed`; a file the server refuses is deleted. Either way the harness starts: the
  server reuses whatever prefix of the conversation is in the slot and processes the rest.
- **Delete.** With the resume record: when the attempt is counted, when the harness ended and only the check
  is left, when the task cannot run, when a new attempt starts, and on `idle-agent cancel`. At
  startup and before every model load the loop removes the files of tasks that are not `Queued` or
  `Running` (`kv_removed`); in a `--slot-save-path` of your
  own, only files named after a task known to be finished are touched.
- **Off** when `model.kv_resume` is false, when it is `"auto"` and the server is not `llama-server`,
  or when `server_cmd` has `-np`/`--parallel` above 1 (a
  checkpoint is one slot, and the agent uses slot 0).

Because the save and the restore are in `run_harness` and `run_task`, `idle-agent run-task` gets them
exactly like the loop. Measurements are in [performance.md](performance.md#kv-checkpoints).

## Compaction

The harness keeps the whole conversation in the model's context. When fewer than *reserve* tokens are
free (the threshold is `context_window` minus the reserve), the SDK's summarising condenser
(`LLMSummarizingCondenser`, a subclass in the runner that reports each compaction) has the same model
summarise the older part, and the work goes on at about half the threshold. The reserve is derived from
`model.context_window` (30%) or set explicitly, and the runner receives the threshold in its request.
The reasoning for the minimum reserve (`max_tokens` + about 10,000 tokens for one truncated tool result,
which is cut at 30,000 characters) is in [configuration.md](configuration.md#compaction).

The stream parser counts successful and failed compactions; they go to the journal as a
`compaction` event with the last context size. A resumed conversation is replayed from its saved
files, and compacted if needed.

## Leftovers

The model server and the harness are started in their own sessions (process groups) so that they can be
killed as a group. The price is that they survive the agent if it dies hard (SIGKILL, a crash). So:

- each is recorded while alive in `<data_dir>/pid/server.pid` and `pid/harness.pid`. The server's file
  also stores its full command line;
- when the loop starts, and again when it exits, every recorded process that is still alive is
  killed — but only after checking that its command line still looks like ours (the recorded command
  line, or `llama-server`; for the harness: `openhands_runner` or `sandbox-exec`), because the system reuses pids.

This is what guarantees that the model does not stay in memory when the agent is gone.

## Frozen apps

Optional (`freeze_apps`); the reasons and the list of what is never frozen are in
[design.md §4-bis](design.md#4-bis-freezing-the-users-apps).

```
step(): guard says yes, a task is waiting, the model is not loaded
   │
   ▼
Freezer.freeze(idle_s)                         skipped if input < 15 s ago
   1. thaw whatever an earlier freeze left
   2. take frozen.lock
   3. snapshot: ps, lsappinfo, event taps, power assertions      ─► select.plan(): apps to freeze,
      never-freeze rules: built in + freeze_never + freeze-never.json          apps left, and why
   4. write frozen.json (pid, start time, app of every process), fsync
   5. start the watchdog in its own session, wait for its marker   ── no watchdog: undo, no freeze
   6. SIGSTOP every recorded process whose start time still matches, parents first
   7. record and stop helpers born meanwhile
   │
   ▼
model server starts, tasks run          status.json "freeze.frozen" lists the apps
   │
   ▼  thaw(reason): take the lock, SIGCONT recorded processes (start time checked), repeat for
      any still stopped, remove frozen.json, journal "thaw"
```

Who calls `thaw`:

| Caller | When |
|---|---|
| `Agent._should_stop` | input seen by the 2-second poll (also under Start working now, where the work continues), **Stop working**, the user back at the full sensor sweep; before the model is told to stop |
| `Agent._shutdown` | every end of a session (queue empty, guard says no, failed start, loop error), after the model has exited |
| `Agent.step` | every idle step |
| `Agent.run` | at startup (`recover`), in the `finally` of the loop before the model is stopped, and at interpreter exit (`atexit`) |
| the watchdog | every second: input within 5 s, the freezing process gone, `status.json` older than 10 minutes; also when it receives SIGTERM, SIGINT or SIGHUP |
| `idle-agent thaw` | by hand |

`thaw` with no state file is one `stat` call, so it is called freely. All callers go through the
same function and the same lock; a second thaw finds no file and does nothing.

The watchdog is `python -m idle_agent.freeze.watchdog DATA_DIR FREEZE_ID OWNER_PID STATUS_FILE`,
started with `start_new_session` so that it is outside the agent's process group and survives it. It
is bound to one freeze by its id and exits when `frozen.json` is gone or carries another id.

## Notion sync and rate limits

With `notion.data_source_id` and a token, the queue is a `NotionQueue` around the local SQLite file
(the *mirror*). All reads come from the mirror.

- **Adding** a task creates the page in Notion first, then writes the mirror. If Notion is down the
  task is stored locally and marked *pending*.
- **Updating** a task writes the mirror, marks it pending, and tries to send it. On failure it stays
  pending. The pending set is persisted in `<data_dir>/notion-pending.json`; the file is re-read and
  merged before every save and every push, so an `idle-agent add` typed while the loop is running
  (two processes, one file) is not lost.
- **Sync** happens when the loop asks for the next task, at most once every 60 seconds: first push
  every pending task, then pull every page whose state is `Queued` (paginated, 100 per request).
  Local pending changes win over what Notion says. Then every task that is `Queued` locally but was
  not in the answer is re-read one by one: it was cancelled or edited in Notion, and its state is
  copied over.
- A page with an unknown state, with no type, or without an id, is skipped with a warning in `agent.log`. A page
  with an unknown type (a type removed since, an option added by hand) is read: if it is queued the
  task fails with a clear outcome, and its Type is left as it is in Notion.
- If the pull fails the loop works from the mirror and tries again a minute later.

Since the sync only runs when the agent is allowed to work, a row added in Notion during the day
shows up in `idle-agent list` when the agent next looks for work.

The client (`NotionClient`, plain `urllib`) sends `Notion-Version: 2026-12-01` and retries up to 5
times on network errors, HTTP 429, 529 and any 5xx: it waits the `Retry-After` the server asks for,
otherwise an exponential backoff from 0.5 s up to 60 s with jitter. Other 4xx errors are not
retried. Long texts are split into rich-text chunks of at most 2000 UTF-16 units, 100 chunks at
most. In normal operation the agent makes one query per minute while working and two or three
writes per task, far below Notion's limit of about 3 requests per second.

## Status and control files

The agent and the app share only the data directory. The agent writes `status.json` atomically
(temporary file, then rename) at every change of phase and at least every 30 seconds while working;
the app reads it every 2 seconds. The app creates and removes `STOP_NOW`, `START_NOW` and
`DONT_START`; the agent reads them, removes the first two when they are consumed and the third when
it lapses. The agent also writes the model's speed (`tokens_per_s`) there while a task runs, and
under `freeze` the never-freeze lists and the apps frozen now; the app writes its own never-freeze
list to `freeze-never.json`. The exact format is in [contract.md](contract.md).

## Morning report

At every step the loop calls the reporter. It publishes when the local hour is `night_end` (default
07:00) or later and outside the night window, no
report was made today, and the journal shows work since the previous report (a task finished or
requeued, or the model was running). The facts are collected from the journal events in that window
and from the queue; the text is rendered by code. The date of the last report is kept in
`<data_dir>/report_state.json`.

## The data directory

Default `~/.local/share/mac-idle-llm-agent` (`data_dir`):

```
queue.sqlite                 the queue (the mirror, when Notion is on)
notion-pending.json          task ids whose changes still have to be sent to Notion
status.json                  current state, for the app
STOP_NOW  START_NOW  DONT_START     control files (exist only while active)
freeze-never.json            the menu bar app's never-freeze list (written by the app only)
frozen.json                  apps frozen right now: pids and start times (exists only while frozen)
frozen.lock  frozen.watchdog lock around freeze and thaw; marker of the running watchdog
report_state.json            when the last morning report was made
pid/
  server.pid  harness.pid    running children, for cleanup after a crash
resume/
  <id>.json                  attempt in progress of a task
kv/
  <id>.bin                   KV checkpoint of that attempt (gigabytes; deleted with the record)
openhands/
  venv/                      the OpenHands SDK's Python environment (about 530 MB; install.sh builds it)
  home/                      the SDK's home folder, instead of ~/.openhands (which is never read)
  sessions/
    <id>/                    the SDK's saved conversation of a task (used to resume)
proactive/
  YYYY-MM-DD-failures.md     input prepared for a self_improvement task
lessons/
  <task id>-<n>.md           one lesson: front matter (id, type, created, source_task), the text,
                             the reason. Written on `review --accept`, removed only by the user
journal/
  YYYY-MM-DD.jsonl           events
  agent.log                  Python log
  launchd.out.log  launchd.err.log
  freeze-watchdog.log        output of the freeze watchdog (normally empty)
  server/YYYY-MM-DD.log      model server output
  tasks/<id>/                prompt-N.txt, harness-N.jsonl, harness-N.err, check-N.txt
  tasks/reports/YYYY-MM-DD.md    morning reports
```

The folders `pi-agent/` and `pi-sessions/` of an earlier install (the pi harness) are no longer used and
can be deleted.

The work directory, default `~/idle-agent-work` (`work_dir`):

```
<id>/
  work/                      the working copy: a git worktree, or a folder with the result file
  work.sb                    the sandbox profile of the last run
  work.snapshot.json         snapshot of the inspected folder (cleanup: before the work; memory: renewed around every run of the harness)
  work.factcheck.json        the fact check of the notes (memory), kept where the model cannot write
  work-2/ …                  the copy of a second attempt (not for generic: it continues in work/)
```

Elsewhere:

```
~/.config/mac-idle-llm-agent/config.json       configuration
~/.config/mac-idle-llm-agent/notion_token      Notion token (optional, chmod 600)
~/.local/bin/idle-agent                        the command (a wrapper around the checkout)
/Applications/IdleAgent.app                    the app (or ~/Applications)
~/Library/LaunchAgents/io.github.mac-idle-llm-agent.agent.plist
~/Library/LaunchAgents/io.github.mac-idle-llm-agent.app.plist
```
