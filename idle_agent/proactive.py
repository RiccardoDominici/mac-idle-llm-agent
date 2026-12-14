"""Proactive tasks (docs/design.md §1, §6): what the agent gives itself when the queue is empty.

`generate(cfg, queue, now)` returns the NEXT task to enqueue now, as a list of one (or none); it
does not enqueue it. The agent calls it every time the queue is empty, so the tasks are created one
at a time, each when the one before is over: a night that ends early leaves no backlog behind.

Kinds:
- self_improvement   once a night, if something failed in the last 14 days;
- memory             one task per source per week: the folders of notes and the single Markdown
                     files of cfg.proactive_memory_dirs, plus the agent's own lessons folder;
- cleanup            one task per folder per week (cfg.proactive_cleanup_dirs).

The entries of both lists are paths or glob patterns, expanded here each time (idle_agent/sources.py):
a project created today is a source tonight.

Rotation of the memory and cleanup sources: a source is due when no proactive task of that type
was created for it in the last 7 days (a task in ANY state counts, even failed or cancelled); among
the due ones, those never checked come first, then the one checked longest ago. With more sources
than a week of nights can hold, every source still gets its turn: the rotation just takes longer.

Definitions:
- "night" = the calendar date 12 hours before `now`: 23:00 and 02:00 of the following day are the
  same night, and Monday 02:00 still belongs to Sunday night;
- cfg.proactive_max_per_night caps the proactive tasks created per night, counted on `created`,
  which is set from `now`; 0 or None = no cap (the default): the agent goes on while it may work.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

from idle_agent import lessons, sources
from idle_agent.queue.base import Queue
from idle_agent.tasks import self_improvement
from idle_agent.config import APP_NAME, Config
from idle_agent.model import Task, TaskType
from idle_agent.timeutil import aware as _aware, instant as _instant

REQUESTER = APP_NAME
PRIORITY = 3
LIST_LIMIT = 2000
EVERY = dt.timedelta(days=7)        # a source is checked again no sooner than this
MEMORY_INSTRUCTIONS = ("Propose which notes to merge, which look outdated and which links are missing, and "
                       "explain the results of the fact check. Do not modify the notes.")
CLEANUP_INSTRUCTIONS = ("Report what could be cleaned up in this folder (duplicate, old, temporary, very large "
                        "files). A list only: do not touch, move or delete anything.")


# ---------------------------------------------------------------- time
def night_of(now: dt.datetime) -> dt.date:
    return (now - dt.timedelta(hours=12)).date()


def week_of(night: dt.date) -> str:
    year, week, _ = night.isocalendar()
    return f"{year}-W{week:02d}"


def _night_window(now: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """Noon to noon around the night of `now`, in the timezone of `now`."""
    start = dt.datetime.combine(night_of(now), dt.time(12), tzinfo=_aware(now).tzinfo)
    return start, start + dt.timedelta(hours=24)


# ---------------------------------------------------------------- the kinds
def _new(now: dt.datetime, title: str, task_type: TaskType, instructions: str, folder: str) -> Task:
    created = _aware(now).astimezone(dt.timezone.utc).isoformat(timespec="seconds")
    return Task(title, task_type, instructions, folder=folder, priority=PRIORITY, requested_by=REQUESTER,
                   proactive=True, created=created, modified=created)


def source_list(cfg: Config) -> list[tuple[TaskType, Path]]:
    """Every (type, source) the rotation covers now, in a stable order: the memory sources (the
    lessons folder last, as soon as it holds one lesson), then the cleanup folders."""
    memory = sources.memory_sources(getattr(cfg, "proactive_memory_dirs", None))
    own = lessons.folder(cfg)
    if sources.note_count(own) >= 1 and own.resolve() not in {p.resolve() for p in memory}:
        memory.append(own)
    cleanup = sources.folder_sources(getattr(cfg, "proactive_cleanup_dirs", None))
    return [(TaskType.MEMORY, p) for p in memory] + [(TaskType.CLEANUP, p) for p in cleanup]


def _last_checked(proactive: list[Task]) -> dict[tuple[TaskType, str], dt.datetime]:
    """(type, folder) → when the newest proactive task for it was created."""
    last: dict[tuple[TaskType, str], dt.datetime] = {}
    for c in proactive:
        when = _instant(c.created)
        key = (c.type, c.folder)
        if c.folder and when is not None and (key not in last or when > last[key]):
            last[key] = when
    return last


def due_sources(cfg: Config, proactive: list[Task], now: dt.datetime) -> list[tuple[TaskType, Path]]:
    """The sources whose turn it is: first the never checked, then the one checked longest ago.
    Sources equally old alternate between the types (first memory source, first cleanup folder,
    second memory source…), so a long list of one type does not keep the other waiting for weeks."""
    last = _last_checked(proactive)
    limit = _aware(now) - EVERY
    position: dict[TaskType, int] = {}
    due = []
    for task_type, p in source_list(cfg):
        n = position[task_type] = position.get(task_type, -1) + 1
        when = last.get((task_type, str(p)))
        if when is None or when <= limit:
            due.append((when.timestamp() if when else float("-inf"), n, task_type.value != "memory", task_type, p))
    return [(task_type, p) for *_, task_type, p in sorted(due, key=lambda d: d[:3])]


def _source_task(now: dt.datetime, night: dt.date, task_type: TaskType, p: Path) -> Task:
    week = week_of(night)
    if task_type == TaskType.MEMORY:
        return _new(now, f"Memory: {sources.label(p)}, week {week}", TaskType.MEMORY, MEMORY_INSTRUCTIONS, str(p))
    return _new(now, f"Cleanup: {sources.label(p)}, week {week}", TaskType.CLEANUP, CLEANUP_INSTRUCTIONS, str(p))


def _self_improvement(cfg: Config, queue: Queue, now: dt.datetime, night: dt.date) -> Task | None:
    dest = Path(cfg.data_dir) / "proactive" / f"{night.isoformat()}-failures.md"
    if self_improvement.prepare_input(cfg, queue, now, dest) is None:
        return None
    return _new(now, f"Self-improvement, night {night.isoformat()}", TaskType.SELF_IMPROVEMENT, "", str(dest))


def cap(cfg: Config) -> int | None:
    """The most proactive tasks to create per night; None when there is no cap (0, null, negative)."""
    value = getattr(cfg, "proactive_max_per_night", None)
    return int(value) if value and int(value) > 0 else None


# ---------------------------------------------------------------- public
def generate(cfg: Config, queue: Queue, now: dt.datetime) -> list[Task]:
    """The next proactive task to enqueue at `now`: a list of one, or empty. The caller adds it to
    the queue and calls again when the queue is empty once more."""
    night = night_of(now)
    proactive = [c for c in queue.list_tasks(limit=LIST_LIMIT) if c.proactive]
    limit = cap(cfg)
    if limit is not None:
        start, end = _night_window(now)
        tonight = sum(1 for c in proactive if (t := _instant(c.created)) is not None and start <= t < end)
        if tonight >= limit:
            return []
    title = f"Self-improvement, night {night.isoformat()}"
    if not any(c.type == TaskType.SELF_IMPROVEMENT and c.title == title for c in proactive):
        c = _self_improvement(cfg, queue, now, night)
        if c is not None:
            return [c]
    for task_type, p in due_sources(cfg, proactive, now):
        return [_source_task(now, night, task_type, p)]
    return []

