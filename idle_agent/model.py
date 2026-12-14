"""Data model shared by every part of the agent: a queued task and its states (docs/design.md §3, §6)."""
from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import uuid


class State(str, enum.Enum):
    QUEUED = "Queued"
    RUNNING = "Running"
    DONE = "Done"
    FAILED = "Failed"
    NEEDS_REVIEW = "Needs review"
    CANCELLED = "Cancelled"


class TaskType(str, enum.Enum):
    MEMORY = "memory"
    CLEANUP = "cleanup"
    SELF_IMPROVEMENT = "self_improvement"
    TESTS = "tests"
    DOCS = "docs"
    RESEARCH = "research"
    GENERIC = "generic"


class UnknownType(str):
    """The type of a task whose type this version does not have: one that was removed after the task
    was written to the queue, or a name the agent never knew. It only keeps the name, so old tasks
    can still be listed, shown and reported; it has no handler, so a task of this type that is still
    queued fails at once with a clear outcome (execution/run_task.py). Never a member of TaskType:
    it is not offered by the CLI, the Notion schema or the prompts."""

    @property
    def value(self) -> str:
        return str(self)


def parse_type(name: str) -> "TaskType | UnknownType":
    """The type called `name`; an UnknownType carrying the name if there is none (never raises)."""
    try:
        return TaskType(name)
    except ValueError:
        return UnknownType(name)


PRIORITIES = {"high": 1, "normal": 2, "low": 3}      # the names a person uses → Task.priority
PRIORITY_NAME = {v: k for k, v in PRIORITIES.items()}


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


@dataclasses.dataclass
class Task:
    title: str
    type: TaskType | UnknownType     # UnknownType only for tasks read back from a queue
    instructions: str
    folder: str = ""                 # project folder (code tasks) or input path; may be empty
    priority: int = 2                  # 1 = high, 2 = normal, 3 = low
    requested_by: str = "user"
    state: State = State.QUEUED
    outcome: str = ""
    result: str = ""                # git branch or file path produced
    duration_min: float = 0.0
    attempts: int = 0
    proactive: bool = False
    id: str = dataclasses.field(default_factory=lambda: uuid.uuid4().hex[:8])
    notion_id: str = ""                # page id when the task lives in Notion
    created: str = dataclasses.field(default_factory=now_iso)
    modified: str = dataclasses.field(default_factory=now_iso)

    def to_dict(self) -> dict:
        d = dataclasses.asdict(self)
        d["type"] = self.type.value
        d["state"] = self.state.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Task":
        d = dict(d)
        d["type"] = parse_type(d["type"])
        d["state"] = State(d["state"])
        known = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in d.items() if k in known})
