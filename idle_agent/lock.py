"""The run-task lock: `<data_dir>/run-task.lock` holds the pid of an `idle-agent run-task` in progress.

While it is held by a live process the background loop neither starts work nor touches status.json
(it would otherwise see a model server that is not its own and publish "idle" over the manual run).
A lock whose process is gone is stale and is removed by whoever looks at it.
"""
from __future__ import annotations

import os
from pathlib import Path

from idle_agent.execution.processes import alive


def lock_file(data_dir: Path) -> Path:
    return Path(data_dir) / "run-task.lock"


def holder(data_dir: Path) -> int | None:
    """Pid of the live process holding the lock, None if nobody does (a stale lock is removed)."""
    f = lock_file(data_dir)
    try:
        pid = int(f.read_text().strip())
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        pid = 0
    if pid > 0 and alive(pid):
        return pid
    f.unlink(missing_ok=True)
    return None


def acquire(data_dir: Path) -> int | None:
    """Take the lock for this process. Returns None on success, or the pid of the live holder."""
    other = holder(data_dir)
    if other == os.getpid():
        return None
    if other is not None:
        return other
    f = lock_file(data_dir)
    f.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(f, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    except FileExistsError:                 # someone took it between the check and now
        return acquire(data_dir)
    with os.fdopen(fd, "w") as out:
        out.write(str(os.getpid()))
    return None


def release(data_dir: Path) -> None:
    """Drop the lock if this process holds it."""
    f = lock_file(data_dir)
    try:
        if int(f.read_text().strip()) == os.getpid():
            f.unlink(missing_ok=True)
    except (OSError, ValueError):
        pass
