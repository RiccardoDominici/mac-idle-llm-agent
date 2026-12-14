import contextlib
import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idle_agent import cli, wiring
from idle_agent.queue.local import LocalQueue
from idle_agent.model import Task, State, TaskType


class CliTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.db = str(Path(self._tmp.name) / "queue.sqlite")
        env = mock.patch.dict(os.environ, {"IDLE_AGENT_DB": self.db})
        env.start()
        self.addCleanup(env.stop)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def add(self, title="Sample task", *extra):
        code, out, _ = self.cli("add", title, "--type", "cleanup",
                                     "--instructions", "summarise", *extra)
        self.assertEqual(code, 0)
        return out.strip()

    def queue(self):
        return LocalQueue(self.db)

    def test_add_prints_id_and_saves_fields(self):
        id_ = self.add("Clean up journal", "--type", "cleanup", "--priority", "high",
                            "--folder", "/tmp/x", "--by", "someone")
        self.assertEqual(len(id_), 8)
        c = self.queue().read(id_)
        self.assertEqual(c.title, "Clean up journal")
        self.assertEqual(c.type, TaskType.CLEANUP)
        self.assertEqual(c.priority, 1)
        self.assertEqual(c.folder, "/tmp/x")
        self.assertEqual(c.requested_by, "someone")
        self.assertEqual(c.state, State.QUEUED)

    def test_add_default_priority_is_normal(self):
        id_ = self.add()
        self.assertEqual(self.queue().read(id_).priority, 2)
        self.assertEqual(self.queue().read(id_).requested_by, "user")

    def test_add_invalid_type_exits_with_error(self):
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                cli.main(["add", "x", "--type", "correction", "--instructions", "y"])

    def test_add_invalid_priority_exits_with_error(self):
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                cli.main(["add", "x", "--type", "docs", "--instructions", "y", "--priority", "urgent"])

    def test_list_default_shows_queued_and_running(self):
        a = self.add("Active")
        b = self.add("Running")
        c_done = self.add("Done")
        queue = self.queue()
        running = queue.read(b)
        running.state = State.RUNNING
        queue.update(running)
        f = queue.read(c_done)
        f.state = State.DONE
        queue.update(f)

        code, out, _ = self.cli("list")
        self.assertEqual(code, 0)
        self.assertIn(a, out)
        self.assertIn("Running", out)
        self.assertNotIn(c_done, out)
        self.assertNotIn("Done", out)

    def test_list_table_aligned_with_header(self):
        self.add("First", "--priority", "high")
        self.add("Second long title", "--priority", "low")
        _, out, _ = self.cli("list")
        lines = out.splitlines()
        self.assertEqual(len(lines), 3)
        header = lines[0]
        self.assertTrue(header.startswith("ID"))
        for field in ["STATE", "TYPE", "PRIORITY", "TITLE"]:
            self.assertIn(field, header)
        # newest first: within the same second the most recent insertion wins
        second_line, first_line = lines[1], lines[2]
        self.assertIn("Second long title", second_line)
        self.assertIn("low", second_line)
        self.assertIn("First", first_line)
        self.assertIn("high", first_line)
        # TITLE column aligned on every line
        position = header.index("TITLE")
        self.assertEqual(first_line[position:position + 5], "First")
        self.assertEqual(second_line[position:position + 5], "Secon")

    def test_list_multiple_state_filter(self):
        self.add("Waiting")
        f = self.add("Needs review")
        queue = self.queue()
        c = queue.read(f)
        c.state = State.NEEDS_REVIEW
        queue.update(c)

        _, out, _ = self.cli("list", "--state", "Needs review", "Queued")
        self.assertIn("Waiting", out)
        self.assertIn("Needs review", out)

        _, out, _ = self.cli("list", "--state", "Failed")
        self.assertEqual(out.strip(), "No tasks.")

    def test_list_invalid_state(self):
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                cli.main(["list", "--state", "Dunno"])

    def test_list_all(self):
        id_ = self.add("Cancellable")
        self.cli("cancel", id_)
        _, out, _ = self.cli("list")
        self.assertEqual(out.strip(), "No tasks.")
        _, out, _ = self.cli("list", "--all")
        self.assertIn(id_, out)
        self.assertIn("Cancelled", out)

    def test_list_empty(self):
        _, out, _ = self.cli("list")
        self.assertEqual(out.strip(), "No tasks.")

    def test_show_every_field(self):
        id_ = self.add("Show me", "--instructions", "long text", "--folder", "/p")
        code, out, _ = self.cli("show", id_)
        self.assertEqual(code, 0)
        for line in ["id: " + id_, "title: Show me", "type: cleanup", "state: Queued",
                     "instructions: long text", "folder: /p", "priority: 2", "proactive: False",
                     "notion_id: "]:
            self.assertIn(line, out.splitlines())
        for field in Task.__dataclass_fields__:
            self.assertTrue(any(l.startswith(field + ":") for l in out.splitlines()), field)

    def test_show_unknown_task(self):
        code, out, err = self.cli("show", "nope")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("not found", err)

    def test_cancel_queued_task(self):
        id_ = self.add()
        code, out, _ = self.cli("cancel", id_)
        self.assertEqual(code, 0)
        self.assertIn(id_, out)
        self.assertEqual(self.queue().read(id_).state, State.CANCELLED)

    def test_cancel_deletes_the_kv_checkpoint_of_an_interrupted_task(self):
        data = Path(self._tmp.name) / "data"
        (data / "kv").mkdir(parents=True)
        config = Path(self._tmp.name) / "config.json"
        config.write_text('{"data_dir": "%s"}' % data)
        id_ = self.add()
        (data / "kv" / f"{id_}.bin").write_bytes(b"k")
        (data / "kv" / "other.bin").write_bytes(b"k")
        with mock.patch.dict(os.environ, {"IDLE_AGENT_CONFIG": str(config)}):
            self.assertEqual(self.cli("cancel", id_)[0], 0)
        self.assertEqual([f.name for f in (data / "kv").iterdir()], ["other.bin"])

    def test_cancel_refuses_states_other_than_queued(self):
        id_ = self.add()
        queue = self.queue()
        c = queue.read(id_)
        c.state = State.RUNNING
        queue.update(c)
        code, out, err = self.cli("cancel", id_)
        self.assertEqual(code, 1)
        self.assertIn("Running", err)
        self.assertEqual(self.queue().read(id_).state, State.RUNNING)

    def test_cancel_unknown_task(self):
        code, _, err = self.cli("cancel", "nope")
        self.assertEqual(code, 1)
        self.assertIn("not found", err)

    def test_cancelled_task_is_not_offered_again(self):
        id_ = self.add()
        self.cli("cancel", id_)
        self.assertIsNone(self.queue().next_task())

    def test_review_accepts_or_rejects_a_needs_review_task(self):
        for flag, state, word in (("--accept", State.DONE, "Accepted"), ("--reject", State.CANCELLED, "Rejected")):
            with self.subTest(flag=flag):
                id_ = self.add()
                queue = self.queue()
                c = queue.read(id_)
                c.state, c.outcome, c.result = State.NEEDS_REVIEW, "2 new tests.", "branch idle-agent/x in /repo"
                queue.update(c)
                code, out, _ = self.cli("review", id_, flag, "--note", "looked at  the diff")
                self.assertEqual(code, 0)
                after = self.queue().read(id_)
                self.assertEqual(after.state, state)
                self.assertEqual(after.outcome, f"2 new tests. [{word} in review: looked at the diff]")
                self.assertEqual(after.result, "branch idle-agent/x in /repo")      # the branch is kept, nothing is merged
                self.assertIn(f"now '{state.value}'", out)
                self.assertIn("Result kept: branch idle-agent/x in /repo", out)
                code, _, err = self.cli("review", id_, flag)                        # already closed
                self.assertEqual(code, 1)
                self.assertIn("only 'Needs review' tasks", err)

    def test_review_refuses_other_states_unknown_ids_and_missing_verdict(self):
        id_ = self.add()
        code, _, err = self.cli("review", id_, "--accept")
        self.assertEqual(code, 1)
        self.assertIn("its state is 'Queued'", err)
        self.assertEqual(self.queue().read(id_).state, State.QUEUED)
        code, _, err = self.cli("review", "nope", "--reject")
        self.assertEqual((code, "not found" in err), (1, True))
        for argv in (["review", id_], ["review", id_, "--accept", "--reject"]):
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                cli.main(argv)

    def test_no_command_shows_help(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = cli.main([])
        self.assertEqual(code, 1)
        self.assertIn("usage", out.getvalue().lower())

    def test_help_in_english(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            cli.main(["add", "--help"])
        text = out.getvalue()
        self.assertIn("priority", text)
        self.assertIn("--type", text)

    def test_open_queue_uses_env_and_otherwise_data_dir(self):
        from idle_agent.config import Config
        cfg = Config()
        cfg.data_dir = Path(self._tmp.name) / "data_dir"
        cfg.notion.token_file = Path(self._tmp.name) / "no-token"   # never the real token in tests
        with mock.patch.dict(os.environ, {"IDLE_AGENT_DB": self.db}):
            self.assertEqual(Path(wiring.open_queue(cfg).path), Path(self.db))
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("IDLE_AGENT_DB", None)
            queue = wiring.open_queue(cfg)
            # Notion queue in local-only mode (no token), backed by the mirror in the data dir
            self.assertIsNone(queue._client)
            self.assertEqual(Path(queue._mirror.path), cfg.data_dir / "queue.sqlite")
            self.assertTrue((cfg.data_dir / "queue.sqlite").exists())


if __name__ == "__main__":
    unittest.main()
