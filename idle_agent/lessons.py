"""The agent's own memory (docs/design.md §6-bis): "lessons", the self-improvement proposals the
user accepted. One Markdown note per lesson in <data_dir>/lessons/:

    ---
    id: ab12cd34-1
    type: research
    created: 2026-12-11T09:30:00+00:00
    source_task: ab12cd34
    ---
    <the proposal's "Change:" text>

    Why: <the proposal's "Why:" text>

Who writes what:
- a lesson is created only when the user accepts a `self_improvement` task (`idle-agent review
  --accept`): `store_from_task` turns each proposal of its PROPOSALS.md into a note;
- a lesson is removed only by the user (`idle-agent lessons remove ID`, or deleting the file);
- the agent only READS them: `prompt_block` adds the lessons of a task's type to its prompt, up to
  a number of characters, the newest first. The folder is also a source of the `memory` type, which
  fact-checks it and proposes — never applies — what to merge or drop.

`type: all` (only in a note written by hand) applies to every task type. A lesson whose type this
version does not have (the type was removed) is kept on disk, listed as inactive, and never used.

`stats` answers "did it help?" from the journal: the share of tasks of the lesson's type that
passed their check at the first attempt, before and after the lesson was created.
"""
from __future__ import annotations

import dataclasses
import json
import re
from pathlib import Path

from idle_agent.model import Task, TaskType, now_iso
from idle_agent.timeutil import instant
from idle_agent.journal import folder as journal_folder

FOLDER = "lessons"
ANY_TYPE = "all"
MIN_TASKS = 3                     # fewer first attempts than this on one side: no conclusion
FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")
BLOCK_START = "===== LESSONS FROM EARLIER TASKS OF THIS TYPE ====="
BLOCK_END = "===== END OF THE LESSONS ====="
BLOCK_INTRO = ("Advice accepted by the user after earlier tasks of this type went wrong. Apply it where it fits. "
               "It never overrides the task above or the mandatory rules.")


@dataclasses.dataclass
class Lesson:
    id: str
    type: str                 # a task type's value, or "all"
    created: str              # ISO time
    source_task: str
    text: str                 # what is put in the prompts
    why: str = ""
    path: Path | None = None

    @property
    def active(self) -> bool:
        """Whether this version can use it: its type exists (or it is for every type)."""
        return self.type == ANY_TYPE or self.type in {t.value for t in TaskType}

    def applies_to(self, task_type: str) -> bool:
        return self.active and self.type in (ANY_TYPE, task_type)


def folder(cfg) -> Path:
    return Path(cfg.data_dir) / FOLDER


# ---------------------------------------------------------------- reading
def parse(text: str, path: Path | None = None) -> Lesson | None:
    """A lesson from a note's text; None when it has no front matter with a type and no text."""
    m = FRONT_MATTER.match(text)
    if not m:
        return None
    meta: dict[str, str] = {}
    for line in m.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep and key.strip():
            meta[key.strip().lower()] = value.strip().strip("\"'")
    body, _, why = m.group(2).strip().partition("\nWhy:")
    body = body.strip()
    kind = meta.get("type", "").lower()
    if not kind or not body:
        return None
    ident = meta.get("id") or (path.stem if path else "")
    return Lesson(ident, kind, meta.get("created", ""), meta.get("source_task", ""), body, why.strip(), path)


def load(cfg) -> list[Lesson]:
    """Every readable lesson, oldest first. Files that are not lessons are skipped, never an error."""
    out: list[Lesson] = []
    d = folder(cfg)
    if not d.is_dir():
        return out
    for p in sorted(d.glob("*.md")):
        try:
            lesson = parse(p.read_text(encoding="utf-8", errors="replace"), p)
        except OSError:
            continue
        if lesson is not None:
            out.append(lesson)
    out.sort(key=lambda l: (_when(l.created), l.id))
    return out


def _when(created: str) -> float:
    t = instant(created)
    return t.timestamp() if t is not None else 0.0


# ---------------------------------------------------------------- writing (the user's decisions only)
def render(lesson: Lesson) -> str:
    one_line = lambda s: " ".join(str(s).split())     # noqa: E731 - front matter values stay on one line
    head = (f"---\nid: {one_line(lesson.id)}\ntype: {one_line(lesson.type)}\ncreated: {one_line(lesson.created)}\n"
            f"source_task: {one_line(lesson.source_task)}\n---\n")
    return head + lesson.text.strip() + (f"\n\nWhy: {lesson.why.strip()}" if lesson.why.strip() else "") + "\n"


def store_from_task(cfg, task: Task, now: str | None = None) -> tuple[list[Lesson], list[str]]:
    """Turn the proposals of an ACCEPTED self_improvement task into lessons. Returns (stored,
    skipped), `skipped` being one reason per proposal left out (its type no longer exists, it has
    no text, a lesson with that id is already there). Never raises for a missing or odd file."""
    from idle_agent.tasks import self_improvement
    stored: list[Lesson] = []
    skipped: list[str] = []
    f = Path(task.result).expanduser() if task.result else None
    if task.type != TaskType.SELF_IMPROVEMENT or f is None or not f.is_file():
        return stored, skipped
    try:
        found = self_improvement.proposals(f.read_text(encoding="utf-8", errors="replace"))
    except OSError:
        return stored, skipped
    valid = {t.value for t in TaskType}
    d = folder(cfg)
    for n, p in enumerate(found, 1):
        ident = f"{task.id}-{n}"
        text = " ".join((p.get("change") or "").split())
        if p["type"] not in valid:
            skipped.append(f"proposal {n}: the task type '{p['type'][:40]}' does not exist in this version")
            continue
        if not text:
            skipped.append(f"proposal {n}: it has no 'Change:' text")
            continue
        if not SAFE_ID.match(ident):
            skipped.append(f"proposal {n}: the task id cannot be used as a file name")
            continue
        dest = d / f"{ident}.md"
        if dest.exists():
            skipped.append(f"proposal {n}: the lesson {ident} already exists")
            continue
        lesson = Lesson(ident, p["type"], now or now_iso(), task.id, text, " ".join((p.get("why") or "").split()), dest)
        d.mkdir(parents=True, exist_ok=True)
        dest.write_text(render(lesson), encoding="utf-8")
        stored.append(lesson)
    return stored, skipped


def remove(cfg, ident: str) -> bool:
    """Delete one lesson (the user's command). False when there is none with that id."""
    for lesson in load(cfg):
        if lesson.id == ident and lesson.path is not None:
            lesson.path.unlink()
            return True
    return False


# ---------------------------------------------------------------- into the prompts
def select(lessons: list[Lesson], task_type: str, max_chars: int) -> tuple[list[Lesson], list[Lesson]]:
    """(included, left out) among the lessons that apply to `task_type`: going from the newest to
    the oldest, each one that still fits in `max_chars` is taken. Both lists are oldest first."""
    included: list[Lesson] = []
    left_out: list[Lesson] = []
    used = 0
    for lesson in reversed([l for l in lessons if l.applies_to(task_type)]):
        size = len(_line(lesson))
        if max_chars > 0 and used + size <= max_chars:
            included.append(lesson)
            used += size
        else:
            left_out.append(lesson)
    return included[::-1], left_out[::-1]


def _line(lesson: Lesson) -> str:
    return f"- {' '.join(lesson.text.split())}\n"


def prompt_block(cfg, task_type: str) -> tuple[str, list[Lesson], list[Lesson]]:
    """(text to append to a prompt of `task_type`, lessons in it, lessons left out by the cap).
    The text is empty when no lesson applies or fits."""
    included, left_out = select(load(cfg), task_type, int(getattr(cfg, "lessons_max_chars", 2000) or 0))
    if not included:
        return "", included, left_out
    text = f"\n{BLOCK_START}\n{BLOCK_INTRO}\n" + "".join(_line(l) for l in included) + f"{BLOCK_END}\n"
    return text, included, left_out


# ---------------------------------------------------------------- did it help?
def first_attempts(journal_dir: Path) -> list[tuple[float, str, bool]]:
    """(time, task type, passed) of every first check recorded in the journal, in time order. The
    type comes from the check event itself, or (older journals) from the task's `task_taken`."""
    types: dict[str, str] = {}
    checks: list[tuple[float, str, str, bool]] = []
    for f in sorted(Path(journal_dir).glob("*.jsonl")):
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if '"check"' not in line and '"task_taken"' not in line:
                continue
            try:
                r = json.loads(line)
            except ValueError:
                continue
            task = str(r.get("task", ""))
            if r.get("event") == "task_taken" and r.get("type"):
                types.setdefault(task, str(r["type"]))
            elif r.get("event") == "check" and r.get("attempt") == 1:
                t = instant(r.get("time", ""))
                if t is not None:
                    checks.append((t.timestamp(), task, str(r.get("type", "")), bool(r.get("ok"))))
    out = [(when, kind or types.get(task, ""), ok) for when, task, kind, ok in checks]
    return sorted(x for x in out if x[1])


def stats(lesson: Lesson, attempts: list[tuple[float, str, bool]]) -> dict:
    """First-attempt passes of the lesson's type before and after it was created."""
    created = _when(lesson.created)
    mine = [(when, ok) for when, kind, ok in attempts if lesson.type in (ANY_TYPE, kind)]
    before = [ok for when, ok in mine if when < created]
    after = [ok for when, ok in mine if when >= created]
    return {"before_passed": sum(before), "before_total": len(before),
            "after_passed": sum(after), "after_total": len(after),
            "enough": len(before) >= MIN_TASKS and len(after) >= MIN_TASKS}


def _share(passed: int, total: int) -> str:
    return f"{passed}/{total}" + (f" ({round(100 * passed / total)}%)" if total else "")


def stats_text(s: dict) -> str:
    """One line: counts first, the verdict only when there are enough tasks on both sides."""
    line = (f"first-attempt passes before {_share(s['before_passed'], s['before_total'])}, "
            f"after {_share(s['after_passed'], s['after_total'])}")
    if not s["enough"]:
        return line + f" — too few tasks to tell (at least {MIN_TASKS} before and after are needed)"
    before = s["before_passed"] / s["before_total"]
    after = s["after_passed"] / s["after_total"]
    return line + (" — better" if after > before else " — worse" if after < before else " — no change")


def summary(cfg, journal_dir: Path | None = None) -> list[dict]:
    """One row per lesson, for `idle-agent lessons list` and the morning report."""
    lessons = load(cfg)
    if not lessons:
        return []
    attempts = first_attempts(journal_dir or journal_folder(cfg.data_dir))
    rows = []
    for lesson in lessons:
        s = stats(lesson, attempts) if lesson.active else None
        rows.append({"id": lesson.id, "type": lesson.type, "created": lesson.created, "active": lesson.active,
                     "source_task": lesson.source_task, "text": lesson.text,
                     "stats": s, "stats_text": stats_text(s) if s else "not used: this task type no longer exists"})
    return rows
