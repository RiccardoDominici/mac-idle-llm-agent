"""Shared status file between the agent and the screen saver / menu bar app (docs/design.md §7).

The agent writes it atomically; the Swift app only reads it. Control goes the other way through three
plain files in the data dir: DONT_START ("don't start tonight"), STOP_NOW ("stop now") and
START_NOW ("start now": work even while the user is at the Mac, until the queue is empty).
The full contract is in docs/contract.md.

Schema (all keys always present):
{
  "phase": "idle" | "starting" | "working" | "stopping",
  "task": null | {"id": str, "title": str, "type": str, "started": ISO-8601},
  "session": {"started": ISO-8601 | null, "done": int, "failed": int},
  "memory": {"free_pct": int | null, "swap_mb": int | null},
  "tokens_per_s": float | null,
  "message": str,
  "manual": bool,            # started with "Start now": the screen saver must not stop it
  "queue_url": str,          # where the queue can be opened (the Notion database), "" if unknown
  "freeze": {"enabled": bool, "builtin_never": [str], "config_never": [str], "frozen": [str]},
  "updated": ISO-8601
}
"""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from idle_agent import atomic
from idle_agent.model import now_iso
from idle_agent.timeutil import instant

PHASES = ("idle", "starting", "working", "stopping")


def empty() -> dict:
    return {"phase": "idle", "task": None,
            "session": {"started": None, "done": 0, "failed": 0},
            "memory": {"free_pct": None, "swap_mb": None},
            "tokens_per_s": None, "message": "", "manual": False, "queue_url": "",
            "freeze": {"enabled": False, "builtin_never": [], "config_never": [], "frozen": []},
            "updated": now_iso()}


def read_raw(path: Path) -> dict | None:
    """The file exactly as it is; None when it is missing, unreadable or not a JSON object."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def read(path: Path) -> dict:
    """The status with every key present: what the file lacks (or all of it) is the empty status."""
    return {**empty(), **(read_raw(path) or {})}


FRESH_S = 180       # the agent rewrites the file at least every 30 s while it works (docs/contract.md)


def busy(status: dict) -> bool:
    """Whether a live agent is at work: the phase is not idle and the file was written in the last
    FRESH_S seconds. An old "working" status is an agent that died without cleaning up."""
    when = instant(status.get("updated") or "")
    if status.get("phase", "idle") == "idle" or when is None:
        return False
    return abs((dt.datetime.now(dt.timezone.utc) - when).total_seconds()) < FRESH_S


def write(path: Path, status: dict) -> None:
    """Atomic write (temp file + rename) so the reader never sees half a file."""
    assert status.get("phase") in PHASES, status.get("phase")
    status = {**status, "updated": now_iso()}
    atomic.write(path, json.dumps(status, ensure_ascii=False, indent=1))


def stop_now_file(data_dir: Path) -> Path:
    return Path(data_dir) / "STOP_NOW"


def dont_start_file(data_dir: Path) -> Path:
    return Path(data_dir) / "DONT_START"


def dont_start_expiry(created: dt.datetime, night_end: int) -> dt.datetime:
    """When a "don't start tonight" request stops counting: the first end of a night window
    (night_end:00, local time) after it was made. So it covers the coming night, or the rest of the
    current one, and never the night after."""
    end = created.replace(hour=night_end % 24, minute=0, second=0, microsecond=0)
    return end if end > created else end + dt.timedelta(days=1)


def start_now_file(data_dir: Path) -> Path:
    return Path(data_dir) / "START_NOW"


CONTROL_ACTIONS = ("start_now", "stop_now", "dont_start_tonight", "allow_tonight")


def control(data_dir: Path, action: str) -> None:
    """The four requests of the menu, done exactly as the app does them (docs/contract.md): "Start now"
    creates START_NOW and removes STOP_NOW, "Stop now" the reverse, "Don't start tonight" creates
    DONT_START and "allow tonight" removes it. A file that exists is left as it is: its age counts."""
    if action not in CONTROL_ACTIONS:
        raise ValueError(f"unknown action '{action}' (one of: {', '.join(CONTROL_ACTIONS)})")
    create, remove = {
        "start_now": (start_now_file, stop_now_file),
        "stop_now": (stop_now_file, start_now_file),
        "dont_start_tonight": (dont_start_file, None),
        "allow_tonight": (None, dont_start_file),
    }[action]
    Path(data_dir).mkdir(parents=True, exist_ok=True)
    if remove is not None:
        remove(data_dir).unlink(missing_ok=True)
    if create is not None and not create(data_dir).exists():
        create(data_dir).write_text(now_iso() + "\n")
