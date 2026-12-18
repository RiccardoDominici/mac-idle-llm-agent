# Configuration

The agent reads one JSON file: `~/.config/mac-idle-llm-agent/config.json`. `install.sh` creates it
from [`config.example.json`](../config.example.json) if it does not exist.

Rules:

- **Every key is optional.** A missing key has the default shown below. A missing file means "all
  defaults". The only key you must set to make the agent useful is `model.server_cmd`.
- **Unknown keys are an error**, at the top level and inside the sections, so a typo is reported
  instead of being silently ignored.
- **Keys starting with `_` are comments** and are skipped everywhere (JSON has no comments).
- Paths may start with `~`. In `model.server_cmd` a leading `~` and `$VARIABLES` (`$HOME`,
  `${MODELS}`) are expanded in every element when the file is read; nothing else of a shell applies.
- The main loop reads the file once, when it starts. After a change, restart it:
  `launchctl kickstart -k gui/$(id -u)/io.github.mac-idle-llm-agent.agent`. The other commands
  (`add`, `list`, `doctor`, …) read it every time.
- `idle-agent doctor` validates the file and says which key is wrong and why.
- The menu bar app edits this file through `idle-agent api config-set`
  ([contract.md](contract.md#json-api-for-the-app)): only the keys you change are touched, your
  comment keys stay, the result is validated before it is written, and the previous file is kept as
  `config.json.bak-app`.

## Top-level keys

### Paths

| Key | Type | Default | Meaning |
|---|---|---|---|
| `data_dir` | path | `~/.local/share/mac-idle-llm-agent` | Everything the agent stores: the queue, the journal, the status file, the harness's private environment, its home folder and its saved conversations. Layout in [architecture.md](architecture.md#the-data-directory). After changing it, run `./install.sh` again so that the menu bar app and the LaunchAgent logs follow |
| `work_dir` | path | `~/idle-agent-work` | Where working copies are created: `<work_dir>/<task id>/work`. Results of non-code tasks stay here. Nothing in it is ever deleted by the agent |
| `status_file` | path or null | `<data_dir>/status.json` | The status file read by the menu bar app. Leave it alone: the app always looks in the data directory |
| `output_language` | string | `"English"` | The language the model is asked to write its results in. It is inserted in every task prompt (`"Italian"`, `"German"`, …). The checks accept the fixed headings in English and Italian only, so with another language the model must still use the English headings the prompt gives it |

### Guard: when the agent may work

| Key | Type | Default | Meaning |
|---|---|---|---|
| `idle_min` | number | `30` | Minutes without keyboard or mouse input after which the agent may start, at any hour |
| `night_start` | number | `1` | First hour (0–23, local time) of the night window |
| `night_end` | number | `7` | Hour at which the night window ends (excluded). Also the hour of the morning report, and when "Skip tonight" lapses |
| `idle_night_min` | number | `5` | Minutes without input that are enough inside the night window |
| `swap_max_mb` | number | `12000` | The agent does not start, and stops while working, when more than this many MB of swap are in use |
| `swap_growth_max_mb` | number | `2500` | Stops the work when swap has grown by more than this many MB since the model finished loading (the baseline is read when the first task starts, not before the load: making room for the weights alone moves 1.5–3.5 GB of other programs to swap on a 16 GB Mac), whatever the starting level (a Mac that already swaps because of other programs thrashes long before `swap_max_mb`). After any swap stop the agent waits 30 minutes before starting again |
| `memory_stops_max` | number | `3` | After this many memory stops in a row (swap stops, including one while the model loads, and slow-generation stops) with no task finishing in between, the agent stops trying instead of loading the model again every 30 minutes: the menu says "Stopped for tonight", the journal has `memory_backoff`, the morning report mentions it. It tries again once you have used the Mac after that moment (and left again), when you press **Start working now**, or after 18 hours. The count is kept in memory: restarting the agent resets it. `0` = keep trying every 30 minutes |
| `rehearsal_ignore_presence` | boolean | `false` | **For rehearsals only.** When true the guard behaves as if you were always away, and your return does not stop the work. Power, lid, thermal and swap checks still apply. Prefer **Start working now**, which does the same for one run |

The night window is `night_start <= hour < night_end` on the local hour. It may cross midnight:
`night_start: 22, night_end: 7` covers 22:00 to 06:59. Equal values mean there is no night window.
Outside the window the day rule (`idle_min`) still applies, so an evening away from the Mac starts
the agent anyway. The window also decides when proactive tasks may be created, when the morning
report is written (at `night_end`) and when "Skip tonight" lapses.

The conditions that are not configurable (AC power, no Low Power Mode, no thermal warning,
no other `llama-server`) are described in [architecture.md](architecture.md#the-guard).

### Freezing apps while the model works

| Key | Type | Default | Meaning |
|---|---|---|---|
| `freeze_apps` | boolean | `false` | When true, right before the model is loaded the agent stops (`SIGSTOP`) your GUI apps so that their memory is paged out once and stays out, and continues them (`SIGCONT`) exactly as they were when the work ends or at your first key press or mouse move |
| `freeze_never` | list | `[]` | Apps that must never be frozen, added to the built-in list. Each entry is a pattern (below) |
| `freeze_also` | list | `[]` | Menu bar or background apps (no Dock icon) to freeze as well; by default only regular apps are frozen. Same patterns. It never overrides a never-freeze list, an event tap or a power assertion |

A pattern is compared, ignoring case, with the app's name (`"Spotify"`), its bundle id
(`"com.spotify.client"`) and the name of each of its processes; `*`, `?` and `[..]` are wildcards
(`"com.example.*"`, `"Mail*"`). Without a wildcard the whole name must match. A pattern containing
`/` is compared with paths instead: the bundle path and the executable path of each process
(`"*/my-tools/*"`). One match spares the whole app, helpers included.

Only app bundles under `/Applications`, `~/Applications` and `/System/Applications` are ever
candidates: a server you started from a terminal, a script, a container are not touched whatever the
lists say, so they need no entry. An entry is needed only for an **app** that must keep working
while you are away: a music player, a chat client that must stay reachable, a download manager, an
app that runs a job for you.

The built-in list cannot be changed: the agent's own app, Docker and virtual machines, terminal
emulators, Claude and Claude Code, OpenCode, code editors and IDEs, password managers, fan-control
and keep-awake tools, VPN and remote-access apps. Apps that own an active event tap, hold a power
assertion (audio, a call) or run other programs are skipped too. The complete rules and the reasons
are in [design.md §4-bis](design.md#4-bis-freezing-the-users-apps).

The menu bar app keeps a third list, edited in its window, in `<data_dir>/freeze-never.json`
([contract.md](contract.md#never-freeze-list-data_dirfreeze-neverjson)); the agent merges it with
the other two at every freeze.

Before turning it on, look at what would happen on your Mac right now:

```sh
idle-agent freeze --dry-run
```

It lists every running app, whether it would be frozen and, if not, which rule or which entry of
which list spares it. To undo a freeze by hand at any time: `idle-agent thaw`.

### Execution

| Key | Type | Default | Meaning |
|---|---|---|---|
| `task_limit_min` | number | `0` | Minutes of model time after which a task is stopped (the check still runs on what it wrote). `0` = no limit: a task may take the whole night; loops, slow generation, memory pressure and your return still stop it (it resumes later) |
| `tool_call_max_min` | number | `20` | Minutes one single tool call (a shell command of the model) may run. After that the command and the shell it runs in are killed, and the task goes on: the model gets a failed command and tries another way, in a new shell. `0` = no limit. See [below](#one-command-that-never-returns) |
| `loop_in_a_row` | number | `3` | The run is stopped as a loop when the same tool call (same tool, same arguments) is made this many times in a row |
| `loop_total` | number | `5` | …or this many times in total during the run. The `tests` type uses 12 instead |
| `max_attempts` | number | `2` | Attempts before a task whose check fails is marked Failed. Interruptions are not attempts |
| `min_generation_tps` | number | `1.0` | The slow-generation stop: when the model writes fewer than this many tokens per second for `slow_window_s` seconds, the run is stopped, the task is requeued without counting an attempt (it resumes later), the model is unloaded and the agent pauses 30 minutes. `0` disables the check |
| `slow_window_s` | number | `120` | The window, in seconds, over which the generation speed is measured for `min_generation_tps` |

The slow-generation stop catches a model that is thrashing: its memory-mapped weights are being
paged out, it still answers, but at a fraction of a token per second (measured in such a night:
about 400 tokens in 10 minutes, against a normal 10–16 per second). Only **generation** is measured,
on the stream of the message being written. The time the model spends reading the prompt (prefill)
produces no output and can legitimately last minutes on a long context: it never counts, and neither
does the time a tool takes to run. Nothing is decided before `slow_window_s` seconds have passed
since the first token of a message.

#### One command that never returns

While a tool runs, the model writes nothing: the loop detection and the slow-generation stop cannot
see a command that hangs (measured in such a night: a `find` over the whole home folder that sat for
eight and a half hours, with the model loaded, until the user came back). `tool_call_max_min` is
the limit for one call:

- every tool call is written in the journal when it starts (`tool_call`), so a call that hangs is
  the last line of the night;
- when a call has run for longer than the limit, the processes it started are killed
  (`tool_call_timeout`, with how many). Only descendants of this run of the harness are signalled: not the harness,
  not the model server, nothing of yours. The shell the command ran in is ended with it, so the
  next command the model runs opens a new shell: environment variables and the working directory
  set by the old one are gone. The model sees the command fail and goes on. (If the model had
  started several commands in the same message, the others are killed with it: from outside they
  cannot be told apart);
- a call that is still running five minutes after that has no process to kill (it runs inside the
  harness). The run of the harness is then ended; it counts as an attempt and the check runs on
  what was written.

Every prompt also tells the model about the limit, and not to search the whole home folder.

### Compaction

| Key | Type | Default | Meaning |
|---|---|---|---|
| `compaction_reserve` | number or null | 30% of `model.context_window` | The harness compacts the conversation when fewer than this many tokens of the context window are free |

Long tasks fill the context window. When the conversation grows past `context_window` minus
`compaction_reserve`, the summarising condenser of the SDK (`LLMSummarizingCondenser`) has the same
model summarise the older part of the conversation, and the work goes on with about half of that
threshold in use. The key `compaction_keep_recent` of earlier versions is no longer used; an old file
that still has it works, and the key is ignored.

Why the reserve has a minimum: the threshold is checked between one step and the next. After it has
been crossed, one more model answer (up to `model.max_tokens`) and one more tool result can still
arrive before the compaction. A tool result is cut at 30,000 characters, at most about 10,000 tokens,
and both must fit in what is left. So:

```
compaction_reserve  >=  model.max_tokens + 10000
```

With the defaults: 30% of 65536 = 19661, and 4096 + 10000 = 14096, so it fits. With a smaller window
it does not: 30% of 32768 = 9830. In that case the agent logs a warning and `idle-agent doctor`
shows it on its `compaction` line. Set the reserve yourself, for example:

```json
{
  "compaction_reserve": 14096,
  "model": {"context_window": 32768}
}
```

Remember that the reserve is taken out of the usable window: with 32768 tokens and a reserve of
14096 the model has about 18,600 tokens of working conversation between compactions. Below a 32K
window the agent is not practical.

### Proactive tasks

| Key | Type | Default | Meaning |
|---|---|---|---|
| `proactive_max_per_night` | number or `null` | `0` | Cap on the proactive tasks created per night. `0` or `null` = no cap: the agent goes on while sources are due and it may work |
| `proactive_memory_dirs` | list of paths or glob patterns | `[]` | Folders of Markdown notes (at least two notes) and single Markdown files. Each gets at most one `memory` task per week |
| `proactive_cleanup_dirs` | list of paths or glob patterns | `[]` | Folders to inspect. Each gets at most one `cleanup` task per week |
| `memory_stale_days` | number | `90` | The `memory` fact check calls a note old when it was not modified, or names no date, more recent than this many days |

Glob patterns: `*`, `?`, `[..]` inside one path segment; `**` for zero to three folders. Hidden
folders, `node_modules`, build and virtual-environment folders are never entered by a wildcard.
Patterns are expanded every night. Sources are visited in rotation, the one checked longest ago
first; with many sources a full round can take longer than a week. With both lists empty the
proactive tasks are `self_improvement`, only after a failure, and `memory` on the agent's own
lessons folder once it holds a lesson. See [usage.md](usage.md#proactive-tasks).

To estimate a full round: each `memory` task may use up to 20 minutes of model time and each
`cleanup` task up to 15 (twice that if the first attempt fails its check), plus the time to load
the model once per session. Divide by the hours the Mac is idle inside the night window.

### Lessons

| Key | Type | Default | Meaning |
|---|---|---|---|
| `lessons_max_chars` | number | `2000` | At most this many characters of lessons are added to one prompt; the newest that fit are taken. `0` = never add lessons |

Lessons live in `<data_dir>/lessons/`; see [usage.md](usage.md#lessons-the-agents-own-memory).

## `model`

How to start the model server and how the harness reaches it.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `server_cmd` | list of strings | `[]` | **Required.** The full command line of the model server, one argument per element. Empty means "not configured": the model never starts. It is executed directly, without a shell: a leading `~` and `$VARIABLES` are expanded in each element, quoting and wildcards are not interpreted. Give the executable by full path unless it is in a standard folder. The server must answer `GET /health` with 200 when ready and serve an OpenAI-compatible API under `/v1` at `server_url` |
| `server_url` | string | `"http://127.0.0.1:8099"` | Where the server listens. Its port is the only localhost port the sandbox lets the model's tools reach, and it must match the port in `server_cmd` |
| `start_timeout_s` | number | `900` | Seconds to wait for `/health` after starting the server before giving up |
| `context_window` | number | `65536` | Context size in tokens. It must equal what the server is started with (`-c`) |
| `max_tokens` | number | `4096` | Maximum tokens of one model answer |
| `sampling` | object | `{}` | Sampling parameters merged into every request, e.g. `{"temperature": 0.7, "top_p": 0.8}`. Use the values recommended for your model |
| `model_id` | string | `"local-model"` | Model id sent to the server in each request. llama-server ignores it; change it if your server serves several models by name. The key `pi_model_id` of earlier versions is still read as this one |
| `kv_resume` | `"auto"`, `true` or `false` | `"auto"` | KV checkpoints (llama.cpp only, below): save the model's KV cache while a task runs and restore it when the task resumes. `"auto"` turns them on when the executable of `server_cmd` (the file name of its first element) is `llama-server`, and leaves any other server alone. `true` forces them on (a wrapper script that starts llama-server), `false` off |
| `kv_save_interval_s` | number | `300` | Least seconds between two saves while a task runs. The first save is never earlier than one interval after the harness starts |
| `kv_min_new_tokens` | number | `8000` | A save happens only when the conversation has grown by at least this many tokens since the last successful save (for the first save: when it is at least this long). `0` saves at every interval |
| `kv_max_disk_mb` | number | `8000` | A save is skipped when it would take the checkpoint folder above this many MB |
| `thinking` | string | `"off"` | The thinking level: `off`, `minimal`, `low`, `medium`, `high` or `xhigh`. Anything but `off` is sent as `reasoning_effort` with each request; the server must allow thinking (llama-server: `--reasoning on`; `--reasoning-budget N` caps the thinking of one answer). Thinking costs time and context, but on a model like Qwen4-35B-A3B it stays short (a few hundred characters per answer at `high`) |

The harness gets this section with each run: one OpenAI-compatible model at `<server_url>/v1`, with
`sampling` merged into every request and `thinking` sent as `reasoning_effort` when it is not `off`.
Nothing about the model is written to a file of its own; the harness's files are in
`<data_dir>/openhands`.

### KV checkpoints

When an interrupted task resumes, the whole conversation is sent again and a freshly started model has
to read it all: at 60–137 tokens per second that is minutes on a long context. llama-server
can instead write the processed state of a conversation (its KV cache) to a file and load it back.
With `kv_resume` on (by default: when the server is llama-server), the agent:

- adds `--slot-save-path <data_dir>/kv` to `server_cmd` when it starts the server. If your command
  already has a `--slot-save-path`, that folder is used instead and nothing is added.
  `idle-agent doctor` shows which on its `KV checkpoints` line;
- while the harness works on a task, at most every `kv_save_interval_s` seconds and only when the
  conversation has grown by `kv_min_new_tokens` tokens, asks the server to save slot 0 to
  `<task id>.tmp.bin` and renames it to `<task id>.bin` once the server has confirmed it. The server
  runs the save when the model is not generating (between two steps);
- on resume, with the server up and before the harness starts, asks the server to restore `<task id>.bin`;
- deletes the file when the attempt is counted or the task is cancelled, and — at startup and before
  each model start — deletes the files of tasks that are no longer `Queued` or `Running`.

A checkpoint is large: about 78 KB per token of conversation with a 35B model and a q8_0 KV cache,
so a few hundred MB for a short conversation and around 5 GB for a full 64K context. Writing it took
3.2 s for 303 MB on the Mac it was measured on, during which the model does nothing else; a full
context costs most of a minute per save — and gigabytes written to the SSD each time.

That is why a save needs **new tokens**, not only time. The model reads a prompt at roughly 120
tokens per second, so 8,000 tokens (the default `kv_min_new_tokens`) are about one minute of
reading: a checkpoint that would save less than that on resume is not worth a write of comparable
length, nor the wear. A conversation shorter than 8,000 tokens is never saved (it is re-read in
under a minute anyway), and a long one is saved again only after it has grown by another 8,000 —
with tasks that add a few thousand tokens per step, every few steps instead of every five minutes.
The size of the conversation is taken from the usage the harness reports for the last model call
(prompt plus answer); the size of the last checkpoint is what the server said it saved. After a compaction the
conversation is shorter than the checkpoint: the count starts again from zero. A resumed task
starts from the size of the checkpoint it restored. Tune both keys to your model: faster prefill
or a slower disk → raise `kv_min_new_tokens`.
`kv_max_disk_mb` bounds the folder: the next size is estimated from the conversation's tokens and
the bytes per token of the last save (80 KB per token before the first one), and the save is skipped
(journal event `kv_save_skipped`) when the folder would end above the limit. While a new checkpoint
is being written the task's previous one is still on disk, so the peak can briefly exceed the limit
by one file.

Everything is best effort. A save or restore that fails (journal events `kv_save_failed`,
`kv_restore_failed`) changes nothing else: the task resumes anyway and the harness reads the conversation
again. A checkpoint that no longer matches the conversation (a compaction happened after it) is
harmless too: the server reuses the common beginning and processes the rest.

Requirements and limits:

- **llama.cpp only.** Another server would not know the `--slot-save-path` flag and would not
  start. With the default `"auto"` nothing is added unless the executable is called `llama-server`,
  so other servers work without touching this key; if you start llama-server through a script of
  your own, set `kv_resume` to `true` (and let the script pass its arguments on);
- **one slot.** The checkpoint is slot 0. Start the server with `-np 1`. With `-np` above 1 in
  `server_cmd` the agent turns checkpoints off (the doctor says so); with no `-np` at all it leaves
  them on, but a recent llama-server then picks its own number of slots and the conversation may
  not be in slot 0;
- checkpoints are tied to the model: after changing the model file, old checkpoints are refused by
  the server (harmlessly) and deleted.

## `notion`

Optional. See [setup.md](setup.md#10-optional-the-queue-in-notion).

| Key | Type | Default | Meaning |
|---|---|---|---|
| `token_file` | path | `~/.config/mac-idle-llm-agent/notion_token` | File containing the integration token and nothing else. Must be `chmod 600`; the agent warns if group or others can read it. Used for the queue and for the report |
| `data_source_id` | string | `""` | The data source that is queried and written. **Empty = local queue only** |
| `database_id` | string | `""` | Only used to build the link behind the menu's **Open queue** item |
| `mapping` | object | `{}` | The names of your database's properties and select options, if they are not the English defaults |

`mapping` has four optional parts. Whatever is missing keeps its default.

| Part | Keys (fixed) | Default values |
|---|---|---|
| `properties` | `title`, `type`, `instructions`, `folder`, `priority`, `state`, `requested_by`, `outcome`, `result`, `duration_min`, `attempts`, `proactive`, `local_id`, `code` | `Title`, `Type`, `Instructions`, `Folder`, `Priority`, `State`, `Requested by`, `Outcome`, `Result`, `Duration (min)`, `Attempts`, `Proactive`, `Local ID`, `Code` |
| `states` | `Queued`, `Running`, `Done`, `Failed`, `Needs review`, `Cancelled` | the same words |
| `types` | `memory`, `cleanup`, `self_improvement`, `tests`, `docs`, `research`, `generic` | the same words |
| `priorities` | `high`, `normal`, `low` | `High`, `Normal`, `Low` |

A key that is not in the table is an error, including the key of a task type that no longer exists
(`summary` was removed): delete that line. The select option itself can stay in the Notion database,
where old rows still use it.

The Notion property types the agent expects:

| Field | Notion type |
|---|---|
| `title` | Title |
| `type`, `priority`, `state` | Select |
| `instructions`, `folder`, `requested_by`, `outcome`, `result`, `local_id` | Text |
| `duration_min`, `attempts` | Number |
| `proactive` | Checkbox |
| `code` | ID (unique id) |

`local_id` carries the agent's own task id. `code` is Notion's auto-numbered ID column: a row typed
directly in Notion has no local id yet, and gets `n<number>` from this column. A row with neither is
skipped.

An invalid mapping (an unknown field, state or type) is rejected when the configuration is read. A
complete example is in [setup.md](setup.md#a-database-with-other-column-names-or-another-language).

## `report`

The morning report. It is always saved under `<data_dir>/journal/tasks/reports/`; this section only
controls the optional copy in Notion.

| Key | Type | Default | Meaning |
|---|---|---|---|
| `notion_data_source_id` | string | `""` | Data source that receives the report as a new row. Empty = no Notion copy. Needs the token of `notion.token_file`, and the database must be shared with the integration |
| `sender` | string | `"mac-idle-llm-agent"` | Name used in the report title (`Night report YYYY-MM-DD (<sender>)`) and in the sender column |
| `mapping` | object | `{}` | Which columns of that data source to fill |

`mapping` keys, all optional:

| Key | Type | Default | Meaning |
|---|---|---|---|
| `title` | string | `"Title"` | Name of the title property |
| `due` | string | `""` | Name of a date property, set to one week after the report. Empty = not sent |
| `sender` | string | `""` | Name of a text property that receives `report.sender`. Empty = not sent |
| `select` | object | `{}` | Fixed select values: `{"Column": "Option"}` |
| `text` | object | `{}` | Fixed text values: `{"Column": "text"}` |

The report text itself becomes the body of the page.

## The full example

This is `config.example.json` without its comment keys: every key with its default.

```json
{
  "data_dir": "~/.local/share/mac-idle-llm-agent",
  "work_dir": "~/idle-agent-work",
  "output_language": "English",

  "idle_min": 30,
  "night_start": 1,
  "night_end": 7,
  "idle_night_min": 5,
  "swap_max_mb": 12000,
  "swap_growth_max_mb": 2500,
  "memory_stops_max": 3,

  "task_limit_min": 0,
  "tool_call_max_min": 20,
  "loop_in_a_row": 3,
  "loop_total": 5,
  "max_attempts": 2,
  "min_generation_tps": 1.0,
  "slow_window_s": 120,

  "freeze_apps": false,
  "freeze_never": [],
  "freeze_also": [],

  "proactive_max_per_night": 0,
  "proactive_memory_dirs": [],
  "proactive_cleanup_dirs": [],
  "memory_stale_days": 90,

  "lessons_max_chars": 2000,

  "model": {
    "server_cmd": [],
    "server_url": "http://127.0.0.1:8099",
    "start_timeout_s": 900,
    "model_id": "local-model",
    "context_window": 65536,
    "max_tokens": 4096,
    "sampling": {},
    "kv_resume": "auto",
    "kv_save_interval_s": 300,
    "kv_min_new_tokens": 8000,
    "kv_max_disk_mb": 8000,
    "thinking": "off"
  },

  "notion": {
    "token_file": "~/.config/mac-idle-llm-agent/notion_token",
    "database_id": "",
    "data_source_id": "",
    "mapping": {}
  },

  "report": {
    "notion_data_source_id": "",
    "sender": "mac-idle-llm-agent",
    "mapping": {}
  }
}
```

Also accepted, not in the example file: `status_file`, `rehearsal_ignore_presence`,
`compaction_reserve`.

## Environment variables

### The `idle-agent` command

| Variable | Meaning |
|---|---|
| `IDLE_AGENT_CONFIG` | Path of the configuration file, instead of `~/.config/mac-idle-llm-agent/config.json`. The installed LaunchAgent does not set it, so it only affects commands you run yourself |
| `IDLE_AGENT_DB` | Path of a SQLite file to use as the queue, local only, ignoring Notion. Meant for tests |
| `IDLE_AGENT_HARNESS_CMD` | Command to run instead of the harness, `<data_dir>/openhands/venv/bin/python -I idle_agent/runner/openhands_runner.py` (split like a shell command line). Meant for tests, which use a fake harness; `doctor` honours it too |
| `IDLE_AGENT_JOURNAL` | Journal folder read by `idle-agent journal`, instead of `<data_dir>/journal`. Reading only |

The data directory of the Python side is always the `data_dir` key; there is no variable for it.

### The menu bar app

| Variable | Default | Meaning |
|---|---|---|
| `IDLE_AGENT_DATA_DIR` | `~/.local/share/mac-idle-llm-agent` | Where the app reads `status.json` and writes its control files. `install.sh` sets it in the app's LaunchAgent to the `data_dir` of your configuration |
| `IDLE_AGENT_INACTIVITY_S` | `60` | Seconds without input before the screen saver appears (minimum 1) |
| `IDLE_AGENT_EXPIRY_S` | `180` | A status file not updated for this long counts as "agent not running"; `0` disables the check |

### `install.sh`

| Variable | Meaning |
|---|---|
| `PYTHON` | The Python interpreter to use (3.10 or newer) |
| `IDLE_AGENT_SKIP_APP` | `1` = install the command and the agent only, without the menu bar app |
| `IDLE_AGENT_APP` | Path of an already built `IdleAgent.app` to install instead of building one |
| `IDLE_AGENT_SKIP_HARNESS` | `1` = do not create the harness's environment (`<data_dir>/openhands/venv`) |

### Tests

| Variable | Meaning |
|---|---|
| `IDLE_AGENT_OFFLINE` | Set it to skip the sandbox test that needs the internet |
| `IDLE_AGENT_REAL_HARNESS_LOG` | Path of a real harness JSON log, to run the stream parser test against it |
| `IDLE_AGENT_OPENHANDS_PYTHON` | The Python of an environment with the OpenHands SDK, for `tests/test_openhands_runner.py` (default: the installed one; the test is skipped when there is none) |
| `HARNESS_FAKE`, `HARNESS_FAKE_WRITE`, `HARNESS_FAKE_PID`, `HARNESS_FAKE_REQUESTS`, `HARNESS_FAKE_COMPACT`, `HARNESS_FAKE_CRAWL` | Control the fake harness (`tests/fake_harness.py`) |

### What the model's processes see

The harness and every command it runs get a clean environment: only `PATH`, `HOME`, `LANG`, `TMPDIR`,
and any variable whose name starts with `HARNESS_` (used by the tests). Nothing else from the agent's
environment is passed on. See [security.md](security.md).
