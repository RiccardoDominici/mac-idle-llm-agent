"""A time limit for ONE tool call of the harness (docs/design.md §5).

While a tool runs the stream is silent, so neither the loop detection nor the slow-generation stop
can see a command that never returns (measured: a `find` over the whole home folder that sat for
8.5 hours with the model loaded). The terminal tool has a `timeout` argument, but only the model can
set it, and the runner switches off the SDK's own limit for silent commands (openhands_runner.py).

This watch reads the `tool_start` / `tool_end` events of the stream and is
polled by the loop that waits for the harness:
- every started call is reported (`tool_call`), so that a call that hangs is visible in the journal;
- a call running for longer than the limit has its processes killed (`processes.kill_tools`: the
  descendants of the harness, never the harness itself, never anything else) and is reported (`tool_call_timeout`).
  The shell of the model is among them: the call is reported as failed, the next one gets a new shell;
- a call that is STILL running `give_up_s` after that was not ended by the kill (a tool that runs
  inside the harness, with no process of its own): `poll` then returns a description, and the caller ends
  the run of the harness. That counts as an attempt, like the time limit, and the check runs on what is there.
"""
from __future__ import annotations

import dataclasses
import json
import threading
import time
from typing import Callable

from idle_agent.execution import processes

COMMAND_MAX = 200          # characters of the command kept in the journal
GIVE_UP_S = 300.0
_MARK = b'"tool_'      # cheap test before parsing: most lines are deltas


@dataclasses.dataclass
class ToolCall:
    name: str
    command: str
    started: float
    killed_at: float | None = None


def describe(args) -> str:
    """One short line for the journal: the shell command, or the arguments of another tool."""
    if isinstance(args, dict) and isinstance(args.get("command"), str):
        text = args["command"]
    else:
        text = json.dumps(args, ensure_ascii=False, sort_keys=True, default=str)
    text = " ".join(text.split())
    return text if len(text) <= COMMAND_MAX else text[:COMMAND_MAX - 1] + "…"


class ToolWatch:
    """`limit_s` <= 0: no limit (calls are still reported). `on_event(name, **fields)` receives the
    journal events; `kill(pid) -> int` kills the tools of the harness with that pid."""

    def __init__(self, limit_s: float, on_event: Callable[..., None] | None = None, *,
                 give_up_s: float = GIVE_UP_S, clock=time.monotonic,
                 kill: Callable[[int], int] = processes.kill_tools) -> None:
        self.limit_s = limit_s
        self.give_up_s = give_up_s
        self._on_event = on_event
        self._clock = clock
        self._kill = kill
        self._lock = threading.Lock()         # `line` runs in the reader thread, `poll` in the waiting loop
        self._running: dict[str, ToolCall] = {}

    def _event(self, name: str, **fields) -> None:
        if self._on_event is not None:
            try:
                self._on_event(name, **fields)
            except Exception:       # a journal that cannot be written must not stop the run
                pass

    def line(self, raw: bytes | str) -> None:
        if isinstance(raw, str):
            raw = raw.encode("utf-8", "replace")
        if _MARK not in raw:
            return
        try:
            e = json.loads(raw)
        except ValueError:
            return
        if not isinstance(e, dict) or not e.get("id"):
            return
        ident = str(e["id"])
        if e.get("type") == "tool_start":
            call = ToolCall(str(e.get("tool") or "?"), describe(e.get("args")), self._clock())
            with self._lock:
                self._running[ident] = call
            self._event("tool_call", tool=call.name, command=call.command)
        elif e.get("type") == "tool_end":
            with self._lock:
                self._running.pop(ident, None)

    def running(self) -> list[ToolCall]:
        with self._lock:
            return list(self._running.values())

    def poll(self, harness_pid: int) -> str:
        """To be called often while the harness runs. Kills the tools of a call that is over the limit; returns
        a non-empty description when a call survived that and the harness itself has to be ended."""
        if self.limit_s <= 0:
            return ""
        now = self._clock()
        for call in self.running():
            if call.killed_at is None:
                if now - call.started > self.limit_s:
                    call.killed_at = now
                    killed = self._kill(harness_pid)
                    self._event("tool_call_timeout", tool=call.name, command=call.command,
                                seconds=round(now - call.started), limit_s=round(self.limit_s), killed=killed)
            elif now - call.killed_at > self.give_up_s:
                return (f"the {call.name} call `{call.command}` did not end: still running after "
                        f"{now - call.started:.0f} s, limit {self.limit_s:.0f} s")
        return ""
