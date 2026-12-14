"""The folders and files a proactive task works on (docs/design.md §6): configuration entries are
plain paths or glob patterns, expanded when the tasks are scheduled.

Pattern syntax, one path segment at a time: `*`, `?` and `[...]` as in the shell; `**` stands for
zero to GLOB_DEPTH folders. A wildcard never enters a hidden folder or one of PRUNED (dependencies,
build output, virtual environments, `.git`), and never follows a symbolic link to a folder; a
segment written out literally (`.claude`) is taken as it is. Nothing here writes anything.
"""
from __future__ import annotations

import fnmatch
import os
from pathlib import Path

GLOB_DEPTH = 3                    # folders a `**` may stand for
MATCH_MAX = 2000                  # a pattern matching more than this is a mistake, not a list of sources
INDEX_NAME = "MEMORY.md"          # the index of a folder of notes: readable, never counted as a note
PRUNED = frozenset({"node_modules", "venv", "env", "build", "dist", "target", "out", "vendor", "Pods",
                    "DerivedData", "site-packages", "__pycache__", "bower_components"})
_WILD = frozenset("*?[")


def has_wildcard(text: str) -> bool:
    return any(ch in _WILD for ch in text)


def _subfolders(folder: Path) -> list[Path]:
    """The folders a wildcard may enter, sorted: no hidden ones, no pruned ones, no symlinks."""
    try:
        with os.scandir(folder) as it:
            return sorted(Path(e.path) for e in it
                          if not e.name.startswith(".") and e.name not in PRUNED
                          and e.is_dir(follow_symlinks=False))
    except OSError:
        return []


def _children(folder: Path, pattern: str) -> list[Path]:
    """Entries of `folder` whose name matches one wildcard segment (files and folders alike)."""
    try:
        with os.scandir(folder) as it:
            return sorted(Path(e.path) for e in it
                          if not e.name.startswith(".") and e.name not in PRUNED
                          and fnmatch.fnmatchcase(e.name, pattern))
    except OSError:
        return []


def _walk(base: Path, parts: tuple[str, ...], found: list[Path]) -> None:
    if len(found) >= MATCH_MAX:
        return
    if not parts:
        if os.path.lexists(base):
            found.append(base)
        return
    head, rest = parts[0], parts[1:]
    if head == "**":
        level = [base]
        for _ in range(GLOB_DEPTH + 1):
            for folder in level:
                _walk(folder, rest, found)
            level = [sub for folder in level for sub in _subfolders(folder)]
    elif has_wildcard(head):
        for child in _children(base, head):
            _walk(child, rest, found)
    else:
        _walk(base / head, rest, found)


def expand(entry: str) -> list[Path]:
    """The existing paths one configuration entry stands for, sorted and without repetitions."""
    text = os.path.expanduser(str(entry).strip())
    if not text:
        return []
    p = Path(text)
    if not has_wildcard(text):
        return [p] if p.exists() else []
    if not p.is_absolute():
        return []                                  # a relative pattern has no folder to start from
    found: list[Path] = []
    _walk(Path(p.anchor), p.parts[1:], found)
    return sorted(dict.fromkeys(found))


def _unique(paths: list[Path]) -> list[Path]:
    """First occurrence of every real file or folder: a link to something already listed is dropped."""
    seen: set[Path] = set()
    out: list[Path] = []
    for p in paths:
        try:
            real = p.resolve()
        except OSError:
            continue
        if real not in seen:
            seen.add(real)
            out.append(p)
    return out


def note_files(folder: Path) -> list[Path]:
    """The Markdown files of a folder of notes, sorted; hidden files and folders are skipped."""
    try:
        return sorted(p for p in folder.rglob("*")
                      if p.suffix.lower() == ".md" and p.is_file()
                      and not any(x.startswith(".") for x in p.relative_to(folder).parts))
    except OSError:
        return []


def note_count(folder: Path) -> int:
    """How many notes a folder holds, its index (MEMORY.md at the top) not counted."""
    return sum(1 for p in note_files(folder) if p.relative_to(folder).as_posix() != INDEX_NAME)


def memory_sources(entries, notes_min: int = 2) -> list[Path]:
    """What the `memory` type can work on among the configured entries: folders with at least
    `notes_min` notes, and single Markdown files (a project's AGENTS.md or CLAUDE.md)."""
    out: list[Path] = []
    for entry in entries or []:
        for p in expand(entry):
            if p.is_dir():
                if note_count(p) >= notes_min:
                    out.append(p)
            elif p.is_file() and p.suffix.lower() == ".md":
                out.append(p)
    return _unique(out)


def folder_sources(entries) -> list[Path]:
    """The folders among the configured entries (what the `cleanup` type inspects)."""
    return _unique([p for entry in entries or [] for p in expand(entry) if p.is_dir()])


def label(path: Path) -> str:
    """Short name of a source for a task title: its last two parts, three when the parent is a
    hidden folder (`project/.claude/CLAUDE.md`), so that different projects never share a label."""
    parts = Path(path).parts
    n = 3 if len(parts) >= 3 and parts[-2].startswith(".") else 2
    return "/".join(parts[-n:])
