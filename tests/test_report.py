"""Morning report: facts from the journal and the queue, the text, the Notion row (fake transport, no
network) and the publication rule."""
import datetime as dt
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from idle_agent import report
from idle_agent.queue.base import Queue
from idle_agent.queue.notion import NotionClient
from idle_agent.journal import Journal
from idle_agent.model import Task, State, TaskType

START = dt.datetime(2026, 12, 8, 23, 0)
END = dt.datetime(2026, 12, 9, 7, 0)


def _write(journal: Journal, when: dt.datetime, event: str, **fields) -> None:
    """Journal.write stamps 'now': patch the clock the journal uses to write at `when`."""
    class DT(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return when

    class D(dt.date):
        @classmethod
        def today(cls):
            return when.date()

    fake = types.SimpleNamespace(datetime=DT, date=D)
    with mock.patch("idle_agent.journal.dt", fake):
        journal.write(event, **fields)


class FakeQueue(Queue):
    def __init__(self, tasks):
        self._c = {c.id: c for c in tasks}

    def add(self, c):
        self._c[c.id] = c
        return c

    def next_task(self):
        return None

    def update(self, c):
        self._c[c.id] = c

    def list_tasks(self, states=None, limit=100):
        return list(self._c.values())[:limit]

    def read(self, id_):
        return self._c.get(id_)


def _tasks():
    return [
        Task(title="Cleanup A", type=TaskType.CLEANUP, instructions="", id="a1", state=State.DONE),
        Task(title="Test B", type=TaskType.TESTS, instructions="", id="b2", state=State.NEEDS_REVIEW,
                result="idle-agent/cleanup-b2"),
        Task(title="Research C", type=TaskType.RESEARCH, instructions="", id="c3", state=State.FAILED,
                outcome="Check failed: red test. Attempt 3 of 3."),
        Task(title="Cleanup D", type=TaskType.CLEANUP, instructions="", id="d4", state=State.DONE),
        Task(title="Memory F", type=TaskType.MEMORY, instructions="", id="f6", state=State.QUEUED),
    ]


def _guard(journal, when, swap):
    _write(journal, when, "guard", can_start=True, reasons=[],
            sensors={"swap_mb": swap, "idle_s": 900})


def _night(journal: Journal) -> None:
    """A realistic night that crosses midnight (two journal files) plus events outside the window."""
    h = lambda d, hh, mm: dt.datetime(2026, 12, d, hh, mm)   # noqa: E731
    _write(journal, h(8, 22, 0), "task_finished", task="old", state="Done")   # before window
    _guard(journal, h(8, 23, 10), 200)
    _write(journal, h(8, 23, 15), "model_start", task="a1")
    _write(journal, h(8, 23, 16), "task_taken", task="a1", type="cleanup", title="Cleanup A",
            proactive=False)
    _write(journal, h(8, 23, 50), "task_finished", task="a1", state="Done", outcome="ok", result="",
            duration_min=34.0, attempts=1)
    _write(journal, h(8, 23, 51), "task_taken", task="b2", type="tests", title="Test B",
            proactive=True)
    _write(journal, h(9, 0, 20), "task_finished", task="b2", state="Needs review", outcome="ok",
            result="idle-agent/cleanup-b2")
    _guard(journal, h(9, 0, 30), 900)
    _write(journal, h(9, 1, 0), "task_taken", task="c3", type="research", title="Research C",
            proactive=False)
    _write(journal, h(9, 1, 5), "task_finished", task="c3", state="Queued", outcome="Check failed",
            result="")
    # a token-looking value in an error: the journal masks it before it reaches the disk
    _write(journal, h(9, 1, 30), "loop_error", error="RuntimeError('call with ntn_abcdefghijklmnop')")
    _write(journal, h(9, 2, 0), "task_finished", task="c3", state="Failed",
            outcome="Check failed: red test.", result="")
    _write(journal, h(9, 2, 30), "interruption", reason="user back (idle for 120 s)")
    _write(journal, h(9, 2, 32), "model_stopped")
    _write(journal, h(9, 5, 0), "model_start", task="d4")
    _write(journal, h(9, 5, 5), "task_taken", task="d4", type="cleanup", title="Cleanup D",
            proactive=True)
    _write(journal, h(9, 5, 10), "task_finished", task="d4", state="Done", outcome="ok", result="")
    _write(journal, h(9, 4, 0), "task_finished", task="f6", state="Queued", outcome="Will retry", result="")
    _write(journal, h(9, 4, 0), "task_taken", task="f6", type="memory", title="Memory F",
            proactive=False)
    _guard(journal, h(9, 6, 30), 300)
    _write(journal, h(9, 5, 40), "model_stopped")
    _write(journal, h(9, 7, 30), "task_finished", task="e5", state="Done")   # after window


class TestCollect(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.journal = Journal(self.dir)
        _night(self.journal)
        self.queue = FakeQueue(_tasks())
        self.facts = report.collect(self.queue, self.journal, START, END)

    def test_tasks_by_state(self):
        self.assertEqual(sorted(x["id"] for x in self.facts["done"]), ["a1", "d4"])
        self.assertEqual([x["id"] for x in self.facts["needs_review"]], ["b2"])
        self.assertEqual(self.facts["needs_review"][0]["result"], "idle-agent/cleanup-b2")
        self.assertEqual([x["id"] for x in self.facts["failed"]], ["c3"])
        self.assertIn("Attempt 3 of 3", self.facts["failed"][0]["outcome"])   # from the queue
        self.assertEqual(self.facts["requeued"], 1)   # f6 only: c3 was requeued, then failed

    def test_proactive_and_queued(self):
        self.assertEqual(self.facts["proactive_tasks"], 2)   # b2, d4
        self.assertEqual(self.facts["queued_tasks"], 3)     # a1, c3, f6

    def test_model_minutes(self):
        # 23:15 -> 02:32 (197 min) + 05:00 -> 05:40 (40 min)
        self.assertEqual(self.facts["model_minutes"], 237)

    def test_interruptions_errors_swap(self):
        self.assertEqual(self.facts["interruptions"], ["user back (idle for 120 s)"])
        self.assertEqual(len(self.facts["errors"]), 1)
        self.assertNotIn("ntn_abcdefghijklmnop", self.facts["errors"][0])
        self.assertEqual(self.facts["swap_mb_max"], 900)

    def test_window_excludes_outside_events(self):
        ids = [x["id"] for x in self.facts["done"]] + [x["id"] for x in self.facts["needs_review"]]
        self.assertNotIn("old", ids)
        self.assertNotIn("e5", ids)

    def test_empty_window(self):
        empty = report.collect(self.queue, self.journal, dt.datetime(2026, 12, 20, 0, 0),
                                   dt.datetime(2026, 12, 20, 7, 0))
        self.assertEqual(empty["done"], [])
        self.assertEqual(empty["model_minutes"], 0)
        self.assertIsNone(empty["swap_mb_max"])


class TestRender(unittest.TestCase):
    def setUp(self):
        self.journal = Journal(Path(tempfile.mkdtemp()))
        _night(self.journal)
        self.queue = FakeQueue(_tasks())

    def test_summary_line_and_sections(self):
        t = report.render(report.collect(self.queue, self.journal, START, END))
        first_line = t.splitlines()[0]
        self.assertEqual(first_line, "Last night: 2 tasks done, 1 to review, 1 failed; model running for 3 h 57 min.")
        for title in ("## Needs review", "## Failed", "## Interruptions", "## Memory", "## Errors"):
            self.assertIn(title, t)
        self.assertIn("idle-agent/cleanup-b2", t)
        self.assertIn("Research C", t)
        self.assertNotIn("ntn_", t)

    def test_the_night_the_agent_gave_up_for_memory_is_said(self):
        _write(self.journal, dt.datetime(2026, 12, 9, 2, 38), "memory_backoff", stops=3, last="swap too high (12334 MB)")
        facts = report.collect(self.queue, self.journal, START, END)
        self.assertEqual(facts["memory_backoffs"], [{"at": "02:38", "stops": 3}])
        text = report.render(facts)
        self.assertIn("## Memory", text)
        self.assertIn("- stopped trying for the night at 02:38: memory ran short 3 times in a row", text)

    def test_length(self):
        t = report.render(report.collect(self.queue, self.journal, START, END))
        self.assertLessEqual(len(t.split()), 250)

    def test_empty_sections_omitted(self):
        empty = report.collect(self.queue, self.journal, dt.datetime(2026, 12, 20, 0, 0),
                                   dt.datetime(2026, 12, 20, 7, 0))
        t = report.render(empty)
        self.assertEqual(t.splitlines()[0],
                         "Last night: 0 tasks done, 0 to review, 0 failed; model running for 0 min.")
        self.assertNotIn("## ", t)

    def test_long_outcome_truncated_on_one_line(self):
        facts = {"done": [], "needs_review": [], "failed": [{"id": "x", "title": "T",
                                                               "outcome": "word " * 400}],
                 "requeued": 0, "model_minutes": 5, "interruptions": [], "errors": [],
                 "swap_mb_max": None}
        t = report.render(facts)
        line = [r for r in t.splitlines() if r.startswith("- T:")][0]
        self.assertLessEqual(len(line), 200)
        self.assertLessEqual(len(t.split()), 250)


class FakeTransport:
    def __init__(self):
        self.calls = []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, headers, json.loads(body) if body else None))
        return 200, {}, json.dumps({"id": "11111111-2222-3333-4444-555555555555",
                                    "url": "https://www.notion.so/Report-111"}).encode()


class TestPublish(unittest.TestCase):
    def test_default_mapping_sends_only_the_title(self):
        tr = FakeTransport()
        client = NotionClient("fake-token", transport=tr, sleep=lambda s: None)
        report.publish(client, "ds-board", "Morning report", "Last night: nothing.\n", dt.date(2026, 12, 9))
        props = tr.calls[0][3]["properties"]
        self.assertEqual(list(props), ["Title"])
        self.assertEqual(props["Title"]["title"][0]["text"]["content"], "Morning report")
        with self.assertRaises(ValueError):
            report.BoardMapping.from_dict({"titel": "x"})

    def test_reporter_publishes_only_when_a_data_source_is_configured(self):
        import tempfile
        from pathlib import Path
        from idle_agent.config import Config, NotionConfig, ReportConfig
        from idle_agent.queue.local import LocalQueue
        for configured in (False, True):
            with self.subTest(configured=configured):
                d = Path(tempfile.mkdtemp())
                (d / "token").write_text("fake-token")
                (d / "token").chmod(0o600)
                cfg = Config(data_dir=d, notion=NotionConfig(token_file=d / "token"),
                             report=ReportConfig(notion_data_source_id="ds-board" if configured else "",
                                                 sender="night-shift", mapping={"sender": "From"}))
                queue, journal = LocalQueue(d / "c.sqlite"), Journal(d / "journal")
                c = queue.add(Task(title="Cleanup", type=TaskType.CLEANUP, instructions="x"))
                c.state = State.DONE
                queue.update(c)
                journal.write("task_finished", task=c.id, state="Done", outcome="ok")
                self.assertEqual(report.client_from_config(cfg) is not None, configured)
                tr = FakeTransport()
                client = NotionClient("fake-token", transport=tr, sleep=lambda s: None)
                now = (dt.datetime.now() + dt.timedelta(days=1)).replace(hour=7, minute=30)
                where = report.Reporter(cfg, queue, journal, client).maybe_publish(now)
                local = journal.task_dir("reports") / f"{now.date().isoformat()}.md"
                self.assertIn("(night-shift)", local.read_text())           # always saved locally
                if configured:
                    self.assertEqual(where, "https://www.notion.so/Report-111")
                    props = tr.calls[0][3]["properties"]
                    self.assertEqual(props["From"]["rich_text"][0]["text"]["content"], "night-shift")
                else:
                    self.assertEqual((where, tr.calls), (str(local), []))

    def test_payload_properties_and_blocks(self):
        tr = FakeTransport()
        client = NotionClient("fake-token", transport=tr, sleep=lambda s: None)
        long_text = "x" * 2500
        body = f"Last night: 1 task done.\n\n## Needs review\n- Cleanup A: branch/a1\n# Title\n{long_text}\n"
        # a board with its own (here Italian) columns: everything beyond the title comes from the mapping
        mapping = report.BoardMapping.from_dict({
            "title": "Titolo", "due": "Scadenza", "sender": "Mittente",
            "select": {"Tipo": "Info", "Stato": "Nuovo", "Urgenza": "Normale"},
            "text": {"Destinatario": "team", "Progetto": "demo"}})
        url = report.publish(client, "ds-board", "Morning report", body, dt.date(2026, 12, 9),
                             sender="mac-idle-llm-agent", mapping=mapping)

        self.assertEqual(url, "https://www.notion.so/Report-111")
        self.assertEqual(len(tr.calls), 1)
        method, endpoint, headers, body = tr.calls[0]
        self.assertEqual((method, endpoint), ("POST", "https://api.notion.com/v1/pages"))
        self.assertEqual(headers["Notion-Version"], "2026-12-01")
        self.assertEqual(body["parent"], {"type": "data_source_id", "data_source_id": "ds-board"})

        p = body["properties"]
        self.assertEqual(p["Titolo"]["title"][0]["text"]["content"], "Morning report")
        self.assertEqual(p["Tipo"], {"select": {"name": "Info"}})
        self.assertEqual(p["Stato"], {"select": {"name": "Nuovo"}})
        self.assertEqual(p["Urgenza"], {"select": {"name": "Normale"}})
        self.assertEqual(p["Mittente"]["rich_text"][0]["text"]["content"], "mac-idle-llm-agent")
        self.assertEqual(p["Destinatario"]["rich_text"][0]["text"]["content"], "team")
        self.assertEqual(p["Progetto"]["rich_text"][0]["text"]["content"], "demo")
        self.assertEqual(p["Scadenza"], {"date": {"start": "2026-12-09"}})
        self.assertEqual(set(p), {"Titolo", "Tipo", "Stato", "Mittente", "Destinatario", "Urgenza",
                                  "Progetto", "Scadenza"})

        children = body["children"]
        self.assertEqual([b["type"] for b in children],
                         ["paragraph", "heading_2", "bulleted_list_item", "heading_2", "paragraph"])
        self.assertEqual(children[2]["bulleted_list_item"]["rich_text"][0]["text"]["content"],
                         "Cleanup A: branch/a1")
        long_rt = children[4]["paragraph"]["rich_text"]
        self.assertEqual(len(long_rt), 2)
        self.assertTrue(all(len(r["text"]["content"]) <= 2000 for r in long_rt))
        self.assertEqual("".join(r["text"]["content"] for r in long_rt), long_text)


class TestShouldPublish(unittest.TestCase):
    def test_rules(self):
        today = dt.date(2026, 12, 9)
        yesterday = dt.date(2026, 12, 8)
        self.assertFalse(report.should_publish(dt.datetime(2026, 12, 9, 6, 59), None, True))
        self.assertTrue(report.should_publish(dt.datetime(2026, 12, 9, 7, 0), None, True))
        self.assertTrue(report.should_publish(dt.datetime(2026, 12, 9, 9, 30), yesterday, True))
        self.assertFalse(report.should_publish(dt.datetime(2026, 12, 9, 9, 30), today, True))
        self.assertFalse(report.should_publish(dt.datetime(2026, 12, 9, 9, 30), None, False))

    def test_report_time_follows_the_night_window(self):
        from idle_agent.config import Config
        at = lambda h, m=0: dt.datetime(2026, 12, 9, h, m)
        early = Config(night_start=23, night_end=5)                     # the night ends at 05:00: so does the wait
        self.assertFalse(report.should_publish(at(4, 59), None, True, early.night_end, early.is_night))
        self.assertTrue(report.should_publish(at(5, 0), None, True, early.night_end, early.is_night))
        self.assertTrue(report.should_publish(at(22, 59), None, True, early.night_end, early.is_night))
        self.assertFalse(report.should_publish(at(23, 30), None, True, early.night_end, early.is_night))  # tonight's work: tomorrow's report
        late = Config(night_start=1, night_end=9)
        self.assertFalse(report.should_publish(at(8, 30), None, True, late.night_end, late.is_night))
        self.assertTrue(report.should_publish(at(9, 0), None, True, late.night_end, late.is_night))

    def test_time_with_timezone(self):
        tz = dt.datetime.now().astimezone().tzinfo
        self.assertTrue(report.should_publish(dt.datetime(2026, 12, 9, 7, 5, tzinfo=tz), None, True))
        self.assertFalse(report.should_publish(dt.datetime(2026, 12, 9, 6, 5, tzinfo=tz), None, True))


if __name__ == "__main__":
    unittest.main()


class TestReporter(unittest.TestCase):
    def test_once_per_morning_and_local_copy(self):
        import tempfile
        from pathlib import Path
        from idle_agent.config import Config
        from idle_agent.queue.local import LocalQueue
        from idle_agent.journal import Journal
        from idle_agent.model import Task, State, TaskType
        from idle_agent.report import Reporter
        d = Path(tempfile.mkdtemp())
        cfg = Config(data_dir=d)
        queue = LocalQueue(d / "c.sqlite")
        journal = Journal(d / "journal")
        c = queue.add(Task("Cleanup", TaskType.CLEANUP, "x"))
        c.state = State.DONE
        queue.update(c)
        journal.write("task_finished", task=c.id, state="Done", outcome="ok")
        r = Reporter(cfg, queue, journal, client=None)
        now = (dt.datetime.now() + dt.timedelta(days=1)).replace(hour=7, minute=30)   # the morning after
        self.assertIsNone(r.maybe_publish(now.replace(hour=6)))         # too early
        where = r.maybe_publish(now)
        self.assertTrue(where and Path(where).exists())
        self.assertIn("Last night", Path(where).read_text())
        self.assertIsNone(r.maybe_publish(now.replace(minute=45)))      # once per morning
