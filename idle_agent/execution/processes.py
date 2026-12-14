"""Process helpers: a clean environment and a kill that takes the whole tree with it."""
from __future__ import annotations

import os
import signal
import subprocess
import time

PATH_BASE = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
KEPT = ("PATH", "HOME", "LANG", "TMPDIR")


def clean_env(extra: dict | None = None) -> dict:
    """Only PATH, HOME, LANG, TMPDIR and PI_* survive: no token or key reaches pi (§5)."""
    env = {k: os.environ[k] for k in KEPT if k in os.environ}
    env.update({k: v for k, v in os.environ.items() if k.startswith("PI_")})
    entries = [p for p in env.get("PATH", "").split(":") if p]
    env["PATH"] = ":".join(entries + [p for p in PATH_BASE if p not in entries])
    env.setdefault("LANG", "en_US.UTF-8")
    env.update(extra or {})
    return env


def descendants(pid: int) -> list[int]:
    """Every descendant of pid (from ps), including the ones that moved to another process group."""
    out = subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True).stdout
    children: dict[int, list[int]] = {}
    for line in out.splitlines():
        try:
            p, pp = map(int, line.split())
        except ValueError:
            continue
        children.setdefault(pp, []).append(p)
    found, to_visit = [], [pid]
    while to_visit:
        for f in children.get(to_visit.pop(), []):
            found.append(f)
            to_visit.append(f)
    return found


def _signal_all(pgid: int, others: list[int], sig: int) -> None:
    try:
        os.killpg(pgid, sig)
    except (ProcessLookupError, PermissionError):
        pass
    for pid in others:
        try:
            os.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass


def kill_group(p: subprocess.Popen, grace: float = 5.0) -> None:
    """SIGTERM to the process group (p must be its leader: start_new_session=True), then SIGKILL
    after `grace` seconds. Descendants that left the group are signalled one by one."""
    others = descendants(p.pid)
    _signal_all(p.pid, others, signal.SIGTERM)
    end = time.monotonic() + grace
    try:
        p.wait(grace)
    except subprocess.TimeoutExpired:
        pass
    while time.monotonic() < end and any(alive(x) for x in others):
        time.sleep(0.1)
    _signal_all(p.pid, others, signal.SIGKILL)      # whoever ignored SIGTERM
    p.wait()


def alive(pid: int, if_unsure: bool = False) -> bool:
    """Whether a process with this pid exists (one we may not signal exists too). A pid that is not
    a usable number gives `if_unsure`."""
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OverflowError, ValueError, TypeError):
        return if_unsure
