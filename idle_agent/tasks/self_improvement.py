"""Type "self_improvement" (docs/design.md §6): reread the recent failures and PROPOSE better
instructions or limits for the task types that failed. It never applies anything: the result is a
file for the user to read (state "Needs review").

Two halves:
- our code (`collect`, `failures_text`, `prepare_input`) builds FAILURES.md from the queue
  and the journal, deterministically: the tasks of the last 14 days that ended "Failed" or needed
  more than one attempt, with type, outcome and the tail of their `check-*.txt`;
- the model reads that file and writes PROPOSALS.md.

The type hooks get neither the config nor the queue, so the input file is built by whoever creates
the task (idle_agent.proactive) and its path travels in `folder`; `prompt()` copies it into the
working copy as FAILURES.md. No file, or a file with no failures → `problems()` gives the reason
and the harness is not run.

Check (deterministic), against the ORIGINAL input file (the copy in the work dir is writable by the harness):
1. PROPOSALS.md exists;
2. at least one proposal = a `- Type: <type>` line followed by its `Change:` and `Why:` lines
   (the Italian labels `Tipo:`, `Modifica:`, `Perché:` are accepted too);
3. every Type is a valid task type;
4. every `Why:` line cites at least one task id, and every id it cites is in FAILURES.md.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import re
import shutil
from pathlib import Path

from idle_agent.queue.base import Queue
from idle_agent.tasks.base import RULES, TaskHandler, register
from idle_agent.tasks.words import word_count
from idle_agent.config import Config
from idle_agent.execution.workcopy import WorkCopy
from idle_agent.model import Task, State, TaskType
from idle_agent.timeutil import aware as _aware, instant as _instant
from idle_agent.journal import folder as journal_folder

INPUT_FILE = "FAILURES.md"
OUTPUT_FILE = "PROPOSALS.md"
DAYS = 14
TASKS_MAX = 30             # newest first: a small model cannot read more than this anyway
CHECKS_MAX = 2            # attempts shown per task (the last ones)
TAIL_LINES, TAIL_CHARS = 8, 600
OUTCOME_CHARS = 500
LIST_LIMIT = 2000

TASK_HEADING = re.compile(r"^## Task `([^`\n]+)`\s*$", re.MULTILINE)
# the labels are matched in English and in Italian, whatever language the model answered in
TYPE_LINE = re.compile(r"^\s*(?:[-*•]\s*)?\**(?:Type|Tipo)\**\s*:\**\s*(.*?)\s*$", re.IGNORECASE)
CHANGE_LINE = re.compile(r"^\s*(?:[-*•]\s*)?\**(?:Change|Modifica)\**\s*:\**\s*(.*)$", re.IGNORECASE)
WHY_LINE = re.compile(r"^\s*(?:[-*•]\s*)?\**(?:Why|Perch[éèe]'?)\**\s*:\**\s*(.*)$", re.IGNORECASE)
LABEL_LINE = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\**[A-Za-zÀ-ÿ' ]{2,20}\**\s*:")      # "- Something:" starts a new field
IN_BACKTICKS = re.compile(r"`([^`\n]+)`")
BARE_ID = re.compile(r"(?<![0-9A-Za-z])[0-9a-f]{8}(?![0-9A-Za-z])")


@dataclasses.dataclass
class Failure:
    id: str
    type: str
    title: str
    state: str
    attempts: int
    outcome: str
    modified: str
    checks: list[tuple[str, str]]     # (file name, tail of its text)


# ---------------------------------------------------------------- our half: build FAILURES.md
def _text_tail(text: str) -> str:
    lines = [r.rstrip() for r in text.strip().splitlines() if r.strip()]
    return "\n".join(lines[-TAIL_LINES:])[-TAIL_CHARS:].replace("```", "'''")


def _checks(task_dir: Path) -> list[tuple[str, str]]:
    def number(p: Path) -> int:
        m = re.search(r"(\d+)", p.stem)
        return int(m.group(1)) if m else 0
    file = sorted(task_dir.glob("check-*.txt"), key=number) if task_dir.is_dir() else []
    return [(f.name, _text_tail(f.read_text(errors="replace"))) for f in file[-CHECKS_MAX:]]


def collect(queue: Queue, journal_dir: Path, now: dt.datetime, days: int = DAYS) -> list[Failure]:
    """Tasks changed in the last `days` days that are "Failed" or took more than one attempt,
    newest first. Left out: a self_improvement task that never ran (attempts 0), i.e. one that
    was skipped because there was nothing to improve: it is not a failure to learn from."""
    limit = _aware(now) - dt.timedelta(days=days)
    found = []
    for c in queue.list_tasks(limit=LIST_LIMIT):
        if not (c.state == State.FAILED or c.attempts > 1):
            continue
        if c.type == TaskType.SELF_IMPROVEMENT and c.attempts == 0:
            continue
        if not isinstance(c.type, TaskType):         # a type that no longer exists has nothing to improve
            continue
        when = _instant(c.modified)
        if when is None or when < limit or when > _aware(now) + dt.timedelta(minutes=5):
            continue
        found.append((when, c))
    found.sort(key=lambda qc: (-qc[0].timestamp(), qc[1].id))
    return [Failure(c.id, c.type.value, " ".join(c.title.split()), c.state.value, c.attempts,
                       " ".join(c.outcome.split())[:OUTCOME_CHARS], c.modified,
                       _checks(Path(journal_dir) / "tasks" / c.id))
            for _, c in found]


def failures_text(entries: list[Failure], days: int = DAYS) -> str:
    shown = entries[:TASKS_MAX]
    lines = [f"# Failures of the last {days} days", "",
             f"Tasks that failed or succeeded only after several attempts: {len(entries)}"
             + (f" (the {len(shown)} most recent here)" if len(entries) > len(shown) else ""),
             "Types involved: " + (", ".join(sorted({v.type for v in shown})) or "none"), ""]
    for v in shown:
        lines += [f"## Task `{v.id}`", f"- Type: {v.type}", f"- Title: {v.title}",
                  f"- State: {v.state}", f"- Attempts: {v.attempts}", f"- Outcome: {v.outcome or '(empty)'}"]
        for name, tail_text in v.checks:
            lines += [f"- End of {name}:", "```", tail_text, "```"]
        lines.append("")
    return "\n".join(lines)


def ids_in(text: str) -> list[str]:
    """The task ids listed in a FAILURES.md text."""
    return TASK_HEADING.findall(text)


def prepare_input(cfg: Config, queue: Queue, now: dt.datetime, dest: Path) -> Path | None:
    """Write the failures of the window to `dest`; None (and no file) when there are none."""
    entries = collect(queue, journal_folder(cfg.data_dir), now)
    if not entries:
        return None
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(failures_text(entries), encoding="utf-8")
    return dest


# ---------------------------------------------------------------- the model's half: PROPOSALS.md
def proposals(text: str) -> list[dict]:
    """One dict per `Type:` line: {'type', 'change', 'why'} ('' / None when the line is missing).
    A `Change:` or `Why:` that the model wrapped over several lines is joined back into one; a
    heading, a blank line or the next label ends it. An accepted proposal becomes a lesson
    (idle_agent/lessons.py), so this is also the parser of what gets remembered."""
    outcome: list[dict] = []
    open_field: str | None = None
    for line in text.splitlines():
        m = TYPE_LINE.match(line)
        if m:
            outcome.append({"type": m.group(1).strip("`*\"' .").lower(), "change": "", "why": None})
            open_field = None
            continue
        if not outcome:
            continue
        m = CHANGE_LINE.match(line)
        if m and not outcome[-1]["change"]:
            outcome[-1]["change"] = m.group(1).strip()
            open_field = "change"
            continue
        m = WHY_LINE.match(line)
        if m and outcome[-1]["why"] is None:
            outcome[-1]["why"] = m.group(1).strip()
            open_field = "why"
            continue
        if not line.strip() or line.lstrip().startswith("#") or LABEL_LINE.match(line):
            open_field = None
        elif open_field:
            outcome[-1][open_field] = (outcome[-1][open_field] + " " + line.strip()).strip()
    return outcome


def cited(why: str) -> set[str]:
    """What a `Why:` line cites: everything in backticks, plus bare tokens shaped like our ids."""
    return {t.strip() for t in IN_BACKTICKS.findall(why)} | set(BARE_ID.findall(why))


class SelfImprovement(TaskHandler):
    type = TaskType.SELF_IMPROVEMENT
    final_state_ok = State.NEEDS_REVIEW
    file_output = OUTPUT_FILE

    def problems(self, c: Task) -> str:
        if not c.folder:
            return ("the failures file is missing: this task is created by the agent itself (proactive), "
                    "which prepares the file and puts its path in the folder field")
        f = Path(c.folder).expanduser()
        if not f.is_file():
            return f"the failures file does not exist: {c.folder}"
        if not ids_in(f.read_text(errors="replace")):
            return f"no failures in the last {DAYS} days: nothing to improve"
        return ""

    def prompt(self, c: Task, work: Path, output_language: str = "English") -> str:
        shutil.copyfile(Path(c.folder).expanduser(), Path(work) / INPUT_FILE)
        types = ", ".join(t.value for t in TaskType)
        extra = f"\nNotes from whoever asked for the task:\n{c.instructions.strip()}\n" if c.instructions.strip() else ""
        return f"""Task: {c.title}

The current folder contains the file {INPUT_FILE}: it lists the agent's tasks that failed or
succeeded only at the second attempt, with type, outcome and the end of the automatic check.
Read it and write in the file {OUTPUT_FILE} one proposal for every task type that failed: how to
change the instructions given to the model or the limits (time, length, format) so that it fails
less. Use exactly this format, one block per proposal (keep the labels "Type:", "Change:" and
"Why:" as they are, in English):

## Proposal 1
- Type: research
- Change: what to change in the instructions or in the limits of that type
- Why: what went wrong, citing the ids of the tasks in backticks, e.g. `ab12cd34`

Format rules:
- every proposal starts with its own "## Proposal N" heading and has exactly these three lines, each
  starting with "- " and its label;
- "Type:" is exactly one of: {types};
- "Change:" stays on a single line and is written as a direct instruction to the model that will do
  the next task of that type ("Before writing, list …"), complete in itself: if the user accepts the
  proposal, that line is added as it is to the prompts of that type;
- "Why:" stays on a single line and cites at least one id; use only ids that appear in {INPUT_FILE};
- put in backticks only task ids, nothing else.
Write the result in {output_language}.
It is only a proposal: do not modify any other file.

{RULES}
{extra}"""

    def check(self, c: Task, work: Path, workcopy: WorkCopy) -> tuple[bool, str]:
        f = Path(work) / OUTPUT_FILE
        if not f.is_file():
            return False, f"the file {OUTPUT_FILE} was not created"
        source = Path(c.folder).expanduser()
        if not source.is_file():
            return False, f"the failures file no longer exists: {c.folder}"
        known = set(ids_in(source.read_text(errors="replace")))
        found = proposals(f.read_text(errors="replace"))
        if not found:
            return False, "no proposals: at least one block with a '- Type: <type>' line is needed"
        valid = {t.value for t in TaskType}
        used: set[str] = set()
        for n, p in enumerate(found, 1):
            if p["type"] not in valid:
                return False, f"proposal {n}: '{p['type'][:40]}' is not a valid task type"
            if word_count(p["change"]) < 3:
                return False, f"proposal {n}: the 'Change:' line with the proposed change is missing"
            if p["why"] is None:
                return False, f"proposal {n}: the 'Why:' line is missing"
            cit = cited(p["why"])
            if not cit:
                return False, f"proposal {n}: the 'Why:' line cites no task id"
            unknown = sorted(cit - known)
            if unknown:
                return False, (f"proposal {n}: it cites ids that are not in {INPUT_FILE}: "
                               + ", ".join(i[:40] for i in unknown[:5]))
            used |= cit
        types = ", ".join(sorted({p["type"] for p in found}))
        return True, (f"{len(found)} proposals for the types: {types}; they cite {len(used)} of the {len(known)} "
                      f"failed tasks. No change applied.")


register(SelfImprovement())
