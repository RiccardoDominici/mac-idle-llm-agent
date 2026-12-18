"""The agent's main loop (docs/design.md §4, §5, §7): ask the guard, take a task, run it, stop when
the user comes back. Everything with side effects is injected so the loop can be tested without a model."""
from __future__ import annotations

import dataclasses
import datetime as dt
import logging
import os
import time
from pathlib import Path
from typing import Callable

from idle_agent import status as st
from idle_agent.config import Config
from idle_agent.queue.base import Queue
from idle_agent.queue.notion import page_url
from idle_agent.journal import Journal, folder as journal_folder
from idle_agent import leftovers, lock, proactive
from idle_agent.execution import kv
from idle_agent.guard import can_start, user_back
from idle_agent.model import Task, State, now_iso

START_NOW_EXPIRY_S = 600      # "Start now" that cannot start within 10 min (battery, swap…) expires

log = logging.getLogger("idle_agent.agent")

MEMORY_PAUSE_S = 1800  # after a swap stop or a slow-generation stop, wait this long before starting again
# After cfg.memory_stops_max memory stops in a row with no task finishing in between, the agent stops
# trying (journal: memory_backoff) until one of: the user has used the Mac since then (whatever filled
# the memory may have changed, and they have seen the message); "Start now"; this many seconds have
# passed (a Mac left alone for days tries again the next night). Kept in memory only: an agent
# restart starts counting from zero.
MEMORY_BACKOFF_MAX_S = 18 * 3600
PAUSE_S = 60          # how often the guard is asked when idle
NEW_SESSION_H = 4     # a gap this long between working sessions starts a new "night" for the counters


@dataclasses.dataclass
class Dependencies:
    sensors: Callable[[], object]                     # -> presence.Sensors
    run: Callable[[Task, Config, Callable[[], bool]], Task]
    server: object                                    # ModelServer-like: start(should_stop), stop(), running
    now: Callable[[], dt.datetime] = lambda: dt.datetime.now()
    sleep: Callable[[float], None] = time.sleep
    report: Callable[[dt.datetime], object] | None = None   # morning report, called every step
    idle: Callable[[], float | None] | None = None             # cheap idle-only reading for the 2 s stop poll
    freezer: object | None = None                     # freeze.Freezer-like: freeze(idle_s), thaw(reason), status(), sample(when)
    memory_top: Callable[[], object] | None = None    # memtop.begin: a started snapshot with result() -> rows


class Agent:
    def __init__(self, cfg: Config, queue: Queue, deps: Dependencies, journal: Journal | None = None):
        self.cfg, self.queue, self.deps = cfg, queue, deps
        self.journal = journal or Journal(journal_folder(cfg.data_dir))
        self._last_decision: tuple | None = None
        self._last_decision_t = 0.0
        self.status = st.read(cfg.status_file)
        self.status["queue_url"] = page_url(cfg.notion.database_id)
        self._last_work: dt.datetime | None = None
        self._heartbeat = time.monotonic()
        self._last_full_check = 0.0
        self._stop_signalled = False
        self._stop_detected_reason = ""
        self._stop_cause = ""                     # why the last _should_stop said yes, from the reading it used
        self._swap_baseline: int | None = None    # swap once the model is loaded, see _swap_too_high
        self._memory_pause_until = 0.0
        self._memory_stops = 0                    # memory stops in a row, no task finished in between
        self._memory_backoff_at: float | None = None   # monotonic time the agent gave up for the night
        self._slow_tps: float | None = None      # set by the executor when it stopped a task for slow generation
        self._lock_seen: int | None = None
        self._top_at_stop = False                 # the memory_top of the current stop has been started
        self._top_thread = None

    # ------------------------------------------------------------------ helpers
    def _file(self, name: str) -> Path:
        return Path(self.cfg.data_dir) / name

    def _publish(self, phase: str, message: str = "", task: Task | None = None, s=None) -> None:
        self.status["phase"] = phase
        self.status["message"] = message
        if phase == "idle":
            self.status["tokens_per_s"] = None
        self.status["task"] = None if task is None else {
            "id": task.id, "title": task.title, "type": task.type.value, "started": now_iso()}
        if s is not None:
            self.status["memory"] = {"free_pct": getattr(s, "free_pct", None), "swap_mb": getattr(s, "swap_mb", None)}
        self._write_status()

    def _write_status(self) -> None:
        if self.deps.freezer is not None:
            try:
                self.status["freeze"] = self.deps.freezer.status()
            except Exception as e:
                self.journal.error("freeze_status_error", e)
        st.write(self.cfg.status_file, self.status)

    # ------------------------------------------------------------------ frozen apps
    def _freeze(self, s) -> None:
        """Right before the model is loaded: stop the user's apps so their memory can be paged out
        once and stay out. Never a reason not to work: on any error the apps are thawed and we go on."""
        if self.deps.freezer is None:
            return
        try:
            self.deps.freezer.freeze(getattr(s, "idle_s", None))
        except Exception as e:
            self.journal.error("freeze_error", e)
            self._thaw("freeze error")

    def _thaw(self, reason: str) -> None:
        """Start the frozen apps again. Called on every way out of a working session; does nothing
        (one stat call) when nothing is frozen, and never raises."""
        if self.deps.freezer is None:
            return
        try:
            self.deps.freezer.thaw(reason)
        except Exception as e:
            self.journal.error("thaw_error", e)

    def _memory_top(self, when: str) -> None:
        """Diagnostic, no effect on the work: journal the processes holding the most memory. `top` is
        started here and read by a thread, so neither the task nor freeing the memory waits for it."""
        if self.deps.memory_top is None:
            return
        import threading

        def collect(snapshot) -> None:
            try:
                self.journal.write("memory_top", when=when, top=snapshot.result())
            except Exception:
                pass
        try:
            self._top_thread = threading.Thread(target=collect, args=(self.deps.memory_top(),), daemon=True)
            self._top_thread.start()
        except Exception as e:
            self.journal.error("memory_top_error", e)

    def _memory_top_at_stop(self) -> None:
        """Once per stop, as early as the stop is known (right after the SIGTERM, which it must not
        delay): by the time _shutdown runs the model's memory is already on its way out."""
        if not self._top_at_stop and getattr(self.deps.server, "running", False):
            self._top_at_stop = True
            self._memory_top("model stopping")

    def _maybe_new_session(self) -> None:
        now = self.deps.now()
        if self._last_work is None or now - self._last_work > dt.timedelta(hours=NEW_SESSION_H):
            self.status["session"] = {"started": now_iso(), "done": 0, "failed": 0}
        self._last_work = now

    def _manual(self) -> bool:
        """'Start now' pressed: presence and the night window are ignored, safety checks are not."""
        return st.start_now_file(self.cfg.data_dir).exists()

    def _effective_cfg(self) -> Config:
        if self._manual() and not self.cfg.rehearsal_ignore_presence:
            return dataclasses.replace(self.cfg, rehearsal_ignore_presence=True)
        return self.cfg

    def heartbeat(self) -> None:
        """Rewrite status.json if it is older than 30 s (or the token rate just changed)."""
        if time.monotonic() - self._heartbeat > 30:
            self._heartbeat = time.monotonic()
            self._write_status()

    def set_rate(self, tokens_per_s: float | None) -> None:
        """Called by the executor (from its reader thread) whenever the model finishes a message: the
        rolling generation speed of the current task, shown by the menu bar app."""
        if tokens_per_s != self.status.get("tokens_per_s"):
            self.status["tokens_per_s"] = tokens_per_s
            self._heartbeat = 0.0           # written at the next poll (a couple of seconds), by the main thread

    def _run(self, c: Task) -> Task:
        """Run the task with the executor, handing it set_rate when it can report progress."""
        extra = {"progress": self.set_rate, "on_slow": self._on_slow}
        parameters = self._run_parameters
        return self.deps.run(c, self.cfg, self.should_stop, **{k: v for k, v in extra.items() if k in parameters})

    def _on_slow(self, tokens_per_s: float) -> None:
        """The executor stopped the harness because the model was crawling (thrashing under memory pressure).
        As for any stop, the server gets SIGTERM at once: the memory is what the Mac is short of."""
        self._slow_tps = tokens_per_s
        begin = getattr(self.deps.server, "begin_stop", None)
        if begin is not None and getattr(self.deps.server, "running", False):
            begin()
        self._memory_top_at_stop()

    @property
    def _run_parameters(self):
        import inspect
        try:
            return inspect.signature(self.deps.run).parameters
        except (TypeError, ValueError):
            return {}

    def should_stop(self) -> bool:
        """_should_stop, plus: the first time it says yes, the model server gets SIGTERM at once.
        Freeing the memory is what the user is waiting for; stopping the harness, saving the resume record and
        syncing Notion can happen while llama-server is already exiting."""
        if not self._should_stop():
            return False
        if not self._stop_signalled:
            self._stop_signalled = True
            # the reason comes from the very reading that said "stop" (_should_stop): swap hovering at
            # the limit is back under it a second later, and reading the sensors again here gave
            # "stop requested", no memory pause, and the model reloaded two minutes later
            self._stop_detected_reason = self._stop_cause or "stop requested"
            self.journal.write("stop_detected", reason=self._stop_detected_reason)
            begin = getattr(self.deps.server, "begin_stop", None)
            if begin is not None and getattr(self.deps.server, "running", False):
                begin()
            self._memory_top_at_stop()
        return True

    def _should_stop(self) -> bool:
        """Polled by the executor every few seconds: user back, 'stop now' file, or swap above
        cfg.swap_max_mb (memory protection: the guard refuses to start above it, this stops mid-work).
        Also the heartbeat: refreshes status.json every 30 s so the screen saver can tell a dead agent."""
        self.heartbeat()
        self._stop_cause = ""
        if st.stop_now_file(self.cfg.data_dir).exists():
            self._thaw("Stop now")
            self._stop_cause = "STOP_NOW"
            return True
        # every 2 s only the idle time (one ioreg call); the full sensor sweep once a minute
        if self.deps.idle is not None:
            idle = self.deps.idle()
            if idle is not None and idle < 5:
                # the user is waiting for his apps: thaw first, before anything slower. Also under
                # "Start now", where input does not stop the work
                self._thaw("user input")
                if not self._effective_cfg().rehearsal_ignore_presence:
                    self._stop_cause = f"user back (idle for {idle} s)"
                    return True
            if time.monotonic() - self._last_full_check < 60:
                return False
        self._last_full_check = time.monotonic()
        s = self.deps.sensors()
        if user_back(s, cfg=self._effective_cfg()):
            self._thaw("user back")
            self._stop_cause = f"user back (idle for {getattr(s, 'idle_s', None)} s)"
            return True
        self._stop_cause = self._swap_too_high(s)
        return bool(self._stop_cause)

    def _swap_too_high(self, s) -> str:
        """Why this reading means "stop" ("" when it does not). Absolute ceiling, plus growth since the model finished loading: a Mac that already swaps a lot
        before we start (other programs) is thrashing well before any fixed ceiling. The baseline is
        taken after the load, not before: macOS pushes 1.5-3.5 GB of other programs to swap just to
        make room for the weights, and that is not the model thrashing."""
        swap = getattr(s, "swap_mb", None)
        if swap is None:
            return ""
        if swap > self.cfg.swap_max_mb:
            return f"swap too high ({swap} MB)"
        base = self._swap_baseline
        if base is not None and swap - base > self.cfg.swap_growth_max_mb:
            return f"swap too high ({swap} MB, {swap - base} MB more than when the model was loaded)"
        return ""

    def _shutdown(self, reason: str) -> None:
        try:
            if getattr(self.deps.server, "running", False):
                self._publish("stopping", reason)
                self.journal.write("model_stopping", reason=reason)
                self._memory_top_at_stop()
                self.deps.server.stop()
                self.journal.write("model_stopped")
        finally:
            # after the model is gone, so that a stop for memory pressure does not wake the apps while
            # the Mac is still short of memory (when the user is back they are already thawed, see
            # _should_stop). In a finally: whatever goes wrong stopping the model, nothing stays frozen
            self._thaw(reason or "session ended")
            self._swap_baseline = None
            self._top_at_stop = False
            self._publish("idle", reason)

    def _memory_stop(self, reason: str) -> None:
        """After any stop: if its reason is memory (swap, or a crawling model), the Mac is short of
        memory and the agent does not come straight back once the swap drops a little."""
        if not reason.startswith(("swap", "slow")):
            return
        self._memory_pause_until = time.monotonic() + MEMORY_PAUSE_S
        self.journal.write("memory_pause", minutes=MEMORY_PAUSE_S // 60)
        # every half hour the same load, the same stop, nothing finished: a whole night of loading
        # the model 36 times for one task. After a few in a row, stop trying
        self._memory_stops += 1
        limit = self.cfg.memory_stops_max
        if limit and self._memory_stops >= limit and self._memory_backoff_at is None:
            self._memory_backoff_at = time.monotonic()
            self.journal.write("memory_backoff", stops=self._memory_stops, last=reason)

    def _memory_backoff(self, s, manual: bool) -> str:
        """The reason not to start while the agent has given up for the night, "" otherwise (see
        MEMORY_BACKOFF_MAX_S for what ends it)."""
        if self._memory_backoff_at is None:
            return ""
        since = time.monotonic() - self._memory_backoff_at
        idle = getattr(s, "idle_s", None)
        lifted = ("Start now" if manual else
                  "the user has used the Mac since" if idle is not None and idle < since else
                  "a day later" if since > MEMORY_BACKOFF_MAX_S else "")
        if not lifted:
            return f"stopped for tonight: memory ran short {self._memory_stops} times in a row"
        self.journal.write("memory_backoff_lifted", reason=lifted, after_min=round(since / 60))
        self._memory_backoff_at, self._memory_stops = None, 0
        return ""

    def _log_decision(self, ok: bool, reasons: list[str], s) -> None:
        """Guard decisions go to the journal when they change, plus a reminder every 30 min."""
        key = (ok, tuple(m.split(":")[0] for m in reasons))
        if key != self._last_decision or time.monotonic() - self._last_decision_t > 1800:
            self._last_decision, self._last_decision_t = key, time.monotonic()
            self.journal.write("guard", can_start=ok, reasons=reasons,
                               sensors={k: getattr(s, k, None) for k in getattr(s, "__dataclass_fields__", {})})

    # ------------------------------------------------------------------ one step
    def step(self) -> str:
        """One decision. Returns a short label of what happened (used by tests and the log)."""
        if self.deps.report is not None:
            try:
                self.deps.report(self.deps.now())
            except Exception as e:   # the report must never stop the night's work
                self.journal.error("report_error", e)
        # a manual `idle-agent run-task` owns the model and status.json while it runs: stay out of its way
        busy = lock.holder(self.cfg.data_dir)
        if busy is not None and busy != os.getpid():
            if self._lock_seen != busy:
                self._lock_seen = busy
                self.journal.write("run_task_in_progress", pid=busy)
            return "waiting"
        if self._lock_seen is not None:
            self._lock_seen = None
            self.status = st.read(self.cfg.status_file)      # what run-task left: idle, its last message
            self.status["queue_url"] = page_url(self.cfg.notion.database_id)
        s = self.deps.sensors()
        # "Stop now" (menu or screen saver): stop and stay off until the user is back at the keyboard,
        # otherwise the guard would restart the model a minute later while he is still away.
        # It also cancels "Start now".
        stop = st.stop_now_file(self.cfg.data_dir).exists()
        if stop and self._manual():
            st.start_now_file(self.cfg.data_dir).unlink(missing_ok=True)
            self.journal.write("start_now_cancelled", reason="Stop now")
        manual = self._manual()
        if manual != self.status.get("manual"):
            self.status["manual"] = manual
            if manual:
                self.journal.write("start_now_requested")
        cfg = self._effective_cfg()
        # "don't start tonight" means tonight: it lapses by itself at the end of the next night window
        dont_start_file = st.dont_start_file(self.cfg.data_dir)
        if dont_start_file.exists():
            asked = dt.datetime.fromtimestamp(dont_start_file.stat().st_mtime)
            if self.deps.now() >= st.dont_start_expiry(asked, self.cfg.night_end):
                dont_start_file.unlink(missing_ok=True)
                self.journal.write("dont_start_expired", asked=asked.isoformat(timespec="seconds"))
        # an explicit "Start now" wins over "don't start tonight"; the safety checks still apply
        dont_start = dont_start_file.exists() and not manual
        ok, reasons = can_start(s, cfg, self.deps.now(), dont_start,
                                 our_server_running=getattr(self.deps.server, "running", False))
        left = self._memory_pause_until - time.monotonic()
        given_up = self._memory_backoff(s, manual)
        if given_up:
            ok, reasons = False, reasons + [given_up]
        elif left > 0:
            until = (self.deps.now() + dt.timedelta(seconds=left)).strftime("%H:%M")
            ok, reasons = False, reasons + [f"paused after memory pressure (until {until})"]
        if manual and not ok and not getattr(self.deps.server, "running", False):
            age = time.time() - st.start_now_file(self.cfg.data_dir).stat().st_mtime
            if age > START_NOW_EXPIRY_S:   # never start by surprise long after the click
                st.start_now_file(self.cfg.data_dir).unlink(missing_ok=True)
                self.status["manual"] = False
                self.journal.write("start_now_expired", reasons=reasons)
        if stop:
            if s.idle_s is not None and s.idle_s < 60:
                st.stop_now_file(self.cfg.data_dir).unlink(missing_ok=True)
                self.journal.write("stop_now_consumed")
            ok, reasons = False, ["stopped by hand (Stop now)"]
        self._log_decision(ok, reasons, s)
        if not ok:
            if getattr(self.deps.server, "running", False) or self.status["phase"] != "idle":
                self._shutdown("; ".join(reasons))
            else:
                self._thaw("agent idle")       # nothing may stay frozen while the agent does not work
                self._publish("idle", "; ".join(reasons), s=s)
            return "waiting"

        c = self.queue.next_task()
        now = self.deps.now()
        if c is None and (manual or self.cfg.is_night(now.hour)):
            # queue empty at night: let the agent create its own small maintenance tasks (docs/design.md §6)
            for new_task in proactive.generate(self.cfg, self.queue, now):
                self.queue.add(new_task)
                self.journal.write("proactive_created", task=new_task.id, type=new_task.type.value, title=new_task.title)
            c = self.queue.next_task()
        if c is None:
            if getattr(self.deps.server, "running", False):
                self.journal.write("queue_empty")
            if manual:     # "Start now" lasts until there is nothing left to do
                st.start_now_file(self.cfg.data_dir).unlink(missing_ok=True)
                self.status["manual"] = False
                self.journal.write("start_now_finished")
            self._shutdown("queue empty")
            return "queue empty"

        self._maybe_new_session()
        self._publish("starting", f"starting the model for: {c.title}", c, s)
        loading = not getattr(self.deps.server, "running", False)
        if loading:
            self._sweep_checkpoints()      # e.g. a task cancelled in Notion after an interruption
            self._freeze(s)
            self.journal.write("model_start", task=c.id)
            self._swap_baseline = None
        t0 = time.monotonic()
        # a stop seen while the model loads is a stop like any other: without this the flag of the
        # previous interruption was still set, so nothing was journaled and the reason was lost
        self._stop_signalled = False
        self._stop_detected_reason = ""
        if not self.deps.server.start(self.should_stop):
            reason = self._stop_detected_reason
            self.journal.write("model_start_failed", task=c.id, seconds=round(time.monotonic() - t0),
                               reason=reason or "the server exited or did not answer in time: see the server log")
            if not reason:
                self._shutdown("the model did not start: see the server log")
                return "start failed"
            self._memory_stop(reason)
            self._shutdown(f"{reason.split(' (')[0]} while the model was loading: model stopped and memory freed")
            return "start failed"

        if loading or self._swap_baseline is None:
            # once per model load: later tasks are measured from the same point, so swap cannot
            # creep up by swap_growth_max_mb per task
            s = self.deps.sensors()
            self._swap_baseline = getattr(s, "swap_mb", None)
            self.journal.write("model_loaded", task=c.id, seconds=round(time.monotonic() - t0),
                               swap_mb=self._swap_baseline)
            self._memory_top("model loaded")
            if self.deps.freezer is not None:
                try:
                    self.deps.freezer.sample("model loaded")
                except Exception as e:
                    self.journal.error("freeze_sample_error", e)
        c.state = State.RUNNING
        self.queue.update(c)
        self._publish("working", "", c, s)
        log.info("task %s (%s): %s", c.id, c.type.value, c.title)
        self._stop_signalled = False
        self._stop_detected_reason = ""
        self._slow_tps = None
        self.journal.write("task_taken", task=c.id, type=c.type.value, title=c.title,
                           folder=c.folder, attempts=c.attempts, requested_by=c.requested_by,
                           proactive=c.proactive)
        done = self._run(c)
        self.queue.update(done)
        self.journal.write("task_finished", task=done.id, state=done.state.value, outcome=done.outcome,
                           result=done.result, duration_min=done.duration_min, attempts=done.attempts)
        if done.state in (State.DONE, State.NEEDS_REVIEW):
            self.status["session"]["done"] += 1
        elif done.state == State.FAILED:
            self.status["session"]["failed"] += 1
        if done.state in (State.DONE, State.NEEDS_REVIEW, State.FAILED):
            self._memory_stops = 0         # a task got to its end: the memory stops are not "in a row"
        self._publish("working", f"last: {done.title} → {done.state.value}", None, s)
        reason = ""
        if self._slow_tps is not None:
            reason = f"slow generation ({self._slow_tps:.1f} tok/s)"
        elif self._stop_detected_reason:
            reason = self._stop_detected_reason
        elif self.should_stop():
            reason = self._stop_detected_reason
        if reason:
            self.journal.write("interruption", reason=reason)
            self._memory_stop(reason)
            self._shutdown(f"{reason.split(' (')[0]}: model stopped and memory freed")
            return "interrupted"
        return f"ran:{done.state.value}"

    # ------------------------------------------------------------------ loop
    def recover(self) -> None:
        """At startup: kill what a crashed previous run left behind and put its task back in the queue."""
        self._thaw("agent started: apps left frozen by a previous run")
        killed = leftovers.clean_up(self.cfg.data_dir)
        if killed:
            self.journal.write("leftovers_killed", processes=killed)
        for c in self.queue.list_tasks([State.RUNNING], limit=1000):
            c.state = State.QUEUED
            c.outcome = (c.outcome + " " if c.outcome else "") + "Requeued: the agent had stopped half-way."
            self.queue.update(c)
            self.journal.write("task_requeued", task=c.id)
        self._sweep_checkpoints()
        self._publish("idle", "agent started")

    def _sweep_checkpoints(self) -> None:
        """KV checkpoints are gigabytes: drop those of tasks that will not resume (cancelled while
        queued, finished by a run that crashed before deleting the file…). Done at startup and before
        every model load, so a stale file cannot use up model.kv_max_disk_mb for the tasks that run."""
        try:
            live = [c.id for c in self.queue.list_tasks([State.QUEUED, State.RUNNING], limit=100000)]
            over = [c.id for c in self.queue.list_tasks(
                [State.DONE, State.NEEDS_REVIEW, State.FAILED, State.CANCELLED], limit=100000)]
            removed = kv.sweep(self.cfg, live, over)
        except Exception as e:      # housekeeping must not keep the agent from starting
            self.journal.error("kv_sweep_error", e)
            return
        if removed:
            self.journal.write("kv_removed", files=removed)

    def run(self, max_steps: int | None = None) -> None:
        """Main loop. SIGTERM/SIGINT (launchd stop, logout, Ctrl+C) stop the harness and the model before exiting."""
        import signal
        import threading

        def _exit(sig, _frame):
            raise SystemExit(f"signal {sig}")
        if threading.current_thread() is threading.main_thread():
            signal.signal(signal.SIGTERM, _exit)
            signal.signal(signal.SIGINT, _exit)
        import atexit
        atexit.register(self._thaw, "agent exit")
        try:
            self.recover()
            self.journal.write("agent_started", pid=os.getpid())
            self._loop(max_steps)
        finally:
            self._thaw("agent stopping")        # first: stopping the model can take most of launchd's exit timeout
            self.journal.write("agent_stopping")
            try:
                self._shutdown("agent stopped")
            finally:
                leftovers.clean_up(self.cfg.data_dir)

    def _loop(self, max_steps: int | None) -> None:
        n = 0
        while max_steps is None or n < max_steps:
            n += 1
            try:
                outcome = self.step()
            except Exception as e:  # never die in the night: log, free the model, wait
                log.exception("error in the loop")
                self.journal.error("loop_error", e)
                try:
                    self._shutdown("internal error, see the log")
                except Exception as e2:   # the model would not stop: the apps are thawed, try again later
                    self.journal.error("shutdown_error", e2)
                outcome = "error"
            if outcome in ("waiting", "queue empty", "start failed", "error", "interrupted"):
                self.deps.sleep(PAUSE_S)
