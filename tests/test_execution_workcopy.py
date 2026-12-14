import unittest

from idle_agent.execution.workcopy import WorkCopyError, prepare, slug
from tests.execution_helpers import NEW_TEST, Base, git


class TestWorkCopy(Base):
    def test_slug(self):
        self.assertEqual(slug("Tests for Già/done!  è"), "tests-for-gia-done-e")
        self.assertEqual(slug("???"), "task")

    def test_worktree_on_new_branch_without_touching_the_original(self):
        r = self.repo()
        (r / "calc.py").write_text("# uncommitted change by the user\n")
        c = self.make_tests_task(r)
        workcopy = prepare(c, self.cfg, on_code=True)
        self.assertEqual(workcopy.work, self.cfg.work_dir / c.id / "work")
        self.assertEqual(workcopy.branch, f"idle-agent/{c.id}-tests-for-double")
        self.assertEqual(git(workcopy.work, "rev-parse", "--abbrev-ref", "HEAD"), workcopy.branch)
        self.assertEqual(workcopy.base, git(r, "rev-parse", "HEAD"))
        self.assertIn("def add", (workcopy.work / "calc.py").read_text())       # from HEAD
        self.assertEqual(git(r, "rev-parse", "--abbrev-ref", "HEAD"), "main")     # original untouched
        self.assertEqual((r / "calc.py").read_text(), "# uncommitted change by the user\n")
        self.assertIn(workcopy.branch, workcopy.describe_result())
        self.assertEqual(list(workcopy.file_status()), [])

    def test_changed_files_and_commit(self):
        r = self.repo()
        workcopy = prepare(self.make_tests_task(r), self.cfg, True)
        (workcopy.work / "tests" / "test_double.py").write_text(NEW_TEST)
        (workcopy.work / "calc.py").write_text("x = 1\n")
        (workcopy.work / "tests" / "test_add.py").unlink()
        (workcopy.work / "__pycache__").mkdir()
        (workcopy.work / "__pycache__" / "a.pyc").write_text("")
        self.assertEqual(workcopy.file_status(), {"calc.py": "M", "tests/test_double.py": "A", "tests/test_add.py": "D"})
        self.assertIn("def add", workcopy.base_content("calc.py"))
        self.assertIsNone(workcopy.base_content("tests/test_double.py"))
        workcopy.commit(["tests/test_double.py"], "trial")
        self.assertEqual(git(r, "show", "--name-only", "--format=", workcopy.branch), "tests/test_double.py")
        self.assertEqual(git(r, "log", "--format=%s", "main"), "started")
        self.assertIn("tests/test_double.py", list(workcopy.file_status()))      # still different from base

    def test_fake_git_in_the_workcopy_ignored(self):
        """The model can rewrite the worktree's .git file: our git commands must not follow it."""
        r = self.repo()
        workcopy = prepare(self.make_tests_task(r), self.cfg, True)
        (workcopy.work / ".git").write_text("gitdir: /nonexistent\n")
        (workcopy.work / "tests" / "test_double.py").write_text(NEW_TEST)
        self.assertEqual(list(workcopy.file_status()), ["tests/test_double.py"])

    def test_second_run_same_id(self):
        r = self.repo()
        c = self.make_tests_task(r)
        a = prepare(c, self.cfg, True)
        (a.work / "remaining.txt").write_text("from the first attempt")
        b = prepare(c, self.cfg, True)
        self.assertEqual((b.work.name, b.branch), ("work-2", a.branch + "-2"))
        self.assertTrue((a.work / "remaining.txt").exists())                  # nothing deleted
        self.assertFalse((b.work / "remaining.txt").exists())

    def test_rejects_merge_in_progress(self):
        r = self.repo()
        (r / ".git" / "MERGE_HEAD").write_text(git(r, "rev-parse", "HEAD") + "\n")
        with self.assertRaisesRegex(WorkCopyError, "merge"):
            prepare(self.make_tests_task(r), self.cfg, True)
        self.assertEqual(git(r, "branch", "--list", "idle-agent/*"), "")

    def test_rejects_non_git_folder_and_empty_repo(self):
        d = self.tmp / "plain"
        d.mkdir()
        with self.assertRaisesRegex(WorkCopyError, "not a git repository"):
            prepare(self.make_tests_task(d), self.cfg, True)
        git(d, "init", "-q")
        with self.assertRaisesRegex(WorkCopyError, "no commits yet"):
            prepare(self.make_tests_task(d), self.cfg, True)

    def test_empty_folder_for_non_code_tasks(self):
        r = self.repo()
        c = self.make_cleanup_task()
        c.folder = str(r)                       # a git repo, but the type does not work on code
        workcopy = prepare(c, self.cfg, on_code=False)
        self.assertFalse(workcopy.git)
        self.assertEqual(list(workcopy.work.iterdir()), [])
        self.assertEqual(git(r, "branch", "--list", "idle-agent/*"), "")
        (workcopy.work / "CLEANUP.md").write_text("x")
        self.assertEqual(workcopy.describe_result("CLEANUP.md"), str(workcopy.work / "CLEANUP.md"))
        self.assertEqual(list(workcopy.file_status()), ["CLEANUP.md"])
        self.assertEqual(prepare(c, self.cfg, False).work.name, "work-2")


if __name__ == "__main__":
    unittest.main()
