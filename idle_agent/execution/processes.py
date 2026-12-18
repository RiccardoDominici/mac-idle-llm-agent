"""Process helpers: a clean environment and a kill that takes the whole tree with it."""
from __future__ import annotations

import os
import signal
import subprocess
import time

PATH_BASE = ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
KEPT = ("PATH", "HOME", "LANG", "TMPDIR")


def clean_env(extra: dict | None = None) -> dict:
    """Only PATH, HOME, LANG, TMPDIR and HARNESS_* survive: no token or key reaches the harness (§5)."""
    env = {k: os.environ[k] for k in KEPT if k in os.environ}
    env.update({k: v for k, v in os.environ.items() if k.startswith("HARNESS_")})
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


def tool_processes(pid: int, table: str | None = None) -> tuple[list[int], list[int]]:
    """(process groups, pids) of the tools a harness with this pid is running, for kill_tools. `table` is
    the output of `ps -axo pid=,ppid=,pgid=` (read here when None).

    The model's shell is the leader of a process group of its own, and so is each job it starts. So the pids are the
    descendants of `pid` that are outside its process group: what stayed in the group may be the harness
    itself (a launcher that starts the harness as a child instead of becoming it) and is never named. The
    groups are the ones led by one of those pids: signalling the group also reaches what a command
    left behind after its parent exited (no longer a descendant). Nothing that does not descend
    from `pid` is returned: the model server and the user's processes cannot be named here."""
    if table is None:
        table = subprocess.run(["ps", "-axo", "pid=,ppid=,pgid="], capture_output=True, text=True).stdout
    children: dict[int, list[int]] = {}
    group_of: dict[int, int] = {}
    for line in table.splitlines():
        try:
            p, pp, pg = map(int, line.split())
        except ValueError:
            continue
        children.setdefault(pp, []).append(p)
        group_of[p] = pg
    found, to_visit = [], [pid]
    while to_visit:
        for f in children.get(to_visit.pop(), []):
            if f != pid and f not in found:
                found.append(f)
                to_visit.append(f)
    own = group_of.get(pid, pid)
    tools = [f for f in found if group_of.get(f, own) != own]
    return sorted(f for f in tools if group_of[f] == f), tools


def kill_tools(pid: int, kill=os.kill, killpg=os.killpg, read=tool_processes) -> int:
    """Kill what the tools of the harness with this pid are running, and leave the harness alive: its tool call
    then returns as failed and the model goes on. Returns how many processes were there to kill
    (0 = the tool runs inside the harness or in its process group: there was nothing safe to signal). Whatever the harness's tools run at that
    moment is killed: from outside, a process cannot be told to belong to one call or another, and
    the harness may run the calls of one message at the same time. A sibling command then fails with it.

    SIGSTOP comes first: on macOS a shell woken by the death of its child
    would start the next command of `a; b` before the signal reaches it. SIGKILL also ends
    stopped processes."""
    groups, pids = read(pid)
    for sig in (signal.SIGSTOP, signal.SIGKILL):
        for g in groups:
            try:
                killpg(g, sig)
            except (ProcessLookupError, PermissionError):
                pass
        for x in pids:
            try:
                kill(x, sig)
            except (ProcessLookupError, PermissionError):
                pass
    return len(pids)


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
