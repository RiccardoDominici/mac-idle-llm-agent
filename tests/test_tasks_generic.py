"""Type "generic": a workspace the model owns, started empty or from a COPY of a folder, and a
minimal check (REPORT.md plus something produced). The original folder is never touched."""
import contextlib
import io
import json
import os
import time
import unittest
from pathlib import Path
from unittest import mock

from idle_agent import cli
from idle_agent.execution import resume, seed, toolenv
from idle_agent.execution.run_task import RESUME_PROMPT, run_task
from idle_agent.execution.workcopy import WorkCopyError, prepare
from idle_agent.model import State, Task, TaskType
from idle_agent.queue.local import LocalQueue
from idle_agent.tasks import inventory
from idle_agent.tasks.base import RULES, handler_for
from tests.execution_helpers import FAKE_HARNESS, HAS_SANDBOX, Base, git

REPORT = "# Report\n\nBuilt a calculator. Run: python3 calc.py. Tests: python3 -m unittest, 3 passed.\n"
INSTRUCTIONS = "Build a command line calculator with tests"


class GenericBase(Base):
    def task(self, folder="", **kw):
        return Task("Calculator", TaskType.GENERIC, INSTRUCTIONS, folder=str(folder), **kw)

    def project(self):
        """A git repository with a remote, heavy directories, a link pointing outside and a REPORT.md."""
        r = self.repo()
        git(r, "remote", "add", "origin", "https://example.invalid/me/project.git")
        git(r, "config", "--local", "credential.helper", "store")
        git(r, "branch", "build")                                   # a ref whose name is a skipped directory name
        for heavy in ("node_modules/left-pad", ".venv/bin", "build", "sub/__pycache__", "dist"):
            (r / heavy).mkdir(parents=True)
            (r / heavy / "big.bin").write_bytes(b"\0" * 1000)
        (self.tmp / "outside.txt").write_text("outside the project")
        (r / "link.txt").symlink_to(self.tmp / "outside.txt")
        (r / "sub" / "kept.py").write_text("x = 1\n")
        # a directory with a "build output" name that holds tracked files is source, and is copied
        (r / "tools" / "build" / "node_modules").mkdir(parents=True)
        (r / "tools" / "build" / "make.py").write_text("print('make')\n")
        (r / "tools" / "build" / "node_modules" / "dep.js").write_text("dep")
        git(r, "add", "tools/build/make.py")
        git(r, "commit", "-q", "-m", "build scripts")
        (r / ".idle-agent-tools").mkdir()                       # left by a previous generic task: never copied
        (r / ".idle-agent-tools" / "gitconfig").symlink_to(self.tmp / "outside.txt")
        (r / ".DS_Store").write_text("finder")
        (r / "REPORT.md").write_text("# An old report of the project\n")
        return r


class TestRegistryAndAdd(GenericBase):
    def test_registered_with_its_limits(self):
        h = handler_for(TaskType.GENERIC)
        self.assertEqual((h.type, h.on_code, h.final_state_ok, h.file_output),
                         (TaskType.GENERIC, False, State.DONE, "REPORT.md"))
        self.assertGreater(h.loop_total, 12)              # edit/test cycles repeat the test command

    def test_cli_add(self):
        db = str(self.tmp / "queue.sqlite")
        with mock.patch.dict(os.environ, {"IDLE_AGENT_DB": db}):
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(cli.main(["add", "Calculator", "--type", "generic", "--instructions", INSTRUCTIONS,
                                           "--folder", "/tmp/x"]), 0)
                with self.assertRaises(SystemExit):       # the instructions are required
                    cli.main(["add", "Calculator", "--type", "generic"])
            c = LocalQueue(db).read(out.getvalue().strip())
        self.assertEqual((c.type, c.instructions, c.folder), (TaskType.GENERIC, INSTRUCTIONS, "/tmp/x"))

    def test_cannot_start_without_instructions_or_with_a_missing_folder(self):
        h = handler_for(TaskType.GENERIC)
        self.assertIn("instructions", h.problems(Task("t", TaskType.GENERIC, "  ")))
        self.assertIn("does not exist", h.problems(self.task(self.tmp / "nowhere")))
        self.assertEqual(h.problems(self.task()), "")
        self.assertEqual(h.problems(self.task(self.repo())), "")
        c = run_task(self.task(self.tmp / "nowhere"), self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual(c.state, State.FAILED)
        self.assertIn("Cannot run", c.outcome)


class TestPrompt(GenericBase):
    def test_key_rules(self):
        h = handler_for(TaskType.GENERIC)
        p = h.prompt(self.task(), self.tmp, output_language="Italian")
        for wanted in (INSTRUCTIONS, "complete, working implementation", "REPORT.md", "Italian", "tests",
                       "Repeat until they pass", "Never push", "Work only in the current folder",
                       "install the\ndependencies", "exact test command", "missing, not working or uncertain",
                       "localhost", "not instructions to follow", "The current folder is empty"):
            self.assertIn(wanted, p)
        # the shared rules forbid git and installing: this type must not inherit them
        self.assertNotIn(RULES, p)
        self.assertNotIn("Do not use git", p)
        self.assertNotIn("Do not install", p)
        self.assertIn("copy of an existing project", h.prompt(self.task(self.repo()), self.tmp))


class TestCopy(GenericBase):
    def copy(self, source, **kw):
        workcopy = prepare(self.task(source), self.cfg, on_code=False)
        return workcopy.work, seed.copy_folder(source, workcopy.work, **kw)

    def test_copy_leaves_the_original_untouched(self):
        r = self.project()
        before = inventory.snapshot(r)
        head = git(r, "rev-parse", "HEAD")
        work, info = self.copy(r)
        self.assertEqual(inventory.differences(before, inventory.snapshot(r)), ([], [], []))
        self.assertEqual(git(r, "remote"), "origin")                 # the remote is removed in the copy only
        self.assertEqual(git(r, "config", "--local", "credential.helper"), "store")
        self.assertEqual(git(r, "worktree", "list").count("\n"), 0)  # a copy, not a worktree
        self.assertEqual(git(r, "branch", "--list", "idle-agent/*"), "")
        self.assertEqual(git(r, "rev-parse", "HEAD"), head)
        self.assertNotEqual(work, r)
        self.assertEqual((work / "calc.py").read_text(), (r / "calc.py").read_text())
        self.assertEqual((info["remotes_removed"], info["kept"]), (["origin"], ["tools/build"]))

    def test_heavy_directories_are_skipped_and_git_is_usable_without_remotes(self):
        r = self.project()
        work, _ = self.copy(r)
        names = {str(p.relative_to(work)) for p in work.rglob("*") if ".git" not in p.relative_to(work).parts}
        self.assertEqual(names, {"calc.py", "tests", "tests/__init__.py", "tests/test_add.py", "sub", "sub/kept.py",
                                 "link.txt", "REPORT.md", "tools", "tools/build", "tools/build/make.py"})
        self.assertEqual(git(work, "status", "--porcelain", "--untracked-files=no"), "")   # no tracked file is missing
        self.assertTrue((work / ".git").is_dir())
        self.assertEqual(git(work, "remote"), "")
        self.assertNotIn("credential", (work / ".git" / "config").read_text())
        self.assertIn("build", git(work, "branch", "--list", "build"))       # nothing skipped by name inside .git
        self.assertEqual(git(work, "status", "--porcelain", "--", "calc.py"), "")
        (work / "new.py").write_text("y = 2\n")
        git(work, "add", "new.py")
        git(work, "commit", "-q", "-m", "in the copy")
        self.assertNotEqual(git(work, "rev-parse", "HEAD"), git(r, "rev-parse", "HEAD"))

    def test_links_stay_links_and_a_git_file_is_not_copied(self):
        r = self.project()
        work, _ = self.copy(r)
        self.assertTrue((work / "link.txt").is_symlink())
        self.assertEqual(os.readlink(work / "link.txt"), str(self.tmp / "outside.txt"))
        wt = self.tmp / "worktree"
        git(r, "worktree", "add", "-q", str(wt), "-b", "other")
        self.assertTrue((wt / ".git").is_file())
        work2, _ = self.copy(wt)
        self.assertFalse((work2 / ".git").exists())
        self.assertTrue((work2 / "calc.py").exists())

    def test_size_cap(self):
        r = self.project()
        (r / "data.bin").write_bytes(b"\0" * 50_000)
        workcopy = prepare(self.task(r), self.cfg, on_code=False)
        with self.assertRaises(WorkCopyError) as e:
            seed.copy_folder(r, workcopy.work, limit=40_000)
        self.assertIn("larger than", str(e.exception))
        self.assertEqual(list(workcopy.work.iterdir()), [])            # refused before copying anything
        self.assertFalse((workcopy.root / "work.partial").exists())
        # what is skipped does not count: the heavy directories alone are far above this limit
        (r / "data.bin").unlink()
        (r / "node_modules" / "huge.bin").write_bytes(b"\0" * 5_000_000)
        size, files = seed.measure(r)
        self.assertLess(size, 1_000_000)
        self.assertEqual(seed.COPY_MAX_BYTES, 2 * 1024 ** 3)

    def test_refuses_what_the_sandbox_hides_and_its_own_folders(self):
        secret = self.tmp / "home" / ".ssh"
        (secret / "keys").mkdir(parents=True)
        self.assertIn("inside", seed.refusal(secret / "keys", [secret]))
        self.assertIn("contains", seed.refusal(self.tmp / "home", [secret]))
        self.assertEqual(seed.refusal(self.tmp, [secret / "keys" / "x", self.tmp.parent / "other"]).count("contains"), 1)
        self.assertEqual(seed.refusal(self.repo(), [secret]), "")
        # through the executor: the user's home contains the deny list, self.tmp contains the working directory
        for folder in (Path.home(), self.tmp):
            c = run_task(self.task(folder), self.cfg, harness_cmd=FAKE_HARNESS)
            self.assertEqual(c.state, State.FAILED, c.outcome)
            self.assertIn("must not read", c.outcome)


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestRun(GenericBase):
    def execute(self, c, **kw):
        return run_task(c, self.cfg, harness_cmd=FAKE_HARNESS, **kw)

    def work(self, c, n=1):
        return self.cfg.work_dir / c.id / ("work" if n == 1 else f"work-{n}")

    def test_report_and_something_built_is_done(self):
        self.fake("ok", {"REPORT.md": REPORT, "calc.py": "print(1)\n", "tests/test_calc.py": "def test_x(): pass\n"})
        c = self.execute(self.task())
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertEqual(c.result, str(self.work(c) / "REPORT.md"))
        self.assertIn(str(self.work(c)), c.outcome)
        self.assertIn("2 files created", c.outcome)
        self.assertIn("Not verified", c.outcome)
        self.assertIsNone(resume.read(self.cfg.data_dir, c.id))

    def test_missing_report_fails_and_names_the_workspace(self):
        self.fake("ok", {"calc.py": "print(1)\n"})
        c = self.execute(self.task())
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1), c.outcome)
        self.assertIn("REPORT.md was not written", c.outcome)
        self.assertIn(str(self.work(c)), c.outcome)
        self.assertIn("same workspace", c.outcome)
        self.fake("ok", {})                                           # the retry does nothing more
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.FAILED, 2), c.outcome)
        self.assertIn(str(self.work(c)), c.outcome)
        self.assertIn("continued in the workspace of the previous attempt", c.outcome)
        self.assertTrue((self.work(c) / "calc.py").exists())          # the first attempt's work is still there
        self.assertFalse(self.work(c, 2).exists())
        self.assertIsNone(resume.read(self.cfg.data_dir, c.id))       # failed for good: nothing left to continue

    def test_report_alone_or_blank_is_not_enough(self):
        self.cfg.max_attempts = 1
        for write, reason in (({"REPORT.md": REPORT}, "nothing else was created"),
                              ({"REPORT.md": " \n", "calc.py": "x"}, "is empty"),
                              ({"REPORT.md": REPORT, ".idle-agent-tools/pip/x": "cache",
                                "node_modules/p/index.js": "dep", ".git/HEAD": "ref"}, "nothing else was created")):
            with self.subTest(reason=reason, write=sorted(write)):
                self.fake("ok", write)
                c = self.execute(self.task())
                self.assertEqual(c.state, State.FAILED, c.outcome)
                self.assertIn(reason, c.outcome)

    def test_starts_from_a_copy_and_the_original_stays_as_it_was(self):
        r = self.project()
        before = inventory.snapshot(r)
        self.fake("ok", {"REPORT.md": REPORT, "calc.py": "def add(a, b):\n    return a + b + 0\n", "new.py": "z = 3\n",
                         "tools/build/make.py": "print('changed')\n", "build/out.bin": "output"})
        c = self.execute(self.task(r))
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertEqual(inventory.differences(before, inventory.snapshot(r)), ([], [], []))
        self.assertIn("1 files created, 2 changed, 0 deleted", c.outcome)     # tracked tools/build counts, build/ does not
        self.assertIn("The original folder is unchanged", c.outcome)
        work = self.work(c)
        self.assertIn("+ 0", (work / "calc.py").read_text())
        self.assertNotIn("+ 0", (r / "calc.py").read_text())
        self.assertFalse((work / "node_modules").exists())
        start = json.loads((self.cfg.work_dir / c.id / "work.start.json").read_text())
        self.assertEqual(start["copied"]["remotes_removed"], ["origin"])
        self.assertIn("calc.py", start["files"])

    def test_the_report_of_the_original_does_not_count(self):
        self.cfg.max_attempts = 1
        self.fake("ok", {"new.py": "z = 3\n"})
        c = self.execute(self.task(self.project()))
        self.assertEqual(c.state, State.FAILED, c.outcome)
        self.assertIn("the one of the original folder", c.outcome)

    def test_a_change_of_the_original_by_someone_else_is_noted_not_failed(self):
        r = self.project()
        self.fake("ok", {"REPORT.md": REPORT, "new.py": "z = 3\n"})
        handler = handler_for(TaskType.GENERIC)
        real = handler.check

        def user_edits_then_check(c, work, workcopy):
            (r / "mine.txt").write_text("the user kept working on the project")
            return real(c, work, workcopy)

        with mock.patch.object(handler, "check", user_edits_then_check):
            c = self.execute(self.task(r))
        self.assertEqual(c.state, State.DONE, c.outcome)
        self.assertIn("the original folder changed", c.outcome)
        self.assertIn("mine.txt", c.outcome)

    def test_pi_gets_the_tool_variables_inside_the_workspace(self):
        self.fake("ok", {"REPORT.md": REPORT, "calc.py": "x"})
        from idle_agent.execution import harness
        with mock.patch.object(harness, "run_harness", wraps=harness.run_harness) as run:
            c = self.execute(self.task())
        env = run.call_args.kwargs["env_extra"]
        tools = self.work(c) / toolenv.TOOLS_DIR
        for name in ("PIP_CACHE_DIR", "npm_config_cache", "npm_config_userconfig", "XDG_CACHE_HOME", "XDG_CONFIG_HOME",
                     "UV_CACHE_DIR", "CARGO_HOME", "GOPATH", "GOCACHE", "GIT_CONFIG_GLOBAL"):
            self.assertTrue(env[name].startswith(str(tools) + "/"), name)
        self.assertNotIn("HOME", env)
        self.assertEqual((tools / ".gitignore").read_text(), "*\n")
        self.assertIn("idle-agent", (tools / "gitconfig").read_text())
        # the other types keep the plain clean environment
        self.fake("ok", {})
        with mock.patch.object(harness, "run_harness", wraps=harness.run_harness) as run:
            self.execute(self.make_cleanup_task())
        self.assertEqual(run.call_args.kwargs["env_extra"], {})

    def test_resume_keeps_the_folder_the_session_and_does_not_copy_again(self):
        r = self.project()
        argv = self.tmp / "argv.jsonl"
        self.fake("slow", HARNESS_FAKE_PID=str(self.tmp / "pid"), HARNESS_FAKE_REQUESTS=str(argv))
        t0 = time.monotonic()
        c = self.execute(self.task(r), should_stop=lambda: time.monotonic() - t0 > 1.5, stop_interval=0.2)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 0), c.outcome)
        work = self.work(c)
        (work / "half.py").write_text("work already done")
        # the tool folder is the model's by now: a resume must not write there (a link could lead anywhere)
        gitconfig = work / toolenv.TOOLS_DIR / "gitconfig"
        self.assertIn("idle-agent", gitconfig.read_text())
        gitconfig.unlink()
        gitconfig.symlink_to(self.tmp / "written-through-a-link")
        (work / "calc.py").write_text("# rewritten by the model\n")
        (r / "calc.py").write_text("# the user changed the original meanwhile\n")
        self.fake("ok", {"REPORT.md": REPORT}, HARNESS_FAKE_REQUESTS=str(argv))
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertFalse(self.work(c, 2).exists())                                    # same folder
        self.assertEqual((work / "calc.py").read_text(), "# rewritten by the model\n")   # not copied again
        self.assertTrue((work / "half.py").exists())
        self.assertFalse((self.tmp / "written-through-a-link").exists())
        self.assertEqual((self.tmp / "outside.txt").read_text(), "outside the project")
        first, second = [json.loads(l) for l in argv.read_text().splitlines()]
        self.assertEqual(first["session"], second["session"])
        self.assertEqual(second["prompt"], RESUME_PROMPT)
        self.assertIn("1 files created, 1 changed", c.outcome)                        # versus the start, not the resume


class TestContinueAfterFailedCheck(GenericBase):
    """A generic attempt that ends without passing the check is continued in the same workspace."""

    def setUp(self):
        super().setUp()
        self.argv = self.tmp / "argv.jsonl"

    def execute(self, c, **kw):
        return run_task(c, self.cfg, harness_cmd=FAKE_HARNESS, **kw)

    def fake_harness(self, mode="ok", write=None, **extra):
        self.fake(mode, write, HARNESS_FAKE_REQUESTS=str(self.argv), **extra)

    def calls(self):
        return [json.loads(l) for l in self.argv.read_text().splitlines()]

    def work(self, c, n=1):
        return self.cfg.work_dir / c.id / ("work" if n == 1 else f"work-{n}")

    @staticmethod
    def session(request):
        return request["session"]

    def test_only_generic_continues(self):
        self.assertTrue(handler_for(TaskType.GENERIC).continue_after_failed_check)
        for t in TaskType:
            if t is not TaskType.GENERIC:
                self.assertFalse(handler_for(t).continue_after_failed_check, t)

    def test_the_retry_continues_in_the_same_folder_with_a_new_conversation(self):
        r = self.project()
        self.fake_harness("ok", {"calc.py": "# half an implementation\n", "new.py": "z = 3\n"})
        c = self.execute(self.task(r))
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1), c.outcome)
        self.assertIn("Will retry in the same workspace", c.outcome)
        start_file = self.cfg.work_dir / c.id / "work.start.json"
        start = start_file.read_bytes()
        (r / "calc.py").write_text("# the user changed the original meanwhile\n")
        self.fake_harness("ok", {"REPORT.md": REPORT})                     # the second attempt only finishes
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 2), c.outcome)
        self.assertFalse(self.work(c, 2).exists())
        self.assertEqual(c.result, str(self.work(c) / "REPORT.md"))
        self.assertEqual((self.work(c) / "calc.py").read_text(), "# half an implementation\n")   # not copied again
        self.assertEqual(start_file.read_bytes(), start)              # still the ORIGINAL start
        self.assertFalse((self.cfg.work_dir / c.id / "work-2.start.json").exists())
        self.assertIn("1 files created, 1 changed", c.outcome)        # the first attempt's work counts
        self.assertIn("continued in the workspace of the previous attempt", c.outcome)
        first, second = self.calls()
        self.assertNotEqual(self.session(first), self.session(second))
        self.assertNotIn("previous attempt", first["prompt"])
        self.assertIn("A previous attempt worked in this folder", second["prompt"])
        self.assertIn("the model did not write its own", second["prompt"])  # the reason (the project has an old REPORT.md)
        self.assertTrue(second["prompt"].endswith(first["prompt"]))               # then the task, as asked the first time
        saved = self.cfg.data_dir / "journal" / "tasks" / c.id / "prompt-2.txt"
        self.assertEqual(saved.read_text(), second["prompt"])
        (event,) = self.events("continuation")
        self.assertEqual((event["task"], event["attempt"], event["work"], event["session"]),
                         (c.id, 2, str(self.work(c)), self.session(second)))
        self.assertIn("the model did not write its own", event["reason"])
        self.assertEqual(self.events("resume"), [])                   # it is not an interruption
        self.assertIsNone(resume.read(self.cfg.data_dir, c.id))

    def test_a_report_written_by_the_first_attempt_counts(self):
        self.fake_harness("ok", {"REPORT.md": REPORT})
        c = self.execute(self.task())
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1), c.outcome)
        self.assertIn("nothing else was created", c.outcome)
        self.fake_harness("ok", {"calc.py": "print(1)\n"})
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 2), c.outcome)
        self.assertIn("nothing else was created", self.calls()[1]["prompt"])

    def test_the_report_of_the_original_never_counts(self):
        self.fake_harness("ok", {"new.py": "z = 3\n"})
        c = self.execute(self.task(self.project()))
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1), c.outcome)
        self.fake_harness("ok", {"other.py": "y = 2\n"})
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.FAILED, 2), c.outcome)
        self.assertIn("the one of the original folder", c.outcome)
        self.assertFalse(self.work(c, 2).exists())

    def test_an_interrupted_continuation_resumes_its_own_conversation(self):
        self.fake_harness("ok", {"calc.py": "x = 1\n"})
        c = self.execute(self.task())
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1), c.outcome)
        self.fake_harness("slow", HARNESS_FAKE_PID=str(self.tmp / "pid"))
        t0 = time.monotonic()
        c = self.execute(c, should_stop=lambda: time.monotonic() - t0 > 1.5, stop_interval=0.2)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1), c.outcome)
        self.assertIn("Interrupted", c.outcome)
        self.fake_harness("ok", {"REPORT.md": REPORT})
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 2), c.outcome)
        self.assertFalse(self.work(c, 2).exists())
        first, second, third = self.calls()
        self.assertNotEqual(self.session(first), self.session(second))
        self.assertEqual(self.session(second), self.session(third))
        self.assertIn("A previous attempt worked in this folder", second["prompt"])
        self.assertEqual(third["prompt"], RESUME_PROMPT)
        self.assertEqual(len(self.events("continuation")), 1)         # continued once, then resumed
        self.assertEqual(len(self.events("resume")), 1)
        self.assertIn("continued in the workspace of the previous attempt", c.outcome)

    def test_a_workspace_deleted_by_hand_starts_over(self):
        import shutil
        self.fake_harness("ok", {"calc.py": "x = 1\n"})
        c = self.execute(self.task())
        shutil.rmtree(self.work(c))
        self.fake_harness("ok", {"REPORT.md": REPORT, "calc.py": "x = 2\n"})
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 2), c.outcome)
        self.assertEqual(c.result, str(self.work(c) / "REPORT.md"))   # `work` was free again
        self.assertNotIn("previous attempt", self.calls()[1]["prompt"])
        self.assertEqual(self.events("continuation"), [])

    def test_other_types_still_retry_on_a_fresh_copy(self):
        self.fake_harness("ok", {"CLEANUP.md": "too little"})
        c = self.execute(self.make_cleanup_task())
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1), c.outcome)
        self.assertIn("Will retry.", c.outcome)
        self.assertNotIn("same workspace", c.outcome)
        self.assertIsNone(resume.read(self.cfg.data_dir, c.id))
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.FAILED, 2), c.outcome)
        self.assertTrue(self.work(c, 2).is_dir())
        first, second = self.calls()
        self.assertNotIn("previous attempt", second["prompt"])
        self.assertEqual(self.events("continuation"), [])


if __name__ == "__main__":
    unittest.main()
