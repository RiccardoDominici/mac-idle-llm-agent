"""Stop the user's apps while the model works, and start them again exactly as they were.

Only signals to the user's own processes: SIGSTOP to freeze, SIGCONT to thaw. Every process is
recorded with its start time in the state file before it is stopped, and only recorded processes
are ever continued. `thaw` is safe at any time, from any process, any number of times."""
from __future__ import annotations

import datetime as dt
import logging
import os
import signal
import time
import uuid
from pathlib import Path
from typing import Callable

from idle_agent.freeze import never, select, snapshot, state
from idle_agent.freeze.snapshot import Proc

log = logging.getLogger(__name__)

MIN_IDLE_S = 15          # input more recent than this: the user is here, a freeze would be undone at once
THAW_ROUNDS = 5


def _mb(kb: int) -> int:
    return round(kb / 1024)


def _same(recorded: dict, table: dict[int, Proc]) -> Proc | None:
    """The live process a record points to; None if it is gone or the pid now belongs to another one."""
    p = table.get(recorded["pid"])
    return p if p is not None and p.start == recorded.get("start") else None


def thaw(data_dir: Path, reason: str, journal=None, kill: Callable = os.kill,
         procs: Callable = snapshot.read_procs, sleep: Callable = time.sleep) -> dict | None:
    """Continue everything in the state file, then remove it. Returns what was done, None when
    nothing was recorded."""
    if not state.state_file(data_dir).exists():
        return None
    with state.locked(data_dir):
        data = state.read(data_dir)
        if data is None:
            return None
        recorded = data["processes"]
        rss_kb, continued, stuck = 0, 0, 0
        for attempt in range(THAW_ROUNDS):
            rows = procs()
            if rows is None:
                # no process table: a SIGCONT to a process that is not stopped does nothing, so
                # continuing every recorded pid is the safe side of a reused pid
                targets = [r["pid"] for r in recorded]
            else:
                table = {p.pid: p for p in rows}
                live = [p for p in (_same(r, table) for r in recorded) if p is not None]
                if attempt == 0:
                    rss_kb, targets = sum(p.rss_kb for p in live), [p.pid for p in live]
                else:
                    targets = [p.pid for p in live if p.stopped]
            if attempt == 0:
                continued = len(targets)
            stuck = len(targets) if attempt else 0
            if attempt and not targets:
                break
            for pid in targets:
                try:
                    kill(pid, signal.SIGCONT)
                except (ProcessLookupError, PermissionError):
                    pass
            if rows is None:
                break
            sleep(0.1)
        state.clear(data_dir)
    result = {"reason": reason, "count": continued, "apps": state.app_names(data),
              "rss_mb_at_freeze": data.get("rss_mb"), "rss_mb_at_thaw": _mb(rss_kb),
              "frozen_s": _age_s(data.get("frozen_at")), "still_stopped": stuck}
    if journal is not None:
        try:
            journal.write("thaw", **result)
        except Exception:       # the journal must never stand between the user and his apps
            log.exception("thaw: journal")
    return result


def _age_s(iso: str | None) -> int | None:
    try:
        return max(0, round((dt.datetime.now().astimezone() - dt.datetime.fromisoformat(iso)).total_seconds()))
    except (TypeError, ValueError):
        return None


class Freezer:
    def __init__(self, cfg, journal=None, kill: Callable = os.kill, read_snapshot: Callable = snapshot.read,
                 procs: Callable = snapshot.read_procs, start_watchdog: Callable | None = None,
                 sleep: Callable = time.sleep):
        self.cfg, self.journal = cfg, journal
        self.kill, self.read_snapshot, self.procs, self.sleep = kill, read_snapshot, procs, sleep
        if start_watchdog is None:
            from idle_agent.freeze.watchdog import start as start_watchdog
        self.start_watchdog = start_watchdog

    @property
    def data_dir(self) -> Path:
        return Path(self.cfg.data_dir)

    @property
    def enabled(self) -> bool:
        return bool(getattr(self.cfg, "freeze_apps", False))

    def _journal(self, event: str, **fields) -> None:
        if self.journal is not None:
            self.journal.write(event, **fields)

    # ------------------------------------------------------------------ reading
    def plan(self) -> select.Plan:
        return select.plan(self.read_snapshot(), never.all_rules(self.cfg), getattr(self.cfg, "freeze_also", []))

    def frozen(self) -> list[str]:
        """Names of the apps frozen right now (from the state file: the watchdog may have thawed them)."""
        return state.app_names(state.read(self.data_dir))

    def status(self) -> dict:
        """The "freeze" key of status.json (docs/contract.md)."""
        return {"enabled": self.enabled, "builtin_never": list(never.BUILTIN),
                "config_never": [str(e) for e in getattr(self.cfg, "freeze_never", [])],
                "frozen": self.frozen()}

    # ------------------------------------------------------------------ freeze
    def freeze(self, idle_s: float | None = None) -> dict | None:
        """Freeze what the plan allows. Returns the journal record, None when nothing was frozen."""
        if not self.enabled:
            return None
        if idle_s is None or idle_s < MIN_IDLE_S:
            self._journal("freeze_skipped", reason=f"the user is at the Mac (last input {idle_s} s ago)")
            return None
        self.thaw("left over before a new freeze")
        with state.locked(self.data_dir):
            plan = self.plan()
            if plan.blocked or not plan.freeze:
                self._journal("freeze_skipped", reason=plan.blocked or "no app to freeze")
                return None
            data = {"id": uuid.uuid4().hex, "frozen_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
                    "owner_pid": os.getpid(), "rss_mb": _mb(sum(a.rss_kb for a in plan.freeze)),
                    "processes": [{"pid": p.pid, "start": p.start, "app": a.name, "name": p.name}
                                  for a, p in plan.procs]}
            state.write(self.data_dir, data)              # on disk before the first SIGSTOP
            try:
                if not self.start_watchdog(self.cfg, data["id"], os.getpid()):
                    raise RuntimeError("the watchdog did not start")
                self._stop(data, plan)
            except BaseException as e:
                self._undo(data)
                self._journal("freeze_failed", error=repr(e))
                if not isinstance(e, Exception):
                    raise
                return None
        record = {"count": len(data["processes"]), "apps": [a.name for a in plan.freeze], "rss_mb": data["rss_mb"],
                  "excluded": len(plan.excluded)}
        self._journal("freeze", **record)
        return record

    def _stop(self, data: dict, plan: select.Plan) -> None:
        rows = self.procs()
        if rows is None:
            raise RuntimeError("the process table cannot be read")
        table = {p.pid: p for p in rows}
        for r in data["processes"]:
            if _same(r, table) is not None:
                self._signal(r["pid"], signal.SIGSTOP)
        # a helper born between the snapshot and the stop of its parent: record it, then stop it
        rows = self.procs() or []
        known = {r["pid"]: r for r in data["processes"]}
        spared = {p.pid for a in plan.freeze for p in a.spared}        # helpers of protected programs stay up
        late = []
        for p in sorted(rows, key=lambda p: p.pid):
            parent = known.get(p.ppid)
            if (parent is not None and p.pid not in known and p.pid not in spared and not p.stopped
                    and p.uid == os.getuid()):
                known[p.pid] = {"pid": p.pid, "start": p.start, "app": parent["app"], "name": p.name}
                late.append(known[p.pid])
        if late:
            data["processes"] += late
            state.write(self.data_dir, data)
            for r in late:
                self._signal(r["pid"], signal.SIGSTOP)

    def _signal(self, pid: int, sig: int) -> None:
        try:
            self.kill(pid, sig)
        except (ProcessLookupError, PermissionError):
            pass

    def _undo(self, data: dict) -> None:
        for r in data["processes"]:
            self._signal(r["pid"], signal.SIGCONT)
        state.clear(self.data_dir)

    # ------------------------------------------------------------------ thaw and measure
    def thaw(self, reason: str) -> dict | None:
        """Works whether or not freezing is enabled: a record left by an earlier configuration counts."""
        return thaw(self.data_dir, reason, self.journal, self.kill, self.procs, self.sleep)

    def sample(self, when: str) -> None:
        """Journal how much memory the frozen processes still hold (it falls as macOS pages them out)."""
        data = state.read(self.data_dir)
        rows = self.procs()
        if not data or not data["processes"] or rows is None:
            return
        table = {p.pid: p for p in rows}
        live = [p for p in (_same(r, table) for r in data["processes"]) if p is not None]
        self._journal("freeze_memory", when=when, rss_mb_at_freeze=data.get("rss_mb"),
                      rss_mb=_mb(sum(p.rss_kb for p in live)), frozen_s=_age_s(data.get("frozen_at")))
