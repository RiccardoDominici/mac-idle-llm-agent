"""Queue interface (docs/design.md §3). Backends: local (SQLite) and notion (Notion database + local mirror)."""
from __future__ import annotations

import abc

from idle_agent.model import Task, State


LIST_LIMIT = 10_000      # "every task", for the commands that list the queue to a person


class Queue(abc.ABC):
    @abc.abstractmethod
    def add(self, c: Task) -> Task:
        """Store a new task; returns it with ids filled in."""

    @abc.abstractmethod
    def next_task(self) -> Task | None:
        """Highest-priority task in state Queued (non-proactive first, then priority, then oldest), or None."""

    @abc.abstractmethod
    def update(self, c: Task) -> None:
        """Persist every field of an existing task (state, outcome, result, attempts, duration)."""

    @abc.abstractmethod
    def list_tasks(self, states: list[State] | None = None, limit: int = 100) -> list[Task]:
        """Tasks, newest first, optionally filtered by state."""

    @abc.abstractmethod
    def read(self, id_: str) -> Task | None:
        """One task by its local id."""
