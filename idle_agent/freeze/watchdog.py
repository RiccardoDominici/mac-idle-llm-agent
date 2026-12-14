"""The watchdog: a small detached process, one per freeze, that thaws when the agent cannot.

It is started before the first SIGSTOP, in its own session so that it outlives the agent, and
thaws as soon as one of these is true:
  - there was keyboard or mouse input (checked every second, whatever the agent is busy with)
  - the process that froze is gone (crash, SIGKILL, launchd restart)
  - status.json was not rewritten for HEARTBEAT_MAX_S (the agent hangs)
  - it is itself asked to quit (SIGTERM, SIGINT, SIGHUP) or fails
It exits when the state file is gone or belongs to a newer freeze."""
from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from idle_agent.execution import processes
from idle_agent.freeze import state
from idle_agent.freeze.freezer import thaw
from idle_agent.journal import Journal, folder as journal_folder

POLL_S = 1.0
INPUT_S = 5              # input within the last few seconds: the user is back
HEARTBEAT_MAX_S = 600    # the agent rewrites status.json every 30 s while it works
START_TIMEOUT_S = 20     # a Python start-up on a Mac short of memory can take seconds


def ready_file(data_dir: Path) -> Path:
    return Path(data_dir) / "frozen.watchdog"


def reason_to_thaw(owner_alive: bool, heartbeat_age_s: float | None, idle_s: float | None) -> str:
    """Pure decision of one tick; empty = keep waiting."""
    if not owner_alive:
        return "watchdog: the agent process is gone"
    if idle_s is not None and idle_s < INPUT_S:
        return "watchdog: user input"
    if heartbeat_age_s is not None and heartbeat_age_s > HEARTBEAT_MAX_S:
        return f"watchdog: no heartbeat from the agent for {round(heartbeat_age_s)} s"
    return ""


def watch(data_dir: Path, freeze_id: str, owner_pid: int, status_file: Path, idle=None, journal=None,
          sleep=time.sleep, alive=lambda pid: processes.alive(pid, if_unsure=True), do_thaw=thaw, max_ticks: int | None = None) -> str:
    """Loop until there is a reason to thaw (returned) or the freeze is over (returns "")."""
    if idle is None:
        from idle_agent.presence import idle_s as idle
    ticks = 0
    while max_ticks is None or ticks < max_ticks:
        ticks += 1
        data = state.read(data_dir)
        if data is None or data.get("id") != freeze_id:
            return ""
        try:
            age = time.time() - Path(status_file).stat().st_mtime
        except OSError:
            age = None
        reason = reason_to_thaw(alive(owner_pid), age, idle())
        if reason:
            do_thaw(data_dir, reason, journal)
            return reason
        sleep(POLL_S)
    return ""


def start(cfg, freeze_id: str, owner_pid: int) -> bool:
    """Start the watchdog for this freeze; True once it is running. No watchdog, no freeze."""
    log_dir = journal_folder(cfg.data_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    package_parent = str(Path(__file__).resolve().parents[2])
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [package_parent, os.environ.get("PYTHONPATH", "")]))}
    with open(log_dir / "freeze-watchdog.log", "ab") as out:
        proc = subprocess.Popen(
            [sys.executable, "-m", "idle_agent.freeze.watchdog", str(cfg.data_dir), freeze_id, str(owner_pid),
             str(cfg.status_file)],
            stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True, env=env, cwd="/")
    # "running" means its loop is about to start: it says so by writing its marker (see main)
    marker = ready_file(cfg.data_dir)
    deadline = time.monotonic() + START_TIMEOUT_S
    while time.monotonic() < deadline and proc.poll() is None:
        try:
            if marker.read_text().split() == [str(proc.pid), freeze_id]:
                return True
        except OSError:
            pass
        time.sleep(0.05)
    if proc.poll() is None:
        proc.kill()
    return False


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 4:
        print("usage: python -m idle_agent.freeze.watchdog DATA_DIR FREEZE_ID OWNER_PID STATUS_FILE", file=sys.stderr)
        return 2
    data_dir, freeze_id, owner_pid, status_file = Path(args[0]), args[1], int(args[2]), Path(args[3])
    journal = Journal(journal_folder(data_dir))

    def _quit(sig, _frame):          # asked to go: never leave anything frozen behind (thawed in the finally:
        raise SystemExit(f"signal {sig}")   # a thaw from inside the handler could wait on its own lock)
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, _quit)
    marker = ready_file(data_dir)
    marker.write_text(f"{os.getpid()} {freeze_id}")
    try:
        watch(data_dir, freeze_id, owner_pid, status_file, journal=journal)
    except BaseException as e:
        thaw(data_dir, f"watchdog: stopped ({e!r})"[:120], journal)
        raise
    finally:
        try:
            if marker.read_text().split()[:1] == [str(os.getpid())]:
                marker.unlink(missing_ok=True)
        except OSError:
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
