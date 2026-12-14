"""The memory_top diagnostic: parsing `top`, never raising, and where the agent journals it."""
import datetime as dt
import sys
import tempfile
import time
import unittest
from pathlib import Path

from idle_agent import memtop
from idle_agent.agent import Agent, Dependencies
from idle_agent.config import Config
from idle_agent.model import State, Task, TaskType
from idle_agent.queue.local import LocalQueue
from tests.test_agent import FakeServer, sensors

TOP = """Processes: 536 total, 3 running, 533 sleeping, 3021 threads
2026/12/13 09:01:02
PhysMem: 15G used (2900M wired, 6100M compressor), 310M unused.
Disks: 1672878936/41T read, 373410857/17T written.

PID    COMMAND          MEM   CMPRS
3058   qemu-system-aarc 7401M 6573M
79784  llama-server     5769M+ 12K-
25032  Browser Helper ( 444M  440M
678    WindowServer     1.5G  301M
99     tiny             512K  0B
bad    row              1M    1M
"""


class TestParse(unittest.TestCase):
    def test_rows_read_from_the_right_in_mb(self):
        self.assertEqual(memtop.parse(TOP), [
            ["qemu-system-aarc", 7401, 6573], ["llama-server", 5769, 0], ["Browser Helper (", 444, 440],
            ["WindowServer", 1536, 301], ["tiny", 0, 0]])

    def test_anything_else_gives_no_rows(self):
        for text in ("", None, "top: command not found", "PID COMMAND MEM CMPRS\n1 x ? ?\n"):
            self.assertEqual(memtop.parse(text), [])


class TestSnapshot(unittest.TestCase):
    def test_reads_the_command_output(self):
        snap = memtop.Snapshot([sys.executable, "-c", f"print({TOP!r})"])
        self.assertEqual(snap.result()[0], ["qemu-system-aarc", 7401, 6573])

    def test_a_missing_or_stuck_command_gives_nothing_and_does_not_wait(self):
        self.assertEqual(memtop.Snapshot(["/nonexistent/top"]).result(), [])
        snap = memtop.Snapshot([sys.executable, "-c", "import time; time.sleep(30)"])
        t0 = time.monotonic()
        self.assertEqual(snap.result(timeout=0.2), [])
        self.assertLess(time.monotonic() - t0, 3)
        self.assertIsNotNone(snap._proc.poll())                    # killed, not left behind


class FakeSnapshot:
    def __init__(self, log, server):
        log.append("top started, model " + ("running" if server.running else "gone"))

    def result(self):
        return [["llama-server", 5769, 12]]


class TestAgentJournalsTheTopConsumers(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.cfg = Config(data_dir=d, status_file=d / "status.json")
        self.queue = LocalQueue(d / "queue.sqlite")
        self.server, self.log, self.s = FakeServer(), [], sensors()

        def run(c, cfg, should_stop):
            c.state = State.DONE
            return c
        self.deps = Dependencies(sensors=lambda: self.s, run=run, server=self.server,
                                 now=lambda: dt.datetime(2026, 12, 10, 3, 0), sleep=lambda s: None,
                                 memory_top=lambda: FakeSnapshot(self.log, self.server))
        self.agent = Agent(self.cfg, self.queue, self.deps)

    def tops(self):
        if self.agent._top_thread is not None:
            self.agent._top_thread.join(5)
        return [(r["when"], r["top"]) for r in self.agent.journal.read() if r["event"] == "memory_top"]

    def test_at_model_loaded_and_at_model_stopping(self):
        self.queue.add(Task("t", TaskType.CLEANUP, "x"))
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertEqual(self.tops(), [("model loaded", [["llama-server", 5769, 12]])])
        self.assertEqual(self.agent.step(), "queue empty")         # the model is stopped
        self.assertEqual([w for w, _ in self.tops()], ["model loaded", "model stopping"])
        self.assertEqual(self.log, ["top started, model running"] * 2)
        self.assertEqual(self.agent.step(), "queue empty")         # nothing running: nothing more
        self.assertEqual(len(self.tops()), 2)

    def test_once_per_stop_and_as_soon_as_the_stop_is_known(self):
        self.queue.add(Task("t", TaskType.CLEANUP, "x"))

        def run(c, cfg, should_stop):
            self.s = sensors(swap_mb=self.cfg.swap_max_mb + 1)
            self.agent._last_full_check = 0
            self.assertTrue(should_stop())
            self.assertTrue(should_stop())
            self.assertEqual(len(self.log), 2)                     # loaded + this stop, before _shutdown
            return c
        self.deps.run = run
        self.assertEqual(self.agent.step(), "interrupted")
        self.assertEqual([w for w, _ in self.tops()], ["model loaded", "model stopping"])

    def test_a_broken_diagnostic_changes_nothing(self):
        def broken():
            raise OSError("no top here")
        self.deps.memory_top = broken
        self.queue.add(Task("t", TaskType.CLEANUP, "x"))
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertEqual(self.agent.step(), "queue empty")
        self.assertEqual(self.tops(), [])


if __name__ == "__main__":
    unittest.main()
