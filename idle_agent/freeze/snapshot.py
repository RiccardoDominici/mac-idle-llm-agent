"""What runs on the Mac right now, as plain data the selection can be tested on.

Nothing here raises: a probe that cannot be read is None ("unknown"), and the selection then
freezes nothing rather than guess. Parsing lives in pure `parse_*` functions."""
from __future__ import annotations

import dataclasses
import os
import plistlib
import re
import subprocess
from pathlib import Path

TIMEOUT_S = 10


@dataclasses.dataclass(frozen=True)
class Proc:
    pid: int
    ppid: int
    uid: int
    stat: str        # ps state: starts with T when stopped, Z when a zombie
    rss_kb: int
    start: str       # ps lstart, compared as an opaque string to tell a reused pid
    exe: str         # ps comm: the executable path (or whatever name the process gave itself)

    @property
    def name(self) -> str:
        return self.exe.rsplit("/", 1)[-1]

    @property
    def stopped(self) -> bool:
        return self.stat.startswith("T")


@dataclasses.dataclass
class Snapshot:
    procs: list[Proc]
    app_types: dict[int, str] | None = None      # pid -> Foreground | UIElement | BackgroundOnly
    tap_pids: set[int] | None = None             # owners of an active (event-filtering) event tap
    busy_pids: set[int] | None = None            # holders of a power assertion
    bundle_ids: dict[str, str] = dataclasses.field(default_factory=dict)   # bundle path -> bundle id
    uid: int = dataclasses.field(default_factory=os.getuid)
    home: str = dataclasses.field(default_factory=lambda: str(Path.home()))


def _run(cmd: list[str]) -> str | None:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=TIMEOUT_S, check=False,
                           env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    return r.stdout if r.returncode == 0 else None


# ---------------------------------------------------------------- pure parsers

_PS = re.compile(r"^\s*(\d+)\s+(\d+)\s+(\d+)\s+(\S+)\s+(\d+)\s+(\S+\s+\S+\s+\d+\s+[\d:]+\s+\d+)\s+(.*?)\s*$")
PS_CMD = ["ps", "-axo", "pid=,ppid=,uid=,stat=,rss=,lstart=,comm="]


def parse_ps(text: str | None) -> list[Proc] | None:
    """Output of PS_CMD (run with LC_ALL=C). Zombies are left out: they hold no memory and take no signal."""
    if text is None:
        return None
    out = []
    for line in text.splitlines():
        m = _PS.match(line)
        if not m or m.group(4).startswith("Z"):
            continue
        out.append(Proc(int(m.group(1)), int(m.group(2)), int(m.group(3)), m.group(4), int(m.group(5)),
                        " ".join(m.group(6).split()), m.group(7)))
    return out


def parse_lsappinfo(text: str | None) -> dict[int, str] | None:
    """`lsappinfo list`: pid -> application type, for every program registered with LaunchServices."""
    if text is None:
        return None
    out: dict[int, str] = {}
    for block in re.split(r"(?m)^\s*\d+\) ", text):
        pid = re.search(r"\bpid = (\d+)", block)
        kind = re.search(r'\btype="(\w+)"', block)
        if pid and kind:
            out[int(pid.group(1))] = kind.group(1)
    return out


def parse_assertions(text: str | None) -> set[int] | None:
    """`pmset -g assertions`: pids that hold a power assertion, or for which one was created
    (audio goes through coreaudiod, "Created for PID: n")."""
    if text is None:
        return None
    if "Listed by owning process" not in text and "Assertion status" not in text:
        return None
    pids = {int(m) for m in re.findall(r"(?m)^\s*pid (\d+)\(", text)}
    pids |= {int(m) for m in re.findall(r"Created for PID: (\d+)", text)}
    return pids


# ---------------------------------------------------------------- readings from the system

def read_procs() -> list[Proc] | None:
    return parse_ps(_run(PS_CMD))


def read_app_types() -> dict[int, str] | None:
    return parse_lsappinfo(_run(["lsappinfo", "list"]))


def read_busy_pids() -> set[int] | None:
    return parse_assertions(_run(["pmset", "-g", "assertions"]))


def read_tap_pids() -> set[int] | None:
    """Owners of an event tap that can filter events (CGEventTapOptionDefault). While such a process
    is stopped the window server waits for it on every key press, so it must never be frozen.
    Listen-only taps get a copy of the events and cannot hold them up."""
    try:
        import ctypes
        import ctypes.util

        class Info(ctypes.Structure):
            _fields_ = [("eventTapID", ctypes.c_uint32), ("tapPoint", ctypes.c_uint32),
                        ("options", ctypes.c_uint32), ("eventsOfInterest", ctypes.c_uint64),
                        ("tappingProcess", ctypes.c_int32), ("processBeingTapped", ctypes.c_int32),
                        ("enabled", ctypes.c_bool), ("minUsecLatency", ctypes.c_float),
                        ("avgUsecLatency", ctypes.c_float), ("maxUsecLatency", ctypes.c_float)]
        cg = ctypes.CDLL(ctypes.util.find_library("CoreGraphics"))
        taps = (Info * 256)()
        n = ctypes.c_uint32(0)
        if cg.CGGetEventTapList(256, taps, ctypes.byref(n)) != 0:
            return None
        return {taps[i].tappingProcess for i in range(n.value) if taps[i].options == 0}
    except Exception:
        return None


def bundle_id(bundle: str) -> str:
    try:
        with open(Path(bundle) / "Contents" / "Info.plist", "rb") as f:
            return str(plistlib.load(f).get("CFBundleIdentifier") or "")
    except Exception:
        return ""


def read() -> Snapshot:
    from idle_agent.freeze.select import bundle_of, roots
    procs = read_procs() or []
    snap = Snapshot(procs=procs, app_types=read_app_types(), tap_pids=read_tap_pids(),
                    busy_pids=read_busy_pids())
    if not procs:
        snap.app_types = None          # no process table: nothing can be decided
    for bundle in {b for b in (bundle_of(p.exe, roots(snap.home)) for p in procs) if b}:
        snap.bundle_ids[bundle] = bundle_id(bundle)
    return snap
