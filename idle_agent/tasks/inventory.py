"""Deterministic inventory and snapshot of a folder (used by the cleanup type). No model involved.

`scan` walks the folder once (sorted, symlinks not followed) and `inventory_text` turns the
result into INVENTORY.txt:
- the largest LARGEST_FILES_N files;
- files not modified for more than STALE_DAYS days;
- TODO/FIXME lines of small text files;
- empty directories;
- leftovers: *.bak, *.tmp, .DS_Store;
- if the folder is the root of a git repository: local branches already merged into HEAD and
  branches whose last commit is older than STALE_DAYS days (read-only git commands).
Skipped: .git, node_modules, .venv and the directories given in `excluded` (our own working and
data directories). Caps: TIME_LIMIT_S seconds, FILE_MAX files, ENTRIES_MAX lines per section.
Secrets are never opened: `.env*` files and the paths in sandbox.secret_paths() are listed by name and
size like any other file, but their content is not read (the scanner runs outside the sandbox).

`snapshot` is the (size, mtime) of every file, used to prove the folder was not touched.
"""
from __future__ import annotations

import dataclasses
import fnmatch
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Iterable, Iterator

from idle_agent.execution.workcopy import SAFE_GIT
from idle_agent.execution.sandbox import secret_paths

SKIP = {".git", "node_modules", ".venv"}
LARGEST_FILES_N = 30
STALE_DAYS = 180
TIME_LIMIT_S = 60.0
FILE_MAX = 200_000
ENTRIES_MAX = 200                     # lines per section
LINE_MAX = 160                     # characters of a TODO line
TEXT_BYTES_MAX = 1_000_000
LEFTOVERS = ("*.bak", "*.tmp", ".DS_Store")
TEXT_EXTENSIONS = {".md", ".txt", ".rst", ".py", ".js", ".ts", ".tsx", ".jsx", ".swift", ".sh", ".c",
                    ".h", ".cpp", ".rs", ".go", ".java", ".rb", ".html", ".css", ".toml", ".yaml",
                    ".yml", ".cfg", ".ini", ".sql", ".tmpl"}
TODO_RE = re.compile(r"\b(TODO|FIXME)\b")
SECRET_NAME = re.compile(r"^\.env(\..*)?$")
GIT_TIMEOUT_S = 15


@dataclasses.dataclass
class Scan:
    folder: Path
    file: list[tuple[str, int, float]] = dataclasses.field(default_factory=list)   # (rel, size, mtime)
    empty_dirs: list[str] = dataclasses.field(default_factory=list)
    todo: list[str] = dataclasses.field(default_factory=list)                   # "rel:line: text"
    merged_branches: list[str] = dataclasses.field(default_factory=list)
    stale_branches: list[tuple[str, int]] = dataclasses.field(default_factory=list)    # (branch, days)
    truncated: str = ""             # why the scan stopped early, empty if complete

    @property
    def branches(self) -> set[str]:
        return set(self.merged_branches) | {r for r, _ in self.stale_branches}


def _excluded(p: Path, excluded: Iterable[Path]) -> bool:
    return any(p == e or e in p.parents for e in excluded)


def _walk(folder: Path, excluded: tuple[Path, ...], skip: set[str]) -> Iterator[tuple[str, list[str], list[tuple[str, os.stat_result]]]]:
    """Sorted walk without following symlinks: yields (relative dir, sub-directories, [(file, lstat)])."""
    stack = [folder]
    while stack:
        d = stack.pop()
        try:
            entries = sorted(os.scandir(d), key=lambda v: v.name)
        except OSError:
            continue
        subdirs, file = [], []
        for v in entries:
            p = Path(v.path)
            if v.is_dir(follow_symlinks=False):
                if v.name not in skip and not _excluded(p, excluded):
                    subdirs.append(v.name)
            else:
                try:
                    file.append((v.name, v.stat(follow_symlinks=False)))
                except OSError:
                    continue
        rel = "" if d == folder else str(d.relative_to(folder))
        yield rel, subdirs, file
        stack.extend(d / s for s in reversed(subdirs))       # depth-first, alphabetical


def _resolve(excluded: Iterable[Path]) -> tuple[Path, ...]:
    return tuple(Path(e).expanduser().resolve() for e in excluded)


def snapshot(folder: Path, excluded: Iterable[Path] = (), limit_s: float = TIME_LIMIT_S,
               file_max: int = FILE_MAX) -> dict[str, list]:
    """{relative path: [size, mtime_ns]} of every file (also inside .git and node_modules; only
    `excluded` are skipped), in a fixed order, at most file_max entries and limit_s seconds.
    A second call with file_max = len(first result) looks at the same files."""
    folder = Path(folder).expanduser().resolve()
    outcome: dict[str, list] = {}
    end = time.monotonic() + limit_s
    for rel, _, file in _walk(folder, _resolve(excluded), set()):
        for name, st in file:
            if len(outcome) >= file_max or time.monotonic() > end:
                return outcome
            outcome[os.path.join(rel, name)] = [st.st_size, st.st_mtime_ns]
    return outcome


def differences(before: dict[str, list], after: dict[str, list]) -> tuple[list[str], list[str], list[str]]:
    """(deleted, modified, created) paths between two snapshots."""
    deleted = sorted(set(before) - set(after))
    created = sorted(set(after) - set(before))
    modified = sorted(p for p in before if p in after and list(before[p]) != list(after[p]))
    return deleted, modified, created


def _readable(p: Path, name: str, size: int, forbidden: tuple[Path, ...]) -> bool:
    return (p.suffix.lower() in TEXT_EXTENSIONS and size <= TEXT_BYTES_MAX
            and not SECRET_NAME.match(name) and not _excluded(p, forbidden))


def _todo_lines(p: Path, rel: str, remaining: int) -> list[str]:
    try:
        text = p.read_bytes().decode("utf-8", "replace")
    except OSError:
        return []
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        if len(found) >= remaining:
            break
        if TODO_RE.search(line):
            found.append(f"{rel}:{n}: {' '.join(line.split())[:LINE_MAX]}")
    return found


def _git(folder: Path, *args: str) -> str | None:
    try:
        r = subprocess.run(["git", *SAFE_GIT, "--no-optional-locks", *args], cwd=str(folder),
                           capture_output=True, text=True, errors="replace", timeout=GIT_TIMEOUT_S)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout if r.returncode == 0 else None


def git_branches(folder: Path, now: float) -> tuple[list[str], list[tuple[str, int]]]:
    """(branches merged into HEAD, [(branch, days since last commit)] older than STALE_DAYS).
    Only when `folder` is the root of a repository; the current branch is never listed.
    Read-only commands: nothing in .git is written."""
    if not (folder / ".git").exists():
        return [], []
    current = (_git(folder, "symbolic-ref", "--quiet", "--short", "HEAD") or "").strip()
    merged = _git(folder, "for-each-ref", "--merged", "HEAD", "--format=%(refname:short)", "refs/heads")
    all_refs = _git(folder, "for-each-ref", "--format=%(committerdate:unix) %(refname:short)", "refs/heads")
    merged_branches = sorted(r for r in (merged or "").split("\n") if r and r != current)
    stale = []
    for line in (all_refs or "").splitlines():
        when, _, name = line.partition(" ")
        if name and name != current and when.isdigit():
            days = int((now - int(when)) // 86400)
            if days > STALE_DAYS:
                stale.append((name, days))
    return merged_branches[:ENTRIES_MAX], sorted(stale, key=lambda v: (-v[1], v[0]))[:ENTRIES_MAX]


def scan(folder: Path, excluded: Iterable[Path] = (), limit_s: float = TIME_LIMIT_S,
         file_max: int = FILE_MAX) -> Scan:
    folder = Path(folder).expanduser().resolve()
    s = Scan(folder)
    forbidden = _resolve(secret_paths())
    end = time.monotonic() + limit_s
    for rel, subdirs, file in _walk(folder, _resolve(excluded), SKIP):
        if time.monotonic() > end:
            s.truncated = f"limit of {limit_s:.0f} seconds reached"
            break
        if len(s.file) + len(file) > file_max:
            s.truncated = f"limit of {file_max} files reached"
            break
        if rel and not subdirs and not file and not any(True for _ in os.scandir(folder / rel)):
            s.empty_dirs.append(rel)       # really empty: no skipped or excluded directory inside either
        for name, st in file:
            r = os.path.join(rel, name)
            s.file.append((r, st.st_size, st.st_mtime))
            p = folder / r
            if len(s.todo) < ENTRIES_MAX and not p.is_symlink() and _readable(p, name, st.st_size, forbidden):
                s.todo += _todo_lines(p, r, ENTRIES_MAX - len(s.todo))
    return s


def _size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def _section(title: str, lines: list[str], total: int | None = None) -> list[str]:
    total = len(lines) if total is None else total
    out = ["", f"## {title} ({total})"]
    out += lines[:ENTRIES_MAX] or ["(none)"]
    if total > min(len(lines), ENTRIES_MAX):
        out.append(f"… and {total - min(len(lines), ENTRIES_MAX)} more not listed")
    return out


def inventory_text(s: Scan, now: float | None = None) -> str:
    """INVENTORY.txt: the same folder state always gives the same text (apart from the ages,
    computed from `now`). Paths are relative to the inspected folder."""
    now = time.time() if now is None else now
    out = [f"INVENTORY of {s.folder}",
           f"Files examined: {len(s.file)} (folders {', '.join(sorted(SKIP))} excluded). "
           f"All paths are relative to {s.folder}."]
    if s.truncated:
        out.append(f"WARNING: partial inventory, {s.truncated}.")
    largest = sorted(s.file, key=lambda f: (-f[1], f[0]))[:LARGEST_FILES_N]
    out += _section(f"Largest files (first {LARGEST_FILES_N})", [f"{_size(d)}\t{r}" for r, d, _ in largest])
    stale = sorted((f for f in s.file if now - f[2] > STALE_DAYS * 86400), key=lambda f: (f[2], f[0]))
    out += _section(f"Files not modified for more than {STALE_DAYS} days",
                    [f"{int((now - m) // 86400)} days\t{r}" for r, _, m in stale[:ENTRIES_MAX]], len(stale))
    out += _section("TODO/FIXME lines (path:line: text)", s.todo)
    out += _section("Empty folders", s.empty_dirs)
    leftovers = [r for r, _, _ in s.file if any(fnmatch.fnmatch(os.path.basename(r), m) for m in LEFTOVERS)]
    out += _section("Temporary or leftover files (*.bak, *.tmp, .DS_Store)", leftovers)
    if (s.folder / ".git").exists():
        out += _section("Git branches already merged into the current branch", s.merged_branches)
        out += _section(f"Git branches with no commits for more than {STALE_DAYS} days",
                        [f"{g} days\t{r}" for r, g in s.stale_branches])
    return "\n".join(out) + "\n"


def inventory(folder: Path, excluded: Iterable[Path] = (), now: float | None = None,
               limit_s: float = TIME_LIMIT_S) -> tuple[Scan, str]:
    now = time.time() if now is None else now
    s = scan(folder, excluded, limit_s)
    s.merged_branches, s.stale_branches = git_branches(s.folder, now)
    return s, inventory_text(s, now)
