"""A diagnostic only: which processes hold the most memory right now (`top`, sorted by memory).
Written to the journal when the model has loaded and when it is stopped, so that after a night of
memory stops one can see whose memory went to swap. Best effort: never raises, and the agent never
waits for it (`top` takes 2 s on a quiet Mac and much longer on one that is swapping)."""
from __future__ import annotations

import re
import subprocess

ROWS = 12
CMD = ["top", "-l", "1", "-o", "mem", "-n", str(ROWS), "-stats", "pid,command,mem,cmprs"]
_SIZE = re.compile(r"^(\d+(?:\.\d+)?)([BKMGT])[+-]?$")
_MB = {"B": 1 / 1048576, "K": 1 / 1024, "M": 1, "G": 1024, "T": 1048576}


def _mb(text: str) -> int | None:
    m = _SIZE.match(text)
    return None if m is None else round(float(m.group(1)) * _MB[m.group(2)])


def parse(text: str) -> list[list]:
    """The process rows of `top -stats pid,command,mem,cmprs` as [command, mem MB, compressed MB]:
    MEM is the memory footprint, CMPRS the part of it sitting in the compressor (what goes to swap
    next). Read from the right, because a command name can contain spaces."""
    rows: list[list] = []
    seen_header = False
    for line in (text or "").splitlines():
        parts = line.split()
        if not seen_header:
            seen_header = parts[:2] == ["PID", "COMMAND"]
            continue
        if len(parts) < 4 or not parts[0].rstrip("*").isdigit():
            continue
        mem, cmprs = _mb(parts[-2]), _mb(parts[-1])
        if mem is None or cmprs is None:
            continue
        rows.append([" ".join(parts[1:-2]), mem, cmprs])
    return rows


class Snapshot:
    """`top` started in the background; result() collects it later. Starting costs nothing, so a
    stop can launch it before the model is signalled and read it after the memory is freed."""

    def __init__(self, cmd: list[str] | None = None):
        try:
            self._proc = subprocess.Popen(cmd or CMD, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                          stdin=subprocess.DEVNULL, text=True)
        except Exception:
            self._proc = None

    def result(self, timeout: float = 30) -> list[list]:
        """The rows, or [] on any failure. Kills `top` if it has not answered within the timeout."""
        if self._proc is None:
            return []
        try:
            out, _ = self._proc.communicate(timeout=timeout)
            return parse(out)
        except Exception:
            try:
                self._proc.kill()
                self._proc.communicate(timeout=1)
            except Exception:
                pass
            return []


def begin() -> Snapshot:
    return Snapshot()
