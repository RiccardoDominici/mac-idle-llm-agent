"""The agent's own memory: accepted proposals become lessons, lessons go into the prompts of their
type (within a size cap), the journal says whether they helped, the user lists and removes them."""
import contextlib
import datetime as dt
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from idle_agent import cli, lessons, report
from idle_agent.execution.run_task import run_task
from idle_agent.journal import Journal
from idle_agent.model import Task, State, TaskType
from idle_agent.queue.local import LocalQueue
from idle_agent.tasks import self_improvement
from tests.execution_helpers import FAKE_HARNESS, GOOD_CLEANUP, HAS_SANDBOX, Base

PROPOSALS = """# Proposals

## Proposal 1
- Type: research
- Change: Before writing, list the sources you will cite and check that each URL answers.
- Why: `ab12cd34` failed because two sources did not exist

## Proposal 2
- **Type**: `cleanup`
- **Change**: Write every path exactly as it appears in the inventory,
  never from memory.
- **Why**: `ef567890` named paths that do not exist

## Proposal 3
- Type: summary
- Change: List the key terms first.
- Why: `12071ae3` missed the key terms
"""


class LessonsBase(Base):
    def setUp(self):
        super().setUp()
        self.queue = LocalQueue(self.tmp / "queue.sqlite")

    def accepted_task(self, text=PROPOSALS, id_="aa11bb22"):
        f = self.tmp / "work" / id_ / "PROPOSALS.md"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(text)
        return Task("Self-improvement, night 2026-12-10", TaskType.SELF_IMPROVEMENT, "", id=id_,
                    state=State.NEEDS_REVIEW, result=str(f))

    def lesson(self, id_, type_="cleanup", text="Name real paths only.", created="2026-12-01T10:00:00+00:00"):
        d = lessons.folder(self.cfg)
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{id_}.md").write_text(lessons.render(lessons.Lesson(id_, type_, created, id_.split("-")[0], text)))


class TestParser(unittest.TestCase):
    def test_wrapped_lines_are_joined_and_labels_tolerated(self):
        found = self_improvement.proposals(PROPOSALS)
        self.assertEqual([p["type"] for p in found], ["research", "cleanup", "summary"])
        self.assertEqual(found[1]["change"], "Write every path exactly as it appears in the inventory, never from memory.")
        self.assertEqual(found[1]["why"], "`ef567890` named paths that do not exist")

    def test_a_field_ends_at_a_blank_line_a_heading_or_another_label(self):
        text = ("- Type: docs\n- Change: explain the arguments\n- Note: not part of the change\n"
                "- Why: `ab12cd34` failed\n\nA closing remark that belongs to nothing.\n## Proposal 2\n- Tipo: tests\n"
                "- Modifica: una sola funzione per volta\n- Perché: `ef567890`\n")
        found = self_improvement.proposals(text)
        self.assertEqual(found[0], {"type": "docs", "change": "explain the arguments", "why": "`ab12cd34` failed"})
        self.assertEqual(found[1], {"type": "tests", "change": "una sola funzione per volta", "why": "`ef567890`"})

    def test_prompt_asks_for_the_format_a_lesson_needs(self):
        from idle_agent.tasks.base import handler_for
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "f.md").write_text("## Task `ab12cd34`\n")
            prompt = handler_for(TaskType.SELF_IMPROVEMENT).prompt(
                Task("x", TaskType.SELF_IMPROVEMENT, "", folder=str(Path(d) / "f.md")), Path(d))
        for expected in ('"## Proposal N" heading', "- Type: research", '"Change:" stays on a single line',
                         "direct instruction to the model", "added as it is to the prompts of that type"):
            self.assertIn(expected, prompt)


class TestStore(LessonsBase):
    def test_one_note_per_proposal_of_an_existing_type(self):
        stored, skipped = lessons.store_from_task(self.cfg, self.accepted_task(), now="2026-12-11T09:00:00+00:00")
        self.assertEqual([(l.id, l.type) for l in stored], [("aa11bb22-1", "research"), ("aa11bb22-2", "cleanup")])
        self.assertEqual(len(skipped), 1)
        self.assertIn("'summary' does not exist in this version", skipped[0])     # a removed type is not remembered
        d = self.cfg.data_dir / "lessons"
        self.assertEqual(sorted(p.name for p in d.iterdir()), ["aa11bb22-1.md", "aa11bb22-2.md"])
        self.assertEqual((d / "aa11bb22-2.md").read_text(),
                         "---\nid: aa11bb22-2\ntype: cleanup\ncreated: 2026-12-11T09:00:00+00:00\nsource_task: aa11bb22\n---\n"
                         "Write every path exactly as it appears in the inventory, never from memory.\n\n"
                         "Why: `ef567890` named paths that do not exist\n")
        (back,) = [l for l in lessons.load(self.cfg) if l.id == "aa11bb22-2"]
        self.assertEqual((back.type, back.source_task, back.why), ("cleanup", "aa11bb22", "`ef567890` named paths that do not exist"))

    def test_storing_twice_changes_nothing(self):
        task = self.accepted_task()
        lessons.store_from_task(self.cfg, task)
        (self.cfg.data_dir / "lessons" / "aa11bb22-1.md").write_text("edited by the user")
        stored, skipped = lessons.store_from_task(self.cfg, task)
        self.assertEqual(stored, [])
        self.assertEqual(len(skipped), 3)
        self.assertEqual((self.cfg.data_dir / "lessons" / "aa11bb22-1.md").read_text(), "edited by the user")

    def test_nothing_from_other_tasks_or_missing_files(self):
        task = self.accepted_task()
        Path(task.result).unlink()
        self.assertEqual(lessons.store_from_task(self.cfg, task), ([], []))
        other = self.accepted_task()
        other.type = TaskType.MEMORY
        self.assertEqual(lessons.store_from_task(self.cfg, other), ([], []))
        self.assertEqual(lessons.store_from_task(self.cfg, self.accepted_task("no proposals here")), ([], []))
        self.assertFalse((self.cfg.data_dir / "lessons").exists())

    def test_load_survives_files_that_are_not_lessons(self):
        self.lesson("aa11bb22-1")
        d = lessons.folder(self.cfg)
        (d / "notes.md").write_text("a note without front matter")
        (d / "empty.md").write_text("---\nid: x\ntype: cleanup\n---\n")
        (d / "binary.md").write_bytes(b"\xff\xfe\x00")
        (d / "by-hand.md").write_text("---\ntype: all\n---\nAnswer in short sentences.\n")
        (d / "old.md").write_text("---\nid: old-1\ntype: summary\ncreated: 2026-12-10T00:00:00+00:00\n---\nKey terms first.\n")
        got = {l.id: (l.type, l.active) for l in lessons.load(self.cfg)}
        self.assertEqual(got, {"aa11bb22-1": ("cleanup", True), "by-hand": ("all", True), "old-1": ("summary", False)})

    def test_remove(self):
        self.lesson("aa11bb22-1")
        self.assertFalse(lessons.remove(self.cfg, "nope"))
        self.assertTrue(lessons.remove(self.cfg, "aa11bb22-1"))
        self.assertEqual(lessons.load(self.cfg), [])


class TestPromptBlock(LessonsBase):
    def test_only_lessons_of_the_type_and_for_every_type(self):
        self.lesson("a-1", "cleanup", "Name real paths only.")
        self.lesson("b-1", "research", "Check every URL.")
        self.lesson("c-1", "all", "Short sentences.")
        self.lesson("d-1", "summary", "Key terms first.")                 # removed type: never used
        text, included, left_out = lessons.prompt_block(self.cfg, "cleanup")
        self.assertEqual(([l.id for l in included], left_out), (["a-1", "c-1"], []))
        self.assertTrue(text.startswith(f"\n{lessons.BLOCK_START}\n"))
        self.assertTrue(text.endswith(f"{lessons.BLOCK_END}\n"))
        self.assertIn("- Name real paths only.\n- Short sentences.\n", text)
        self.assertNotIn("URL", text)
        self.assertNotIn("Key terms", text)
        self.assertEqual(lessons.prompt_block(self.cfg, "tests")[1][0].id, "c-1")
        self.assertEqual(lessons.prompt_block(self.cfg, "summary")[0].count("- "), 1)   # only the one for every type

    def test_no_lessons_no_block(self):
        self.assertEqual(lessons.prompt_block(self.cfg, "cleanup"), ("", [], []))
        self.lesson("b-1", "research")
        self.assertEqual(lessons.prompt_block(self.cfg, "cleanup"), ("", [], []))

    def test_cap_keeps_the_newest_that_fit(self):
        for n in range(1, 6):
            self.lesson(f"t-{n}", "cleanup", f"Lesson number {n}: " + "x" * 80, created=f"2026-12-0{n}T10:00:00+00:00")
        self.cfg.lessons_max_chars = 250                                   # each line is 100 characters
        text, included, left_out = lessons.prompt_block(self.cfg, "cleanup")
        self.assertEqual([l.id for l in included], ["t-4", "t-5"])
        self.assertEqual([l.id for l in left_out], ["t-1", "t-2", "t-3"])
        self.assertLessEqual(sum(len(line) + 1 for line in text.splitlines() if line.startswith("- ")), 250)
        self.lesson("t-6", "cleanup", "Short and newest.", created="2026-12-09T10:00:00+00:00")
        self.lesson("t-0", "cleanup", "Short and oldest.", created="2026-11-01T10:00:00+00:00")
        _, included, left_out = lessons.prompt_block(self.cfg, "cleanup")
        self.assertEqual([l.id for l in included], ["t-0", "t-4", "t-5", "t-6"])   # an old short one still fits
        self.cfg.lessons_max_chars = 0
        self.assertEqual(lessons.prompt_block(self.cfg, "cleanup")[0], "")

    def test_default_cap(self):
        self.assertEqual(self.cfg.lessons_max_chars, 2000)


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestInjection(LessonsBase):
    def run_cleanup(self):
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        c = run_task(self.make_cleanup_task(), self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual(c.state, State.DONE, c.outcome)
        return c, (self.cfg.data_dir / "journal" / "tasks" / c.id / "prompt-1.txt").read_text()

    def test_the_prompt_of_a_task_carries_the_lessons_of_its_type(self):
        self.lesson("a-1", "cleanup", "Name real paths only.")
        self.lesson("b-1", "research", "Check every URL.")
        c, prompt = self.run_cleanup()
        self.assertIn(f"{lessons.BLOCK_START}\n{lessons.BLOCK_INTRO}\n- Name real paths only.\n{lessons.BLOCK_END}", prompt)
        self.assertNotIn("Check every URL", prompt)
        self.assertLess(prompt.index("Mandatory rules"), prompt.index(lessons.BLOCK_START))
        (event,) = self.events("lessons")
        self.assertEqual((event["task"], event["type"], event["included"], event["left_out"]), (c.id, "cleanup", ["a-1"], []))
        self.assertEqual(self.events("check")[0]["type"], "cleanup")

    def test_what_the_cap_leaves_out_is_in_the_journal(self):
        self.cfg.lessons_max_chars = 30
        self.lesson("a-1", "cleanup", "A long lesson that will not fit in thirty characters.", created="2026-12-01T10:00:00+00:00")
        self.lesson("a-2", "cleanup", "Real paths only.", created="2026-12-02T10:00:00+00:00")
        _, prompt = self.run_cleanup()
        self.assertIn("- Real paths only.", prompt)
        self.assertNotIn("A long lesson", prompt)
        self.assertEqual(self.events("lessons")[0]["left_out"], ["a-1"])

    def test_no_lessons_no_block_no_event(self):
        _, prompt = self.run_cleanup()
        self.assertNotIn(lessons.BLOCK_START, prompt)
        self.assertEqual(self.events("lessons"), [])

    def test_an_unreadable_lessons_folder_does_not_stop_the_task(self):
        with mock.patch.object(lessons, "prompt_block", side_effect=OSError("disk")):
            _, prompt = self.run_cleanup()
        self.assertNotIn(lessons.BLOCK_START, prompt)
        self.assertEqual(len(self.events("lessons_error")), 1)


class TestStats(LessonsBase):
    def journal(self, rows):
        """rows: (day, task id, type, passed at the first attempt)."""
        d = self.cfg.data_dir / "journal"
        d.mkdir(parents=True, exist_ok=True)
        for day, task, kind, ok in rows:
            with open(d / f"{day}.jsonl", "a") as f:
                f.write(json.dumps({"time": f"{day}T02:00:00+01:00", "event": "task_taken", "task": task, "type": kind}) + "\n")
                f.write(json.dumps({"time": f"{day}T02:10:00+01:00", "event": "check", "task": task, "attempt": 1, "ok": ok}) + "\n")
                if not ok:      # the retry passes: it must not count
                    f.write(json.dumps({"time": f"{day}T02:30:00+01:00", "event": "check", "task": task, "attempt": 2,
                                        "ok": True, "type": kind}) + "\n")
            (d / "agent.log").write_text("not json")
        return d

    def test_first_attempt_pass_rate_before_and_after(self):
        d = self.journal([("2026-12-01", "r1", "research", False), ("2026-12-02", "r2", "research", False),
                          ("2026-12-03", "r3", "research", True), ("2026-12-03", "c1", "cleanup", True),
                          ("2026-12-06", "r4", "research", True), ("2026-12-07", "r5", "research", True),
                          ("2026-12-08", "r6", "research", False), ("2026-12-08", "r7", "research", True)])
        self.lesson("a-1", "research", "Check every URL.", created="2026-12-05T09:00:00+00:00")
        attempts = lessons.first_attempts(d)
        self.assertEqual(len(attempts), 8)                              # one per task: retries are not first attempts
        (l,) = lessons.load(self.cfg)
        s = lessons.stats(l, attempts)
        self.assertEqual(s, {"before_passed": 1, "before_total": 3, "after_passed": 3, "after_total": 4, "enough": True})
        self.assertEqual(lessons.stats_text(s), "first-attempt passes before 1/3 (33%), after 3/4 (75%) — better")

    def test_too_few_tasks(self):
        d = self.journal([("2026-12-01", "r1", "research", False), ("2026-12-06", "r4", "research", True)])
        self.lesson("a-1", "research", created="2026-12-05T09:00:00+00:00")
        s = lessons.stats(lessons.load(self.cfg)[0], lessons.first_attempts(d))
        self.assertFalse(s["enough"])
        self.assertEqual(lessons.stats_text(s), "first-attempt passes before 0/1 (0%), after 1/1 (100%) — too few tasks "
                                                "to tell (at least 3 before and after are needed)")
        empty = lessons.stats(lessons.load(self.cfg)[0], [])
        self.assertIn("before 0/0, after 0/0 — too few tasks", lessons.stats_text(empty))

    def test_a_lesson_for_every_type_counts_every_task_and_the_type_can_come_from_the_check(self):
        d = self.journal([("2026-12-01", "r1", "research", True), ("2026-12-06", "c1", "cleanup", False)])
        with open(d / "2026-12-07.jsonl", "a") as f:                   # newer journals: the type is in the check event
            f.write(json.dumps({"time": "2026-12-07T02:00:00+01:00", "event": "check", "task": "x9", "type": "docs",
                                "attempt": 1, "ok": True}) + "\n")
            f.write("not a json line with \"check\"\n")
        self.lesson("h-1", "all", created="2026-12-05T09:00:00+00:00")
        s = lessons.stats(lessons.load(self.cfg)[0], lessons.first_attempts(d))
        self.assertEqual((s["before_total"], s["after_passed"], s["after_total"]), (1, 1, 2))

    def test_summary_marks_lessons_of_removed_types(self):
        self.journal([("2026-12-01", "r1", "research", True)])
        self.lesson("a-1", "research")
        self.lesson("old-1", "summary")
        rows = {r["id"]: r for r in lessons.summary(self.cfg)}
        self.assertTrue(rows["a-1"]["active"])
        self.assertIn("too few tasks", rows["a-1"]["stats_text"])
        self.assertEqual((rows["old-1"]["active"], rows["old-1"]["stats"]), (False, None))
        self.assertIn("no longer exists", rows["old-1"]["stats_text"])


class TestCli(LessonsBase):
    def setUp(self):
        super().setUp()
        config = self.tmp / "config.json"
        config.write_text(json.dumps({"data_dir": str(self.cfg.data_dir), "work_dir": str(self.cfg.work_dir)}))
        env = mock.patch.dict(os.environ, {"IDLE_AGENT_DB": str(self.tmp / "queue.sqlite"),
                                           "IDLE_AGENT_CONFIG": str(config)})
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("IDLE_AGENT_JOURNAL", None)

    def cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def test_accepting_a_self_improvement_task_stores_its_proposals(self):
        task = self.queue.add(self.accepted_task())
        code, out, _ = self.cli("review", task.id, "--accept")
        self.assertEqual(code, 0)
        self.assertEqual(self.queue.read(task.id).state, State.DONE)
        self.assertIn("Lesson aa11bb22-1 saved for the type 'research'", out)
        self.assertIn("Lesson aa11bb22-2 saved for the type 'cleanup'", out)
        self.assertIn("Not saved as a lesson — proposal 3: the task type 'summary' does not exist", out)
        self.assertEqual([l.id for l in lessons.load(self.cfg)], ["aa11bb22-1", "aa11bb22-2"])

    def test_rejecting_stores_nothing(self):
        task = self.queue.add(self.accepted_task())
        code, out, _ = self.cli("review", task.id, "--reject")
        self.assertEqual((code, self.queue.read(task.id).state), (0, State.CANCELLED))
        self.assertNotIn("Lesson", out)
        self.assertEqual(lessons.load(self.cfg), [])

    def test_accepting_other_types_stores_nothing(self):
        task = self.accepted_task()
        task.type = TaskType.MEMORY
        self.queue.add(task)
        self.assertEqual(self.cli("review", task.id, "--accept")[0], 0)
        self.assertEqual(lessons.load(self.cfg), [])

    def test_a_proposal_only_about_a_removed_type_leaves_no_lesson(self):
        """What the first accepted task of the real queue looked like: one proposal, type "summary"."""
        task = self.queue.add(self.accepted_task("## Proposal 1\n- Type: summary\n- Change: key terms first\n- Why: `12071ae3`\n"))
        code, out, _ = self.cli("review", task.id, "--accept")
        self.assertEqual(code, 0)
        self.assertIn("Not saved as a lesson", out)
        self.assertEqual(lessons.load(self.cfg), [])
        self.assertIn("No lessons yet", self.cli("lessons")[1])

    def test_list_and_remove(self):
        code, out, _ = self.cli("lessons", "list")
        self.assertEqual(code, 0)
        self.assertIn("No lessons yet", out)
        self.lesson("aa11bb22-1", "research", "Check every URL.")
        self.lesson("old-1", "summary", "Key terms first.")
        code, out, _ = self.cli("lessons")                                 # list is the default
        self.assertEqual(code, 0)
        self.assertIn("aa11bb22-1  [research]  created 2026-12-01, from task aa11bb22", out)
        self.assertIn("    Check every URL.", out)
        self.assertIn("first-attempt passes before 0/0, after 0/0 — too few tasks to tell", out)
        self.assertIn("old-1  [summary, inactive]", out)
        self.assertIn("not used: this task type no longer exists", out)
        code, _, err = self.cli("lessons", "remove")
        self.assertEqual(code, 1)
        self.assertIn("Which lesson?", err)
        code, _, err = self.cli("lessons", "remove", "nope")
        self.assertEqual(code, 1)
        self.assertIn("Lesson not found: nope", err)
        code, out, _ = self.cli("lessons", "remove", "old-1")
        self.assertEqual(code, 0)
        self.assertEqual([l.id for l in lessons.load(self.cfg)], ["aa11bb22-1"])

    def test_list_says_which_lessons_the_cap_leaves_out(self):
        (self.tmp / "config.json").write_text(json.dumps({"data_dir": str(self.cfg.data_dir), "lessons_max_chars": 30}))
        self.lesson("a-1", "cleanup", "A long lesson that will not fit in thirty characters.", created="2026-12-01T10:00:00+00:00")
        self.lesson("a-2", "cleanup", "Real paths only.", created="2026-12-02T10:00:00+00:00")
        out = self.cli("lessons")[1]
        self.assertIn("1 lesson(s) of type cleanup do not fit in lessons_max_chars (30)", out)
        self.assertIn("a-1", out.splitlines()[-1])


class TestReport(LessonsBase):
    def test_morning_report_shows_lessons_and_what_was_left_out(self):
        journal = Journal(self.cfg.data_dir / "journal")
        self.lesson("a-1", "cleanup", "Real paths only.")
        c = self.queue.add(Task("Cleanup", TaskType.CLEANUP, "x"))
        c.state = State.DONE
        self.queue.update(c)
        journal.write("lessons", task=c.id, type="cleanup", included=["a-1"], left_out=["a-0"])
        journal.write("task_finished", task=c.id, state="Done", outcome="ok")
        r = report.Reporter(self.cfg, self.queue, journal, client=None)
        now = (dt.datetime.now() + dt.timedelta(days=1)).replace(hour=self.cfg.night_end, minute=30)
        text = Path(r.maybe_publish(now)).read_text()
        self.assertIn("## Lessons", text)
        self.assertIn("- a-1 (cleanup): first-attempt passes before 0/0, after 0/0 — too few tasks to tell", text)
        self.assertIn("- left out of the prompts by the size cap (lessons_max_chars): a-0", text)

    def test_no_lessons_no_section(self):
        facts = report.collect(self.queue, Journal(self.cfg.data_dir / "journal"),
                               dt.datetime.now() - dt.timedelta(hours=1), dt.datetime.now())
        self.assertEqual((facts["lessons"], facts["lessons_left_out"]), ([], []))
        self.assertNotIn("Lessons", report.render(facts))


if __name__ == "__main__":
    unittest.main()
