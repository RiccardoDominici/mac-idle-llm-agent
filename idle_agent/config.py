"""All tunables in one place (docs/design.md §4, §5), read from ~/.config/mac-idle-llm-agent/config.json
(or the file named by IDLE_AGENT_CONFIG). Every key is optional; `config.example.json` lists them all.

The file is a JSON object: plain keys for paths, guard and execution, plus three sections,
`model`, `notion` and `report`. Unknown keys are an error (a typo must not be silently ignored);
keys starting with "_" are comments and are skipped everywhere.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
from pathlib import Path
from urllib.parse import urlsplit

log = logging.getLogger(__name__)

APP_NAME = "mac-idle-llm-agent"
# what install.sh installs (the LaunchAgent templates in launchd/ are named after these labels)
LAUNCHD_LABELS = ("io.github.mac-idle-llm-agent.agent", "io.github.mac-idle-llm-agent.app")
APP_BUNDLE = "IdleAgent.app"
TOOL_RESULT_TOKENS = 10000      # the harness cuts one tool result at 30,000 characters: 10K tokens at worst


class ConfigError(ValueError):
    """The configuration file cannot be used; the message says which key and why."""


def default_config_file() -> Path:
    return Path(os.environ.get("IDLE_AGENT_CONFIG") or Path.home() / ".config" / APP_NAME / "config.json")


def read_file(path: Path | None = None) -> dict:
    """The configuration file as plain data, nothing checked or filled in; {} when it does not exist.
    ConfigError when it is not a JSON object."""
    f = Path(path) if path else default_config_file()
    try:
        text = f.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ConfigError(f"{f} is not valid JSON: {e}") from e
    if not isinstance(data, dict):
        raise ConfigError(f"{f}: the configuration must be a JSON object")
    return without_old_keys(data)


def without_old_keys(data: dict) -> dict:
    """The same configuration with the keys of the pi harness (used until December 2026) renamed or dropped, so
    that an existing file keeps working. The file itself changes only when the app next saves it."""
    data = {k: v for k, v in data.items() if k != "compaction_keep_recent"}
    model = data.get("model")
    if isinstance(model, dict):
        model = {("model_id" if k == "pi_model_id" and "model_id" not in model else k): v for k, v in model.items()}
        data["model"] = {k: v for k, v in model.items() if k not in ("pi_provider", "pi_model_id", "pi_model_name")}
    return data


THINKING_LEVELS = ("off", "minimal", "low", "medium", "high", "xhigh")


@dataclasses.dataclass
class ModelConfig:
    """The local model: how to start its server and how the harness reaches it."""
    server_cmd: list = dataclasses.field(default_factory=list)   # argv of the model server; empty = not configured
    server_url: str = "http://127.0.0.1:8099"                    # must answer GET /health and serve /v1
    start_timeout_s: float = 900
    model_id: str = "local-model"                                # model id sent to the server
    context_window: int = 65536
    max_tokens: int = 4096
    sampling: dict = dataclasses.field(default_factory=dict)     # e.g. {"temperature": 0.7}; merged in every request
    # KV-cache checkpoints for resume (llama.cpp only, see execution/kv.py)
    # "auto" = on when the server executable is called llama-server; true / false force it
    kv_resume: bool | str = "auto"      # save the server's slot while a task runs, restore it on resume
    kv_save_interval_s: float = 300     # least seconds between two saves
    kv_min_new_tokens: int = 8000       # ...and only when the conversation grew by this many tokens
    kv_max_disk_mb: int = 8000          # no save that would take the checkpoint folder above this
    # thinking level: "off" or minimal | low | medium | high | xhigh. Anything but "off" is sent as
    # `reasoning_effort` with each request. The server must allow thinking too (llama-server: `--reasoning on`, optionally `--reasoning-budget N`).
    thinking: str = "off"

    def __post_init__(self) -> None:
        # the command is run without a shell: expand ~ and $HOME here, once, for the agent and for doctor alike
        self.server_cmd = [os.path.expandvars(os.path.expanduser(str(a))) for a in self.server_cmd]
        if self.thinking not in THINKING_LEVELS:
            raise ConfigError(f"'model.thinking' must be one of {', '.join(THINKING_LEVELS)}")
        if not (isinstance(self.kv_resume, bool) or self.kv_resume == "auto"):
            raise ConfigError('\'model.kv_resume\' must be true, false or "auto"')

    @property
    def port(self) -> int:
        u = urlsplit(self.server_url)
        return u.port or (443 if u.scheme == "https" else 80)


@dataclasses.dataclass
class NotionConfig:
    """The Notion queue. Without a token or a data source the queue is the local SQLite file alone."""
    token_file: Path = dataclasses.field(default_factory=lambda: Path.home() / ".config" / APP_NAME / "notion_token")
    database_id: str = ""        # only used to build the "open queue" link (status.json's queue_url)
    data_source_id: str = ""     # the data source that is queried and written
    mapping: dict = dataclasses.field(default_factory=dict)   # see NotionMapping.from_dict; {} = English names

    @property
    def configured(self) -> bool:
        return bool(self.data_source_id)


@dataclasses.dataclass
class ReportConfig:
    """The morning report. It is always saved in the journal; publishing it as a row of a Notion data
    source is optional (see report.BoardMapping for `mapping`)."""
    notion_data_source_id: str = ""
    sender: str = APP_NAME
    mapping: dict = dataclasses.field(default_factory=dict)


_SECTIONS = {"model": ModelConfig, "notion": NotionConfig, "report": ReportConfig}


@dataclasses.dataclass
class Config:
    # paths
    data_dir: Path = dataclasses.field(default_factory=lambda: Path.home() / ".local/share" / APP_NAME)
    work_dir: Path = dataclasses.field(default_factory=lambda: Path.home() / "idle-agent-work")
    status_file: Path | None = None          # read by the menu bar app; default <data_dir>/status.json
    # guard
    idle_min: int = 30
    night_start: int = 1
    night_end: int = 7
    idle_night_min: int = 5
    swap_max_mb: int = 12000
    swap_growth_max_mb: int = 2500     # stop if swap grows this much after the model finished loading
    memory_stops_max: int = 3          # memory stops in a row (no task finished) before giving up for the night; 0 = never
    rehearsal_ignore_presence: bool = False   # REHEARSAL ONLY: act as if the user were away
    # execution
    task_limit_min: int = 0     # 0 = no time limit: a task may take the whole night (loops are still stopped)
    # one tool call (a shell command of the model) running longer than this many minutes has its processes
    # killed; the harness and the task go on. 0 = no limit
    tool_call_max_min: int = 20
    loop_in_a_row: int = 3
    loop_total: int = 5
    max_attempts: int = 2
    # a model that generates slower than this for slow_window_s is thrashing (memory pressure): the task
    # is stopped and requeued. Prefill (reading the prompt) never counts. 0 disables the check.
    min_generation_tps: float = 1.0
    slow_window_s: float = 120
    # freezing the user's apps while the model works (docs/design.md §4-bis, idle_agent/freeze/)
    freeze_apps: bool = False          # SIGSTOP the user's GUI apps for the working session, SIGCONT after
    freeze_never: list = dataclasses.field(default_factory=list)   # patterns added to the built-in never-freeze list
    freeze_also: list = dataclasses.field(default_factory=list)    # menu bar / background apps to freeze as well
    # automatic compaction of the conversation (docs/design.md §5-bis): starts when fewer tokens than this
    # are free. None = derived from the model's context window, see compaction_reserve_tokens().
    compaction_reserve: int | None = None
    # proactive tasks
    # entries of the two lists are paths or glob patterns (idle_agent/sources.py), expanded every night;
    # each source gets one task a week at most, the one checked longest ago first
    proactive_max_per_night: int | None = 0  # cap on proactive tasks created per night; 0 or null = no cap
    proactive_memory_dirs: list = dataclasses.field(default_factory=list)    # folders of notes, or single .md files
    proactive_cleanup_dirs: list = dataclasses.field(default_factory=list)   # folders to inspect for clean-up
    memory_stale_days: int = 90        # the fact check calls a note "old" when untouched for longer than this
    # the agent's own memory: lessons accepted by the user, added to the prompts of their task type
    lessons_max_chars: int = 2000      # at most this many characters of lessons per prompt; the newest win
    # language the model is asked to write its results in (used by every task prompt)
    output_language: str = "English"
    # sections
    model: ModelConfig = dataclasses.field(default_factory=ModelConfig)
    notion: NotionConfig = dataclasses.field(default_factory=NotionConfig)
    report: ReportConfig = dataclasses.field(default_factory=ReportConfig)

    def __post_init__(self) -> None:
        self.data_dir = Path(self.data_dir)
        self.work_dir = Path(self.work_dir)
        self.status_file = Path(self.status_file) if self.status_file else self.data_dir / "status.json"

    # ------------------------------------------------------------------ derived values
    def is_night(self, hour: int) -> bool:
        """Whether `hour` (0-23, local) is inside the night window night_start <= hour < night_end.
        The window may cross midnight (22 -> 7); equal values mean there is no night window."""
        if self.night_start <= self.night_end:
            return self.night_start <= hour < self.night_end
        return hour >= self.night_start or hour < self.night_end

    def compaction_reserve_tokens(self) -> int:
        """Compaction starts when fewer than this many tokens of the context window are free. After that
        point one more answer (max_tokens) and one tool result (~10K tokens) must still fit, so it should
        be at least max_tokens + 10000. Unless set explicitly: 30% of the context window."""
        if self.compaction_reserve is not None:
            return self.compaction_reserve
        return round(0.3 * self.model.context_window)

    def compact_at(self) -> int:
        """Size of the conversation, in tokens, above which the harness compacts it (to about half of this)."""
        return max(1, self.model.context_window - self.compaction_reserve_tokens())

    def compaction_warning(self) -> str:
        """Non-empty when the reserve does not leave room for one answer plus one tool result."""
        reserve = self.compaction_reserve_tokens()
        needed = self.model.max_tokens + TOOL_RESULT_TOKENS
        if reserve < needed:
            return (f"compaction reserve {reserve} is below max_tokens + {TOOL_RESULT_TOKENS} = {needed}: "
                    f"with a context window of {self.model.context_window} a long tool result may overflow "
                    f"the context before the harness compacts")
        return ""

    # ------------------------------------------------------------------ loading
    @classmethod
    def from_dict(cls, d: dict) -> "Config":
        """Config from plain data (the parsed JSON file). Raises ConfigError on anything unknown."""
        if not isinstance(d, dict):
            raise ConfigError("the configuration must be a JSON object")
        top = {f.name: f for f in dataclasses.fields(cls)}
        values: dict = {}
        for key, value in d.items():
            if key.startswith("_"):
                continue
            if key not in top:
                raise ConfigError(f"unknown configuration key '{key}'. Valid keys: {', '.join(sorted(top))}")
            if key in _SECTIONS:
                values[key] = _section(key, _SECTIONS[key], value)
            else:
                values[key] = _coerce(key, top[key], value)
        c = cls(**values)
        _check_mappings(c)
        warning = c.compaction_warning()
        if warning:
            log.warning(warning)
        return c

    @classmethod
    def load(cls, path: Path | None = None) -> "Config":
        f = Path(path) if path else default_config_file()
        if not f.exists():
            return cls()
        data = read_file(f)             # its errors name the file already
        try:
            return cls.from_dict(data)
        except ConfigError as e:
            raise ConfigError(f"{f}: {e}") from e

    @classmethod
    def load_or_defaults(cls) -> "tuple[Config, str | None]":
        """The user's configuration, or the defaults and what is wrong with the file: for whatever
        must keep working while the file is broken (thawing apps, doctor, the app's status)."""
        try:
            return cls.load(), None
        except ConfigError as e:
            return cls(), str(e)


def _check_mappings(c: "Config") -> None:
    """The two Notion mappings are checked when the configuration is read, not at the first use at night."""
    from idle_agent.queue.notion import NotionMapping       # imported here: these modules import the config
    from idle_agent.report import BoardMapping
    try:
        NotionMapping.from_dict(c.notion.mapping)
    except (ValueError, KeyError, AttributeError, TypeError) as e:
        raise ConfigError(f"notion.mapping is not valid: {e} (expected properties / states / types / priorities, "
                          f"see config.example.json)") from e
    try:
        BoardMapping.from_dict(c.report.mapping)
    except (ValueError, TypeError) as e:
        raise ConfigError(f"report.mapping is not valid: {e}") from e


def _is_path(field: dataclasses.Field) -> bool:
    return "Path" in str(field.type)


def _coerce(name: str, field: dataclasses.Field, value):
    if _is_path(field):
        if value in (None, ""):
            return None
        if not isinstance(value, str):
            raise ConfigError(f"'{name}' must be a path (a string)")
        return Path(value).expanduser()
    kind = str(field.type)
    if kind.startswith("list") and not isinstance(value, list):
        raise ConfigError(f"'{name}' must be a list")
    if kind.startswith("dict") and not isinstance(value, dict):
        raise ConfigError(f"'{name}' must be an object")
    if kind.startswith(("int", "float")) and value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
        raise ConfigError(f"'{name}' must be a number")
    if kind == "str" and not isinstance(value, str):
        raise ConfigError(f"'{name}' must be a string")
    if kind == "bool" and not isinstance(value, bool):
        raise ConfigError(f"'{name}' must be true or false")
    return value


def _section(name: str, cls, data):
    if not isinstance(data, dict):
        raise ConfigError(f"'{name}' must be an object")
    fields = {f.name: f for f in dataclasses.fields(cls)}
    values = {}
    for key, value in data.items():
        if key.startswith("_"):
            continue
        if key not in fields:
            raise ConfigError(f"unknown key '{key}' in section '{name}'. Valid keys: {', '.join(sorted(fields))}")
        value = _coerce(f"{name}.{key}", fields[key], value)
        if value is not None or not _is_path(fields[key]):
            values[key] = value
    return cls(**values)
