# Agent ↔ menu bar app contract

The Python agent and the Swift menu bar app share one folder, the **data directory** (default
`~/.local/share/mac-idle-llm-agent`, overridden by the `data_dir` config key), and talk in two ways:

- **files in the data directory**, for what the app shows and asks all the time: the status file the
  agent writes, the control files and the never-freeze list the app writes (the sections below);
- **the `idle-agent api` command**, for everything the user manages from the app's window: the queue,
  the configuration, Notion, the lessons, the freezing of apps
  ([JSON API for the app](#json-api-for-the-app), at the end).

For the files the app does not read the configuration: it uses the environment variable
`IDLE_AGENT_DATA_DIR`, else the default. `install.sh` resolves `data_dir` and sets that variable in the
app's LaunchAgent, so after changing `data_dir` the install script must be run again.

## Status file: `<data_dir>/status.json`

Written atomically by the agent (temp file + rename), only read by the app. Every key is always
present.

```json
{
  "phase": "idle" | "starting" | "working" | "stopping",
  "task": null | {"id": "a1b2c3d4", "title": "…", "type": "research", "started": "2026-12-09T03:10:00+00:00"},
  "session": {"started": "ISO-8601" | null, "done": 0, "failed": 0},
  "memory": {"free_pct": 63 | null, "swap_mb": 2100 | null},
  "tokens_per_s": 9.8 | null,
  "message": "human-readable line, English",
  "manual": false,
  "queue_url": "https://www.notion.so/… or empty string",
  "freeze": {"enabled": false, "builtin_never": ["…"], "config_never": ["…"], "frozen": ["…"]},
  "updated": "ISO-8601"
}
```

- `manual` is true while a "Start working now" run is active: the screen saver must then NOT stop the agent
  when the user comes back.
- The app treats a status older than 180 s as "agent not running". The agent rewrites the file at
  every change of phase and at least every 30 s while a task runs.
- `tokens_per_s` is the rolling generation speed of the running task: output tokens divided by generation
  seconds over the last five assistant messages, read from pi's stream. It is `null` until the first
  message of a task ends and whenever the phase is `idle`.
- `manual` is also true during an `idle-agent run-task`, which writes this file itself (phase
  `starting`/`working`) and keeps it fresh; while it holds `<data_dir>/run-task.lock` the background loop
  does not write the file.
- `queue_url` is built from the `notion.database_id` config key.
- `freeze` describes the freezing of apps (next section). It is refreshed with every write of the
  file, so at least every 30 s while a task runs:
  - `enabled`: the `freeze_apps` config key;
  - `builtin_never`: display names of the built-in never-freeze list, one per group
    (e.g. `"Docker, containers and virtual machines"`); fixed in the code, shown read-only;
  - `config_never`: the entries of the `freeze_never` config key, as written there (names, bundle
    ids, patterns); shown read-only;
  - `frozen`: names of the apps frozen right now (the bundle name without `.app`), `[]` when none.

## Never-freeze list: `<data_dir>/freeze-never.json`

With `freeze_apps` on, the agent stops the user's apps while the model works
([design.md §4-bis](design.md#4-bis-freezing-the-users-apps)). Which apps are never stopped comes
from three places: the built-in list, the `freeze_never` config key, and this file, which belongs to
the menu bar app.

```json
{"apps": [{"name": "Spotify", "bundle_id": "com.spotify.client", "path": "/Applications/Spotify.app"}]}
```

- **Written atomically by the menu bar app** (temp file + rename). **The agent never writes it.**
- `bundle_id` and `path` may be empty strings; an entry with all three fields empty is skipped.
- The agent reads the file **at every freeze** (so a change counts from the next working session)
  and merges it with the built-in list and `freeze_never`.
- A missing file is an empty list. So is a file that is not valid JSON or not of this shape, with a
  warning in `journal/agent.log`; entries that are not objects are skipped, a field that is not a
  string counts as empty.
- An entry matches an app when **any** of its non-empty fields matches, ignoring case: the
  **bundle id**; the **path** (the app's bundle is that `.app` folder, or one of its processes runs
  from inside it); the **name** (the app's bundle name without `.app`, or the name of one of its
  processes). Any one is enough, so an app whose bundle id cannot be read, or that was moved, is
  still protected: a doubt never freezes.
- A matched app is left running **with all its helpers and descendants**.
- The list can only protect more apps. It cannot make the agent freeze something the built-in list
  or `freeze_never` protects.

`idle-agent freeze --dry-run` prints the three lists with their source (`builtin`, `config`,
`app list`) and, for every running app, whether it would be frozen and which entry spares it.

The agent's own files for this feature, which the app does not need: `frozen.json` (what is frozen
now: pids and start times), `frozen.lock`, `frozen.watchdog`.

## Control files in `<data_dir>` (created by the app, consumed by the agent)

| File | Meaning | Who removes it |
|------|---------|----------------|
| `STOP_NOW` | stop the model now and stay stopped until the user is back at the keyboard | the agent, once input is seen (idle < 60 s), or the app when "Start working now" is chosen |
| `DONT_START` | do not start by itself tonight; it lapses at the end of the next night window (the first `night_end`:00 after the file was created) | the user (menu toggle), or the agent when it lapses (journal event `dont_start_expired`) |
| `START_NOW` | work now even with the user present, until the queue is empty; safety checks still apply; expires after 10 min if it cannot start | the agent (queue empty / expired), or the app when "Stop working" is chosen |

The app also creates `STOP_NOW` by itself when the user returns while the screen saver is visible,
unless `manual` is true. The content of the files is irrelevant (the app writes a timestamp); only
their existence and, for the expiry of `START_NOW`, their modification time are used.

The app writes these files itself, from one place (`ControlFiles.swift`) for the menu, the window's
Overview and the screen saver: stopping the agent when the user comes back must be immediate and
must not depend on the agent's command being installed or quick to start. `idle-agent api control`
does exactly the same from the command line (`status.control` in the agent), for scripts and tests.

## Menu (English)

Headline ("Idle Agent · Ready/Waiting/Starting…/Working/Stopping…") · detail lines: the task, or
each `message` reason ("; "-separated, so a reason never contains ";") made readable — among them
"paused after memory pressure (until HH:MM)" and "stopped for tonight: memory ran short N times in a
row" — and "N apps frozen while the agent works" ·
Start working now (checkmark while `START_NOW` exists) · Stop working · Skip tonight (checkmark) ·
Open task queue in Notion (opens `queue_url`, hidden when empty) · Apps that are never frozen… (the
window on Freezing) · Settings… (the window) · Quit Idle Agent.

## Phases and colours

The menu bar icon is a crescent moon; while the agent is busy it carries a dot: starting/stopping →
blue, working → green. In the window's Overview the dot is always shown: idle → grey, agent not
running → orange.

## JSON API for the app

The menu-bar app (Swift) runs `~/.local/bin/idle-agent api <command> [args]` (path overridable by the
app's setting / env `IDLE_AGENT_CLI`). Every command prints exactly ONE JSON object on stdout.
Exit 0 = success; exit 1 = error with `{"error": "<human message>"}` (still JSON on stdout).
Input, when needed, is one JSON object on stdin. Nothing interactive. Fast (< 2 s) except notion-test.
Secrets (the Notion token) are never printed by any command.

| Command | stdin | stdout |
|---|---|---|
| `api status` | – | `{"status": <status.json content or null>, "agent_running": bool, "agent_pid": int\|null, "app_version": str, "config_path": str, "data_dir": str}` |
| `api tasks [--all]` | – | `{"tasks": [Task]}` (default: Queued, Running, Needs review, plus the last 50 finished) |
| `api task ID` | – | `{"task": Task, "result_text": str\|null (first 20000 chars of the result file if it is a file), "log_tail": [str] (last 30 journal lines about it)}` |
| `api add` | `{"title","type","instructions","folder","priority"}` (`priority`: "high"\|"normal"\|"low") | `{"id": str}` |
| `api cancel ID` | – | `{"ok": true}` |
| `api review ID` | `{"verdict": "accept"\|"reject", "note": str}` | `{"ok": true, "lessons_created": int}` |
| `api types` | – | `{"types": [TaskTypeInfo]}` (see the details below) |
| `api config` | – | `{"config": <the user's config, with the Notion token never included>, "fields": [Field], "path": str}` |
| `api config-set` | `{"changes": {"dotted.key": value, ...}}` | `{"ok": true, "config": {...}, "restart_needed": bool}`; validation errors → exit 1 `{"error", "field": "dotted.key"}`. Writes atomically, keeps the file mode, backup `config.json.bak-app` (last one only). Unknown keys rejected. |
| `api notion-token-set` | `{"token": str}` | `{"ok": true}` (writes `notion.token_file` with mode 600, creating its folder 700) |
| `api notion-test` | – | `{"ok": bool, "token_present": bool, "database_title": str\|null, "missing_columns": [str], "message": str}` |
| `api lessons` | – | `{"lessons": [{"id","type","created","source_task","text","active": bool,"before": {"passed","total"},"after": {"passed","total"},"verdict": str}]}` |
| `api lessons-remove ID` | – | `{"ok": true}` |
| `api freeze-plan` | – | `{"enabled": bool, "freeze": [{"app","bundle_id","processes","rss_mb"}], "keep": [{"app","bundle_id","processes","rss_mb","reason","source"}]}` |
| `api thaw` | – | `{"ok": true, "thawed": int}` |
| `api restart` | `{"force": bool}` | `{"ok": bool, "message": str}` — restarts the agent LaunchAgent; without force only when the phase is idle |
| `api control` | `{"action": "start_now"\|"stop_now"\|"dont_start_tonight"\|"allow_tonight"}` | `{"ok": true}` (the same control files the app writes itself) |
| `api journal [--since ISO] [--limit N]` | – | `{"events": [obj]}` |

`Task` = `{"id","title","type","state","priority","instructions","folder","outcome","result","attempts","duration_min","created","modified","proactive": bool,"requested_by","notion_url": str\|null}`.

`Field` = `{"key": "model.context_window", "section": "Model"|"Schedule"|"Limits"|"Notion"|"Proactive"|"Freezing"|"Report"|"General", "label": str, "type": "bool"|"int"|"float"|"string"|"path"|"list"|"enum"|"command", "choices": [..]|null, "default": any, "doc": str (one or two sentences, from docs/configuration.md), "restart_needed": bool, "advanced": bool}` — one per configurable key the user may edit (nested keys dotted). `notion.mapping` is exposed as one field of type `"mapping"` (object), advanced.

### Details

- **Errors.** Exit 1 prints `{"error": str}`; when one input key or configuration key is at fault it also
  carries `"field"` (`"title"`, `"folder"`, `"verdict"`, `"token"`, `"action"`, `"force"`, or a dotted
  config key). Bad arguments and invalid stdin are errors of the same shape (never exit 2, never a usage on
  stdout). Anything a command prints goes to stderr.
- **`Task.priority`** is the string `"high"` | `"normal"` | `"low"`, as in `api add`.
- **`api tasks`**: active tasks (Queued, Running, Needs review) first, then the last 50 finished (Done,
  Failed, Cancelled); newest first in both groups. `--all`: everything, newest first.
- **`api add`** refuses (exit 1, `field`) a task that could not even start, with the reason the agent would
  give when its turn came: the folder of a type that needs one is missing or does not exist, the
  instructions hold no question, … `requested_by` is always `"user"`; `priority` defaults to `"normal"`.
- **`api types`**: `TaskTypeInfo` = `{"name", "label": str, "description": str, "folder": "none"|"optional"|"required",
  "folder_required": bool, "folder_help": str, "folder_git": bool, "folder_file": bool,
  "instructions_required": bool, "instructions_min_words": int, "instructions_help": str,
  "instructions_example": str, "user_can_add": bool, "output": str, "final_state": str}`. It tells the
  app's New Task wizard everything it must ask for, so that `api add` has nothing left to refuse:
  - `label` is the type's name for a person ("Build something"); `name` is what `api add` takes.
  - `folder`: `"none"` = the type does not use a folder (send `""`); `"optional"` = with a folder the task
    starts from a copy of it, without one from an empty workspace (`generic`); `"required"` = the folder must
    exist. `folder_required` says the same as `folder == "required"` and is kept for older apps.
  - `folder_git`: the folder must be inside a git repository with at least one commit (`tests`, `docs`).
    `api add` does not check this: the task would fail when its turn came. `folder_file`: one Markdown file
    is accepted in place of a folder (`memory`).
  - `instructions_required` and `instructions_min_words`: how many words the instructions need at least
    (`0` = they may be empty; for `tests` a `test_command: …` line does not count).
    `instructions_help` says what to write, `instructions_example` is a sample to show as a placeholder.
  - `user_can_add` is false for `self_improvement`, which only the agent creates. `output` is a file name
    or `"a git branch"`. `final_state` is `"Done"` or `"Needs review"`.
  - `label`, `folder`, `folder_git`, `folder_file` and the `instructions_*` keys are newer than the others: an
    app talking to an older agent must do without them.
- **`api status`** also returns `"config_error": str|null`; with an invalid configuration it still answers,
  using the default data directory. `status` is the raw file (`null` if missing or unreadable): judge its
  age from `updated` as before. `agent_pid` is the pid launchd reports for the agent's LaunchAgent.
- **`api config`**: `config` is the file **as written** — no defaults filled in, nothing expanded (`~`
  stays `~`), `_comment*` keys left out. A key that is absent has the `default` of its Field. Also returns
  `"config_error": str|null` (the file is invalid: `config` is then what could be parsed, `{}` if it is not
  JSON). The Notion token is never in the configuration, only the path of its file.
- **`Field`** also carries `"min"` and `"max"` (number or null). `type` may also be `"object"`
  (`model.sampling`: any sub-key is accepted, `choices` lists the ones to offer); `notion.mapping` and
  `report.mapping` are `"mapping"`. `model.kv_resume` is an
  `"enum"` whose choices are `["auto", true, false]`. `"list"` and `"command"` are lists of strings.
  `default` is `null` for the keys whose default is derived (`status_file`, `compaction_reserve`,
  `compaction_keep_recent`).
- **`api config-set`**: a `null` value removes the key (back to its default). Keys are checked one by one
  (type, range, choices), then the whole result must be accepted by the agent's own validation; nothing is
  written otherwise. Also returns `"changed": [dotted keys whose value really changed]`; when it is empty
  nothing is written. `restart_needed` is true when any changed key is read by the main loop only at
  start: every key except `memory_stale_days`. A file that is not valid JSON is refused, not overwritten. A
  new file is created with mode 600; a symlinked file is written where the link points.
- **`api notion-test`**: `ok` is true only when a data source is configured, readable and matches the
  mapping. `missing_columns` are the mapped columns the database lacks; wrong types and missing select
  options are spelled out in `message`.
- **`api lessons`**: `before`/`after` are always present (zeros for an inactive lesson); `verdict` is the
  sentence `idle-agent lessons` prints.
- **`api freeze-plan`** also returns `"blocked": str` (non-empty: nothing may be frozen at all, and why).
  `keep[].source` is `"builtin"` | `"config"` | `"app list"` when a never-freeze list spares the app,
  `"rule"` for every other reason (menu bar app, event tap, power assertion, …). `processes` is a count.
- **`api thaw`** also returns `"still_stopped": int`; `ok` is false when some process did not start again.
  It works with an invalid configuration.
- **`api restart`**: runs `launchctl kickstart -k gui/<uid>/io.github.mac-idle-llm-agent.agent`. Without
  `force` it answers `{"ok": false, "message": …}` (exit 0) while the phase is not `idle` and the status is
  fresh (< 180 s). With `force` launchd kills the agent as it is; the new instance, at its start, stops the
  model server and pi left behind, thaws frozen apps, and puts the task that was running back to `Queued`
  (attempts unchanged; it resumes from its saved conversation). No input = `force: false`.
- **`api control`**: `start_now` creates `START_NOW` and removes `STOP_NOW`; `stop_now` the reverse;
  `dont_start_tonight` creates `DONT_START`; `allow_tonight` removes it. An existing file is not rewritten.
- **`api task`**: `result_text` is `null` when `result` is not an existing file (a branch name), and
  always for the Notion token file. `log_tail` lines are formatted as `idle-agent journal` prints them.
- **`api journal`**: events oldest first; at most `--limit` (default 200) of the most recent ones, across
  days; `--since` keeps those at or after that instant.

The code is in `idle_agent/api/`; it holds no rule of its own: each command calls what the matching
`idle-agent` command uses (`idle_agent/actions.py`, `lessons.py`, `doctor.py`, `freeze/`, `status.py`).
