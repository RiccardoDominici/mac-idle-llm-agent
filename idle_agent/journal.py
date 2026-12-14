"""The agent's journal (docs/design.md §8-bis): one JSON event per line, one file per day, plus a
folder per task. Everything needed to reconstruct a night goes through here. Never write secrets."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import traceback
from pathlib import Path

_LOCK = threading.Lock()
# values that look like credentials are masked before anything reaches the disk
_SECRET = re.compile(r"(ntn_|secret_|sk-|ghp_|github_pat_|xox[baprs]-)[A-Za-z0-9_\-]{8,}")
_SECRET_KEYS = {"token", "api_key", "apikey", "password", "authorization", "env"}


def _mask(v):
    if isinstance(v, str):
        return _SECRET.sub("[SECRET]", v)
    if isinstance(v, dict):
        return {k: ("[OMITTED]" if k.lower() in _SECRET_KEYS else _mask(x)) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_mask(x) for x in v]
    return v


def folder(data_dir: Path) -> Path:
    """Where the agent keeps its journal: <data_dir>/journal."""
    return Path(data_dir) / "journal"


def default_folder(cfg) -> Path:
    """Where the journal of this configuration is read from: its folder, or IDLE_AGENT_JOURNAL."""
    return Path(os.environ.get("IDLE_AGENT_JOURNAL") or folder(cfg.data_dir))


class Journal:
    def __init__(self, folder: Path):
        self.folder = Path(folder)
        (self.folder / "tasks").mkdir(parents=True, exist_ok=True)
        (self.folder / "server").mkdir(parents=True, exist_ok=True)

    def day_file(self, day: dt.date | None = None) -> Path:
        return self.folder / f"{(day or dt.date.today()).isoformat()}.jsonl"

    def write(self, event: str, **fields) -> None:
        record = {"time": dt.datetime.now().astimezone().isoformat(timespec="seconds"), "event": event,
                **_mask(fields)}
        text = json.dumps(record, ensure_ascii=False, default=str)
        with _LOCK, open(self.day_file(), "a", encoding="utf-8") as f:
            f.write(text + "\n")
            f.flush()
            os.fsync(f.fileno())    # a crash must not lose the last events: they are the useful ones

    def error(self, event: str, exc: BaseException, **fields) -> None:
        self.write(event, error=repr(exc),
                    traceback="".join(traceback.format_exception(type(exc), exc, exc.__traceback__)), **fields)

    def task_dir(self, id_: str) -> Path:
        p = self.folder / "tasks" / id_
        p.mkdir(parents=True, exist_ok=True)
        return p

    def save_task_file(self, id_: str, name: str, content: str) -> Path:
        p = self.task_dir(id_) / name
        p.write_text(_mask(content), encoding="utf-8")
        return p

    def log_server(self) -> Path:
        return self.folder / "server" / f"{dt.date.today().isoformat()}.log"

    # ------------------------------------------------------------------ reading back
    def read(self, day: dt.date | None = None, task: str | None = None) -> list[dict]:
        f = self.day_file(day)
        if not f.exists():
            return []
        lines = [json.loads(l) for l in f.read_text(encoding="utf-8").splitlines() if l.strip()]
        if task:
            lines = [r for r in lines if r.get("task") == task or r.get("id") == task]
        return lines

    def read_range(self, since=None, limit: int | None = None, task: str | None = None) -> list[dict]:
        """Events of every day, oldest first: those at or after `since` (a datetime or an ISO string),
        only those about `task`, and at most the `limit` most recent ones. Lines that are not JSON are
        skipped; days are read from the newest back, and no further than needed."""
        from idle_agent.timeutil import instant
        start = instant(since) if since else None
        out: list[dict] = []
        for f in sorted(self.folder.glob("[0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9].jsonl"), reverse=True):
            if start is not None and f.stem < (start.astimezone().date() - dt.timedelta(days=1)).isoformat():
                break
            day: list[dict] = []
            try:
                lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
            except OSError:
                continue
            for line in lines:
                if task and task not in line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(r, dict) or (task and r.get("task") != task and r.get("id") != task):
                    continue
                if start is not None:
                    when = instant(r.get("time", ""))
                    if when is None or when < start:
                        continue
                day.append(r)
            out = day + out
            if limit is not None and len(out) >= limit:
                break
        return out[max(0, len(out) - limit):] if limit is not None and limit >= 0 else out


def format_event(r: dict) -> str:
    """One readable line per event, for `idle-agent journal`."""
    clock = r.get("time", "")[11:19]
    rest = {k: v for k, v in r.items() if k not in ("time", "event", "traceback")}
    details = " ".join(f"{k}={v}" for k, v in rest.items())
    line = f"{clock}  {r.get('event', '?'):<22} {details}"
    if "traceback" in r:
        line += "\n" + "\n".join("      " + l for l in r["traceback"].rstrip().splitlines())
    return line
