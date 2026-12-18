"""Deterministic checks of the task types: pass and fail cases, no harness involved."""
import unittest

from idle_agent.tasks.base import handler_for
from idle_agent.tasks.tests_task import test_command, is_test_file
from idle_agent.execution import sandbox
from idle_agent.execution.workcopy import prepare
from idle_agent.model import Task, State, TaskType
from tests.execution_helpers import HAS_SANDBOX, NEW_TEST, Base


class TestTestsTask(Base):
    def setUp(self):
        super().setUp()
        self.handler = handler_for(TaskType.TESTS)
        self.r = self.repo()
        self.c = self.make_tests_task(self.r)
        self.workcopy = prepare(self.c, self.cfg, True)
        self.workcopy.profile = sandbox.write_profile(self.tmp / "p.sb", [self.workcopy.work])
        self.w = self.workcopy.work

    def check(self):
        return self.handler.check(self.c, self.w, self.workcopy)

    def test_recognises_test_files(self):
        for f in ("tests/test_a.py", "test/data/x.json", "pkg/tests/conftest.py", "a_test.py", "pkg/test_b.py"):
            self.assertTrue(is_test_file(f), f)
        for f in ("calc.py", "pkg/attestation.txt", "contest/a.py", "README.md"):
            self.assertFalse(is_test_file(f), f)

    def test_command(self):
        self.assertEqual(test_command(self.c), ["python3", "-m", "unittest", "discover", "-v"])
        plain = self.c.instructions
        for label in ("test_command", "comando_test"):          # the English label and the Italian one
            with self.subTest(label=label):
                self.c.instructions = plain + f"\n{label}: python3 -m unittest tests.test_double -v\n"
                self.assertEqual(test_command(self.c), ["/bin/sh", "-c", "python3 -m unittest tests.test_double -v"])
                self.assertNotIn(f"{label}:", self.handler.prompt(self.c, self.w).split("How to proceed")[0])
        self.assertEqual((self.handler.final_state_ok, self.handler.on_code), (State.NEEDS_REVIEW, True))

    def test_passes(self):
        (self.w / "tests" / "test_double.py").write_text(NEW_TEST)
        ok, outcome = self.check()
        self.assertTrue(ok, outcome)
        self.assertIn("1 new tests", outcome)
        self.assertEqual(list(self.workcopy.file_status()), ["tests/test_double.py"])    # the test run left no junk

    def test_nothing_done(self):
        self.assertEqual(self.check(), (False, "no file created or modified"))

    def test_touches_the_code(self):
        (self.w / "tests" / "test_double.py").write_text(NEW_TEST)
        (self.w / "calc.py").write_text("def add(a, b):\n    return 0\n\n\ndef double(a):\n    return 2 * a\n")
        ok, outcome = self.check()
        self.assertFalse(ok)
        self.assertIn("not tests: calc.py", outcome)

    def test_failing_test(self):
        (self.w / "tests" / "test_double.py").write_text(NEW_TEST.replace("8", "9"))
        ok, outcome = self.check()
        self.assertFalse(ok)
        self.assertIn("the tests do not pass", outcome)

    def test_no_new_test(self):
        (self.w / "tests" / "test_empty.py").write_text("# nothing\n")
        self.assertIn("no new test function", self.check()[1])

    def test_existing_test_removed_or_deleted(self):
        (self.w / "tests" / "test_add.py").write_text(NEW_TEST)
        self.assertIn("it removed existing tests", self.check()[1])
        (self.w / "tests" / "test_add.py").unlink()
        self.assertIn("it deleted files", self.check()[1])

    def test_test_not_discovered_by_the_command(self):
        (self.w / "tests" / "test_double.py").write_text(NEW_TEST)
        self.c.instructions += "\ntest_command: python3 -m unittest discover -s /nonexistent-dir-x || echo 'Ran 0 tests'\n"
        self.assertIn("ran no tests", self.check()[1])

    def test_the_test_command_runs_in_the_sandbox(self):
        """A model-written test that tries to write outside the copy cannot."""
        import shutil, tempfile
        from pathlib import Path
        home = Path(tempfile.mkdtemp(prefix=".idle-agent-test-", dir=Path.home()))   # temp dirs are writable
        self.addCleanup(shutil.rmtree, home, True)
        outside = home / "DIRTY"
        (self.w / "tests" / "test_double.py").write_text(
            NEW_TEST + f"\n    def test_escape(self):\n        open({str(outside)!r}, 'w').write('x')\n")
        ok, outcome = self.check()
        self.assertFalse(ok)
        self.assertFalse(outside.exists())

    def test_new_test_not_collected_by_the_command(self):
        """New file in a folder unittest does not look into: old tests pass, the new one never runs."""
        (self.w / "tests" / "others").mkdir()
        (self.w / "tests" / "others" / "test_double.py").write_text(NEW_TEST)
        ok, outcome = self.check()
        self.assertFalse(ok)
        self.assertIn("are not run by", outcome)
        self.assertIn("test_double", outcome)

    def test_problems(self):
        self.assertEqual(self.handler.problems(self.c), "")
        self.assertIn("does not exist", self.handler.problems(Task("x", TaskType.TESTS, "do it", folder="/nonexistent/x")))
        self.assertIn("which module", self.handler.problems(Task("x", TaskType.TESTS, "test_command: make", folder=str(self.r))))


if __name__ == "__main__":
    unittest.main()


class TestResumeLimit(unittest.TestCase):
    def test_a_resumed_run_keeps_enough_time(self):
        from idle_agent.execution.run_task import resume_limit
        self.assertEqual(resume_limit(900, 0), 900)
        self.assertEqual(resume_limit(900, 100), 800)
        self.assertEqual(resume_limit(900, 885), 300)          # not 15 s: it must re-read first
        self.assertEqual(resume_limit(1800, 1790), 600)        # a third of a longer limit
        self.assertEqual(resume_limit(120, 119), 120)          # never more than the limit itself
