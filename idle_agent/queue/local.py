"""Local queue on SQLite (docs/design.md §3): the backend without network and the local mirror of the queue.

One connection per call, WAL mode, 30 s timeout: several processes can read and write the same
queue without blocking each other for long.
"""
from __future__ import annotations

import contextlib
import dataclasses
import sqlite3
from pathlib import Path
from typing import Iterator

from idle_agent.queue.base import Queue
from idle_agent.model import Task, State, now_iso

TIMEOUT_S = 30

COLUMNS = (
    "id", "title", "type", "instructions", "folder", "priority", "requested_by", "state",
    "outcome", "result", "duration_min", "attempts", "proactive", "notion_id", "created", "modified",
)
# The schema must stay aligned with the fields of Task (checked in the tests).
_TASK_FIELDS = tuple(f.name for f in dataclasses.fields(Task))
assert set(COLUMNS) == set(_TASK_FIELDS), "SQLite columns not aligned with Task"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id           TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    type         TEXT NOT NULL,
    instructions   TEXT NOT NULL DEFAULT '',
    folder     TEXT NOT NULL DEFAULT '',
    priority     INTEGER NOT NULL DEFAULT 2,
    requested_by TEXT NOT NULL DEFAULT '',
    state        TEXT NOT NULL,
    outcome        TEXT NOT NULL DEFAULT '',
    result    TEXT NOT NULL DEFAULT '',
    duration_min   REAL NOT NULL DEFAULT 0,
    attempts    INTEGER NOT NULL DEFAULT 0,
    proactive    INTEGER NOT NULL DEFAULT 0,
    notion_id    TEXT NOT NULL DEFAULT '',
    created       TEXT NOT NULL,
    modified   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_queue ON tasks (state, proactive, priority, created);
CREATE INDEX IF NOT EXISTS idx_tasks_notion ON tasks (notion_id);
"""


class LocalQueue(Queue):
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript(_SCHEMA)

    @contextlib.contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.path, timeout=TIMEOUT_S)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except BaseException:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ---- Queue interface ----

    def add(self, c: Task) -> Task:
        with self._connection() as conn:
            conn.execute(_insert_sql(), _tuple(c))
        return c

    def next_task(self) -> Task | None:
        # Non-proactive before proactive, then priority (1 = high), then the oldest.
        # rowid breaks ties within the same second: `created` has a resolution of one second.
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE state = ? "
                "ORDER BY proactive ASC, priority ASC, created ASC, rowid ASC LIMIT 1",
                (State.QUEUED.value,),
            ).fetchone()
        return _from_row(row) if row else None

    def update(self, c: Task) -> None:
        c.modified = now_iso()
        values = _values(c)
        columns = [k for k in COLUMNS if k != "id"]
        sql = f"UPDATE tasks SET {', '.join(k + ' = ?' for k in columns)} WHERE id = ?"
        with self._connection() as conn:
            outcome = conn.execute(sql, [values[k] for k in columns] + [c.id])
            if outcome.rowcount == 0:
                raise KeyError(f"task not found: {c.id}")

    def list_tasks(self, states: list[State] | None = None, limit: int = 100) -> list[Task]:
        sql = "SELECT * FROM tasks"
        params: list = []
        if states:
            sql += " WHERE state IN (" + ", ".join("?" * len(states)) + ")"
            params += [s.value for s in states]
        sql += " ORDER BY created DESC, rowid DESC LIMIT ?"
        params.append(limit)
        with self._connection() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [_from_row(r) for r in rows]

    def read(self, id_: str) -> Task | None:
        with self._connection() as conn:
            row = conn.execute("SELECT * FROM tasks WHERE id = ?", (id_,)).fetchone()
        return _from_row(row) if row else None

    # ---- extensions for the Notion mirror ----

    def upsert(self, c: Task) -> None:
        """Insert the task or replace the one with the same id, without touching `modified`."""
        assignments = ", ".join(f"{k} = excluded.{k}" for k in COLUMNS if k != "id")
        sql = _insert_sql() + f" ON CONFLICT (id) DO UPDATE SET {assignments}"
        with self._connection() as conn:
            conn.execute(sql, _tuple(c))

    def by_notion_id(self, nid: str) -> Task | None:
        with self._connection() as conn:
            row = conn.execute(
                "SELECT * FROM tasks WHERE notion_id = ? ORDER BY rowid LIMIT 1", (nid,)
            ).fetchone()
        return _from_row(row) if row else None


def _insert_sql() -> str:
    placeholders = ", ".join("?" * len(COLUMNS))
    return f"INSERT INTO tasks ({', '.join(COLUMNS)}) VALUES ({placeholders})"


def _values(c: Task) -> dict:
    d = c.to_dict()
    d["proactive"] = int(bool(d["proactive"]))
    return {k: d[k] for k in COLUMNS}


def _tuple(c: Task) -> tuple:
    values = _values(c)
    return tuple(values[k] for k in COLUMNS)


def _from_row(row: sqlite3.Row) -> Task:
    d = dict(row)
    d["proactive"] = bool(d["proactive"])
    return Task.from_dict(d)
