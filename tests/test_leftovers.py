"""Crash recovery with real processes: leftovers recorded in pid files are killed at startup, only if ours."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from idle_agent import leftovers


def fake_server(folder: Path) -> subprocess.Popen:
    """A process whose command line contains 'llama-server', in its own session like the real one."""
    exe = folder / "llama-server"
    exe.write_text("#!/bin/sh\nsleep 300\n")
    exe.chmod(0o755)
    return subprocess.Popen([str(exe)], start_new_session=True)


class TestLeftovers(unittest.TestCase):
    def setUp(self):
        self.d = Path(tempfile.mkdtemp())

    def test_kills_the_leftover_server(self):
        p = fake_server(self.d)
        leftovers.record(self.d, "server", p.pid)
        killed = leftovers.clean_up(self.d)
        p.wait(10)
        self.assertEqual(len(killed), 1)
        self.assertFalse((self.d / "pid" / "server.pid").exists())

    def test_does_not_kill_a_process_that_is_not_ours(self):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True)
        try:
            leftovers.record(self.d, "server", p.pid)        # pid reused by something else
            self.assertEqual(leftovers.clean_up(self.d), [])
            self.assertIsNone(p.poll())
        finally:
            p.kill()

    def test_dead_or_unreadable_pid(self):
        leftovers.record(self.d, "server", 999999)
        (self.d / "pid" / "harness.pid").write_text("abc")
        self.assertEqual(leftovers.clean_up(self.d), [])
        self.assertEqual(list((self.d / "pid").glob("*.pid")), [])


class TestRecovery(unittest.TestCase):
    def test_running_task_requeued_and_server_killed(self):
        from tests.test_agent import TestAgent
        from idle_agent.model import State
        t = TestAgent("test_runs_and_counts")
        t.setUp()
        c = t.put()
        c.state = State.RUNNING
        t.queue.update(c)
        p = fake_server(Path(t.cfg.data_dir))
        leftovers.record(t.cfg.data_dir, "server", p.pid)
        t.agent.recover()
        p.wait(10)
        self.assertEqual(t.queue.read(c.id).state, State.QUEUED)
        events = [r["event"] for r in t.agent.journal.read()]
        self.assertIn("leftovers_killed", events)
        self.assertIn("task_requeued", events)

    def test_sigterm_stops_the_model(self):
        """The real loop in a child process: SIGTERM must stop the (fake) server before exiting."""
        d = Path(tempfile.mkdtemp())
        code = f'''
import datetime as dt, sys, time
sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})
from pathlib import Path
from idle_agent.agent import Agent, Dependencies
from idle_agent.queue.local import LocalQueue
from idle_agent.config import Config
from idle_agent.model import Task, TaskType
from tests.test_agent import sensors, FakeServer
d = Path({str(d)!r})
cfg = Config(data_dir=d, status_file=d / "status.json")
queue = LocalQueue(d / "c.sqlite"); queue.add(Task("t", TaskType.CLEANUP, "x"))
srv = FakeServer()
class Spy(FakeServer):
    def stop(self):
        (d / "stopped").write_text("yes"); super().stop()
srv = Spy()
def run(c, cfg, f):
    (d / "working").write_text("yes"); time.sleep(60); return c
Agent(cfg, queue, Dependencies(sensors=lambda: sensors(), run=run, server=srv,
      now=lambda: dt.datetime(2026,12,10,3,0), sleep=lambda s: None)).run()
'''
        p = subprocess.Popen([sys.executable, "-c", code])
        for _ in range(100):
            if (d / "working").exists():
                break
            time.sleep(0.1)
        p.terminate()
        p.wait(20)
        self.assertTrue((d / "stopped").exists(), "the server was not stopped on SIGTERM")


if __name__ == "__main__":
    unittest.main()


class TestServerBeginStop(unittest.TestCase):
    def test_begin_stop_signals_without_waiting(self):
        import subprocess
        import time
        from idle_agent.server import ModelServer
        srv = ModelServer(["/bin/sleep", "30"], "http://127.0.0.1:1", "/dev/null")
        srv.proc = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
        t0 = time.monotonic()
        srv.begin_stop()
        self.assertLess(time.monotonic() - t0, 0.5)
        self.assertEqual(srv.proc.wait(5), -15)          # SIGTERM
        srv.begin_stop()                                   # already gone: no error
