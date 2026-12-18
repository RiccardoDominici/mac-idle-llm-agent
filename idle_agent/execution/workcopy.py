"""Working copy of a task (docs/design.md §5): never the original project.

- code tasks (tests, docs) on a git repo: a git worktree in cfg.work_dir/<id>/work on a new branch
  `idle-agent/<id>-<slug>` created from HEAD (uncommitted changes of the original are NOT included);
- everything else: an empty directory cfg.work_dir/<id>/work; inputs are only read.
  A type may then fill it through its `populate` hook: generic copies its starting folder there (seed.py).

Nothing is ever deleted. A new copy for the same task (a retry after a failed check, or the copy
was deleted by hand) gets the first free name: work-2 / branch …-2, and so on. An interrupted
attempt resumes in its copy, and so does a retry of a type with `continue_after_failed_check`.

Every git command on the worktree passes --git-dir/--work-tree explicitly and disables hooks and
fsmonitor: the `.git` file inside the worktree is writable by the model and must not be trusted.
"""
from __future__ import annotations

import dataclasses
import re
import subprocess
import unicodedata
from pathlib import Path

from idle_agent.config import Config
from idle_agent.model import Task

SAFE_GIT = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")
AUTHOR = ("-c", "user.name=idle-agent", "-c", "user.email=idle-agent@localhost")
IN_PROGRESS_MARKERS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply")
IGNORED = re.compile(r"(^|/)(__pycache__|\.pytest_cache|\.mypy_cache|\.ruff_cache)(/|$)|\.py[co]$|(^|/)\.DS_Store$")


class WorkCopyError(Exception):
    """The working copy cannot be prepared; the message goes in the task's outcome."""


def _git(args: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", *SAFE_GIT, *args], cwd=str(cwd) if cwd else None,
                       capture_output=True, text=True, errors="replace")
    if check and r.returncode != 0:
        raise WorkCopyError(f"git {' '.join(args[:3])}: {r.stderr.strip()[:300]}")
    return r


def slug(title: str, length: int = 30) -> str:
    s = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:length].strip("-")
    return s or "task"


def git_root(folder: str) -> Path | None:
    p = Path(folder).expanduser() if folder else None
    if not p or not p.is_dir():
        return None
    r = _git(["rev-parse", "--show-toplevel"], cwd=p, check=False)
    return Path(r.stdout.strip()) if r.returncode == 0 and r.stdout.strip() else None


@dataclasses.dataclass
class WorkCopy:
    id: str
    root: Path                    # cfg.work_dir/<id>
    work: Path                      # where the harness runs
    git: bool = False
    repo: Path | None = None        # original repository (never written, except its .git metadata)
    gitdir: Path | None = None      # <repo>/.git/worktrees/<name>
    branch: str = ""
    base: str = ""                  # commit the branch started from
    profile: Path | None = None     # sandbox profile of this run, set by the executor

    def _g(self, *args: str, check: bool = True) -> subprocess.CompletedProcess:
        assert self.git
        return _git([f"--git-dir={self.gitdir}", f"--work-tree={self.work}", *args], cwd=self.work, check=check)

    def file_status(self) -> dict[str, str]:
        """Path → 'A' (new), 'M' (modified), 'D' (deleted), … versus the base commit: committed,
        uncommitted and untracked changes together. Caches and bytecode are ignored."""
        if not self.git:
            return {str(p.relative_to(self.work)): "A" for p in sorted(self.work.rglob("*"))
                    if p.is_file() and not IGNORED.search(str(p.relative_to(self.work)))}
        outcome: dict[str, str] = {}
        parts = self._g("diff", "--name-status", "--no-renames", "-z", self.base).stdout.split("\0")
        for st, name in zip(parts[0::2], parts[1::2]):
            outcome[name] = st[:1]
        for name in self._g("ls-files", "--others", "--exclude-standard", "-z").stdout.split("\0"):
            if name:
                outcome[name] = "A"
        return {n: s for n, s in sorted(outcome.items()) if not IGNORED.search(n)}

    def base_content(self, path: str) -> str | None:
        """Content of a file at the base commit, None if it did not exist."""
        r = self._g("show", f"{self.base}:{path}", check=False)
        return r.stdout if r.returncode == 0 else None

    def commit(self, file: list[str], message: str) -> str:
        """Commit the given files on the task branch (only the executor does this, after the check:
        the harness cannot, the repository's .git is read-only in the sandbox). Returns the commit id."""
        self._g("add", "--", *file)
        self._g(*AUTHOR, "commit", "--no-verify", "-m", message, "--", *file)
        return self._g("rev-parse", "HEAD").stdout.strip()

    def describe_result(self, file_output: str = "") -> str:
        """What goes in the task's result field: the branch, or the output file path."""
        if self.git:
            return f"branch {self.branch} in {self.repo}"
        return str(self.work / file_output) if file_output else str(self.work)


def _first_free(root: Path, branch_base: str, repo: Path | None) -> tuple[Path, str]:
    for n in range(1, 1000):
        suffix = "" if n == 1 else f"-{n}"
        work, branch = root / f"work{suffix}", f"{branch_base}{suffix}"
        if work.exists():
            continue
        if repo and _git(["show-ref", "--verify", "--quiet", f"refs/heads/{branch}"], cwd=repo, check=False).returncode == 0:
            continue
        return work, branch
    raise WorkCopyError("too many working copies for this task")


def prepare(c: Task, cfg: Config, on_code: bool) -> WorkCopy:
    root = Path(cfg.work_dir) / c.id
    root.mkdir(parents=True, exist_ok=True)
    if not on_code:
        work, _ = _first_free(root, "", None)
        work.mkdir()
        return WorkCopy(c.id, root, work.resolve())
    repo = git_root(c.folder)
    if repo is None:
        raise WorkCopyError(f"the folder is not a git repository: {c.folder or '(empty)'}")
    base = _git(["rev-parse", "--verify", "--quiet", "HEAD^{commit}"], cwd=repo, check=False).stdout.strip()
    if not base:
        raise WorkCopyError("the repository has no commits yet")
    gitdir = Path(_git(["rev-parse", "--absolute-git-dir"], cwd=repo).stdout.strip())
    if any((gitdir / n).exists() for n in IN_PROGRESS_MARKERS):
        raise WorkCopyError("the repository has a merge or a rebase in progress: leaving it alone")
    work, branch = _first_free(root, f"idle-agent/{c.id}-{slug(c.title)}", repo)
    _git(["worktree", "add", "-b", branch, str(work), base], cwd=repo)
    work = work.resolve()
    wt_gitdir = Path(_git(["rev-parse", "--absolute-git-dir"], cwd=work).stdout.strip())
    return WorkCopy(c.id, root, work, True, repo, wt_gitdir, branch, base)
