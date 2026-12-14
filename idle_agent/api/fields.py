"""The configuration keys the user may edit, described for a form: section, label, type, default,
one or two sentences from docs/configuration.md, and whether a change needs the agent restarted.

Keys and defaults come from the dataclasses of idle_agent/config.py; a test checks that this table
and those dataclasses name exactly the same keys, so a new key cannot be forgotten here."""
from __future__ import annotations

import dataclasses
from pathlib import Path

from idle_agent.config import THINKING_LEVELS, Config, ModelConfig, NotionConfig, ReportConfig

SECTIONS = ("Model", "Schedule", "Limits", "Notion", "Proactive", "Freezing", "Report", "General")
TYPES = ("bool", "int", "float", "string", "path", "list", "enum", "command", "mapping", "object")
SAMPLING_KEYS = ("temperature", "top_p", "top_k", "min_p", "repeat_penalty")   # suggested, any key is accepted
_CLASSES = {"": Config, "model": ModelConfig, "notion": NotionConfig, "report": ReportConfig}


@dataclasses.dataclass(frozen=True)
class Field:
    key: str
    section: str
    label: str
    type: str
    doc: str
    advanced: bool = False
    restart_needed: bool = True        # the main loop reads the file once, when it starts
    choices: tuple | None = None       # enum: the values allowed; object: sub-keys to offer (others are accepted)
    min: float | None = None
    max: float | None = None

    @property
    def default(self):
        section, _, name = self.key.rpartition(".")
        f = next(x for x in dataclasses.fields(_CLASSES[section]) if x.name == name)
        value = f.default if f.default is not dataclasses.MISSING else f.default_factory()
        if isinstance(value, Path):                       # as the user would write it
            home = str(Path.home())
            text = str(value)
            return "~" + text[len(home):] if text.startswith(home + "/") else text
        return value

    def to_dict(self) -> dict:
        return {"key": self.key, "section": self.section, "label": self.label, "type": self.type,
                "choices": list(self.choices) if self.choices is not None else None, "default": self.default,
                "doc": self.doc, "restart_needed": self.restart_needed, "advanced": self.advanced,
                "min": self.min, "max": self.max}


def _f(key, section, label, type_, doc, **kw) -> Field:
    assert section in SECTIONS and type_ in TYPES, key
    return Field(key, section, label, type_, doc, **kw)


FIELDS: tuple[Field, ...] = (
    # ---------------------------------------------------------------- Model
    _f("model.server_cmd", "Model", "Server command", "command",
       "Required. The full command line of the model server, one argument per element; empty means the model "
       "never starts. It is run without a shell: a leading ~ and $VARIABLES are expanded in each element."),
    _f("model.server_url", "Model", "Server URL", "string",
       "Where the server listens. It must answer GET /health and serve an OpenAI-compatible API under /v1, "
       "and its port must match the port in the server command."),
    _f("model.context_window", "Model", "Context window (tokens)", "int",
       "Context size in tokens. It must equal what the server is started with (-c).", min=1),
    _f("model.max_tokens", "Model", "Max tokens per answer", "int", "Maximum tokens of one model answer.", min=1),
    _f("model.thinking", "Model", "Thinking level", "enum",
       "pi's thinking level. Anything but off marks the model as a reasoning model; the server must allow "
       "thinking too (llama-server: --reasoning on).", choices=THINKING_LEVELS),
    _f("model.sampling", "Model", "Sampling parameters", "object",
       'Sampling parameters merged into every request, e.g. {"temperature": 0.7, "top_p": 0.8}. Use the values '
       "recommended for your model.", choices=SAMPLING_KEYS),
    _f("model.start_timeout_s", "Model", "Start timeout (s)", "float",
       "Seconds to wait for /health after starting the server before giving up.", advanced=True, min=1),
    _f("model.pi_provider", "Model", "pi provider id", "string",
       "Provider id written in pi's private models.json. No need to change it.", advanced=True),
    _f("model.pi_model_id", "Model", "Model id", "string",
       "Model id sent to the server in each request. llama-server ignores it; change it if your server serves "
       "several models by name.", advanced=True),
    _f("model.pi_model_name", "Model", "Model display name", "string",
       "Display name, optional (defaults to the id).", advanced=True),
    _f("model.kv_resume", "Model", "KV checkpoints", "enum",
       "llama.cpp only: save the model's KV cache while a task runs and restore it when the task resumes. "
       '"auto" turns it on when the executable of the server command is llama-server.',
       advanced=True, choices=("auto", True, False)),
    _f("model.kv_save_interval_s", "Model", "KV save interval (s)", "float",
       "Least seconds between two saves while a task runs.", advanced=True, min=0),
    _f("model.kv_min_new_tokens", "Model", "KV save: new tokens", "int",
       "A save happens only when the conversation has grown by at least this many tokens since the last one. "
       "0 saves at every interval.", advanced=True, min=0),
    _f("model.kv_max_disk_mb", "Model", "KV checkpoints: disk cap (MB)", "int",
       "A save is skipped when it would take the checkpoint folder above this many MB.", advanced=True, min=0),
    # ---------------------------------------------------------------- Schedule
    _f("idle_min", "Schedule", "Idle minutes (any hour)", "int",
       "Minutes without keyboard or mouse input after which the agent may start, at any hour.", min=0),
    _f("night_start", "Schedule", "Night starts at (hour)", "int",
       "First hour (0-23, local time) of the night window. The window may cross midnight.", min=0, max=23),
    _f("night_end", "Schedule", "Night ends at (hour)", "int",
       "Hour at which the night window ends (excluded). Also the hour of the morning report, and when "
       "\"Don't start tonight\" lapses.", min=0, max=23),
    _f("idle_night_min", "Schedule", "Idle minutes (at night)", "int",
       "Minutes without input that are enough inside the night window.", min=0),
    _f("rehearsal_ignore_presence", "Schedule", "Rehearsal: ignore presence", "bool",
       "For rehearsals only. When true the guard behaves as if you were always away, and your return does not "
       "stop the work. Prefer Start now, which does the same for one run.", advanced=True),
    # ---------------------------------------------------------------- Limits
    _f("swap_max_mb", "Limits", "Swap limit (MB)", "int",
       "The agent does not start, and stops while working, when more than this many MB of swap are in use.", min=0),
    _f("swap_growth_max_mb", "Limits", "Swap growth limit (MB)", "int",
       "Stops the work when swap has grown by more than this many MB since the model finished loading. After "
       "any swap stop the agent waits 30 minutes before starting again.", min=0),
    _f("memory_stops_max", "Limits", "Memory stops before giving up", "int",
       "After this many stops for memory in a row (swap or slow generation) with no task finished in between, "
       "the agent stops trying until you have used the Mac again, or the next day. 0 = keep trying every "
       "30 minutes.", advanced=True, min=0),
    _f("task_limit_min", "Limits", "Task time limit (min)", "int",
       "Minutes of model time after which a task is stopped. 0 = no limit: a task may take the whole night.", min=0),
    _f("tool_call_max_min", "Limits", "Tool call time limit (min)", "int",
       "A single command of the model that runs for longer than this many minutes is killed; the task goes "
       "on. 0 = no limit.", min=0, max=1440),
    _f("max_attempts", "Limits", "Attempts per task", "int",
       "Attempts before a task whose check fails is marked Failed. Interruptions are not attempts.", min=1),
    _f("loop_in_a_row", "Limits", "Loop: same call in a row", "int",
       "The run is stopped as a loop when the same tool call (same tool, same arguments) is made this many "
       "times in a row.", advanced=True, min=1),
    _f("loop_total", "Limits", "Loop: same call in total", "int",
       "The run is stopped as a loop when the same tool call is made this many times in total. The tests type "
       "uses 12 instead.", advanced=True, min=1),
    _f("min_generation_tps", "Limits", "Slowest generation (tokens/s)", "float",
       "When the model writes fewer than this many tokens per second for the slow window, the task is "
       "requeued and the agent pauses 30 minutes. 0 disables the check.", advanced=True, min=0),
    _f("slow_window_s", "Limits", "Slow window (s)", "float",
       "The window, in seconds, over which the generation speed is measured.", advanced=True, min=1),
    _f("compaction_reserve", "Limits", "Compaction reserve (tokens)", "int",
       "pi compacts the conversation when fewer than this many tokens of the context window are free. Empty = "
       "30% of the context window; it should be at least max tokens + 13000.", advanced=True, min=0),
    _f("compaction_keep_recent", "Limits", "Compaction: keep recent (tokens)", "int",
       "Tokens of the most recent conversation kept verbatim by a compaction. Empty = 15% of the context "
       "window.", advanced=True, min=0),
    # ---------------------------------------------------------------- Notion
    _f("notion.data_source_id", "Notion", "Data source id", "string",
       "The data source that is queried and written. Empty = local queue only."),
    _f("notion.database_id", "Notion", "Database id", "string",
       "Only used to build the link behind the menu's Open queue item."),
    _f("notion.token_file", "Notion", "Token file", "path",
       "File containing the integration token and nothing else (chmod 600). Used for the queue and for the "
       "report.", advanced=True),
    _f("notion.mapping", "Notion", "Column names", "mapping",
       "The names of your database's properties and select options, if they are not the English defaults: "
       "properties, states, types, priorities.", advanced=True),
    # ---------------------------------------------------------------- Proactive
    _f("proactive_max_per_night", "Proactive", "Proactive tasks per night", "int",
       "Cap on the proactive tasks created per night. 0 or empty = no cap: the agent goes on while sources "
       "are due and it may work.", min=0),
    _f("proactive_memory_dirs", "Proactive", "Notes to fact-check", "list",
       "Folders of Markdown notes and single Markdown files, as paths or glob patterns. Each gets at most one "
       "memory task per week."),
    _f("proactive_cleanup_dirs", "Proactive", "Folders to inspect", "list",
       "Folders to inspect for clean-up, as paths or glob patterns. Each gets at most one cleanup task per week."),
    _f("memory_stale_days", "Proactive", "Notes are old after (days)", "int",
       "The memory fact check calls a note old when it was not modified, or names no date, more recent than "
       "this many days.", restart_needed=False, min=1),
    # ---------------------------------------------------------------- Freezing
    _f("freeze_apps", "Freezing", "Freeze apps while the model works", "bool",
       "When true, right before the model is loaded the agent stops your GUI apps so that their memory is "
       "paged out once, and continues them exactly as they were when the work ends or at your first key press."),
    _f("freeze_never", "Freezing", "Never freeze", "list",
       "Apps that must never be frozen, added to the built-in list. Each entry is an app name, a bundle id or "
       "a process name, with * ? wildcards."),
    _f("freeze_also", "Freezing", "Freeze as well", "list",
       "Menu bar or background apps (no Dock icon) to freeze as well; by default only regular apps are "
       "frozen. It never overrides a never-freeze list.", advanced=True),
    # ---------------------------------------------------------------- Report
    _f("report.notion_data_source_id", "Report", "Report data source id", "string",
       "Data source that receives the morning report as a new row. Empty = no Notion copy; the report is "
       "always saved in the journal."),
    _f("report.sender", "Report", "Sender name", "string",
       "Name used in the report title and in the sender column."),
    _f("report.mapping", "Report", "Report columns", "mapping",
       "Which columns of that data source to fill: title, due, sender, select, text.", advanced=True),
    # ---------------------------------------------------------------- General
    _f("output_language", "General", "Output language", "string",
       "The language the model is asked to write its results in. It is inserted in every task prompt "
       '("Italian", "German", …).'),
    _f("lessons_max_chars", "General", "Lessons per prompt (characters)", "int",
       "At most this many characters of lessons are added to one prompt; the newest that fit are taken. "
       "0 = never add lessons.", min=0),
    _f("data_dir", "General", "Data folder", "path",
       "Everything the agent stores: the queue, the journal, the status file. After changing it, run "
       "./install.sh again so that the menu bar app and the LaunchAgent logs follow.", advanced=True),
    _f("work_dir", "General", "Work folder", "path",
       "Where working copies are created. Results of non-code tasks stay here; nothing in it is ever deleted "
       "by the agent.", advanced=True),
    _f("status_file", "General", "Status file", "path",
       "The status file read by the menu bar app. Leave it alone: the app always looks in the data folder.",
       advanced=True),
)

BY_KEY = {f.key: f for f in FIELDS}


def check_value(field: Field, value) -> str:
    """Why `value` cannot be the value of `field`; "" when it can. None is always accepted: it means
    "back to the default" (the key is removed from the file)."""
    if value is None:
        return ""
    number = isinstance(value, (int, float)) and not isinstance(value, bool)
    t = field.type
    if t == "bool" and not isinstance(value, bool):
        return "must be true or false"
    if t == "int" and not (number and float(value).is_integer()):
        return "must be a whole number"
    if t == "float" and not number:
        return "must be a number"
    if t in ("string", "path") and not isinstance(value, str):
        return "must be a string"
    if t in ("list", "command") and not (isinstance(value, list) and all(isinstance(x, str) for x in value)):
        return "must be a list of strings"
    if t in ("mapping", "object") and not isinstance(value, dict):
        return "must be an object"
    if t == "enum" and not any(value == c and type(value) is type(c) for c in field.choices or ()):
        return "must be one of: " + ", ".join(str(c).lower() if isinstance(c, bool) else str(c) for c in field.choices)
    if number and field.min is not None and value < field.min:
        return f"must be at least {field.min:g}"
    if number and field.max is not None and value > field.max:
        return f"must be at most {field.max:g}"
    return ""
