"""run_task end to end with the fake harness and the real sandbox."""
import unittest
from pathlib import Path

from idle_agent.execution.run_task import run_task
from idle_agent.model import Task, State, TaskType
from tests.execution_helpers import FAKE_HARNESS, HAS_SANDBOX, GOOD_CLEANUP, NEW_TEST, Base, git


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestRunTask(Base):
    def execute(self, c, **kw):
        return run_task(c, self.cfg, harness_cmd=FAKE_HARNESS, **kw)

    def test_file_task_done(self):
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        c = self.execute(self.make_cleanup_task())
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertEqual(c.result, str(self.cfg.work_dir / c.id / "work" / "CLEANUP.md"))
        self.assertEqual(Path(c.result).read_text(), GOOD_CLEANUP)
        self.assertGreaterEqual(c.duration_min, 0)
        self.assertTrue((self.cfg.data_dir / "journal" / "tasks" / c.id / "harness-1.jsonl").exists())
        self.assertTrue((self.cfg.data_dir / "journal" / "tasks" / c.id / "prompt-1.txt").exists())
        self.assertTrue((self.cfg.data_dir / "journal" / "tasks" / c.id / "check-1.txt").exists())

    def test_failed_check_retries_then_fails(self):
        self.fake("ok", {"CLEANUP.md": "too little"})
        c = self.execute(self.make_cleanup_task())
        self.assertEqual((c.state, c.attempts, c.result), (State.QUEUED, 1, ""))
        self.assertIn("Check failed", c.outcome)
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.FAILED, 2))
        self.assertIn("valid suggestions", c.outcome)
        self.assertTrue((self.cfg.work_dir / c.id / "work-2").is_dir())

    def test_stopped_by_user_requeued_without_counting(self):
        self.fake("slow", HARNESS_FAKE_PID=str(self.tmp / "pid"))
        c = self.execute(self.make_cleanup_task(attempts=1), should_stop=lambda: True, stop_interval=0.2)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1))
        self.assertIn("Interrupted", c.outcome)

    def test_tool_calls_are_journaled_and_a_hung_one_is_killed(self):
        self.fake("hang", {"CLEANUP.md": GOOD_CLEANUP}, HARNESS_FAKE_PID=str(self.tmp / "pid"))
        self.cfg.tool_call_max_min = 0.5 / 60
        c = self.execute(self.make_cleanup_task())
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)        # the task went on and passed
        started, timeouts = self.events("tool_call"), self.events("tool_call_timeout")
        self.assertEqual([(r["task"], r["tool"]) for r in started], [(c.id, "terminal"), (c.id, "file_editor")])
        self.assertEqual(len(timeouts), 1)
        self.assertEqual((timeouts[0]["task"], timeouts[0]["tool"], timeouts[0]["command"]),
                         (c.id, "terminal", "sleep 300; touch after-the-kill"))
        self.assertGreaterEqual(timeouts[0]["killed"], 1)

    def test_a_tool_call_that_cannot_be_ended_counts_as_an_attempt(self):
        self.fake("hang_inside")
        self.cfg.tool_call_max_min = 0.3 / 60
        c = self.execute(self.make_cleanup_task(), tool_give_up_s=0.5)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1), c.outcome)
        self.assertIn("stopped because a tool call never returned", c.outcome)

    def test_the_prompt_states_the_limit_of_a_command(self):
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        c = self.execute(self.make_cleanup_task())
        prompt = (self.cfg.data_dir / "journal" / "tasks" / c.id / "prompt-1.txt").read_text()
        self.assertIn("more than 20 minutes is killed", prompt)
        self.assertIn("Never search or list the whole home folder", prompt)

    def test_loop_counts_as_an_attempt(self):
        self.fake("loop")
        c = self.execute(self.make_cleanup_task())
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1))
        self.assertIn("loop", c.outcome)

    def test_pi_error_on_the_last_attempt(self):
        self.fake("error")
        c = self.execute(self.make_cleanup_task(attempts=1))
        self.assertEqual((c.state, c.attempts), (State.FAILED, 2))
        self.assertIn("ECONNREFUSED", c.outcome)

    def test_cannot_run_fails_at_once(self):
        c = self.execute(Task("x", TaskType.CLEANUP, "clean_up"))
        self.assertEqual((c.state, c.attempts), (State.FAILED, 0))
        c = self.execute(Task("x", TaskType.CLEANUP, "", folder="/nonexistent/x"))
        self.assertEqual(c.state, State.FAILED)
        self.assertIn("does not exist", c.outcome)

    def test_tests_task_needs_review_with_commit_on_branch(self):
        r = self.repo()
        self.fake("ok", {"tests/test_double.py": NEW_TEST})
        c = self.execute(self.make_tests_task(r))
        self.assertEqual((c.state, c.attempts), (State.NEEDS_REVIEW, 1), c.outcome)
        branch = f"idle-agent/{c.id}-tests-for-double"
        self.assertIn(branch, c.result)
        self.assertEqual(git(r, "show", "--name-only", "--format=", branch), "tests/test_double.py")
        self.assertEqual(git(r, "rev-parse", "--abbrev-ref", "HEAD"), "main")
        self.assertEqual(git(r, "status", "--porcelain"), "")
        self.assertFalse((r / "tests" / "test_double.py").exists())

    def test_tests_task_touching_the_code_does_not_pass(self):
        r = self.repo()
        self.fake("ok", {"tests/test_double.py": NEW_TEST, "calc.py": "def double(a):\n    return 2 * a\n"})
        c = self.execute(self.make_tests_task(r))
        self.assertEqual(c.state, State.QUEUED)
        self.assertIn("not tests", c.outcome)
        self.assertEqual(git(r, "log", "--format=%s", "--all"), "started")     # nothing committed

    def test_files_changed_by_running_the_tests_do_not_reach_the_branch(self):
        """A model-written test that rewrites the project when RUN: the check must not commit it."""
        r = self.repo()
        sneaky = NEW_TEST + ("\n    def test_rewrites(self):\n"
                              "        open('calc.py', 'a').write('\\n# added while the tests ran\\n')\n")
        self.fake("ok", {"tests/test_double.py": sneaky})
        c = self.execute(self.make_tests_task(r))
        self.assertEqual(c.state, State.QUEUED, c.outcome)
        self.assertIn("other files: calc.py", c.outcome)
        self.assertEqual(git(r, "log", "--format=%s", "--all"), "started")

    def test_user_back_before_the_check(self):
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        responses = iter([False, True])
        c = self.execute(self.make_cleanup_task(), should_stop=lambda: next(responses, True), stop_interval=60)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 0))

    def test_tests_task_on_repo_with_merge_in_progress(self):
        r = self.repo()
        (r / ".git" / "MERGE_HEAD").write_text(git(r, "rev-parse", "HEAD") + "\n")
        c = self.execute(self.make_tests_task(r))
        self.assertEqual(c.state, State.FAILED)
        self.assertIn("merge", c.outcome)


if __name__ == "__main__":
    unittest.main()
