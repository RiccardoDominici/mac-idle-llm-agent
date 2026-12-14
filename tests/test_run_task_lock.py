"""`idle-agent run-task` next to the background loop: the lock file, who writes status.json, the
heartbeat and the token rate."""
import contextlib
import datetime as dt
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idle_agent import lock, status as st, wiring
from idle_agent.agent import Agent, Dependencies
from idle_agent.config import Config
from idle_agent.model import State, Task, TaskType
from idle_agent.queue.local import LocalQueue
from tests.test_agent import FakeServer, sensors


class Base(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())
        self.cfg = Config(data_dir=self.d)
        self.queue = LocalQueue(self.d / "queue.sqlite")
        self.server = FakeServer()
        self.ran = []

        def run(c, cfg, should_stop):
            self.ran.append(c.id)
            c.state = State.DONE
            return c
        self.deps = Dependencies(sensors=sensors, run=run, server=self.server,
                                 now=lambda: dt.datetime(2026, 12, 10, 3, 0), sleep=lambda s: None)
        self.agent = Agent(self.cfg, self.queue, self.deps)

    def other_process(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p


class TestLock(Base):
    def test_acquire_release_and_stale(self):
        self.assertIsNone(lock.holder(self.d))
        self.assertIsNone(lock.acquire(self.d))                     # taken by us
        self.assertEqual(lock.holder(self.d), os.getpid())
        self.assertIsNone(lock.acquire(self.d))                     # taking it again is fine
        lock.release(self.d)
        self.assertFalse(lock.lock_file(self.d).exists())
        other = self.other_process()
        lock.lock_file(self.d).write_text(str(other.pid))
        self.assertEqual(lock.acquire(self.d), other.pid)           # held by a live process: refused
        lock.release(self.d)                                        # not ours: left alone
        self.assertEqual(lock.holder(self.d), other.pid)
        other.kill()
        other.wait()
        self.assertIsNone(lock.holder(self.d))                      # its process is gone: stale, removed
        self.assertFalse(lock.lock_file(self.d).exists())
        for junk in ("", "abc", "-5", "999999999999999999999"):
            lock.lock_file(self.d).write_text(junk)
            self.assertIsNone(lock.holder(self.d), junk)
            self.assertFalse(lock.lock_file(self.d).exists())


class TestLoopStaysOutOfTheWay(Base):
    def test_loop_neither_starts_nor_rewrites_status_while_a_run_task_holds_the_lock(self):
        self.queue.add(Task("t", TaskType.CLEANUP, "x"))
        other = self.other_process()
        lock.lock_file(self.d).write_text(str(other.pid))
        manual = {**st.empty(), "phase": "working", "manual": True, "message": "manual run"}
        st.write(self.cfg.status_file, manual)
        before = self.cfg.status_file.read_text()
        # the guard alone would say "another llama-server is already running" and publish idle
        self.deps.sensors = lambda: sensors(llama_running=True)
        for _ in range(3):
            self.assertEqual(self.agent.step(), "waiting")
        self.assertEqual(self.cfg.status_file.read_text(), before)
        self.assertEqual((self.server.starts, self.ran), (0, []))
        events = [r for r in self.agent.journal.read() if r["event"] == "run_task_in_progress"]
        self.assertEqual([e["pid"] for e in events], [other.pid])           # journalled once, not at every step
        # the manual run ends (its process exits without cleaning up): the loop takes over again
        other.kill()
        other.wait()
        self.deps.sensors = sensors
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertEqual(len(self.ran), 1)


class TestRunNow(Base):
    def run_now(self, task, fake_run):
        out = io.StringIO()
        with mock.patch.object(wiring, "real_agent", return_value=self.agent), \
                mock.patch.object(wiring, "run_task", fake_run), contextlib.redirect_stdout(out):
            rc = wiring.run_now(self.cfg, task.id)
        return rc, out.getvalue()

    def test_holds_the_lock_keeps_status_fresh_and_reports_the_rate(self):
        task = self.queue.add(Task("By hand", TaskType.CLEANUP, "x"))
        seen = {}

        def fake_run(c, cfg, should_stop, progress=None):
            seen["lock"] = lock.holder(self.d)
            seen["status"] = st.read(self.cfg.status_file)
            progress(11.5)
            # the rate change alone makes the next poll rewrite status.json
            seen["stop"] = should_stop()
            seen["after_poll"] = st.read(self.cfg.status_file)
            (self.d / "STOP_NOW").touch()
            seen["stop_file"] = should_stop()
            (self.d / "STOP_NOW").unlink()
            c.state, c.outcome = State.DONE, "ok"
            return c
        rc, out = self.run_now(task, fake_run)
        self.assertEqual(rc, 0, out)
        self.assertEqual(seen["lock"], os.getpid())
        self.assertEqual((seen["status"]["phase"], seen["status"]["manual"], seen["status"]["task"]["id"]),
                         ("working", True, task.id))
        self.assertEqual((seen["stop"], seen["stop_file"]), (False, True))
        self.assertEqual(seen["after_poll"]["tokens_per_s"], 11.5)
        final = st.read(self.cfg.status_file)
        self.assertEqual((final["phase"], final["manual"], final["tokens_per_s"], final["message"]),
                         ("idle", False, None, "manual run finished"))
        self.assertIsNone(lock.holder(self.d))
        self.assertEqual((self.server.starts, self.server.stops, self.server.running), (1, 1, False))
        self.assertEqual(self.queue.read(task.id).state, State.DONE)

    def test_lock_released_when_the_run_fails_or_the_model_does_not_start(self):
        task = self.queue.add(Task("By hand", TaskType.CLEANUP, "x"))

        def explodes(c, cfg, should_stop, progress=None):
            raise RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            self.run_now(task, explodes)
        self.assertIsNone(lock.holder(self.d))
        self.assertEqual(st.read(self.cfg.status_file)["phase"], "idle")
        task = self.queue.add(Task("Again", TaskType.CLEANUP, "x"))
        self.server.starts_ok = False
        rc, out = self.run_now(task, explodes)
        self.assertEqual(rc, 1)
        self.assertIn("did not start", out)
        self.assertIsNone(lock.holder(self.d))

    def test_refused_while_another_run_task_or_the_loop_is_working(self):
        task = self.queue.add(Task("By hand", TaskType.CLEANUP, "x"))
        never = mock.Mock()
        other = self.other_process()
        lock.lock_file(self.d).write_text(str(other.pid))
        rc, out = self.run_now(task, never)
        self.assertEqual(rc, 1)
        self.assertIn(f"Another run-task is in progress (pid {other.pid})", out)
        self.assertEqual(lock.holder(self.d), other.pid)                 # the other one keeps its lock
        lock.lock_file(self.d).unlink()
        st.write(self.cfg.status_file, {**st.empty(), "phase": "working"})   # the loop is mid-task, just now
        rc, out = self.run_now(task, never)
        self.assertEqual(rc, 1)
        self.assertIn("busy right now (working)", out)
        never.assert_not_called()
        self.assertEqual((self.server.starts, self.queue.read(task.id).state), (0, State.QUEUED))
        # a "working" left behind long ago by a dead agent does not block
        stale = {**st.empty(), "phase": "working", "updated": "2026-01-01T00:00:00+00:00"}
        self.cfg.status_file.write_text(json.dumps(stale))
        done = lambda c, cfg, should_stop, progress=None: (setattr(c, "state", State.DONE), c)[1]
        self.assertEqual(self.run_now(task, done)[0], 0)


class TestRateInTheLoop(Base):
    def test_loop_passes_progress_and_clears_the_rate_when_idle(self):
        self.queue.add(Task("t", TaskType.CLEANUP, "x"))
        during = {}

        def run(c, cfg, should_stop, progress=None):
            progress(9.8)
            should_stop()
            during.update(st.read(self.cfg.status_file))
            c.state = State.DONE
            return c
        self.deps.run = run
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertEqual((during["phase"], during["tokens_per_s"]), ("working", 9.8))
        self.assertEqual(self.agent.step(), "queue empty")
        self.assertIsNone(st.read(self.cfg.status_file)["tokens_per_s"])


if __name__ == "__main__":
    unittest.main()
