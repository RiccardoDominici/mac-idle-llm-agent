"""The two LaunchAgents install.sh installs, as launchd sees them: loaded or not, the pid, a restart.
Every call to launchctl goes through launchctl() (the tests replace it: nothing real is restarted)."""
from __future__ import annotations

import os
import re
import subprocess


def launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, timeout=30)


def service(label: str) -> str:
    """The service target of one of our labels (idle_agent.config.LAUNCHD_LABELS) for this user."""
    return f"gui/{os.getuid()}/{label}"


def _print(label: str) -> str | None:
    """What `launchctl print` says about the service; None when it is not loaded."""
    try:
        r = launchctl("print", service(label))
    except (OSError, subprocess.SubprocessError):
        return None
    return (r.stdout or "") if r.returncode == 0 else None


def loaded(label: str) -> bool:
    return _print(label) is not None


def pid(label: str) -> int | None:
    """Pid of the service's process; None when it is not loaded or not running."""
    m = re.search(r"^\s*pid = (\d+)\s*$", _print(label) or "", re.MULTILINE)
    return int(m.group(1)) if m else None


def kickstart(label: str) -> subprocess.CompletedProcess:
    """Kill the service's process, if any, and start it again at once."""
    return launchctl("kickstart", "-k", service(label))
