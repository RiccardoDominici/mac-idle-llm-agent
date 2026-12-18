# Design and requirements

This is the base document of the project: the goals, the constraints, and the decisions with their
reasons. A change in behaviour should be checked against it, and if a requirement changes it is
changed here first.

The section numbers are stable. Comments in the code cite them (as `docs/design.md §N`), so do
not renumber.

For how to install and use the agent, start from the [README](../README.md).

## 1. Goal

An autonomous agent that uses a **local** LLM (llama.cpp's `llama-server` driven by the
[OpenHands Software Agent SDK](https://docs.openhands.dev/sdk) as its harness) **only while the
owner of the Mac is not using it** — at night, or whenever they are away. During that time it:

- runs the tasks that people or other programs have put in a **queue**;
- when the queue is empty at night, gives itself a few small **proactive** maintenance tasks.

The expectations are deliberately low. A model that fits on a laptop is slow and often wrong: it
loops, it loses the thread on long specifications, it reports success when there is none. The system
is therefore built so that **every error of the model is harmless**: it works on copies, inside a
sandbox, and nothing counts as done unless a deterministic check written in ordinary code says so.

## 2. Constraints of the machine

- A laptop has room for **one heavy model at a time**. The agent never starts a second one and
  refuses to start if another `llama-server` is already running.
- The model competes for memory with everything else on the Mac. Other programs have priority: the
  agent never quits, kills or reconfigures them. The one thing it may do, only if `freeze_apps` is
  turned on, is pause the user's apps while it works and resume them exactly as they were (§4-bis). It does not start, and it stops while working, when the
  swap in use exceeds `swap_max_mb`.
- Local generation is slow. As an example of the order of magnitude: a ~35B-parameter
  mixture-of-experts model, heavily quantised, with a 64K context on a 16 GB M1 writes about
  9–11 tokens per second, takes about 20 s to start warm and a few minutes cold. Tasks must
  therefore be small, and time limits generous.
- A small model succeeds on most small, well-specified tasks, not all. It can repeat the same action
  forever. The executor must detect this and stop.
- Work happens only with the charger connected. The lid does not matter: a Mac kept awake with the
  lid closed was set up that way on purpose (one that sleeps never runs anything); heat is covered
  by the thermal check.

## 3. The queue

- The queue is a **local SQLite file**. It is always there and it is enough on its own.
- Optionally the queue is **mirrored to a Notion database**, so that tasks can be added and results
  read from a phone or by other tools. Fields: title, type, instructions, folder, priority, state,
  requested by, outcome, duration, result (git branch or file), attempts, proactive.
- States: Queued → Running → Done / Needs review / Failed, plus Cancelled.
- **Anyone** can add a task: with `idle-agent add …` on the Mac, or by adding a row in Notion.
- There is only **one consumer** (the agent), so there are no concurrent-access problems to solve.
- With Notion, the local file is the mirror that the agent actually reads. If Notion does not
  answer, the agent works on what it has already downloaded and pushes its changes later.
- Notion's rate limits (about 3 requests per second per integration; HTTP 429 with `Retry-After`)
  must be respected with a wide margin: at most one sync per minute plus a few writes per task, and
  backoff on 429.
- The Notion token lives **only on the Mac**, in a file with permissions 600. It is never in the
  repository, never in the environment of the model's processes, never readable from the sandbox.

## 4. When it works (the guard)

A LaunchAgent keeps the main loop running in the user's session; the loop asks the guard about once
a minute. The model may start only if **all** of these are true:

- the user is away: no keyboard or mouse input for `idle_min` minutes (default 30), **or** it is
  night (`night_start`–`night_end`, default 01:00–07:00; the window may cross midnight) and there has been no input for
  `idle_night_min` minutes (default 5);
- the Mac is on AC power, Low Power Mode is off, the lid is open (a Mac without a lid counts as
  open), no thermal warning is recorded;
- swap in use is at most `swap_max_mb` (default 12000 MB);
- no other `llama-server` is running, and "Skip tonight" is not set (it lapses by itself at
  the end of the next night window).

A sensor that cannot be read counts as "not satisfied" (fail safe).

When it starts, it launches the model server and keeps the Mac awake only while that server lives
(`caffeinate -i -w <pid>`). When the user comes back, it stops the harness and the server **within a few
seconds**, which frees the memory, and puts the interrupted task back in the queue without counting
an attempt.

The model must never stay loaded when the agent is gone: processes are recorded in pid files and
whatever a crashed run left behind is killed at the next start.

## 4-bis. Freezing the user's apps

Off by default (`freeze_apps`). Code: `idle_agent/freeze/`.

**The problem.** On a 16 GB Mac the model needs about 11 GB. A browser, a few Electron apps and a
chat client left open keep touching their memory all night (timers, garbage collection, page
refreshes), so macOS keeps moving pages between them and the model. Measured on a real night: 8.7 to
11 GB of swap, 3 tokens per second instead of 15, prompt reading ten times slower.

**The decision.** Right before the model is loaded, the agent sends `SIGSTOP` to the user's GUI
apps. A stopped process touches nothing, so its memory goes cold, is paged out once and stays out.
When the work ends, or at the first key press or mouse move, the apps get `SIGCONT` and go on
exactly where they were: nothing is quit, no window is closed, no state is lost. Only signals to the
user's own processes: no `sudo`, no system setting.

**What is frozen.** Only app bundles under `/Applications`, `~/Applications` and
`/System/Applications`, owned by the user, registered as a regular (Dock) app, started by launchd;
each as a whole: the main process, its helpers (renderer and GPU processes), its XPC services.
Everything else on the Mac is not even a candidate. Every doubt keeps an app running:

| Left running | Why |
|---|---|
| the built-in never-freeze list: the agent's own menu bar app, the model server and the harness; Docker, OrbStack and virtual machines; terminal emulators and shells; Claude and Claude Code, OpenCode; VS Code, Cursor, Zed, Xcode, JetBrains IDEs; password managers; fan-control and keep-awake tools; VPN and remote-access apps | they run the user's jobs overnight, or the Mac depends on them (a frozen fan-control app would leave the fans where they were while the model heats the Mac). It cannot be switched off |
| `freeze_never` in the configuration, and the menu bar app's own list | the user's choice |
| an app one of whose own processes (inside its bundle) matches any of those lists | the app is, or contains, a protected program |
| inside a frozen app: a helper that belongs to a protected program, with whatever it started | e.g. the native-messaging host of Claude's extension, run by the browser: the helper keeps running, the browser is frozen. A Claude session that drives the browser overnight would stall until the thaw: if you do that, put the browser in `freeze_never` |
| an app that runs programs from outside app bundles and the system (a shell, `node`, `python`) | it is hosting a job |
| menu bar and background apps (no Dock icon), unless named in `freeze_also` | they are small, and many are utilities the Mac relies on |
| an app owning an active event tap | the window server waits for it on every key press: stopped, it would hold up the keyboard just as the user returns |
| an app holding a power assertion | it is playing audio, in a call, downloading |
| an app already stopped by something else | thawing would resume what somebody else paused |
| app extensions (`.appex`: widgets, share and intent extensions) | they serve the system, not their app |

If the list of GUI apps, the event taps or the power assertions cannot be read, nothing is frozen.
`idle-agent freeze --dry-run` shows the decision for every running app.

**Thaw guarantees.** Being left with frozen apps is the failure this feature must never have, so
thawing does not depend on any single process:

1. *The state file first.* Every process is written to `<data_dir>/frozen.json` with its pid and
   start time, synced to disk, **before** the first `SIGSTOP`. Only recorded processes are ever
   continued, and only if the start time still matches (pids are reused). `SIGCONT` is repeated for
   any process still seen stopped (five rounds; one that never responds is reported as
   `still_stopped`), then the file is removed. Freeze and thaw take a file lock, so a thaw
   can never land in the middle of a freeze.
2. *The agent* thaws on every way out of a working session: user input (checked every 2 s, before
   the slower steps of stopping the model: the user is waiting), **Stop working**, the end of the
   session, a failed model start, any exception in the loop, `SIGTERM`/`SIGINT`, normal exit, and
   every idle step. At startup it thaws whatever a previous run left in the state file.
3. *The watchdog*: a small separate process, one per freeze, started in its own session **before**
   the first `SIGSTOP` (if it does not start, nothing is frozen). Every second it checks, on its
   own: was there keyboard or mouse input? is the process that froze still alive? was `status.json`
   rewritten in the last 10 minutes? Any "no" thaws. So the apps come back within about two seconds
   of input even while the agent is busy in a long call (a Notion sync, stopping the model), and
   they come back if the agent is killed with `SIGKILL` or hangs. Asked to quit, the watchdog thaws
   first. It exits when the state file is gone.
4. *The user*: `idle-agent thaw` continues everything in the state file, at any time, even with a
   broken configuration; `idle-agent doctor` fails when processes are recorded as frozen while the
   agent is idle.

A detached process was preferred to a second launchd job because it needs no installation step,
exists only while something is frozen, and is tied to one freeze by its id. What remains uncovered
is the agent and the watchdog both dying at the same instant: then launchd restarts the agent
(`KeepAlive`, within a minute) and its startup thaws. A reboot or a logout ends the frozen processes
with everything else.

**When.** Once per model load, after the guard said yes and right before the server starts. Not if
the last input was less than 15 seconds ago: the user is there, and the freeze would be undone at
once. Under **Start working now** and `run-task` the same rule applies; if apps were frozen, the first input
thaws them while the work goes on, and they are not frozen again in that session. Apps opened after
the freeze are left alone. When the stop is for memory pressure (swap, slow generation) the apps are
thawed after the model has exited, not before, so that they do not wake into a Mac that is still
short of memory.

**Risks, accepted.**

- *Network apps reconnect.* A chat client, a mail client or a browser tab frozen for hours has lost
  its connections; on thaw it reconnects, and messages arrive then, not during the night. Anything
  that must stay reachable belongs in `freeze_never`.
- *The first use after the thaw is slower.* The apps' memory was paged out; it comes back when they
  touch it. This is the same cost as today, paid once at the return instead of all night.
- *A frozen app holds up whoever talks to it.* Another program that sends it an Apple event, asks it
  for the clipboard it owns, or waits on a pipe to it, waits until the thaw. This is why apps that
  host or serve other programs are on the never-freeze side, and why the list errs on the long side.
- *A frozen app looks hung.* If the screen is looked at without touching the Mac, frozen apps show
  as "not responding". Any input thaws them.
- *Helpers of a frozen app are not restarted by anyone,* but an app that watches its own helpers
  with timers may, on thaw, decide one was unresponsive and restart it (Chromium does this for a
  hung renderer: the tab reloads).
- *Not everything can be frozen.* Safari's web content processes are system XPC services outside the
  app bundle and stay running; so does every app on the lists above. The freeze reduces the
  pressure, it does not remove it; the swap limits and the slow-generation stop still apply.
- *Crash safety* rests on the four layers above; the residual case is named there.

## 5. Running a task

- One task at a time.
- Every task works on a **copy**, never on the original: a git worktree on a new branch
  `idle-agent/<id>-<slug>` for code tasks, an empty folder under `work_dir` for the others.
- The harness (the OpenHands SDK, run by `idle_agent/runner/openhands_runner.py`) runs
  non-interactively, with the configured thinking level (`model.thinking`, off by default) and only
  the tools the model is given: a shell, a file editor and `finish`. Without user, public or project
  skills, SDK memory, tracing or a download of the price list. Its home folder is the agent's own;
  the user's own `~/.openhands` is never read. (Until December 2026 the harness was the pi coding
  agent; the design above did not change with it.)
- **macOS sandbox** (`sandbox-exec`): writes are allowed only in the working copy and in temporary
  folders; reading secrets is denied (SSH and cloud keys, keychains, shell startup files, `.env`
  files, the Notion token, browser and mail data, and more — see [security.md](security.md)). All
  localhost ports except the model's are blocked, and so is the Docker socket.
  One exception to the read denials: a `memory` task may read its own source (the folder of notes
  or the single file), which is often inside a hidden folder such as `~/.claude`; without it the
  model wrote proposals about notes it could not open. Only that path, reading only, `.env` files
  still denied; a source that is a hidden path or contains one makes the task fail unopened.
- **The network is allowed** (web research, documentation), with these mitigations: no keys in the
  environment of the harness; text from the web is declared untrusted in every prompt; no task type involves
  sending data anywhere.
- No time limit by default (`task_limit_min: 0`): a slow Mac or a large folder may need the whole
  night, and a limit failed good work on a night with memory pressure. What stops a run is a loop,
  slow generation, memory, the user, or an optional `task_limit_min`. The run is stopped as a loop when the same tool call (same name, same
  arguments) is made `loop_in_a_row` times in a row or `loop_total` times overall. The whole process
  group is killed.
- One tool call may run for `tool_call_max_min` minutes (default 20, 0 = no limit). While a tool runs
  the stream is silent, so nothing above can see a command that never returns, and it would hold the
  model in memory for the rest of the night. Past the limit only what the tool started is killed —
  the descendants of this run of the harness, never the harness, never the model server — and the
  shell the command runs in, so that the harness reports a failed command and the model goes on, in
  a new shell. If the call is still running five minutes later (a tool inside the harness, nothing to
  kill), the run of the harness is ended: one attempt, and the check runs. Every tool call is
  journaled when it starts, and every prompt states the limit and forbids searching the whole home
  folder.
- A model that generates slower than `min_generation_tps` tokens per second (default 1) for
  `slow_window_s` seconds (default 120) is thrashing under memory pressure. The run is stopped, the
  task is requeued as after an interruption (no attempt counted, it resumes), the model is unloaded
  and the agent pauses 30 minutes, as after a swap stop. Reading the prompt (prefill) and running
  tools never count as slow.
- Memory stops that repeat with nothing finished in between are not retried for ever: after
  `memory_stops_max` in a row (default 3) the agent stops trying until the user has used the Mac
  again, asks with "Start working now", or 18 hours have passed.
- After the harness, the **automatic check** of the task type runs: deterministic, never the model's own
  judgment. Passed → Done or Needs review (with the branch or file). Failed → one more attempt on a
  fresh copy, then Failed with the reason. A `generic` task keeps its copy instead: the next attempt
  continues in the same workspace (§5-bis).
- The check runs whatever way the harness ended (finished, time limit, loop, error): a model that wrote a
  good result and then looped still passes, and the abnormal ending is noted in the outcome.
- **Never**: push, merge, deletions outside the copy, sudo, changes to system settings, to Docker or
  to other programs on the Mac.

## 5-bis. Resume and context window

- **An interrupted task resumes where it stopped**, not from the beginning. This holds when the user
  comes back, for "Stop working", for a crash and for a reboot. The resumed attempt uses the same
  working copy (files already written included) and the same conversation: the SDK reloads it from
  its saved files and the model receives a "continue from where you left off" message. A tool call
  that was running at the interruption is not run again by itself. If `task_limit_min` is set, the limit is reduced
  by the time already spent, with a floor (a third of the limit, at least 5 minutes, at most the
  limit) because a resumed run must first re-read or restore its conversation. If the harness had finished but the check had not run, the resume only runs the
  check. An interruption is not an attempt.
- **The model does not read the conversation again from the start.** With llama.cpp, the server's
  KV cache of the conversation is saved to disk while a task runs and restored before the harness resumes.
  A save happens at most every `model.kv_save_interval_s` (default 300 s) and only when the
  conversation has grown by `model.kv_min_new_tokens` (default 8000): the model re-reads 8,000
  tokens in about a minute, while a full-context checkpoint is about 5 GB and a minute of writing,
  so smaller steps are not worth the pause or the SSD wear. Measured: restoring a
  3,932-token conversation took 0.26 s, and only the 520 tokens after the checkpoint were processed
  again (5.9 s instead of 32 s). A checkpoint is written under a temporary name and renamed when
  complete; it is deleted with the resume record; a failed save or restore is ignored (the
  conversation is simply read again). `model.kv_resume` is `"auto"`: on only when the server
  executable is `llama-server`, so other servers run unchanged.
- The resume record (`<data_dir>/resume/<id>.json`) is written as soon as the copy exists and is
  removed when the attempt is counted. A new attempt after a failed check starts from a new copy and
  a new session.
- **A `generic` attempt that fails its check is continued, not redone**: an implementation can take
  hours, and the usual failure is an ending before the last step (no `REPORT.md`, a loop, a harness
  error), not bad work. For the types with `continue_after_failed_check` the record of the counted
  attempt is replaced by one for the next attempt: same working copy, a NEW session (the old
  conversation may be what went wrong, or near the context limit), the reason of the failure. The
  prompt of that attempt is the original one preceded by "a previous attempt worked in this folder
  and did not pass the check because …: continue from what is there". The start manifest is not
  rewritten, so the check still compares with the state before the first attempt. Nothing is
  written into the workspace by the agent. An interruption of the continued attempt resumes as
  any other (same copy, same new session). If the copy was deleted by hand the task starts over; if the saved conversation is
  missing the original prompt is sent again.
- **Automatic compaction** of the conversation is configured by the agent. When fewer than `reserve`
  tokens of the context window are free, the same model summarises the older part of the conversation
  (the SDK's summarising condenser) and the work goes on. The threshold is checked between one step and
  the next, but after it has been crossed one more answer (`max_tokens`) and one tool result (a result is
  cut at 30,000 characters, about 10,000 tokens) can still arrive, and both must fit. Hence:
  reserve ≥ `max_tokens` + 10,000. By default the reserve is 30% of the context window. Compactions
  are recorded in the journal.

## 6. Task types

| Type | Proactive | From the queue | Automatic check (summary) |
|---|---|---|---|
| `research` | no | yes | answer of a sensible length, a Sources section with at least two valid URLs that answer |
| `tests` | no | yes | only test files changed, at least one new test, the test command passes in the sandbox |
| `docs` | no | yes | only `.py`/`.md` changed, code identical apart from docstrings, something was added |
| `memory` | weekly, per configured source (a folder of notes or one Markdown file) and for the lessons folder | yes | the four sections, real note names, every failed fact-check claim reported, the fact-check numbers equal to the code's, notes not changed by the model |
| `cleanup` | weekly, per configured folder | yes | suggestions name real paths, inspected folder untouched |
| `self_improvement` | nightly, only if something failed in the last 14 days | no | proposals cite real failed task ids; nothing is applied |
| `generic` | no | yes | minimal on purpose: `REPORT.md` written during the task and at least one other file created or changed in the workspace. The model is free inside the workspace (install, build, run, git); the sandbox is the only boundary and nothing it built is verified |

A `summary` type (summarise a file or a folder) existed and was **removed**: a person does the same
in a few minutes, and its check — the key terms of the source must appear in the summary — was not
reliable when the summary was written in another language than the source. Tasks of a type that no
longer exists stay readable in the queue, in the journal and in Notion; one that is still queued
ends as `Failed` with "Task type '…' is no longer supported" (`model.UnknownType`, no handler), and
its type is never written back to Notion.

A "fix this bug" type is **deliberately excluded**: there is no deterministic check for "the bug is
fixed" that a weak model cannot satisfy by accident or by damaging something else.

Decisions:

- queued tasks always come before proactive ones; proactive tasks are created only when the queue is
  empty and only inside the night window (or during a "Start working now" run). An absence during the day
  must not use up the night's work;
- proactive tasks are created one at a time, each when the queue is empty again, and there is **no
  cap per night by default** (decided 2026-12-11; `proactive_max_per_night` still sets one, 0 = none):
  as long as a source is due the agent keeps working, and what stops it is the guard — the night
  window, the user's presence, power, swap, thermal state, the slow-generation stop;
- the sources of the proactive `memory` and `cleanup` tasks are listed in the configuration as
  paths or glob patterns, expanded every night, so that "every project under this folder" can be
  said once (decided 2026-12-11). Wildcards are bounded (`**` = at most three folders) and never
  enter dependency, build or hidden folders;
- sources are visited in a **weekly rotation**: each at most once in 7 days, never-checked first,
  then the one checked longest ago, the two types taking turns. This replaced "memory in the ISO
  week, cleanup on Sunday night", which cannot hold dozens of sources: a round that does not fit
  in a week now just takes longer, and nothing is skipped or starved;
- the `memory` type **tests** the notes before the model reads them (decided 2026-12-11, after
  Hermes Agent's periodic memory review and "sleep-time" consolidation): code extracts the claims
  that can be verified offline — paths, links, commands, age — and verifies them, as the cleanup
  inventory does for a folder. A small model cannot be trusted to notice that a path is gone, but
  it can explain a fact it is handed; and the check can then demand that every failed claim is
  reported and that the numbers are the code's. The extractor is conservative on purpose: a false
  "failed" becomes a mandatory wrong item, so doubtful cases (temporary folders, unmounted volumes,
  placeholders, identifiers that might not be commands) are never failures;
- a single Markdown file (a project's `AGENTS.md`/`CLAUDE.md`) is a valid `memory` source: such
  files are how coding assistants keep a project's instructions and memory. There is nothing to
  merge, so an empty proposal is valid when no claim failed;
- report-only types (`memory`, `cleanup`, `self_improvement`) produce a proposal for a person to
  read. The agent never modifies notes, never deletes files, never changes its own rules;
- the `cleanup` and `memory` checks prove with a before/after snapshot that the inspected folder was
  not touched (the sandbox already forbids it; this is defence in depth). For `memory` the snapshot
  is renewed at the start and at the end of every run of the harness: the notes are the user's, a task can
  wait and resume for days, and only a change made while the model works can be the model's. A
  change between the runs never fails the check; a change during a run fails it only where the
  sandbox profile would have let the model write (the temporary folders). The outcome names what changed
  meanwhile. No snapshot is still a failure;
- `tests` tasks tolerate up to 12 identical tool calls, because re-running the tests after every
  change is normal;
- checks accept the fixed headings in English and in Italian, so the output language can be changed
  without changing the checks.

## 6-bis. Lessons: the agent's own memory

The `self_improvement` type produced proposals that a person read and then had to apply by hand, in
the code. Lessons close that loop without letting the agent change its own rules (decided
2026-12-11, modelled on Hermes Agent's bounded `MEMORY.md` with write approval):

- **write approval is the review**: a proposal becomes a lesson only when the user accepts the task
  with `idle-agent review --accept`. One Markdown note per lesson in `<data_dir>/lessons/`, with a
  front matter (id, type, created, source task);
- **bounded**: the lessons of a task's type are appended to its prompt up to `lessons_max_chars`
  (default 2000 characters), the newest that fit. A context window is small and a prompt full of
  old advice is worse than none; what is left out is recorded in the journal and in the report;
- **the agent never edits lessons**. Only the user removes or rewrites them. The folder is a source
  of the `memory` type like any other, so lessons are fact-checked and consolidation is *proposed*;
- **measured**: for each lesson the journal gives the first-attempt pass rate of its type before
  and after it was created, as counts, with "too few tasks to tell" under 3 on either side. It is
  not an experiment, but it is enough to see a lesson that did nothing, and remove it;
- lessons of a type that no longer exists are ignored (kept on disk, listed as inactive), like the
  old tasks of such a type; a proposal about such a type is not stored at all;
- acceptance is detected in the CLI only. The Notion mirror reads back `Queued` rows only, so a
  review done by changing the state in Notion does not create lessons (see §11).

## 7. Screen saver and menu bar

- A native macOS app (Swift, AppKit, no dependencies). While the agent works and the user is away it
  covers the screens like a screen saver and shows the task in progress and for how long, the tasks
  done and failed in this session, and memory figures.
- When the user returns (mouse or keyboard) it shows "Stopping the agent and freeing memory…" for a
  few seconds, asks the agent to stop, and disappears.
- A dot in the menu bar, always visible, with **Start working now**, **Stop working**, **Skip tonight**.
- **Stop working** stops the model at once and **does not let it restart until the user has been back at
  the keyboard** (input within the last 60 s); then the command counts as used up. Without this rule
  the guard would restart the model a minute later while the user is still away.
- The app and the agent never talk directly: a JSON status file one way, three control files the
  other way ([contract.md](contract.md)). No extra server, no permissions.

### 7-bis. Start working now

- **Start working now** makes the agent work right away, even with the user at the Mac and outside the night
  window, including proactive tasks if the queue is empty. It overrides "Skip tonight". The
  safety checks remain (power, lid, temperature, swap, another `llama-server`).
- It ends by itself when the queue is empty. **Stop working** cancels it. If it cannot start within
  10 minutes it expires, so that the model never starts by surprise long after the click.
- In this mode the screen saver, when the user returns, disappears without stopping the agent.
- Only one visible copy of the app: the build goes to a `.noindex` folder that Spotlight ignores;
  the copy in use is the one in `/Applications` (or `~/Applications`).

## 8. Morning report

Once per morning, at or after the end of the night window (`night_end`, default 07:00), if the agent
has worked since the previous report: a short
Markdown text built from facts only (the journal and the queue, no model) — tasks done, branches and
files to review, failures with their reason, interruptions, peak swap, the lessons with their
before/after counts, errors. It is always saved in
the journal; optionally it is also published as a row of a Notion data source chosen by the user.

## 8-bis. Journal

A place where **everything** the agent does is written, so that when something goes wrong it is
possible to reconstruct what happened, in what order, and why.

- `<data_dir>/journal/YYYY-MM-DD.jsonl`: one event per line with time, event name and data. Guard
  decisions (when they change, plus a reminder every 30 minutes), model start and stop and why, task
  taken, end of the harness, outcome of the check, compactions, resumes, interruptions, errors with the full
  traceback.
- `journal/tasks/<id>/`: all the material of one task — prompts, the harness's complete JSON event
  stream, the check's verdict.
- `journal/server/YYYY-MM-DD.log`: the output of the model server.
- The journal contains no secrets: environment variables are never written, and values that look
  like credentials are masked before reaching the disk.
- `idle-agent journal [--day YYYY-MM-DD] [--task ID]` reads it back in time order.
- Only summaries go to Notion (the task's outcome and the morning report); the journal stays on the
  Mac.

## 9. Phases

1. Queue (local and Notion), executor with sandbox and checks, the first task types, manual runs,
   automated tests. *Done.*
2. Guard, presence detection, screen saver and menu bar, morning report. *Done.*
3. More task types, generic configuration, `doctor` and `notion-setup`. *Done.*
4. After a period of real use: remove the task types that fail too often.

## 10. Development rules

- Modular code, small files, separate responsibilities. Python standard library only; Swift with
  AppKit only.
- Tests (unittest) that are actually run, not only read. Whatever touches the outside world is
  injected, so the loop, the guard and the queue can be tested without a model, a network or Notion.
- Frequent commits whose messages explain the why.
- No secrets and no personal data in the repository.

## 11. Not implemented

Ideas from the original requirements that the code does not have, listed so that nobody assumes
them:

- rotation or compression of old journal files (the journal grows; delete old days by hand);
- a time-share cap for proactive work (only the optional per-night count exists);
- lessons from a review done in Notion: a `self_improvement` task set to Done by hand in Notion is
  not seen by the agent, so its proposals do not become lessons; accept it with the CLI;
- relative paths in the notes of a memory *folder* are not fact-checked (only those of a single
  file, against its project): a note does not say reliably which project it is about;
- a list of contacted web sites in the morning report;
- merging an accepted branch: `idle-agent review ID --accept` only closes the task, the merge is done
  by hand.
