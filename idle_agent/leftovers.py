"""Leftover processes after a crash (docs/design.md §4: the model must never stay loaded when the agent is gone).

The model server and the harness run in their own sessions, so if the agent dies hard (SIGKILL, crash, logout)
they survive it. Each one is recorded in a pid file while alive; at startup the agent kills whatever is
still recorded, after checking the process really is ours (pids get reused)."""
from __future__ import annotations

import os
import signal
import subprocess
import time
from pathlib import Path

from idle_agent.execution.processes import alive

# what the command line of each recorded process must contain to be considered ours. Whoever records
# a process can add its own signature: the model server records its whole configured command line, so
# that a generic launcher (python3 -m …, sh start.sh) is never matched by name alone when a pid is reused.
SIGNATURES = {"server": ("llama-server",), "harness": ("openhands_runner", "sandbox-exec")}


def _dir(data_dir: Path) -> Path:
    d = Path(data_dir) / "pid"
    d.mkdir(parents=True, exist_ok=True)
    return d


def record(data_dir: Path, name: str, pid: int, signature: str = "") -> None:
    (_dir(data_dir) / f"{name}.pid").write_text(f"{pid}\n{signature}".rstrip())


def remove(data_dir: Path, name: str) -> None:
    (_dir(data_dir) / f"{name}.pid").unlink(missing_ok=True)


def _command(pid: int) -> str:
    r = subprocess.run(["ps", "-o", "command=", "-p", str(pid)], capture_output=True, text=True)
    return r.stdout.strip()


def clean_up(data_dir: Path) -> list[str]:
    """Kill recorded leftovers (whole process group). Returns a description of what was killed."""
    killed = []
    for f in sorted(_dir(data_dir).glob("*.pid")):
        name = f.stem
        try:
            first, _, signature = f.read_text().strip().partition("\n")
            pid = int(first.strip())
        except ValueError:
            f.unlink(missing_ok=True)
            continue
        cmd = _command(pid) if alive(pid) else ""
        if cmd and any(s in cmd for s in (*SIGNATURES.get(name, ()), *filter(None, [signature.strip()]))):
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(pid, sig)
                except (ProcessLookupError, PermissionError):
                    break
                for _ in range(40):
                    if not alive(pid):
                        break
                    time.sleep(0.2)
                if not alive(pid):
                    break
            killed.append(f"{name} pid {pid}: {cmd[:80]}")
        f.unlink(missing_ok=True)
    return killed
