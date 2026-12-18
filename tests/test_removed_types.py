"""Tasks of a type this version no longer has (e.g. "summary", removed) are still in old queues,
journals and Notion databases. Nothing may crash on them, and one that is still queued must end as
Failed with a clear outcome instead of waiting or being retried for ever."""
import contextlib
import datetime as dt
import io
import os
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idle_agent import cli, report
from idle_agent.agent import Agent, Dependencies
from idle_agent.config import Config
from idle_agent.execution.run_task import run_task
from idle_agent.journal import Journal
from idle_agent.model import Task, State, TaskType, UnknownType, parse_type
from idle_agent.queue.local import LocalQueue
from idle_agent.queue.notion import DEFAULT_MAPPING, NotionQueue, properties_from_task, task_from_page
from idle_agent.tasks import self_improvement
from idle_agent.tasks.base import handler_for
from tests.test_agent import FakeServer, sensors
from tests.test_queue_notion import FakeMirror, FakeNotion, _client, _page, _task

OUTCOME = "Task type 'summary' is no longer supported."


def old_task(queue: LocalQueue, title="Old summary", type_="summary", **kw) -> Task:
    """A row as an older version left it: written with a type that exists, then renamed in SQLite."""
    c = queue.add(Task(title, TaskType.CLEANUP, "x", **kw))
    conn = sqlite3.connect(queue.path)
    with conn:
        conn.execute("UPDATE tasks SET type = ? WHERE id = ?", (type_, c.id))
    conn.close()
    return queue.read(c.id)


class Tmp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="idle-agent-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.cfg = Config(data_dir=self.tmp / "data", work_dir=self.tmp / "work", status_file=self.tmp / "status.json")
        self.queue = LocalQueue(self.tmp / "queue.sqlite")


class TestModel(unittest.TestCase):
    def test_parse_type(self):
        self.assertIs(parse_type("cleanup"), TaskType.CLEANUP)
        t = parse_type("summary")
        self.assertIsInstance(t, UnknownType)
        self.assertNotIsInstance(t, TaskType)
        self.assertEqual(t.value, "summary")
        self.assertNotIn("summary", [x.value for x in TaskType])     # not offered anywhere
        self.assertIsNone(handler_for(t))

    def test_task_round_trip_keeps_the_name(self):
        d = Task("t", TaskType.CLEANUP, "x").to_dict() | {"type": "summary"}
        self.assertEqual(Task.from_dict(d).to_dict(), d)


class TestLocalQueue(Tmp):
    def test_old_rows_are_read_listed_and_updated(self):
        done = old_task(self.queue, "Done long ago", state=State.DONE)
        queued = old_task(self.queue, "Still queued")
        self.assertEqual(done.type.value, "summary")
        self.assertEqual({c.id for c in self.queue.list_tasks()}, {done.id, queued.id})
        self.assertEqual(self.queue.next_task().id, queued.id)
        queued.state = State.FAILED
        self.queue.update(queued)
        self.assertEqual(self.queue.read(queued.id).type.value, "summary")       # the name is kept
        self.assertIsNone(self.queue.next_task())


class TestRunTask(Tmp):
    def test_queued_task_fails_at_once_without_pi(self):
        c = run_task(old_task(self.queue), self.cfg, harness_cmd=["/nonexistent/harness"])
        self.assertEqual((c.state, c.attempts, c.outcome), (State.FAILED, 0, OUTCOME))

    def test_a_name_never_known_and_an_empty_one(self):
        c = run_task(old_task(self.queue, type_="correction"), self.cfg, harness_cmd=["/nonexistent/harness"])
        self.assertEqual((c.state, c.outcome), (State.FAILED, "Task type 'correction' is no longer supported."))
        c = run_task(old_task(self.queue, type_=""), self.cfg, harness_cmd=["/nonexistent/harness"])
        self.assertEqual((c.state, c.outcome), (State.FAILED, "The task has no type."))


class TestAgentLoop(Tmp):
    def test_removed_type_fails_and_the_next_task_runs(self):
        """The loop takes the old task once, closes it as Failed and goes on with the queue."""
        old = old_task(self.queue, priority=1)
        good = self.queue.add(Task("Good one", TaskType.CLEANUP, "x"))
        ran = []

        def run(c, cfg, should_stop):
            if handler_for(c.type) is None:
                return run_task(c, cfg, should_stop, harness_cmd=["/nonexistent/harness"])     # the real executor
            ran.append(c.id)
            c.state = State.DONE
            return c
        agent = Agent(self.cfg, self.queue, Dependencies(
            sensors=lambda: sensors(), run=run, server=FakeServer(),
            now=lambda: dt.datetime(2026, 12, 10, 3, 0), sleep=lambda s: None))
        self.assertEqual(agent.step(), "ran:Failed")
        self.assertEqual(agent.step(), "ran:Done")
        self.assertEqual(agent.step(), "queue empty")
        self.assertEqual(ran, [good.id])
        closed = self.queue.read(old.id)
        self.assertEqual((closed.state, closed.attempts, closed.outcome), (State.FAILED, 0, OUTCOME))


class TestCli(Tmp):
    def cli(self, *argv):
        out = io.StringIO()
        with mock.patch.dict(os.environ, {"IDLE_AGENT_DB": str(self.queue.path)}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_list_and_show(self):
        c = old_task(self.queue, "Done long ago", state=State.DONE)
        code, out = self.cli("list", "--all")
        self.assertEqual(code, 0)
        self.assertRegex(out, rf"{c.id}\s+Done\s+summary\s+normal\s+Done long ago")
        code, out = self.cli("show", c.id)
        self.assertEqual(code, 0)
        self.assertIn("type: summary", out.splitlines())

    def test_add_no_longer_offers_it(self):
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            cli.main(["add", "x", "--type", "summary", "--instructions", "y"])


class TestReport(Tmp):
    def test_night_report_with_old_tasks(self):
        journal = Journal(self.cfg.data_dir / "journal")
        done = old_task(self.queue, "Done long ago", state=State.DONE)
        failed = old_task(self.queue, "Closed tonight", state=State.FAILED, outcome=OUTCOME)
        now = dt.datetime.now()
        journal.write("task_taken", task=done.id, type="summary", title=done.title, proactive=False)
        journal.write("task_finished", task=done.id, state="Done", outcome="ok", result="")
        journal.write("task_taken", task=failed.id, type="summary", title=failed.title, proactive=False)
        journal.write("task_finished", task=failed.id, state="Failed", outcome=OUTCOME, result="")
        facts = report.collect(self.queue, journal, now - dt.timedelta(hours=1), now + dt.timedelta(hours=1))
        self.assertEqual([d["title"] for d in facts["done"]], ["Done long ago"])
        self.assertEqual(facts["failed"], [{"id": failed.id, "title": "Closed tonight", "outcome": OUTCOME}])
        self.assertIn("no longer supported", report.render(facts))


class TestSelfImprovement(Tmp):
    def test_failures_of_removed_types_are_not_material_to_learn_from(self):
        """Its proposals must name an existing type, so a failure of a removed one would make it fail."""
        now = dt.datetime.now(dt.timezone.utc)
        old_task(self.queue, "Closed", state=State.FAILED, outcome=OUTCOME)
        current = self.queue.add(Task("Failed", TaskType.RESEARCH, "x", state=State.FAILED, attempts=2))
        entries = self_improvement.collect(self.queue, self.cfg.data_dir / "journal", now)
        self.assertEqual([v.id for v in entries], [current.id])


class TestNotion(unittest.TestCase):
    def setUp(self):
        self.fake, self.mirror = FakeNotion(), FakeMirror()
        self.queue = NotionQueue(self.mirror, _client(self.fake), clock=lambda: 0.0)

    def page(self, pid, number, option="summary", **kw):
        """A page whose type option stands for no current type (the option is still in the database)."""
        page = _page(pid, number, _task(id="", **kw))
        page["properties"]["Type"] = {"select": {"name": option}}
        return page

    def test_page_is_read_with_the_option_name_as_type(self):
        c = task_from_page(self.page("p1", 1, title="Old"))
        self.assertIsInstance(c.type, UnknownType)
        self.assertEqual((c.type.value, c.title), ("summary", "Old"))

    def test_the_type_is_never_written_back(self):
        """Sending the name would create a select option in Notion; the page keeps the one it has."""
        c = task_from_page(self.page("p1", 1))
        self.assertNotIn(DEFAULT_MAPPING.prop("type"), properties_from_task(c))
        self.assertIn(DEFAULT_MAPPING.prop("type"), properties_from_task(_task()))

    def test_unknown_state_and_empty_type_are_still_skipped(self):
        page = self.page("p1", 1)
        page["properties"]["State"] = {"select": {"name": "Someday"}}
        with self.assertRaises(ValueError):
            task_from_page(page)
        empty = self.page("p2", 2, title="Being written")
        empty["properties"]["Type"] = {"select": None}
        with self.assertRaisesRegex(ValueError, "no task type yet"):
            task_from_page(empty)
        self.fake.pages["p2"] = empty
        self.queue.sync()                                              # not pulled, so never failed
        self.assertEqual(self.mirror.lines, {})

    def test_queued_page_is_pulled_failed_and_pushed(self):
        self.fake.pages["p1"] = self.page("p1", 1, title="Queued in Notion")
        self.fake.pages["p2"] = _page("p2", 2, _task(id="", title="Good one"))
        self.queue.sync()
        self.assertEqual(set(self.mirror.lines), {"n1", "n2"})
        cfg = Config(data_dir=Path(tempfile.mkdtemp()))
        c = run_task(self.mirror.read("n1"), cfg, harness_cmd=["/nonexistent/harness"])
        self.queue.update(c)                                           # must not raise
        props = self.fake.pages["p1"]["properties"]
        self.assertEqual(props["State"], {"select": {"name": "Failed"}})
        self.assertEqual(props["Type"], {"select": {"name": "summary"}})          # untouched
        self.assertIn("no longer supported", props["Outcome"]["rich_text"][0]["text"]["content"])
        self.assertNotIn("n1", self.queue._pending)
        self.queue.sync()                                              # no longer queued: not pulled again
        self.assertEqual(self.mirror.read("n1").state, State.FAILED)


if __name__ == "__main__":
    unittest.main()
