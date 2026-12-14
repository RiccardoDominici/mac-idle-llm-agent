"""Journal: events written, secrets masked, readable back, and the main loop leaves a reconstructable trail."""
import contextlib
import datetime as dt
import io
import os
import tempfile
import unittest
from pathlib import Path

from idle_agent.journal import Journal, format_event
from idle_agent import cli


class TestJournal(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.d = Journal(self.dir)

    def test_writes_and_reads_back(self):
        self.d.write("task_taken", task="a1", title="Cleanup")
        self.d.write("task_finished", task="a1", state="Done")
        self.d.write("other", task="b2")
        lines = self.d.read(task="a1")
        self.assertEqual([r["event"] for r in lines], ["task_taken", "task_finished"])
        self.assertIn("task_taken", format_event(lines[0]))

    def test_secrets_masked(self):
        self.d.write("probe", text="token ntn_ABCDEFGHIJKLMNOP123 here", token="xyz", env={"A": "b"},
                      nested={"api_key": "k", "ok": "sk-abcdefghijklmnop"})
        raw_text = self.d.day_file().read_text()
        for secret in ("ntn_ABCDEFGHIJKLMNOP123", '"xyz"', "sk-abcdefghijklmnop", '"k"'):
            self.assertNotIn(secret, raw_text)
        self.assertIn("[SECRET]", raw_text)
        self.assertIn("[OMITTED]", raw_text)

    def test_error_with_traceback(self):
        try:
            raise ValueError("broken")
        except ValueError as e:
            self.d.error("loop_error", e)
        r = self.d.read()[-1]
        self.assertIn("ValueError", r["traceback"])
        self.assertIn("broken", format_event(r))

    def test_task_material(self):
        p = self.d.save_task_file("a1", "prompt.txt", "do X with ghp_abcdefghijklmnopqrst")
        self.assertTrue(p.exists())
        self.assertNotIn("ghp_abcdefghijklmnopqrst", p.read_text())

    def test_journal_command(self):
        self.d.write("guard", can_start=False, reasons=["user active"])
        os.environ["IDLE_AGENT_JOURNAL"] = str(self.dir)
        try:
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["journal"]), 0)
            self.assertIn("guard", out.getvalue())
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cli.main(["journal", "--day", "2001-01-01"])
            self.assertIn("No journal events", out.getvalue())
        finally:
            del os.environ["IDLE_AGENT_JOURNAL"]


class TestLoopTrace(unittest.TestCase):
    def test_a_night_can_be_reconstructed(self):
        from tests.test_agent import TestAgent
        t = TestAgent("test_runs_and_counts")
        t.setUp()
        c = t.put("Journal cleanup")
        t.agent.step()          # works the task
        t.agent.step()          # queue empty: model off
        events = [r["event"] for r in t.agent.journal.read()]
        for expected in ("guard", "model_start", "task_taken", "task_finished",
                       "queue_empty", "model_stopping", "model_stopped"):
            self.assertIn(expected, events)
        self.assertLess(events.index("task_taken"), events.index("task_finished"))


if __name__ == "__main__":
    unittest.main()
