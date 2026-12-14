"""What the user decides about a task: cancel it, accept or reject its result. One place for the rules,
used by the `idle-agent` commands and by the JSON API of the app (idle_agent/api/). Nothing is printed
here: each function returns what happened, or raises ActionError with a message for the user."""
from __future__ import annotations

import dataclasses

from idle_agent.config import Config
from idle_agent.model import State, Task, TaskType
from idle_agent.queue.base import Queue


class ActionError(Exception):
    """The action cannot be done; the message says why."""


@dataclasses.dataclass
class Review:
    task: Task
    verdict: str                                              # "Accepted" | "Rejected"
    lessons: list = dataclasses.field(default_factory=list)   # lessons.Lesson created by an accepted self_improvement
    skipped: list = dataclasses.field(default_factory=list)   # one reason per proposal not saved as a lesson


def find(queue: Queue, id_: str) -> Task:
    """The task with this id, or ActionError."""
    c = queue.read(id_)
    if c is None:
        raise ActionError(f"Task not found: {id_}")
    return c


def cancel(queue: Queue, cfg: Config, id_: str) -> Task:
    """Queued → Cancelled. Only a task that is still waiting can be cancelled."""
    c = find(queue, id_)
    if c.state is not State.QUEUED:
        raise ActionError(f"Task {c.id} cannot be cancelled: its state is '{c.state.value}' "
                          f"(only 'Queued' tasks can be cancelled).")
    c.state = State.CANCELLED
    queue.update(c)
    # a task cancelled after an interruption will not resume: its KV checkpoint is gigabytes of disk
    from idle_agent.execution import kv
    kv.remove(cfg, c.id)
    return c


def review(queue: Queue, cfg: Config, id_: str, accept: bool, note: str = "") -> Review:
    """Needs review → Done (accept) or Cancelled (reject). Only the task's state changes: its result (a
    branch, a file) is left exactly where it is; merging a branch stays a decision made by hand. An
    accepted self_improvement task becomes lessons, one per proposal (idle_agent/lessons.py)."""
    c = find(queue, id_)
    if c.state is not State.NEEDS_REVIEW:
        raise ActionError(f"Task {c.id} cannot be reviewed: its state is '{c.state.value}' "
                          f"(only 'Needs review' tasks can be accepted or rejected).")
    verdict = "Accepted" if accept else "Rejected"
    note = " ".join(str(note or "").split())
    c.state = State.DONE if accept else State.CANCELLED
    c.outcome = (c.outcome + " " if c.outcome else "") + f"[{verdict} in review{': ' + note if note else ''}]"
    queue.update(c)
    out = Review(c, verdict)
    if accept and c.type == TaskType.SELF_IMPROVEMENT:
        from idle_agent import lessons
        out.lessons, out.skipped = lessons.store_from_task(cfg, c)
    return out
