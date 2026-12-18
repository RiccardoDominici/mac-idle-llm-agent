"""`idle-agent doctor`: check that everything the agent needs is in place, and say how to fix what is not.

Every look at the outside world goes through `Probes`, so the checks can be tested without a Mac set up
for the agent (and without the network).
"""
from __future__ import annotations

import dataclasses
import os
import shlex
import shutil
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit

from idle_agent import launchd
from idle_agent.config import APP_BUNDLE, LAUNCHD_LABELS, Config, default_config_file
from idle_agent.execution import harness, kv
from idle_agent.execution.sandbox import SANDBOX_EXEC
from idle_agent.queue.notion import (NotionClient, NotionError, NotionMapping, load_token, missing_properties,
                                     schema_problems, text_from_rich)
from idle_agent.report import BoardMapping


@dataclasses.dataclass
class Check:
    ok: bool
    name: str
    detail: str = ""
    hint: str = ""          # how to fix it, shown only when not ok

    def line(self) -> str:
        text = f"{'✓' if self.ok else '✗'} {self.name}" + (f": {self.detail}" if self.detail else "")
        return text if self.ok or not self.hint else f"{text}\n    fix: {self.hint}"


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=2):
            return True
    except OSError:
        return False


def _sdk_version(python: str) -> str:
    """Version of openhands-sdk in that environment, "" when it is not there. Reads the package's metadata
    without importing it (the import takes seconds)."""
    code = "from importlib.metadata import version as v; v('openhands-tools'); print(v('openhands-sdk'))"
    try:
        return subprocess.run([python, "-I", "-c", code], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def _healthy(url: str) -> bool:
    try:
        with urllib.request.urlopen(url.rstrip("/") + "/health", timeout=5) as r:
            return r.status == 200
    except Exception:
        return False


@dataclasses.dataclass
class Probes:
    python_version: tuple = tuple(sys.version_info[:3])
    which: Callable[[str], str | None] = shutil.which
    exists: Callable[[Path], bool] = lambda p: Path(p).exists()
    port_open: Callable[[str, int], bool] = _port_open
    healthy: Callable[[str], bool] = _healthy
    sdk_version: Callable[[str], str] = _sdk_version
    launchd_loaded: Callable[[str], bool] = launchd.loaded
    home: Path = dataclasses.field(default_factory=Path.home)
    config_file: Path = dataclasses.field(default_factory=default_config_file)
    notion_transport: Callable | None = None        # None = the real HTTP transport
    harness_cmd: str = dataclasses.field(default_factory=lambda: os.environ.get("IDLE_AGENT_HARNESS_CMD", ""))


def _config(cfg: Config, config_error: str, p: Probes) -> Check:
    if config_error:
        return Check(False, "configuration", config_error, f"fix {p.config_file} (config.example.json lists every key); "
                     "the checks below use the defaults")
    if not p.exists(p.config_file):
        return Check(True, "configuration", f"{p.config_file} not found: using the defaults")
    return Check(True, "configuration", str(p.config_file))


def _model(cfg: Config, p: Probes) -> list[Check]:
    m = cfg.model
    checks = []
    if not m.server_cmd:
        checks.append(Check(False, "model server command", "model.server_cmd is not set",
                            'set "model": {"server_cmd": [...]} in the configuration to the command that starts '
                            "your model server (e.g. llama-server -m model.gguf --port 8099)"))
    else:
        exe = str(m.server_cmd[0])
        found = p.which(exe) if os.sep not in exe else (exe if p.exists(Path(exe).expanduser()) else None)
        checks.append(Check(bool(found), "model server command", found or f"'{exe}' not found",
                            "install it or put the full path of the executable in model.server_cmd"))
    u = urlsplit(m.server_url)
    host = u.hostname or "127.0.0.1"
    if u.scheme not in ("http", "https") or not u.hostname:
        checks.append(Check(False, "model server URL", f"'{m.server_url}' is not an http(s) URL",
                            'use something like "http://127.0.0.1:8099"'))
    elif not p.port_open(host, m.port):
        checks.append(Check(True, "model server port", f"{host}:{m.port} is free"))
    elif p.healthy(m.server_url):
        checks.append(Check(True, "model server port", f"a model server already answers on {m.server_url}"))
    else:
        checks.append(Check(False, "model server port", f"{host}:{m.port} is in use by something that does not answer /health",
                            "stop that program or choose another port in model.server_url (and in server_cmd)"))
    warning = cfg.compaction_warning()
    checks.append(Check(True, "compaction", f"warning: {warning}" if warning else
                        f"starts at {cfg.compact_at()} tokens of a {m.context_window} window"))
    checks.append(_kv(cfg))
    return checks


def _kv(cfg: Config) -> Check:
    """KV checkpoints for resume: on or off, where, and the flag the agent adds to the server command.
    Never a failure: without them a resumed task only takes longer to get going."""
    m, name = cfg.model, "KV checkpoints"
    off = kv.disabled_reason(cfg)
    slots = kv.parallel_slots(m.server_cmd)
    if off and m.kv_resume is not False and slots is not None and slots > 1:
        return Check(True, name, f"warning: off, {off}")       # wanted, but the command prevents it
    if off:
        return Check(True, name, f"off ({off}): a resumed task reads its conversation again")
    where = (f"the agent adds {kv.FLAG} {kv.directory(cfg)} to the server command" if kv.own_directory(cfg)
             else f"in the {kv.FLAG} of the server command, {kv.directory(cfg)}")
    detail = (f"on (llama.cpp only): {where}; saved at most every {m.kv_save_interval_s:g} s while a task runs, "
              f"when the conversation grew by {m.kv_min_new_tokens} tokens, at most {m.kv_max_disk_mb} MB on disk")
    if kv.parallel_slots(m.server_cmd) is None and m.server_cmd:
        detail += "; warning: the server command has no -np 1, and only slot 0 is saved"
    return Check(True, name, detail)


def _freeze(cfg: Config) -> Check:
    """Frozen apps while the agent is idle (or gone) are a failure: nothing would thaw them."""
    from idle_agent import status as st
    from idle_agent.freeze import state
    name = "app freezing"
    recorded = state.read(cfg.data_dir)
    status = st.read(cfg.status_file)
    working = st.busy(status)
    if recorded is not None and not working:
        apps = ", ".join(state.app_names(recorded)) or "unreadable state file"
        return Check(False, name, f"{len(recorded['processes'])} processes are recorded as frozen while the agent "
                     f"is idle ({apps})", "run `idle-agent thaw`")
    if recorded is not None:
        return Check(True, name, f"on, frozen now: {', '.join(state.app_names(recorded))}")
    if not cfg.freeze_apps:
        return Check(True, name, "off (freeze_apps): other apps keep running while the model works")
    return Check(True, name, f"on: {len(cfg.freeze_never)} entries in freeze_never besides the built-in list; "
                 "`idle-agent freeze --dry-run` lists what would be frozen")


@dataclasses.dataclass
class QueueProbe:
    """One read-only look at the Notion queue: used by `doctor` and by the app's "test the connection"."""
    configured: bool
    token_present: bool
    check: Check
    title: str | None = None                                           # the database's title, when it was read
    missing: list = dataclasses.field(default_factory=list)            # mapped columns the database lacks


def probe_notion_queue(cfg: Config, transport=None) -> QueueProbe:
    """Read the queue's data source once (no write) and compare it with the mapping. The token is
    read from its file and never returned."""
    n = cfg.notion
    token = load_token(n.token_file)
    if not token:
        return QueueProbe(n.configured, False, Check(
            False, "Notion token", f"no token in {n.token_file}",
            f"create an internal integration on notion.so/my-integrations, save its token in {n.token_file} "
            "and chmod 600 it"))
    if not n.configured:
        return QueueProbe(False, True, Check(True, "Notion queue", "not configured: local queue only"))
    client = NotionClient(token, data_source_id=n.data_source_id, transport=transport, sleep=lambda s: None)
    try:
        mapping = NotionMapping.from_dict(n.mapping)
        source = client.read_data_source()
    except (ValueError, KeyError) as e:
        return QueueProbe(True, True, Check(False, "Notion mapping", str(e), "fix notion.mapping in the configuration"))
    except NotionError as e:
        return QueueProbe(True, True, Check(False, "Notion queue", f"cannot read the data source: {e}",
                                            "check notion.data_source_id and that the database is shared with the integration"))
    props = source.get("properties", {})
    problems = schema_problems(props, mapping)
    check = Check(not problems, "Notion queue", "; ".join(problems) or "reachable, schema matches the mapping",
                  "add or rename the properties in Notion, or adapt notion.mapping "
                  "(`idle-agent notion-setup` creates a matching database)")
    title = text_from_rich(source.get("title")) if isinstance(source.get("title"), list) else str(source.get("name") or "")
    return QueueProbe(True, True, check, title or None, missing_properties(props, mapping))


def _notion(cfg: Config, p: Probes) -> list[Check]:
    n = cfg.notion
    if not n.configured and not cfg.report.notion_data_source_id:
        return [Check(True, "Notion", "not configured: local queue only")]
    queue = probe_notion_queue(cfg, p.notion_transport)
    if not queue.token_present:
        return [queue.check]
    checks = [queue.check]
    client = NotionClient(load_token(n.token_file), data_source_id=n.data_source_id, transport=p.notion_transport,
                          sleep=lambda s: None)
    if cfg.report.notion_data_source_id:
        try:
            board = BoardMapping.from_dict(cfg.report.mapping)
            props = client.read_data_source(cfg.report.notion_data_source_id).get("properties", {})
        except ValueError as e:
            checks.append(Check(False, "Notion report", str(e), "fix report.mapping in the configuration"))
        except NotionError as e:
            checks.append(Check(False, "Notion report", f"cannot read the data source: {e}",
                                "check report.notion_data_source_id and that it is shared with the integration"))
        else:
            wanted = [board.title, board.due, board.sender, *board.select, *board.text]
            missing = [name for name in wanted if name and name not in props]
            checks.append(Check(not missing, "Notion report",
                                ("missing properties: " + ", ".join(missing)) if missing else "reachable, columns found",
                                "add the columns in Notion or adapt report.mapping"))
    return checks


def _harness(cfg: Config, p: Probes) -> Check:
    """The private Python environment of the OpenHands SDK, or the command that replaces it."""
    exe = shlex.split(p.harness_cmd)[0] if p.harness_cmd.strip() else str(harness.venv_python(cfg))
    found = p.which(exe)
    if not found:
        return Check(False, "OpenHands SDK", f"{exe} not found", "run ./install.sh from the repository: it installs the SDK there")
    if p.harness_cmd.strip():
        return Check(True, "OpenHands SDK", f"replaced by IDLE_AGENT_HARNESS_CMD: {found}")
    version = p.sdk_version(exe)
    return Check(version == harness.sdk_version(), "OpenHands SDK", version or "installed, but it cannot be imported",
                 f"version {harness.sdk_version()} is needed: run ./install.sh from the repository")


def run_checks(cfg: Config, config_error: str = "", probes: Probes | None = None) -> list[Check]:
    p = probes or Probes()
    checks = [
        Check(p.python_version >= (3, 10), "Python", ".".join(map(str, p.python_version)),
              "Python 3.10 or newer is needed: install it and run install.sh again (PYTHON=/path/to/python3 ./install.sh)"),
        _config(cfg, config_error, p),
    ]
    checks.append(_harness(cfg, p))
    checks.append(Check(p.exists(Path(SANDBOX_EXEC)), "sandbox-exec", SANDBOX_EXEC if p.exists(Path(SANDBOX_EXEC)) else "not found",
                        "sandbox-exec ships with macOS: the agent only runs on a Mac"))
    checks += _model(cfg, p)
    checks += _notion(cfg, p)
    checks.append(_freeze(cfg))
    # install.sh puts it in /Applications, or in ~/Applications when /Applications is not writable
    places = [Path("/Applications") / APP_BUNDLE, p.home / "Applications" / APP_BUNDLE]
    app = next((a for a in places if p.exists(a)), None)
    checks.append(Check(app is not None, "menu bar app", str(app) if app else f"{places[0]} not found (nor in ~/Applications)",
                        "run ./install.sh from the repository"))
    for label in LAUNCHD_LABELS:
        loaded = p.launchd_loaded(label)
        checks.append(Check(loaded, f"LaunchAgent {label}", "loaded" if loaded else "not loaded",
                            "run ./install.sh from the repository"))
    return checks


def main(cfg: Config, config_error: str = "", probes: Probes | None = None, out=print) -> int:
    checks = run_checks(cfg, config_error, probes)
    for c in checks:
        out(c.line())
    failed = sum(1 for c in checks if not c.ok)
    out(f"\n{len(checks) - failed} of {len(checks)} checks passed." + ("" if not failed else f" {failed} to fix."))
    return 1 if failed else 0
