"""Resume an interrupted attempt from where it stopped (docs/design.md §5-bis).

An attempt is everything between "copy prepared" and "check done". Its record is written as soon as
the working copy exists, so that also a crash or a reboot (not only "the user came back") resumes
the same attempt: same working copy with the files already written, same pi session (pi gets
`--session-id` and replays the conversation, compacted if needed), time limit reduced by the time
already spent. The record is removed when the attempt is counted (check done) or the task cannot run.

`phase`: "pi" while the model works, "check" once pi ended but the check has not run yet: then a
resume only runs the check.

Continuation (types with `continue_after_failed_check`, i.e. generic): when a counted attempt fails
its check and the task will be retried, the record is replaced by one for the NEXT attempt: same
working copy, a new pi session, `previous_failure` = why the check failed, `pending` = True until
that attempt starts. So the retry builds on the files already written instead of a fresh copy.
"""
from __future__ import annotations

import dataclasses
import json
import uuid
from pathlib import Path

from idle_agent import atomic
from idle_agent.execution.workcopy import WorkCopy


@dataclasses.dataclass
class ResumeRecord:
    task: str
    session: str                       # pi session id (UUID) of this attempt
    workcopy: dict                         # WorkCopy fields, paths as strings
    phase: str = "pi"                    # "pi" | "check"
    seconds: float = 0.0                # pi time already spent in this attempt
    interruptions: int = 0
    pi_end: dict = dataclasses.field(default_factory=dict)   # pi outcome, when phase == "check"
    previous_failure: str = ""         # non-empty: this attempt continues in the copy of a failed one (the reason)
    pending: bool = False              # a continuation that has not started yet (starting it is not an interruption)

    @staticmethod
    def new(task: str, workcopy: WorkCopy) -> "ResumeRecord":
        return ResumeRecord(task, str(uuid.uuid4()), _workcopy_dict(workcopy))

    def continuation(self, reason: str) -> "ResumeRecord":
        """The record of the next attempt, in the same working copy with a new conversation."""
        return ResumeRecord(self.task, str(uuid.uuid4()), dict(self.workcopy),
                            previous_failure=reason or "the check failed", pending=True)

    def restore_workcopy(self) -> WorkCopy | None:
        """The working copy, or None if it is gone (deleted by hand): then start a new attempt."""
        d = dict(self.workcopy)
        for k in ("root", "work", "repo", "gitdir"):
            if d.get(k):
                d[k] = Path(d[k])
        c = WorkCopy(**{k: v for k, v in d.items() if k in {f.name for f in dataclasses.fields(WorkCopy)}})
        if not c.work.is_dir() or (c.git and not (c.gitdir and c.gitdir.is_dir())):
            return None
        return c


def _workcopy_dict(c: WorkCopy) -> dict:
    d = dataclasses.asdict(c)
    d.pop("profile", None)
    return {k: (str(v) if isinstance(v, Path) else v) for k, v in d.items()}


def _file(data_dir: Path, task: str) -> Path:
    return Path(data_dir) / "resume" / f"{task}.json"


def read(data_dir: Path, task: str) -> ResumeRecord | None:
    f = _file(data_dir, task)
    try:
        d = json.loads(f.read_text())
        return ResumeRecord(**{k: v for k, v in d.items() if k in {x.name for x in dataclasses.fields(ResumeRecord)}})
    except (OSError, ValueError, TypeError):
        return None


def save(data_dir: Path, r: ResumeRecord) -> None:
    atomic.write(_file(data_dir, r.task), json.dumps(dataclasses.asdict(r), ensure_ascii=False, indent=1))


def remove(data_dir: Path, task: str) -> None:
    _file(data_dir, task).unlink(missing_ok=True)
