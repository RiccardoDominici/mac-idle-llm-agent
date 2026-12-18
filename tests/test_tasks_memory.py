"""Type "memory": deterministic check (pass and fail cases) and one run end to end with the fake harness."""
import json
import unittest
from unittest import mock

from idle_agent.tasks.base import handler_for
from idle_agent.tasks import factcheck
from idle_agent.tasks.memory import OUTPUT_FILE, factcheck_file, snapshot_file
from idle_agent.execution import resume
from idle_agent.execution.workcopy import prepare
from idle_agent.execution.run_task import run_task
from idle_agent.model import Task, State, TaskType
from tests.execution_helpers import FAKE_HARNESS, HAS_SANDBOX, Base

PROPOSAL = """# Memory proposal

## To merge
- `mac-limits.md` + `mac-memory.md`: both say that the Mac has 16 GB

## Possibly outdated
- `old.md`: about a closed project

## Missing links
- `MEMORY.md` does not mention `old.md`

## Fact check
- Checked: 2
- Failed: 0
"""
FACT = "\n## Fact check\n- Checked: 2\n- Failed: 0\n"       # the two links of the sample index, both sound


def not_temporary(test):
    """The tests' folders are under the system's temporary folder, where the fact check does not call
    a missing file a failure (it would be gone anyway): switch that exception off for the test."""
    p = mock.patch.object(factcheck, "TEMPORARY", ())
    p.start()
    test.addCleanup(p.stop)


class MemoryBase(Base):
    def setUp(self):
        super().setUp()
        self.notes_dir = self.tmp / "memory"
        self.notes_dir.mkdir()
        (self.notes_dir / "MEMORY.md").write_text("- [Mac](mac-limits.md) — limits\n- [Mac 2](mac-memory.md) — memory\n")
        for name in ("mac-limits.md", "mac-memory.md", "old.md"):
            (self.notes_dir / name).write_text(f"---\nname: {name[:-3]}\ndescription: sample\n---\nThe Mac has 16 GB.\n")
        self.c = Task("Memory: sample", TaskType.MEMORY, "", folder=str(self.notes_dir))


class TestMemory(MemoryBase):
    def setUp(self):
        super().setUp()
        self.handler = handler_for(TaskType.MEMORY)
        self.workcopy = prepare(self.c, self.cfg, False)
        self.prompt = self.handler.prompt(self.c, self.workcopy.work)      # takes the snapshot, as the executor does

    def check(self, text):
        if text is not None:
            (self.workcopy.work / OUTPUT_FILE).write_text(text)
        return self.handler.check(self.c, self.workcopy.work, self.workcopy)

    def test_registry_and_state(self):
        self.assertEqual((self.handler.final_state_ok, self.handler.on_code, self.handler.file_output),
                         (State.NEEDS_REVIEW, False, OUTPUT_FILE))

    def test_passes(self):
        ok, outcome = self.check(PROPOSAL)
        self.assertTrue(ok, outcome)
        self.assertIn("3 items (1 to merge, 1 possibly outdated, 1 missing links)", outcome)
        self.assertIn("2 claims checked, 0 failed", outcome)

    def test_passes_with_empty_sections_and_one_item(self):
        english = "## To merge\n- none\n\n## Possibly outdated:\n- `old.md`: old\n\n## Missing links\n- none\n" + FACT
        italian = ("## Da unire\n- nessuna\n\n## Forse superate:\n- `old.md`: vecchia\n\n## Collegamenti mancanti\n"
                   "- nessuna\n\n## Verifica\n- Verificate: 2\n- Fallite: 0\n")
        for text in (english, italian):                 # the Italian headings are accepted too
            with self.subTest(text=text.splitlines()[0]):
                ok, outcome = self.check(text)
                self.assertTrue(ok, outcome)
                self.assertIn("1 items", outcome)

    def test_missing_file(self):
        self.assertEqual(self.check(None), (False, f"the file {OUTPUT_FILE} was not created"))

    def test_missing_section(self):
        ok, outcome = self.check(PROPOSAL.replace("## Possibly outdated", "## Old ones"))
        self.assertFalse(ok)
        self.assertIn("'## Possibly outdated'", outcome)

    def test_no_items(self):
        ok, outcome = self.check("## To merge\n- none\n## Possibly outdated\n- none\n## Missing links\nnothing\n" + FACT)
        self.assertFalse(ok)
        self.assertIn("no items", outcome)

    def test_item_outside_the_sections_does_not_count(self):
        text = "# Title\n- `old.md` is old\n## To merge\n## Possibly outdated\n## Missing links\n" + FACT
        self.assertIn("no items", self.check(text)[1])

    def test_invented_note(self):
        ok, outcome = self.check(PROPOSAL.replace("`old.md`: about", "`invented.md`: about"))
        self.assertFalse(ok)
        self.assertIn("invented.md", outcome)

    def test_to_merge_with_a_single_file(self):
        ok, outcome = self.check(PROPOSAL.replace(" + `mac-memory.md`", ""))
        self.assertFalse(ok)
        self.assertIn("a single file", outcome)

    def test_output_file_name_tolerated(self):
        ok, outcome = self.check(PROPOSAL + f"\nWritten in `{OUTPUT_FILE}` after reading `FACTCHECK.md`.\n")
        self.assertTrue(ok, outcome)

    def test_note_in_subfolder(self):
        (self.notes_dir / "projects").mkdir()
        (self.notes_dir / "projects" / "atlas.md").write_text("Atlas\n")
        self.handler.prompt(self.c, self.workcopy.work)                     # new snapshot with the new note
        with_item = lambda item: PROPOSAL.replace("\n## Fact check", item + "\n## Fact check")   # noqa: E731
        self.assertTrue(self.check(with_item("- `projects/atlas.md` is not in the index `MEMORY.md`\n"))[0])
        ok, outcome = self.check(with_item("- `atlas.md` is not in the index\n"))
        self.assertTrue(ok, outcome)
        self.assertIn("2 missing links", outcome)

    def test_folder_modified_during_a_run(self):
        """No sandbox profile here, so nothing proves the model could not write: the strict rule."""
        for action, name in ((lambda: (self.notes_dir / "old.md").write_text("changed"), "old.md"),
                             (lambda: (self.notes_dir / "new.md").write_text("x"), "new.md"),
                             (lambda: (self.notes_dir / "mac-limits.md").unlink(), "mac-limits.md")):
            self.handler.before_run(self.c, self.workcopy.work)
            action()
            self.handler.after_run(self.c, self.workcopy.work)
            ok, outcome = self.check(PROPOSAL.replace("`mac-limits.md` + ", "`MEMORY.md` + "))
            self.assertFalse(ok)
            self.assertIn("were modified", outcome)
            self.assertIn(name, outcome)

    def run_of_the_harness(self, during=lambda: None):
        self.handler.before_run(self.c, self.workcopy.work)
        during()
        self.handler.after_run(self.c, self.workcopy.work)

    def test_a_change_between_the_runs_is_not_the_models(self):
        """The user edits a note while the task waits to be resumed, and another after the last run."""
        self.run_of_the_harness()
        (self.notes_dir / "old.md").write_text("edited by the user between two runs")
        self.run_of_the_harness()
        (self.notes_dir / "mac-memory.md").write_text("edited before a check that was put off")
        ok, outcome = self.check(PROPOSAL)
        self.assertTrue(ok, outcome)
        self.assertIn("changed meanwhile, not by the model (mac-memory.md, old.md)", outcome)
        self.assertIn("older version", outcome)
        self.assertNotIn("untouched", outcome)

    def test_untouched_notes_are_said_to_be_untouched(self):
        self.run_of_the_harness()
        self.run_of_the_harness()
        self.assertIn("notes untouched", self.check(PROPOSAL)[1])

    def test_a_change_during_an_earlier_run_is_not_forgiven_by_the_next_one(self):
        self.run_of_the_harness(lambda: (self.notes_dir / "old.md").write_text("written during run 1"))
        self.run_of_the_harness()
        ok, outcome = self.check(PROPOSAL)
        self.assertFalse(ok)
        self.assertIn("were modified: old.md", outcome)

    def test_a_new_fact_check_does_not_forget_a_change_during_a_run(self):
        """the harness may be started again with the full prompt in the same working copy (no session to resume)."""
        self.run_of_the_harness(lambda: (self.notes_dir / "old.md").write_text("written during run 1"))
        (self.notes_dir / "mac-memory.md").write_text("edited by the user, and in the new fact check")
        self.handler.prompt(self.c, self.workcopy.work)
        self.run_of_the_harness()
        ok, outcome = self.check(PROPOSAL)
        self.assertFalse(ok)
        self.assertIn("were modified: old.md (", outcome)

    def test_a_run_the_agent_did_not_survive_counts_as_a_run(self):
        self.handler.before_run(self.c, self.workcopy.work)       # ...and the agent is killed: no after_run
        (self.notes_dir / "old.md").write_text("who knows when")
        self.run_of_the_harness()
        self.assertIn("were modified: old.md", self.check(PROPOSAL)[1])

    def test_a_run_still_open_at_the_check_counts_as_a_run(self):
        self.handler.before_run(self.c, self.workcopy.work)       # no after_run, and then only the check runs
        (self.notes_dir / "old.md").write_text("who knows when")
        self.assertIn("were modified: old.md", self.check(PROPOSAL)[1])

    def test_a_change_during_a_run_where_the_sandbox_denies_writes_is_not_the_models(self):
        self.workcopy.profile = self.tmp / "p.sb"
        self.workcopy.profile.write_text(f'(version 1)\n(deny file-write*)\n(allow file-write*\n'
                                         f'  (subpath "{self.workcopy.work}")\n  (subpath "/dev"))\n')
        self.run_of_the_harness(lambda: (self.notes_dir / "old.md").write_text("another tool of the user, at night"))
        ok, outcome = self.check(PROPOSAL)
        self.assertTrue(ok, outcome)
        self.assertIn("changed meanwhile, not by the model (old.md)", outcome)

    def test_a_note_removed_meanwhile_may_still_be_named(self):
        self.run_of_the_harness()
        (self.notes_dir / "old.md").unlink()
        ok, outcome = self.check(PROPOSAL)                        # which names `old.md`
        self.assertTrue(ok, outcome)
        ok, outcome = self.check(PROPOSAL.replace("`old.md`: about", "`never-there.md`: about"))
        self.assertIn("do not exist", outcome)

    def test_a_snapshot_of_an_earlier_version_is_still_read(self):
        f = snapshot_file(self.workcopy.work)
        f.write_text(json.dumps(json.loads(f.read_text())["files"]))      # the hashes alone, as it used to be
        self.run_of_the_harness()
        self.assertTrue(self.check(PROPOSAL)[0])
        self.run_of_the_harness(lambda: (self.notes_dir / "old.md").write_text("x"))
        self.assertIn("were modified: old.md", self.check(PROPOSAL)[1])

    def test_a_damaged_snapshot_does_not_pass(self):
        for text in ("not JSON", "[]", '{"files": {}}'):
            snapshot_file(self.workcopy.work).write_text(text)
            self.run_of_the_harness()
            ok, outcome = self.check(PROPOSAL)
            self.assertFalse(ok, text)
            self.assertIn("snapshot", outcome)

    def test_without_snapshot_does_not_pass(self):
        snapshot_file(self.workcopy.work).unlink()
        ok, outcome = self.check(PROPOSAL)
        self.assertFalse(ok)
        self.assertIn("snapshot", outcome)

    def test_snapshot_outside_the_workcopy(self):
        self.assertNotIn(self.workcopy.work, snapshot_file(self.workcopy.work).parents)
        self.assertTrue(snapshot_file(self.workcopy.work).is_file())

    def test_prompt(self):
        for expected in (OUTPUT_FILE, str(self.notes_dir), "- mac-limits.md", "## To merge", "## Possibly outdated",
                         "## Missing links", "## Fact check", "- Checked: 2", "- Failed: 0", "FACTCHECK.md",
                         "do NOT modify", "Write the result in English."):
            self.assertIn(expected, self.prompt)

    def test_problems(self):
        self.assertEqual(self.handler.problems(self.c), "")
        self.assertIn("is missing", self.handler.problems(Task("x", TaskType.MEMORY, "")))
        self.assertIn("does not exist", self.handler.problems(Task("x", TaskType.MEMORY, "", folder="/nonexistent/x")))
        empty = self.tmp / "empty"
        empty.mkdir()
        self.assertIn("no Markdown notes", self.handler.problems(Task("x", TaskType.MEMORY, "", folder=str(empty))))
        (empty / "one.md").write_text("x")                    # one note is enough: it is still fact-checked
        self.assertEqual(self.handler.problems(Task("x", TaskType.MEMORY, "", folder=str(empty))), "")
        (empty / "data.txt").write_text("x")
        self.assertIn("not a Markdown file",
                      self.handler.problems(Task("x", TaskType.MEMORY, "", folder=str(empty / "data.txt"))))


class TestFactCheckRules(MemoryBase):
    """What the fact check adds to the check: failed claims must be reported, numbers must match."""

    def setUp(self):
        super().setUp()
        not_temporary(self)
        (self.tmp / "real").mkdir()
        (self.notes_dir / "old.md").write_text(
            f"---\nname: old\n---\nThe project is in `{self.tmp}/real` and its plan in `{self.tmp}/gone/plan.md`.\n"
            "See [[mac-limits]] and [[never-written]].\n")
        self.handler = handler_for(TaskType.MEMORY)
        self.workcopy = prepare(self.c, self.cfg, False)
        self.prompt = self.handler.prompt(self.c, self.workcopy.work)
        self.gone = f"{self.tmp}/gone/plan.md"

    def proposal(self, outdated, checked=6, failed=2):
        return ("## To merge\n- none\n\n## Possibly outdated\n" + outdated + "\n## Missing links\n- none\n\n"
                f"## Fact check\n- Checked: {checked}\n- Failed: {failed}\n")

    def check(self, text):
        (self.workcopy.work / OUTPUT_FILE).write_text(text)
        return self.handler.check(self.c, self.workcopy.work, self.workcopy)

    def both(self):
        return (f"- `old.md`: path `{self.gone}` — does not exist. The plan was moved.\n"
                "- `old.md`: link [[never-written]] — matches no note. Never created.\n")

    def test_results_are_given_to_the_model_and_kept_out_of_its_reach(self):
        report = (self.workcopy.work / factcheck.REPORT_FILE).read_text()
        for expected in ("- Checked: 6", "- Failed: 2", f"- `old.md`: path `{self.gone}` — does not exist",
                         "- `old.md`: link [[never-written]] — matches no note"):
            self.assertIn(expected, report)
        self.assertIn("- Checked: 6", self.prompt)
        self.assertIn("- Failed: 2", self.prompt)
        self.assertNotIn(self.workcopy.work, factcheck_file(self.workcopy.work).parents)

    def test_passes_when_every_failed_claim_is_reported(self):
        ok, outcome = self.check(self.proposal(self.both()))
        self.assertTrue(ok, outcome)
        self.assertIn("6 claims checked, 2 failed", outcome)

    def test_one_item_may_carry_several_claims_and_backticks_do_not_matter(self):
        item = f"- `old.md` is outdated: {self.gone} is gone and `[[never-written]]` leads nowhere\n"
        self.assertTrue(self.check(self.proposal(item))[0])

    def test_a_missing_md_path_is_not_an_invented_note(self):
        ok, outcome = self.check(self.proposal(self.both()))
        self.assertNotIn("names notes that do not exist", outcome)

    def test_failed_claim_left_out(self):
        ok, outcome = self.check(self.proposal(f"- `old.md`: path `{self.gone}` — does not exist\n"))
        self.assertFalse(ok)
        self.assertIn("1 of the 2 failed claims", outcome)
        self.assertIn("never-written", outcome)

    def test_claim_under_the_wrong_note_or_the_wrong_section_does_not_count(self):
        wrong_note = self.both().replace("`old.md`", "`mac-limits.md`")
        self.assertIn("2 of the 2 failed claims", self.check(self.proposal(wrong_note))[1])
        elsewhere = self.proposal("- none\n").replace("## Missing links\n- none", "## Missing links\n" + self.both())
        self.assertIn("2 of the 2 failed claims", self.check(elsewhere)[1])

    def test_numbers_must_match_the_code(self):
        for checked, failed in ((6, 1), (5, 2), (0, 0)):
            ok, outcome = self.check(self.proposal(self.both(), checked, failed))
            self.assertFalse(ok)
            self.assertIn("'Checked: 6' and 'Failed: 2'", outcome)
        no_numbers = self.proposal(self.both()).replace("- Checked: 6\n- Failed: 2\n", "All good.\n")
        self.assertIn("found checked=None, failed=None", self.check(no_numbers)[1])

    def test_numbers_in_other_wordings(self):
        for wording in ("6 claims checked, 2 failed.", "**Checked**: 6 — **Failed**: 2", "Verificate: 6\nFallite: 2"):
            text = self.proposal(self.both()).replace("- Checked: 6\n- Failed: 2", wording)
            self.assertTrue(self.check(text)[0], wording)

    def test_without_the_saved_fact_check_does_not_pass(self):
        factcheck_file(self.workcopy.work).unlink()
        ok, outcome = self.check(self.proposal(self.both()))
        self.assertFalse(ok)
        self.assertIn("fact check made before the work is missing", outcome)

    def test_the_copy_the_model_can_write_is_not_trusted(self):
        (self.workcopy.work / factcheck.REPORT_FILE).write_text("- Checked: 0\n- Failed: 0\n")
        self.assertFalse(self.check(self.proposal("- none\n", 0, 0))[0])


class TestSingleFile(Base):
    """A single Markdown file as the source (a project's AGENTS.md): nothing to merge."""

    def setUp(self):
        super().setUp()
        not_temporary(self)
        self.project = self.tmp / "project"
        (self.project / "src").mkdir(parents=True)
        (self.project / "src" / "main.py").write_text("x")
        self.file = self.project / "AGENTS.md"
        self.file.write_text("Entry point: `src/main.py`. Tests live in `src/tests/`.\n")
        self.c = Task("Memory: project/AGENTS.md", TaskType.MEMORY, "", folder=str(self.file))
        self.handler = handler_for(TaskType.MEMORY)
        self.assertEqual(self.handler.problems(self.c), "")
        self.workcopy = prepare(self.c, self.cfg, False)
        self.prompt = self.handler.prompt(self.c, self.workcopy.work)

    def check(self, outdated="- `AGENTS.md`: path `src/tests` — does not exist in project/\n", numbers=(2, 1)):
        (self.workcopy.work / OUTPUT_FILE).write_text(
            f"## To merge\n- none\n\n## Possibly outdated\n{outdated}\n## Missing links\n- none\n\n"
            f"## Fact check\n- Checked: {numbers[0]}\n- Failed: {numbers[1]}\n")
        return self.handler.check(self.c, self.workcopy.work, self.workcopy)

    def test_prompt_names_the_file_and_allows_an_empty_merge(self):
        for expected in (str(self.file), "- AGENTS.md", 'there is only one note, so "To merge" is "- none"',
                         "- Checked: 2", "- Failed: 1"):
            self.assertIn(expected, self.prompt)

    def test_passes_with_nothing_to_merge(self):
        ok, outcome = self.check()
        self.assertTrue(ok, outcome)
        self.assertIn("0 to merge, 1 possibly outdated", outcome)

    def test_the_failed_claim_is_still_mandatory(self):
        self.assertIn("1 of the 1 failed claims", self.check("- none\n")[1])

    def test_no_items_at_all_is_fine_when_nothing_failed(self):
        (self.project / "src" / "tests").mkdir()
        self.prompt = self.handler.prompt(self.c, self.workcopy.work)
        ok, outcome = self.check("- none\n", (2, 0))
        self.assertTrue(ok, outcome)

    def test_only_the_file_is_watched_not_the_project(self):
        (self.project / "src" / "main.py").write_text("the project goes on changing")
        self.assertTrue(self.check()[0])
        self.handler.before_run(self.c, self.workcopy.work)
        self.file.write_text("rewritten")
        self.handler.after_run(self.c, self.workcopy.work)
        self.assertIn("were modified: AGENTS.md", self.check()[1])


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestMemoryRun(MemoryBase):
    def test_needs_review(self):
        self.fake("ok", {OUTPUT_FILE: PROPOSAL})
        c = run_task(self.c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual((c.state, c.attempts), (State.NEEDS_REVIEW, 1), c.outcome)
        self.assertEqual(c.result, str(self.cfg.work_dir / c.id / "work" / OUTPUT_FILE))

    def test_the_model_touches_the_notes(self):
        """The test folder is under a temp dir, which the sandbox lets the harness write: the snapshot catches it."""
        self.fake("ok", {OUTPUT_FILE: PROPOSAL, str(self.notes_dir / "old.md"): "rewritten by the model"})
        c = run_task(self.c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual(c.state, State.QUEUED)
        self.assertIn("were modified: old.md", c.outcome)

    def test_the_profile_opens_the_notes_for_reading(self):
        """Real notes sit in a folder the sandbox hides (here: next to the made-up Notion token)."""
        hidden = self.cfg.notion.token_file.parent
        notes = hidden / "memory"
        hidden.mkdir(parents=True)
        self.notes_dir.rename(notes)
        self.c.folder = str(notes)
        self.fake("ok", {OUTPUT_FILE: PROPOSAL})
        c = run_task(self.c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual(c.state, State.NEEDS_REVIEW, c.outcome)
        profile = (self.cfg.work_dir / c.id / "work.sb").read_text()
        self.assertIn(f'(allow file-read*\n  (subpath "{notes}"))', profile)
        self.assertLess(profile.index(f'(subpath "{hidden}")'), profile.index("(allow file-read*"))   # last match wins

    def test_a_source_that_contains_a_secret_is_never_opened(self):
        self.cfg.notion.token_file.parent.mkdir(parents=True)
        (self.tmp / "MEMORY.md").write_text("notes in a folder that also holds the token folder\n")
        self.c.folder = str(self.tmp)
        self.fake("ok", {OUTPUT_FILE: PROPOSAL})
        c = run_task(self.c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual((c.state, c.attempts), (State.FAILED, 0), c.outcome)
        self.assertIn("Cannot run", c.outcome)
        self.assertIn("which the model must not read", c.outcome)
        self.assertEqual(self.events("tool_call"), [])              # the harness never ran

    def test_the_user_edits_a_note_while_the_task_waits_to_resume(self):
        """The night that led to this: prepared, interrupted, a note edited by its owner, resumed."""
        pidfile = self.tmp / "pid"
        self.fake("slow", HARNESS_FAKE_PID=str(pidfile))
        c = run_task(self.c, self.cfg, harness_cmd=FAKE_HARNESS, should_stop=pidfile.exists, stop_interval=0.2)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 0), c.outcome)
        self.assertIsNotNone(resume.read(self.cfg.data_dir, c.id))
        (self.notes_dir / "old.md").write_text("edited by the user the day after")
        self.fake("ok", {OUTPUT_FILE: PROPOSAL})
        c = run_task(c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual((c.state, c.attempts), (State.NEEDS_REVIEW, 1), c.outcome)
        self.assertIn("changed meanwhile, not by the model (old.md)", c.outcome)
        self.assertEqual(len(self.events("resume")), 1)


if __name__ == "__main__":
    unittest.main()
