"""Type "docs": add missing docstrings and README sections, in a git worktree, on a branch to review.

Check (deterministic; it never runs the code, it only parses it):
1. something changed, nothing was deleted, no file became a symlink or changed its executable bit;
2. every changed file is a `.py` or `.md` file;
3. every changed `.py` file still parses, and its syntax tree WITHOUT docstrings is identical to
   the one at the base commit (comments are not in the tree at all), so the behaviour of the code
   cannot have changed; a new `.py` file may therefore contain only comments and a docstring.
   The shebang and the encoding line (comments that do matter) must be unchanged too;
4. no docstring that existed has been removed (rewording is allowed);
5. there is at least one new docstring, or at least MD_LINES_MIN new non-empty Markdown lines.
Known limit: code that reads `__doc__` at run time (doctest, argparse descriptions) sees the new
text; that is the purpose of the task and it is reviewed on the branch before any merge.
"""
from __future__ import annotations

import ast
import collections
import re
import subprocess
from pathlib import Path

from idle_agent.tasks.base import RULES, TaskHandler, register
from idle_agent.execution.workcopy import SAFE_GIT, WorkCopy
from idle_agent.model import Task, State, TaskType

EXTENSIONS = (".py", ".md")
MD_LINES_MIN = 5
WITH_DOCSTRING = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
SPECIAL_LINE = re.compile(rb"^#!|^[ \t\f]*#.*?coding[:=][ \t]*[-\w.]+")     # shebang, PEP 263 cookie


def _is_docstring(node: ast.AST) -> bool:
    body = getattr(node, "body", None)
    return (isinstance(node, WITH_DOCSTRING) and bool(body) and isinstance(body[0], ast.Expr)
            and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str))


def analyse(source: bytes) -> tuple[str, list[str | None]]:
    """(dump of the tree without docstrings, docstring of every module/class/function in tree
    order, None where missing). Raises SyntaxError/ValueError if the source does not parse.
    Two sources with the same dump have the same nodes in the same order, so the two docstring
    lists can be compared position by position."""
    tree = ast.parse(source)
    docstring: list[str | None] = []
    for node in ast.walk(tree):
        if isinstance(node, WITH_DOCSTRING):
            if _is_docstring(node):
                docstring.append(node.body[0].value.value)
                del node.body[0]
            else:
                docstring.append(None)
    return ast.dump(tree), docstring


def special_lines(source: bytes) -> list[bytes]:
    return [r.strip() for r in source.splitlines()[:2] if SPECIAL_LINE.match(r)]


def count_new_md_lines(before: str, after: str) -> int:
    """Non-empty lines of `after` that `before` does not have (as a multiset, order ignored)."""
    count_lines = lambda t: collections.Counter(r.strip() for r in t.splitlines() if r.strip())
    return sum((count_lines(after) - count_lines(before)).values())


def _git_bytes(workcopy: WorkCopy, *args: str) -> bytes | None:
    r = subprocess.run(["git", *SAFE_GIT, f"--git-dir={workcopy.gitdir}", f"--work-tree={workcopy.work}", *args],
                       cwd=str(workcopy.work), capture_output=True)
    return r.stdout if r.returncode == 0 else None


def _executable_at_base(workcopy: WorkCopy, path: str) -> bool | None:
    """Executable bit of the file at the base commit, None if it did not exist."""
    line = _git_bytes(workcopy, "ls-tree", workcopy.base, "--", path) or b""
    return line[:6] == b"100755" if line else None


class Docs(TaskHandler):
    type = TaskType.DOCS
    on_code = True
    final_state_ok = State.NEEDS_REVIEW

    def problems(self, c: Task) -> str:
        if not c.folder or not Path(c.folder).expanduser().is_dir():
            return f"the project folder does not exist: {c.folder or '(empty)'}"
        if not c.instructions.strip():
            return "the instructions do not say which module or folder to document"
        return ""

    def prompt(self, c: Task, work: Path, output_language: str = "English") -> str:
        return f"""Task: {c.title}

Add the documentation that is missing, following this request:
{c.instructions.strip()}

How to proceed:
1. Read the module or folder named above and the documentation that already exists (to imitate its
   style and language; if there is none to imitate, write in {output_language}).
2. Add the missing docstrings to modules, classes and functions: they say what the code does, the
   parameters and the return value, without repeating the name. If the request mentions the README,
   add or complete the missing sections in Markdown.
3. Describe only what the code really does: read it before writing about it.

Specific rules:
- You may change ONLY comments, docstrings and Markdown files (.md). The automatic check compares
  the code before and after: if even one statement, name or value changes, the task fails.
- Do not touch the code, not even to fix a defect or the formatting: if you find a defect,
  say so in the final answer.
- Do not delete existing docstrings or files. Do not create files other than .md ones.
- A docstring is the FIRST statement of the module, class or function, between triple quotes.

{RULES}
"""

    def check(self, c: Task, work: Path, workcopy: WorkCopy) -> tuple[bool, str]:
        state = workcopy.file_status()
        if not state:
            return False, "no file created or modified"
        deleted = [f for f, s in state.items() if s == "D"]
        if deleted:
            return False, "it deleted files: " + ", ".join(deleted[:5])
        foreign = [f for f, s in state.items() if not f.lower().endswith(EXTENSIONS) or s not in "AM"]
        if foreign:
            return False, "it touched files that are not .py or .md: " + ", ".join(foreign[:5])
        new_docstrings = new_md_lines = 0
        for f in state:
            p = Path(work) / f
            if p.is_symlink() or not p.is_file():
                return False, f"{f} is no longer a regular file"
            before = _git_bytes(workcopy, "show", f"{workcopy.base}:{f}")
            was_executable = _executable_at_base(workcopy, f)
            if bool(p.stat().st_mode & 0o111) != bool(was_executable):
                return False, f"it changed the executable permission of {f}"
            after = p.read_bytes()
            if f.lower().endswith(".md"):
                new_md_lines += count_new_md_lines((before or b"").decode("utf-8", "replace"), after.decode("utf-8", "replace"))
                continue
            try:
                tree_after, docs_after = analyse(after)
            except (SyntaxError, ValueError) as e:
                return False, f"{f} is no longer valid Python: {e}"
            try:
                tree_before, docs_before = analyse(before or b"")
            except (SyntaxError, ValueError):
                return False, f"{f} was not valid Python to begin with: the code cannot be compared"
            if tree_before != tree_after:
                return False, (f"the code of {f} changed" if before is not None else
                               f"the new file {f} contains code") + ": only comments and docstrings are allowed"
            if special_lines(before or b"") != special_lines(after) and before is not None:
                return False, f"it changed the special first line (shebang or encoding) of {f}"
            removed = sum(1 for a, b in zip(docs_before, docs_after) if a is not None and b is None)
            if removed:
                return False, f"it removed {removed} existing docstrings from {f}"
            new_docstrings += sum(1 for a, b in zip(docs_before, docs_after) if a is None and b and b.strip())
        if not new_docstrings and new_md_lines < MD_LINES_MIN:
            return False, (f"no new docstring and only {new_md_lines} new Markdown lines "
                           f"(at least {MD_LINES_MIN} are needed)")
        return True, (f"{new_docstrings} new docstrings and {new_md_lines} new Markdown lines in {len(state)} files "
                      f"({', '.join(list(state)[:4])}); the code is identical to before. To review on branch {workcopy.branch}.")


register(Docs())
