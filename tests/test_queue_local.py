import sqlite3
import tempfile
import unittest
from pathlib import Path

from idle_agent.queue.local import LocalQueue
from idle_agent.model import Task, State, TaskType


def _task(title, created, priority=2, proactive=False, state=State.QUEUED, **kw):
    return Task(
        title=title,
        type=TaskType.CLEANUP,
        instructions="do something",
        priority=priority,
        proactive=proactive,
        state=state,
        created=created,
        modified=created,
        **kw,
    )


class LocalQueueTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        # nested folder that does not exist yet: the class must create it
        self.path = Path(self._tmp.name) / "below" / "dir" / "queue.sqlite"
        self.queue = LocalQueue(self.path)

    def test_creates_folders_and_wal(self):
        self.assertTrue(self.path.exists())
        conn = sqlite3.connect(self.path)
        try:
            mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        finally:
            conn.close()
        self.assertEqual(mode.lower(), "wal")

    def test_add_and_read_every_field(self):
        c = _task("Title", "2026-12-09T10:00:00+00:00", priority=1, folder="/x",
                     requested_by="someone", notion_id="abc", duration_min=2.5, attempts=1)
        self.queue.add(c)
        read_back = self.queue.read(c.id)
        self.assertEqual(read_back, c)
        self.assertIsNone(self.queue.read("does-not-exist"))

    def test_next_order_proactive_priority_created(self):
        self.queue.add(_task("proactive high", "2026-01-01T00:00:00+00:00", priority=1, proactive=True))
        self.queue.add(_task("low old", "2026-01-01T00:00:00+00:00", priority=3))
        self.queue.add(_task("normal new", "2026-01-03T00:00:00+00:00", priority=2))
        self.queue.add(_task("normal old", "2026-01-02T00:00:00+00:00", priority=2))
        self.queue.add(_task("high", "2026-01-04T00:00:00+00:00", priority=1))

        order = []
        while (c := self.queue.next_task()) is not None:
            order.append(c.title)
            c.state = State.DONE
            self.queue.update(c)
        self.assertEqual(order, ["high", "normal old", "normal new", "low old",
                                  "proactive high"])

    def test_next_same_creation_time_respects_insertion(self):
        same = "2026-01-01T00:00:00+00:00"
        for t in ["first", "second", "third"]:
            self.queue.add(_task(t, same))
        self.assertEqual(self.queue.next_task().title, "first")

    def test_next_ignores_states_other_than_queued(self):
        self.queue.add(_task("running", "2026-01-01T00:00:00+00:00", priority=1,
                                    state=State.RUNNING))
        self.queue.add(_task("cancelled", "2026-01-01T00:00:00+00:00", priority=1,
                                    state=State.CANCELLED))
        self.assertIsNone(self.queue.next_task())

    def test_next_empty(self):
        self.assertIsNone(self.queue.next_task())

    def test_update_persists_and_sets_modified(self):
        c = _task("to update", "2026-01-01T00:00:00+00:00")
        self.queue.add(c)
        c.state = State.FAILED
        c.outcome = "timeout"
        c.attempts = 2
        c.duration_min = 7.5
        c.result = "branch/x"
        before = c.modified
        self.queue.update(c)
        self.assertNotEqual(c.modified, before)
        read_back = self.queue.read(c.id)
        self.assertEqual(read_back.state, State.FAILED)
        self.assertEqual(read_back.outcome, "timeout")
        self.assertEqual(read_back.attempts, 2)
        self.assertEqual(read_back.duration_min, 7.5)
        self.assertEqual(read_back.result, "branch/x")
        self.assertEqual(read_back.modified, c.modified)
        self.assertEqual(read_back.created, "2026-01-01T00:00:00+00:00")

    def test_update_unknown_task_raises_keyerror(self):
        with self.assertRaises(KeyError):
            self.queue.update(_task("ghost", "2026-01-01T00:00:00+00:00"))

    def test_list_newest_first_and_state_filter(self):
        self.queue.add(_task("old", "2026-01-01T00:00:00+00:00"))
        self.queue.add(_task("new", "2026-01-05T00:00:00+00:00", state=State.DONE))
        self.queue.add(_task("middle", "2026-01-03T00:00:00+00:00"))

        everything = [c.title for c in self.queue.list_tasks()]
        self.assertEqual(everything, ["new", "middle", "old"])

        queued_only = [c.title for c in self.queue.list_tasks([State.QUEUED])]
        self.assertEqual(queued_only, ["middle", "old"])

        mixed = [c.title for c in self.queue.list_tasks([State.DONE, State.QUEUED])]
        self.assertEqual(mixed, ["new", "middle", "old"])

    def test_list_respects_limit(self):
        for i in range(5):
            self.queue.add(_task(f"t{i}", f"2026-01-0{i + 1}T00:00:00+00:00"))
        self.assertEqual(len(self.queue.list_tasks(limit=2)), 2)

    def test_upsert_inserts_then_replaces_by_id(self):
        c = _task("original", "2026-01-01T00:00:00+00:00", notion_id="n1")
        self.queue.upsert(c)
        self.assertEqual(self.queue.read(c.id).title, "original")

        c.title = "updated by Notion"
        c.state = State.NEEDS_REVIEW
        c.modified = "2026-02-02T00:00:00+00:00"
        self.queue.upsert(c)

        read_back = self.queue.read(c.id)
        self.assertEqual(read_back.title, "updated by Notion")
        self.assertEqual(read_back.state, State.NEEDS_REVIEW)
        self.assertEqual(read_back.modified, "2026-02-02T00:00:00+00:00")  # upsert does not touch modified
        self.assertEqual(len(self.queue.list_tasks()), 1)

    def test_upsert_does_not_change_creation_order(self):
        first = _task("first", "2026-01-01T00:00:00+00:00")
        second = _task("second", "2026-01-01T00:00:00+00:00")
        self.queue.upsert(first)
        self.queue.upsert(second)
        self.queue.upsert(first)  # rewriting the same id
        self.assertEqual(self.queue.next_task().title, "first")

    def test_per_notion_id(self):
        c = _task("con notion", "2026-01-01T00:00:00+00:00", notion_id="page-123")
        self.queue.upsert(c)
        self.assertEqual(self.queue.by_notion_id("page-123").id, c.id)
        self.assertIsNone(self.queue.by_notion_id("other"))

    def test_persistence_across_instances(self):
        c = self.queue.add(_task("persistent", "2026-01-01T00:00:00+00:00"))
        other = LocalQueue(self.path)
        self.assertEqual(other.read(c.id).title, "persistent")


if __name__ == "__main__":
    unittest.main()
