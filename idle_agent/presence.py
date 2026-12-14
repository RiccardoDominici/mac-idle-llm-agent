"""Reading the Mac's sensors for the guard (docs/design.md §4).

No public function ever raises: on an error, a timeout or a missing command it returns None
(unknown value). The parsing lives in pure `_parse_*` functions that can be tested on sample
output without running the real commands.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path
import re
import subprocess

from idle_agent.config import Config

TIMEOUT_S = 5


def _run(cmd: list[str], timeout: float = TIMEOUT_S, must_succeed: bool = False) -> str | None:
    """Standard output of a command, or None if it cannot be run / the timeout expires (and, with
    `must_succeed`, also when it exits with an error)."""
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    if must_succeed and r.returncode != 0:
        return None
    return r.stdout


# ---------------------------------------------------------------- pure parsers

def _parse_idle(text: str | None) -> float | None:
    """`ioreg -c IOHIDSystem`: "HIDIdleTime" = <nanoseconds> → seconds."""
    if not text:
        return None
    m = re.search(r'"HIDIdleTime"\s*=\s*(\d+)', text)
    if not m:
        return None
    return int(m.group(1)) / 1_000_000_000


def _parse_ac_power(text: str | None) -> bool | None:
    """`pmset -g batt`: "Now drawing from 'AC Power'"."""
    if not text:
        return None
    if "AC Power" in text:
        return True
    if "Battery Power" in text:
        return False
    return None


def _parse_low_power(text: str | None) -> bool | None:
    """`pmset -g`: line "lowpowermode 0|1"."""
    if not text:
        return None
    m = re.search(r"^\s*lowpowermode\s+(\d+)\s*$", text, re.MULTILINE)
    if not m:
        return None
    return m.group(1) != "0"


def _parse_lid(text: str | None) -> bool | None:
    """`ioreg -r -k AppleClamshellState`: "AppleClamshellState" = Yes|No → True if closed.
    The probe ran but there is no such key (a desktop Mac: no lid) → False, like an open lid.
    None only when the probe itself failed (text is None)."""
    if text is None:
        return None
    m = re.search(r'"AppleClamshellState"\s*=\s*(Yes|No)\b', text)
    if not m:
        return False
    return m.group(1) == "Yes"


_NO_WARNING = re.compile(r"^\s*(Note:\s*)?No\b.*has been recorded", re.IGNORECASE)


def _parse_thermal(text: str | None) -> bool | None:
    """`pmset -g therm`: True if a thermal/performance warning is recorded.

    The lines "No ... has been recorded" mean there is no warning. A CPU speed limit below 100
    (CPU_Speed_Limit) counts as an alarm.
    """
    if not text:
        return None
    for line in text.splitlines():
        if not line.strip():
            continue
        if _NO_WARNING.search(line):
            continue
        if "recorded" in line or "warning level" in line.lower():
            return True
        m = re.search(r"CPU_Speed_Limit\s*=\s*(\d+)", line)
        if m and int(m.group(1)) < 100:
            return True
    return False


def _parse_memory_pressure(text: str | None) -> int | None:
    """`memory_pressure`: "System-wide memory free percentage: 80%"."""
    if not text:
        return None
    m = re.search(r"free percentage:\s*(\d+)\s*%", text)
    if not m:
        return None
    return int(m.group(1))


def _local_number(s: str) -> float:
    """A number with a decimal comma (Italian locale, e.g. "3990,25") or a decimal point ("3990.25")."""
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    return float(s)


def _parse_swap(text: str | None) -> int | None:
    """`sysctl -n vm.swapusage`: "total = 3072,00M  used = 2151,56M  free = ..." → MB used."""
    if not text:
        return None
    m = re.search(r"used\s*=\s*([\d.,]+)\s*([MG])", text)
    if not m:
        return None
    try:
        value = _local_number(m.group(1))
    except ValueError:
        return None
    if m.group(2) == "G":
        value *= 1024
    return int(value)


def _parse_llama(text: str | None) -> bool | None:
    """`pgrep -f llama-server`: True if at least one PID; rc 1 (none) → False."""
    if text is None:
        return None
    return bool(text.strip())


# ---------------------------------------------------------- readings from the system

def idle_s() -> float | None:
    """Seconds since the last keyboard/mouse input."""
    return _parse_idle(_run(["ioreg", "-c", "IOHIDSystem"]))


def on_ac_power() -> bool | None:
    """True when on AC power."""
    return _parse_ac_power(_run(["pmset", "-g", "batt"]))


def low_power_mode() -> bool | None:
    """True when Low Power Mode is on."""
    return _parse_low_power(_run(["pmset", "-g"]))


def lid_closed() -> bool | None:
    """True when the laptop lid is closed; False on a Mac without a lid; None if ioreg cannot be asked."""
    return _parse_lid(_run(["ioreg", "-r", "-k", "AppleClamshellState", "-d", "4"], must_succeed=True))


def thermal_alarm() -> bool | None:
    """True when the system has recorded a thermal or performance warning."""
    return _parse_thermal(_run(["pmset", "-g", "therm"]))


def memory() -> tuple[int | None, int | None]:
    """(free memory in %, swap used in MB)."""
    free = _parse_memory_pressure(_run(["memory_pressure"]))
    swap = _parse_swap(_run(["sysctl", "-n", "vm.swapusage"]))
    return free, swap


def llama_running(names: tuple[str, ...] = ("llama-server",)) -> bool:
    """True when a model server process is running (any, not only ours), matched by exact process
    name: matching the whole command line (`pgrep -f`) also caught shells and editors that merely
    had "llama-server" in their arguments."""
    return any(_parse_llama(_run(["pgrep", "-x", n])) for n in dict.fromkeys(names) if n)


def _server_names(cfg: Config) -> tuple[str, ...]:
    """llama-server, plus the executable name of the configured server command."""
    cmd = list(getattr(getattr(cfg, "model", None), "server_cmd", None) or [])
    return ("llama-server", Path(cmd[0]).name[:15]) if cmd else ("llama-server",)


@dataclasses.dataclass
class Sensors:
    idle_s: float | None
    on_ac_power: bool | None
    low_power_mode: bool | None
    lid_closed: bool | None
    thermal_alarm: bool | None
    free_pct: int | None
    swap_mb: int | None
    llama_running: bool


def read_sensors(cfg: Config | None = None) -> Sensors:
    """Read every sensor at once. Never raises."""
    cfg = cfg or Config.load()
    free, swap = memory()
    return Sensors(
        idle_s=idle_s(),
        on_ac_power=on_ac_power(),
        low_power_mode=low_power_mode(),
        lid_closed=lid_closed(),
        thermal_alarm=thermal_alarm(),
        free_pct=free,
        swap_mb=swap,
        llama_running=llama_running(_server_names(cfg)),
    )
