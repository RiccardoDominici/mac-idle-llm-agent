"""Type "tests": write the missing tests for a module, in a git worktree, on a branch to review.

Check (deterministic):
1. something changed, and nothing was deleted;
2. every changed file is a test file: a directory of its path starts with `test`, or its name
   matches `*test*.py`;
3. there is at least one new test: a new file containing `def test…`, or a new `def test…` in an
   existing file; no `def test…` that existed at the base commit has disappeared;
4. the project's test command passes inside the sandbox and reports at least one test run; with
   the two auto-detected commands (run with -v) every new test name must appear in the output,
   so a new file the command does not collect does not pass.
   Command: the line `test_command: …` of the instructions if present; else pytest when the
   ORIGINAL project has a virtualenv with pytest (.venv or venv); else `python3 -m unittest discover -v`.
"""
from __future__ import annotations

import fnmatch
import re
import subprocess
from pathlib import Path

from idle_agent.tasks.base import RULES, TaskHandler, register
from idle_agent.execution import sandbox
from idle_agent.execution.workcopy import WorkCopy
from idle_agent.model import Task, State, TaskType

# `test_command: …` in the instructions; the Italian `comando_test: …` is accepted too
COMMAND_LINE = re.compile(r"^\s*(?:test_command|comando_test)\s*:\s*(.+?)\s*$", re.MULTILINE | re.IGNORECASE)
DEF_TEST = re.compile(r"^\s*(?:async\s+)?def\s+(test\w*)\s*\(", re.MULTILINE)
TESTS_RUN = re.compile(r"Ran (\d+) tests?|(\d+) passed")
TEST_TIMEOUT_S = 300


def is_test_file(path: str) -> bool:
    p = Path(path)
    return any(d.lower().startswith("test") for d in p.parts[:-1]) or fnmatch.fnmatch(p.name.lower(), "*test*.py")


def test_command(c: Task) -> list[str]:
    m = COMMAND_LINE.search(c.instructions)
    if m:
        return ["/bin/sh", "-c", m.group(1)]
    base = Path(c.folder).expanduser()
    for venv in (".venv", "venv"):
        py = base / venv / "bin" / "python"
        if py.exists():
            try:
                ok = subprocess.run([str(py), "-m", "pytest", "--version"], capture_output=True, timeout=30).returncode == 0
            except (OSError, subprocess.TimeoutExpired):
                ok = False
            if ok:
                return [str(py), "-m", "pytest", "-v"]
    return ["python3", "-m", "unittest", "discover", "-v"]


def show(cmd: list[str]) -> str:
    return cmd[2] if cmd[:2] == ["/bin/sh", "-c"] else " ".join(cmd)


def instructions_without_command(c: Task) -> str:
    return COMMAND_LINE.sub("", c.instructions).strip()


class Tests(TaskHandler):
    type = TaskType.TESTS
    on_code = True
    loop_total = 12        # re-running the same test command after each edit is normal here
    final_state_ok = State.NEEDS_REVIEW

    def problems(self, c: Task) -> str:
        if not c.folder or not Path(c.folder).expanduser().is_dir():
            return f"the project folder does not exist: {c.folder or '(empty)'}"
        if not instructions_without_command(c):
            return "the instructions do not say which module to write tests for"
        return ""

    def prompt(self, c: Task, work: Path, output_language: str = "English") -> str:
        return f"""Task: {c.title}

Write the automatic tests that are missing, following this request:
{instructions_without_command(c)}

How to proceed:
1. Read the module to test and the tests that already exist (to imitate their style and location).
2. Create a NEW test file, with a name that starts with "test_" and ends in ".py", in the
   project's test folder (or here, if there is none). Test functions start with "test".
3. Run the tests with this command, the same one the automatic check will use:
   {show(test_command(c))}
4. If a test fails because the test is wrong, fix the test. Repeat until they all pass.

Specific rules:
- You may create or modify ONLY test files. Do not modify the project's code, not even if you
  find a defect: in that case do not write the test that shows it and say so in the final answer.
- Do not delete or empty the existing tests.
- Write your final answer in {output_language}.

{RULES}
"""

    def check(self, c: Task, work: Path, workcopy: WorkCopy) -> tuple[bool, str]:
        state = workcopy.file_status()          # before running the tests: they may create files
        if not state:
            return False, "no file created or modified"
        deleted = [f for f, s in state.items() if s == "D"]
        if deleted:
            return False, "it deleted files: " + ", ".join(deleted[:5])
        foreign = [f for f in state if not is_test_file(f)]
        if foreign:
            return False, "it touched files that are not tests: " + ", ".join(foreign[:5])
        new_tests: set[str] = set()
        for f in state:
            if not f.endswith(".py"):
                continue
            current = set(DEF_TEST.findall((Path(work) / f).read_text(errors="replace")))
            before = set(DEF_TEST.findall(workcopy.base_content(f) or ""))
            if before - current:
                return False, f"it removed existing tests from {f}: " + ", ".join(sorted(before - current)[:5])
            new_tests |= current - before
        if not new_tests:
            return False, "no new test function (def test…)"
        cmd = test_command(c)
        rc, out, timed_out = sandbox.run(workcopy.profile, cmd, Path(work), TEST_TIMEOUT_S,
                                          {"PYTHONDONTWRITEBYTECODE": "1"})
        tail = " | ".join(out.strip().splitlines()[-3:])[-300:]
        if timed_out:
            return False, f"the tests do not finish within {TEST_TIMEOUT_S} s ({show(cmd)})"
        if rc != 0:
            return False, f"the tests do not pass ({show(cmd)}, exit code {rc}): {tail}"
        ran = [int(a or b) for a, b in TESTS_RUN.findall(out)]
        if ran and max(ran) == 0:
            return False, f"the test command ran no tests ({show(cmd)})"
        if not COMMAND_LINE.search(c.instructions):       # our own commands are verbose: names are listed
            missing = sorted(t for t in new_tests if not re.search(rf"\b{re.escape(t)}\b", out))
            if missing:
                return False, (f"the new tests are not run by '{show(cmd)}' (file not found "
                               f"by the command?): {', '.join(missing[:5])}")
        return True, (f"{len(new_tests)} new tests in {len(state)} files ({', '.join(list(state)[:4])}); "
                      f"the tests pass ({show(cmd)}). To review on branch {workcopy.branch}.")


register(Tests())
