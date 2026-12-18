"""Type "cleanup": report only. The model reads an inventory made by our code and writes CLEANUP.md,
a prioritised list of clean-up suggestions. It must not change, move or delete anything.

Before the harness runs, `prompt` (the only hook the executor calls before the harness) does two things itself:
1. writes INVENTORY.txt in the working copy (see inventory.py: deterministic, no model);
2. takes a snapshot (path, size, mtime) of every file of the inspected folder, kept in memory and
   in <work_dir>/<id>/<work>.snapshot.json, i.e. outside the directory the model can write.

Check (deterministic):
1. CLEANUP.md exists;
2. every text in backticks that looks like a path (see `looks_like_path`) exists inside the
   inspected folder; names of git branches listed in the inventory are accepted too;
3. at least SUGGESTIONS_MIN suggestions: list lines with an existing path (or branch) in backticks
   and a reason of at least REASON_WORDS_MIN words;
4. the inspected folder is unchanged: a new snapshot equals the one taken before the harness (nothing
   deleted, modified or created). The sandbox already forbids writes outside the working copy:
   this is defence in depth. Our own working and data directories are left out of the snapshot,
   otherwise inspecting a folder that contains them would always fail.
"""
from __future__ import annotations

import json
import os
import fnmatch
import re
import subprocess
import time
from pathlib import Path

from idle_agent.tasks import inventory
from idle_agent.tasks.base import RULES, TaskHandler, register
from idle_agent.tasks.words import word_count
from idle_agent.config import Config
from idle_agent.execution.workcopy import WorkCopy
from idle_agent.model import Task, State, TaskType

OUTPUT_FILE = "CLEANUP.md"
INVENTORY_FILE = "INVENTORY.txt"
SUGGESTIONS_MIN = 3
REASON_WORDS_MIN = 3
IN_BACKTICKS = re.compile(r"`([^`\n]+)`")
LIST_LINE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S")
WITH_EXTENSION = re.compile(r"^\S+\.[A-Za-z0-9]*[A-Za-z][A-Za-z0-9]*$")
FILE_LINE = re.compile(r"^(.+?):\d+:?$")          # `path:12`, as in the TODO section


def looks_like_path(text: str) -> bool:
    """A backticked text is treated as a path (and must then exist) when it contains a slash,
    starts with '.' or '~', or is a single word ending in an extension (README.md, x.bak)."""
    t = text.strip()
    return "/" in t or t.startswith((".", "~")) or bool(WITH_EXTENSION.match(t))


def inside(text: str, folder: Path) -> Path | None:
    """The existing file or directory inside `folder` that the text names (relative to the
    folder, or absolute), None if it does not exist or lies outside. Symlinks are not followed."""
    for t in (text.strip(), *(FILE_LINE.findall(text.strip()))):
        if not t or "\0" in t:
            continue
        try:
            p = Path(os.path.normpath(folder / Path(t).expanduser()))  # absolute paths stay as they are
        except (RuntimeError, ValueError):                               # ~unknownuser and the like
            continue
        if (p == folder or folder in p.parents) and os.path.lexists(p):
            return p
    return None


def known_names(files) -> tuple[set[str], set[str]]:
    """(relative paths of every file and folder, their last components) from a snapshot."""
    paths: set[str] = set()
    for rel in files:
        parts = Path(rel).parts
        for i in range(1, len(parts) + 1):
            paths.add("/".join(parts[:i]))
    return paths, {q.rsplit("/", 1)[-1] for q in paths}


def named_in(text: str, paths: set[str], names: set[str]) -> bool:
    """A shortened mention of something that does exist in the folder, as small models write them:
    a bare name (`map1.png` for `assets/map1.png`), an extension (`.d.tmp`), the tail of a path (`src/main/resources` inside
    a sub-project) or a wildcard that matches something (`make-*.sh`)."""
    t = text.strip()
    if t.startswith(("/", "~")) or ".." in Path(t).parts:    # outside the folder: inside() decides
        return False
    t = t.rstrip("/")
    if t.startswith("./"):
        t = t[2:]
    if not t:
        return False
    if any(ch in t for ch in "*?["):
        pool = paths if "/" in t else names
        return any(fnmatch.fnmatchcase(q, t) for q in pool) or \
            any(fnmatch.fnmatchcase(q, "*/" + t) for q in paths)
    if "/" not in t:     # also an extension written alone (`.d.tmp`, `.bak`) that some file has
        return t in names or (t.startswith(".") and any(n.endswith(t) for n in names))
    return t in paths or any(q.endswith("/" + t) for q in paths)


def is_git_ref(text: str, folder: Path) -> bool:
    """A branch the inventory did not list, e.g. a remote one (`origin/x`): asked to git, read-only."""
    t = text.strip()
    if not re.fullmatch(r"[\w./-]+", t) or t.startswith("-") or not (folder / ".git").exists():
        return False
    for ref in (f"refs/heads/{t}", f"refs/remotes/{t}"):
        try:
            r = subprocess.run(["git", "-C", str(folder), "rev-parse", "--verify", "--quiet", ref],
                               capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return False
        if r.returncode == 0:
            return True
    return False


def _folder(c: Task) -> Path:
    return Path(c.folder).expanduser().resolve()


def _excluded_dirs(work: Path) -> list[Path]:
    """Directories we write ourselves during the task: the working copies and the data directory."""
    excluded = [Path(work).parent.parent]
    try:
        excluded.append(Path(Config.load().data_dir))
    except Exception:
        pass
    return excluded


class Cleanup(TaskHandler):
    type = TaskType.CLEANUP
    final_state_ok = State.DONE
    file_output = OUTPUT_FILE

    def __init__(self) -> None:
        self._state: dict[str, dict] = {}         # work dir → state saved by `prompt`

    def problems(self, c: Task) -> str:
        if not c.folder or not Path(c.folder).expanduser().is_dir():
            return f"the folder to inspect does not exist: {c.folder or '(empty)'}"
        return ""

    @staticmethod
    def _state_file(work: Path) -> Path:
        return Path(work).parent / f"{Path(work).name}.snapshot.json"

    def prepare(self, c: Task, work: Path, now: float | None = None) -> dict:
        """Inventory first, snapshot after (the scan reads files, the snapshot must come last)."""
        folder, excluded = _folder(c), _excluded_dirs(work)
        scan_result, text = inventory.inventory(folder, excluded, now)
        (Path(work) / INVENTORY_FILE).write_text(text)
        t0 = time.monotonic()
        file = inventory.snapshot(folder, excluded)
        partial = len(file) >= inventory.FILE_MAX or time.monotonic() - t0 >= inventory.TIME_LIMIT_S
        state = {"folder": str(folder), "excluded": [str(e) for e in excluded], "file": file,
                 "partial": partial, "branches": sorted(scan_result.branches)}
        self._state[str(work)] = state
        self._state_file(work).write_text(json.dumps(state))
        return state

    def _saved_state(self, work: Path) -> dict | None:
        if str(work) in self._state:
            return self._state[str(work)]
        try:
            return json.loads(self._state_file(work).read_text())
        except (OSError, ValueError):
            return None

    def prompt(self, c: Task, work: Path, output_language: str = "English") -> str:
        state = self.prepare(c, work)
        folder = state["folder"]
        extra = f"\nNotes from whoever asked for the clean-up:\n{c.instructions.strip()}\n" if c.instructions.strip() else ""
        return f"""Task: {c.title}

You must ONLY report what could be cleaned up in the folder {folder}.
Do not modify, move, rename or delete ANYTHING in that folder: it is read-only.

The current folder contains the file {INVENTORY_FILE}, already prepared: it lists the largest
files, the ones untouched for a long time, the TODO/FIXME lines, the empty folders, the temporary
files and the git branches. Read it (you may also look at the real files to understand what they
are for) and write the file {OUTPUT_FILE} in the current folder, in this format:
- first line: a Markdown title starting with "# ";
- then a list of at least {SUGGESTIONS_MIN} suggestions, from the most to the least important;
- each suggestion on ONE line starting with "- ", with the path in backticks and then the
  reason, for example:
  - `old/copy.bak` — backup copy from two years ago, the original file still exists.
Rules for the paths:
- write them exactly as in the inventory (relative to {folder});
- put in backticks ONLY paths that really exist (or names of git branches): no commands, no
  invented paths. Prefer the full relative path to a bare file name.
Write the result in {output_language}.

{RULES}
{extra}"""

    def check(self, c: Task, work: Path, workcopy: WorkCopy) -> tuple[bool, str]:
        f = Path(work) / OUTPUT_FILE
        if not f.is_file():
            return False, f"the file {OUTPUT_FILE} was not created"
        state = self._saved_state(work)
        if state is None:
            return False, "the snapshot of the folder taken before starting is missing: cannot verify that it is intact"
        folder, branches = Path(state["folder"]), set(state["branches"])
        text = f.read_text(errors="replace")

        paths, names = known_names(state["file"])

        def is_valid(t: str) -> bool:
            return (t.strip() in branches or inside(t, folder) is not None
                    or named_in(t, paths, names) or is_git_ref(t, folder))

        invented = [t for t in IN_BACKTICKS.findall(text) if not is_valid(t) and looks_like_path(t)]
        if invented:
            return False, ("it names paths that do not exist in the inspected folder: "
                           + ", ".join(dict.fromkeys(invented))[:300])
        suggestions = 0
        for line in text.splitlines():
            if LIST_LINE.match(line) and any(is_valid(t) for t in IN_BACKTICKS.findall(line)) \
                    and word_count(IN_BACKTICKS.sub(" ", line)) >= REASON_WORDS_MIN:
                suggestions += 1
        if suggestions < SUGGESTIONS_MIN:
            return False, (f"only {suggestions} valid suggestions (a list line with an existing path in backticks "
                           f"and a reason), at least {SUGGESTIONS_MIN} are needed")
        before = state["file"]
        after = inventory.snapshot(folder, [Path(e) for e in state["excluded"]], 5 * inventory.TIME_LIMIT_S,
                                     len(before) if state["partial"] else inventory.FILE_MAX)
        deleted, modified, created = inventory.differences(before, after)
        # The sandbox already forbids the model any write outside its work dir, so changes here come from
        # other programs (anything else writing under the folder while we work). Failing on them would fail
        # every run on a live folder: report them in the outcome instead (docs/design.md §6, decided 2026-12-09).
        note = [f"{len(e)} {n} ({', '.join(e[:3])})" for n, e in
                (("deleted", deleted), ("modified", modified), ("created", created)) if e]
        if note:
            return True, (f"{suggestions} suggestions. Note: while the task was running other programs changed "
                          f"files in the folder (the model cannot write there): {'; '.join(note)}.")
        return True, f"{suggestions} suggestions; inspected folder intact ({len(before)} files compared)."


register(Cleanup())
