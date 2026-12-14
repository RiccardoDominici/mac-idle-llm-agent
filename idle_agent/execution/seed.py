"""Starting point of a workspace the model owns (type "generic"): a COPY of a folder, never the folder.

The copy is made by the agent, outside the sandbox, so it must not move anything the sandbox hides
into a place the model can read:
- a source that is inside, or contains, a path of the sandbox's deny list (or the agent's own
  working and data directories) is refused;
- symbolic links are copied as links, never followed: a link that points outside the folder still
  points there, where the sandbox decides.

What is not copied: the directories named in SKIPPED_DIRS at any depth (dependencies, virtualenvs,
caches, build outputs: the model reinstalls or rebuilds them), `.DS_Store`, sockets and pipes, and a
`.git` that is a file (a worktree or a submodule: it only points into another repository). A `.git`
directory IS copied, whole, so the model can use git in its copy; its remotes and credential helpers
are removed, so a push has nowhere to go.

Exception: when the source is a git repository, a directory with one of those names that holds
TRACKED files is source, not output (a `build/` of scripts, a committed `dist/`), and is copied.
Otherwise its files would show as deleted in the copy and the model's first `git add -A` would
commit the deletions. `tracked_dirs` asks git on the original, read-only (`ls-files`).
A tool folder of a previous generic task (toolenv.TOOLS_DIR) is never copied: the new task gets its own.

A source larger than COPY_MAX_BYTES (after the skips) is refused before anything is copied.

`manifest` is the [size, mtime_ns] of every file of a workspace, leaving out what does not count as
work (`.git`, SKIPPED_DIRS, the tool folder): the check of the type compares two of them.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Iterable, Iterator

from idle_agent.execution.toolenv import TOOLS_DIR
from idle_agent.execution.workcopy import SAFE_GIT, WorkCopyError

COPY_MAX_BYTES = 2 * 1024 ** 3
SKIPPED_DIRS = frozenset({
    "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    ".tox", "build", "dist", "target", ".next", ".gradle", ".build", "DerivedData"})
SKIPPED_FILES = frozenset({".DS_Store"})


def _inside(p: Path, of: Path) -> bool:
    return p == of or of in p.parents


def refusal(source: Path, forbidden: Iterable[Path]) -> str:
    """Why this folder may not be copied ("" if it may): it is inside, or contains, a forbidden path."""
    source = source.resolve()
    for f in forbidden:
        f = Path(f).expanduser().resolve()
        if _inside(source, f):
            return f"the folder is inside {f}, which the model must not read"
        if _inside(f, source):
            return f"the folder contains {f}, which the model must not read: choose a project folder, not a parent of it"
    return ""


def tracked_dirs(source: Path) -> frozenset[str]:
    """Relative paths of the SKIPPED_DIRS-named directories of a git repository that hold tracked
    files. Empty when `source` is not the root of a repository (or git fails): then names decide."""
    gitdir = Path(source) / ".git"
    if not gitdir.is_dir():
        return frozenset()
    kept: set[str] = set()
    r = subprocess.run(["git", *SAFE_GIT, f"--git-dir={gitdir}", f"--work-tree={source}", "ls-files", "-z"],
                       cwd=str(source), capture_output=True, text=True, errors="replace")
    for name in (r.stdout if r.returncode == 0 else "").split("\0"):
        parts = Path(name).parts[:-1]
        kept.update(str(Path(*parts[:i + 1])) for i, part in enumerate(parts) if part in SKIPPED_DIRS)
    return frozenset(kept)


def _entries(folder: Path, skip_names: frozenset[str] = frozenset(),
             keep: frozenset[str] = frozenset()) -> Iterator[tuple[os.DirEntry, bool]]:
    """Every entry to keep under `folder`, as (entry, is a directory to walk into), parents first.
    `skip_names` are always skipped; a SKIPPED_DIRS name is skipped unless its relative path is in `keep`.
    Nothing is skipped by name inside a `.git` directory (a branch may be called `build`)."""
    stack = [(folder, False)]
    while stack:
        d, in_git = stack.pop()
        try:
            found = sorted(os.scandir(d), key=lambda e: e.name)
        except OSError:
            continue
        for e in found:
            try:
                mode = e.stat(follow_symlinks=False).st_mode
            except OSError:
                continue
            if stat.S_ISDIR(mode):
                if not in_git and (e.name in skip_names or (
                        e.name in SKIPPED_DIRS and os.path.relpath(e.path, folder) not in keep)):
                    continue
                yield e, True
                stack.append((Path(e.path), in_git or e.name == ".git"))
            elif stat.S_ISREG(mode) or stat.S_ISLNK(mode):
                if not in_git and (e.name in SKIPPED_FILES or (e.name == ".git" and stat.S_ISREG(mode))):
                    continue
                yield e, False


def measure(source: Path, limit: int = COPY_MAX_BYTES, keep: frozenset[str] = frozenset()) -> tuple[int, int]:
    """(bytes, files) the copy would take; stops counting as soon as `limit` is passed."""
    size = files = 0
    for e, is_dir in _entries(source, frozenset({TOOLS_DIR}), keep):
        if not is_dir:
            size += e.stat(follow_symlinks=False).st_size
            files += 1
            if size > limit:
                break
    return size, files


def _git(gitdir: Path, *args: str) -> str:
    r = subprocess.run(["git", *SAFE_GIT, f"--git-dir={gitdir}", *args], capture_output=True, text=True, errors="replace")
    return r.stdout if r.returncode == 0 else ""


def detach_git(work: Path) -> list[str]:
    """Remove every remote and credential helper from the copied repository; returns the remote names.
    Run only on a fresh copy, before the model has written anything in it: afterwards its `.git` is
    the model's and the agent never runs git on it again. Best effort: a prompt rule and the missing
    credentials are what really keep a push from happening."""
    gitdir = work / ".git"
    if not gitdir.is_dir():
        return []
    remotes = [r for r in _git(gitdir, "remote").split() if r]
    for r in remotes:
        _git(gitdir, "remote", "remove", r)
    _git(gitdir, "config", "--local", "--unset-all", "credential.helper")
    return remotes


def copy_folder(source: Path, work: Path, forbidden: Iterable[Path] = (), limit: int = COPY_MAX_BYTES) -> dict:
    """Copy `source` into the empty directory `work`. Returns {"bytes", "files", "remotes_removed", "kept"}
    (`kept`: the tracked directories copied although their name is in SKIPPED_DIRS).
    The copy is built next to `work` and renamed over it, so a crash never leaves a half copy
    looking like a workspace. Raises WorkCopyError with a message for the task's outcome."""
    source = Path(source).expanduser().resolve()
    if not source.is_dir():
        raise WorkCopyError(f"the folder to start from does not exist: {source}")
    why = refusal(source, forbidden)
    if why:
        raise WorkCopyError(why)
    keep = tracked_dirs(source)
    size, files = measure(source, limit, keep)
    if size > limit:
        raise WorkCopyError(f"the folder to start from is larger than {limit / 1024 ** 3:.0f} GB even without "
                            f"dependencies and build outputs ({source}): it is not copied")
    partial = work.parent / f"{work.name}.partial"
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir()
    try:
        for e, is_dir in _entries(source, frozenset({TOOLS_DIR}), keep):
            dest = partial / Path(e.path).relative_to(source)
            if is_dir:
                dest.mkdir()
            else:
                shutil.copy2(e.path, dest, follow_symlinks=False)
        os.rmdir(work)
        os.rename(partial, work)
    except OSError as err:
        shutil.rmtree(partial, ignore_errors=True)
        raise WorkCopyError(f"copying {source} failed: {err}") from err
    return {"bytes": size, "files": files, "remotes_removed": detach_git(work), "kept": sorted(keep)}


def manifest(work: Path, keep: Iterable[str] = ()) -> dict[str, list]:
    """{relative path: [size, mtime_ns]} of the files that count as work in a workspace
    (`keep`: as returned by copy_folder, the SKIPPED_DIRS-named directories that are source)."""
    work = Path(work)
    return {str(Path(e.path).relative_to(work)): [st.st_size, st.st_mtime_ns]
            for e, is_dir in _entries(work, frozenset({".git", TOOLS_DIR}), frozenset(keep)) if not is_dir
            for st in [e.stat(follow_symlinks=False)]}
