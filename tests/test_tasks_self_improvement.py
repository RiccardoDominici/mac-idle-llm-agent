"""Type "self_improvement": building FAILURES.md from queue + journal, the check, one run end to end."""
import datetime as dt
import unittest
from pathlib import Path

from idle_agent.queue.local import LocalQueue
from idle_agent.tasks import self_improvement as am
from idle_agent.tasks.base import handler_for
from idle_agent.journal import Journal
from idle_agent.execution.workcopy import prepare
from idle_agent.execution.run_task import run_task
from idle_agent.model import Task, State, TaskType
from tests.execution_helpers import FAKE_HARNESS, HAS_SANDBOX, Base

NOW = dt.datetime(2026, 12, 9, 2, 0, tzinfo=dt.timezone.utc)


def sample_proposals(*ids, type="research"):
    return ("# Proposals\n\n## Proposal 1\n"
            f"- Type: {type}\n"
            "- Change: ask for more sources and repeat the format at the bottom\n"
            f"- Why: the check rejected {', '.join(f'`{i}`' for i in ids)} because the text was too short\n")


class SelfImprovementBase(Base):
    def setUp(self):
        super().setUp()
        self.queue = LocalQueue(self.tmp / "queue.sqlite")
        self.journal = Journal(self.cfg.data_dir / "journal")

    def put(self, title, type=TaskType.RESEARCH, state=State.FAILED, attempts=2, days_ago=1.0, outcome="too short",
              checks=()):
        when = (NOW - dt.timedelta(days=days_ago)).isoformat(timespec="seconds")
        c = Task(title, type, "", state=state, attempts=attempts, outcome=outcome, created=when, modified=when)
        self.queue.upsert(c)                       # upsert keeps 'modified' as given
        for n, text in enumerate(checks, 1):
            self.journal.save_task_file(c.id, f"check-{n}.txt", text)
        return c

    def input_file(self):
        return am.prepare_input(self.cfg, self.queue, NOW, self.cfg.data_dir / "proactive" / "failures.md")


class TestCollection(SelfImprovementBase):
    def test_who_is_included_and_who_is_not(self):
        failed = self.put("failed")
        second = self.put("succeeded at the second attempt", state=State.DONE, attempts=2, days_ago=2)
        self.put("succeeded at once", state=State.DONE, attempts=1)
        self.put("old", days_ago=15)
        self.put("skipped", type=TaskType.SELF_IMPROVEMENT, attempts=0)
        cannot_run = self.put("cannot run", type=TaskType.TESTS, attempts=0, days_ago=13.9)
        entries = am.collect(self.queue, self.cfg.data_dir / "journal", NOW)
        self.assertEqual([v.id for v in entries], [failed.id, second.id, cannot_run.id])     # newest first

    def test_local_time_without_timezone(self):
        self.put("failed")
        self.assertEqual(len(am.collect(self.queue, self.cfg.data_dir / "journal", NOW.astimezone().replace(tzinfo=None))), 1)

    def test_text_with_check_tails(self):
        long_text = "\n".join(f"line {n}" for n in range(40)) + "\ncheck passed: False\ntoo short: 12 words\n"
        c = self.put("Research   Aurora", outcome="Check failed:\n too short.",
                     checks=["first attempt: the title is missing", long_text, "```third```\nlast"])
        text = am.failures_text(am.collect(self.queue, self.cfg.data_dir / "journal", NOW))
        self.assertEqual(am.ids_in(text), [c.id])
        for expected in (f"## Task `{c.id}`", "- Type: research", "- Title: Research Aurora", "- State: Failed",
                         "- Attempts: 2", "- Outcome: Check failed: too short.", "Types involved: research",
                         "- End of check-2.txt:", "too short: 12 words", "- End of check-3.txt:", "'''third'''"):
            self.assertIn(expected, text)
        self.assertNotIn("check-1.txt", text)      # only the last attempts
        self.assertNotIn("line 5\n", text)             # only the tail
        self.assertEqual(text, am.failures_text(am.collect(self.queue, self.cfg.data_dir / "journal", NOW)))

    def test_too_many_tasks(self):
        for n in range(am.TASKS_MAX + 3):
            self.put(f"c{n}", days_ago=1 + n / 100)
        text = am.failures_text(am.collect(self.queue, self.cfg.data_dir / "journal", NOW))
        self.assertEqual(len(am.ids_in(text)), am.TASKS_MAX)
        self.assertIn(f"{am.TASKS_MAX + 3} (the {am.TASKS_MAX} most recent here)", text)

    def test_no_failures_no_file(self):
        self.put("succeeded", state=State.DONE, attempts=1)
        self.assertIsNone(self.input_file())
        self.assertFalse((self.cfg.data_dir / "proactive" / "failures.md").exists())


class TestCheck(SelfImprovementBase):
    def setUp(self):
        super().setUp()
        self.handler = handler_for(TaskType.SELF_IMPROVEMENT)
        self.a = self.put("Research A", checks=["check passed: False\ntoo short"])
        self.b = self.put("Test B", type=TaskType.TESTS, days_ago=3)
        self.c = Task("Self-improvement", TaskType.SELF_IMPROVEMENT, "", folder=str(self.input_file()))
        self.workcopy = prepare(self.c, self.cfg, False)
        self.prompt = self.handler.prompt(self.c, self.workcopy.work)

    def check(self, text):
        if text is not None:
            (self.workcopy.work / am.OUTPUT_FILE).write_text(text)
        return self.handler.check(self.c, self.workcopy.work, self.workcopy)

    def test_registry_and_state(self):
        self.assertEqual((self.handler.final_state_ok, self.handler.on_code, self.handler.file_output),
                         (State.NEEDS_REVIEW, False, am.OUTPUT_FILE))

    def test_prompt_copies_the_file(self):
        self.assertEqual((self.workcopy.work / am.INPUT_FILE).read_text(), Path(self.c.folder).read_text())
        for expected in (am.INPUT_FILE, am.OUTPUT_FILE, "- Type: research", "Why:", "self_improvement", "Write the result in English."):
            self.assertIn(expected, self.prompt)

    def test_passes(self):
        text = sample_proposals(self.a.id) + sample_proposals(self.b.id, type="tests").replace("Proposal 1", "Proposal 2")
        ok, outcome = self.check(text)
        self.assertTrue(ok, outcome)
        self.assertIn("2 proposals for the types: research, tests", outcome)

    def test_passes_with_tolerated_formats(self):
        english = f"**Type:** Research\nChange: ask for more words in the text\nWhy: {self.a.id} failed twice\n"
        italian = f"**Tipo:** Research\nModifica: chiedere the harnessù parole nel testo\nPerche: fallito {self.a.id} due volte\n"
        for text in (english, italian):                 # the Italian labels are accepted too
            with self.subTest(text=text.splitlines()[0]):
                ok, outcome = self.check(text)
                self.assertTrue(ok, outcome)

    def test_missing_or_empty_file(self):
        self.assertEqual(self.check(None), (False, f"the file {am.OUTPUT_FILE} was not created"))
        self.assertIn("no proposals", self.check("# Proposals\n\nI have no proposals.\n")[1])

    def test_invalid_type(self):
        ok, outcome = self.check(sample_proposals(self.a.id, type="correction"))
        self.assertFalse(ok)
        self.assertIn("'correction' is not a valid task type", outcome)

    def test_invented_id(self):
        ok, outcome = self.check(sample_proposals(self.a.id, "deadbeef"))
        self.assertFalse(ok)
        self.assertIn("deadbeef", outcome)
        ok, outcome = self.check(sample_proposals(self.a.id).replace("because the text", "like 0123abcd because the text"))
        self.assertFalse(ok)
        self.assertIn("0123abcd", outcome)

    def test_id_added_to_the_copy_does_not_count(self):
        """The copy of FAILURES.md in the work dir is writable by the model: only the original counts."""
        with open(self.workcopy.work / am.INPUT_FILE, "a") as f:
            f.write("\n## Task `deadbeef`\n- Type: research\n")
        self.assertFalse(self.check(sample_proposals("deadbeef"))[0])

    def test_without_why_or_id_or_change(self):
        good = sample_proposals(self.a.id)
        self.assertIn("the 'Why:' line is missing", self.check("\n".join(good.splitlines()[:-1]))[1])
        self.assertIn("cites no task id", self.check(good.replace(f"`{self.a.id}`", "some tasks"))[1])
        self.assertIn("the 'Change:' line", self.check(good.replace("- Change: ask", "- Note: ask"))[1])
        self.assertIn("proposal 2", self.check(good + "\n- Type: tests\n- Change: give the tests more time\n")[1])

    def test_problems(self):
        self.assertEqual(self.handler.problems(self.c), "")
        self.assertIn("the failures file is missing", self.handler.problems(Task("x", TaskType.SELF_IMPROVEMENT, "")))
        self.assertIn("does not exist", self.handler.problems(Task("x", TaskType.SELF_IMPROVEMENT, "", folder="/nonexistent/f.md")))
        empty = self.tmp / "empty.md"
        empty.write_text(am.failures_text([]))
        self.assertIn("no failures", self.handler.problems(Task("x", TaskType.SELF_IMPROVEMENT, "", folder=str(empty))))


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestRunTask(SelfImprovementBase):
    def test_needs_review(self):
        a = self.put("Research A")
        self.fake("ok", {am.OUTPUT_FILE: sample_proposals(a.id)})
        c = run_task(Task("Self-improvement", TaskType.SELF_IMPROVEMENT, "", folder=str(self.input_file())),
                           self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual((c.state, c.attempts), (State.NEEDS_REVIEW, 1), c.outcome)
        self.assertEqual(c.result, str(self.cfg.work_dir / c.id / "work" / am.OUTPUT_FILE))
        self.assertTrue((self.cfg.work_dir / c.id / "work" / am.INPUT_FILE).is_file())

    def test_without_failures_pi_does_not_run(self):
        empty = self.tmp / "empty.md"
        empty.write_text(am.failures_text([]))
        c = run_task(Task("Self-improvement", TaskType.SELF_IMPROVEMENT, "", folder=str(empty)),
                           self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual((c.state, c.attempts), (State.FAILED, 0))
        self.assertIn("no failures", c.outcome)
        self.assertFalse((self.cfg.data_dir / "journal" / "tasks" / c.id).exists())      # no harness log, no prompt


if __name__ == "__main__":
    unittest.main()
