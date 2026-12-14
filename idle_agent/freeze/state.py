"""The state file `<data_dir>/frozen.json` and the lock around every freeze and thaw.

The file is written (and synced) BEFORE the first SIGSTOP and removed only once every recorded
process is running again, so whatever happens in between, anyone can thaw from it: the agent, the
watchdog, `idle-agent thaw`, the next start of the agent."""
from __future__ import annotations

import contextlib
import fcntl
import json
from pathlib import Path

from idle_agent import atomic

STATE_FILE = "frozen.json"
LOCK_FILE = "frozen.lock"


def state_file(data_dir: Path) -> Path:
    return Path(data_dir) / STATE_FILE


@contextlib.contextmanager
def locked(data_dir: Path):
    """One freeze or thaw at a time across processes (the lock dies with its holder)."""
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    with open(Path(data_dir) / LOCK_FILE, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def read(data_dir: Path) -> dict | None:
    """The recorded freeze, None when nothing is recorded. An unreadable file counts as an empty
    record, so that it is still noticed and cleared."""
    f = state_file(data_dir)
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"id": "", "processes": [], "unreadable": True}
    if not isinstance(data, dict) or not isinstance(data.get("processes"), list):
        return {"id": "", "processes": [], "unreadable": True}
    data["processes"] = [p for p in data["processes"]
                         if isinstance(p, dict) and isinstance(p.get("pid"), int) and p["pid"] > 1]
    return data


def write(data_dir: Path, data: dict) -> None:
    """Atomic and synced: the record must be on disk before any process is stopped."""
    atomic.write(state_file(data_dir), json.dumps(data, ensure_ascii=False, indent=1), sync=True)


def clear(data_dir: Path) -> None:
    state_file(data_dir).unlink(missing_ok=True)


def app_names(data: dict | None) -> list[str]:
    return sorted({str(p.get("app", "")) for p in (data or {}).get("processes", []) if p.get("app")})
