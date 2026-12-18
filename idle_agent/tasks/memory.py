"""Type "memory" (sleep-time consolidation, docs/design.md §6): read Markdown memory notes, TEST what
they claim, and write MEMORY_PROPOSAL.md, a PROPOSAL of what to merge, what looks outdated and which
links are missing. Report only: the notes are never modified, by the model or by us.

`folder` = the source: a folder of notes (e.g. a Claude Code memory dir: MEMORY.md index + one file
per note) or ONE Markdown file (a project's AGENTS.md or CLAUDE.md). With a single note there is
nothing to merge, so "To merge" may say "none" and an empty proposal is a valid answer.

Before the harness runs, `prompt()` (the only hook the executor calls before the harness) does three things itself:
1. fact-checks the notes (tasks/factcheck.py: paths, links, commands, age; deterministic, offline);
2. writes the results as FACTCHECK.md in the working copy, for the model to read, and as
   `<work>.factcheck.json` NEXT TO the working copy, where the sandbox does not let the harness write;
3. takes a snapshot of the source, stored next to the working copy too (`<work>.snapshot.json`).

The notes belong to the user, who goes on editing them (by hand or through other tools) while a
task waits in the queue: an attempt can be interrupted and resumed for days. Only a change made
WHILE THE MODEL WORKS can be the model's. So the snapshot follows the runs of the harness: `before_run` and
`after_run` (called by the executor around every run of the harness, resumes included) compare the source
with the snapshot, file what changed under "between the runs" or "during a run", and replace the
snapshot. The record also says whether a run is open, so that a run the agent did not survive
(no `after_run`) counts as "during". The check does the same comparison once more (changes after
the last run are "between").
- Changed between the runs: never a failure. It was not the model.
- Changed during a run: a failure only if the sandbox profile of the task lets the harness write the source
  (`sandbox.can_write`, which says yes when it cannot tell). For a real folder of notes it does
  not: writes outside the working copy are denied, so that change is someone else's as well, and
  failing would burn an attempt of a long task for nothing. The profile does allow the temporary
  folders, though: a source under /tmp or /var/folders is still held to the strict rule.
- Either way the outcome names the files that changed meanwhile: the fact check and what the model
  read may be about an older version of them. The names of notes that changed (or were removed)
  meanwhile are accepted in the proposal.
A snapshot written by an earlier version (a plain name → hash object) is read as "no run open,
nothing changed so far".

Check (deterministic):
1. MEMORY_PROPOSAL.md exists in the working copy;
2. it has the sections `## To merge`, `## Possibly outdated`, `## Missing links`, `## Fact check`
   (the Italian headings `## Da unire`, `## Forse superate`, `## Collegamenti mancanti`,
   `## Verifica` are accepted too);
3. a folder of two or more notes needs at least one item in total: a bullet inside one of the first
   three sections that names at least one note in backticks ("- none" does not count);
4. an item of "To merge" names at least two different notes (one file cannot be merged alone);
5. every backticked `*.md` name in the file is a note of the source or a claim of the fact check
   (no invented notes);
6. every note with a FAILED claim (missing path, broken link, missing command) has an item under
   "Possibly outdated" that names the note and quotes the failing claim;
7. "Fact check" gives the numbers of checked and failed claims, equal to the ones our code counted;
8. the source was not changed by the model (see above: byte-for-byte equal across every run of the harness,
   wherever the sandbox would have let the harness write it).

No snapshot or no saved fact check → the check fails (never "pass because we could not compare").
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
import re
from pathlib import Path

from idle_agent import sources
from idle_agent.tasks import factcheck
from idle_agent.tasks.base import RULES, TaskHandler, register
from idle_agent.config import Config
from idle_agent.execution import sandbox
from idle_agent.execution.workcopy import WorkCopy
from idle_agent.model import Task, State, TaskType

OUTPUT_FILE = "MEMORY_PROPOSAL.md"
SECTIONS = ("To merge", "Possibly outdated", "Missing links")       # the sections that hold items
FACT_SECTION = "Fact check"
# lower-cased headings accepted for each section: the one the prompt asks for, then the Italian one
SECTION_HEADINGS = {"To merge": ("to merge", "da unire"),
                    "Possibly outdated": ("possibly outdated", "forse superate"),
                    "Missing links": ("missing links", "collegamenti mancanti"),
                    FACT_SECTION: ("fact check", "verifica")}
# "Checked: 12" / "12 checked", in English or Italian; the number sits right before or after the label
_NUMBER_OF = r"(?:(\d+)[ \t]*(?:claims?[ \t]+|affermazioni[ \t]+)?{label}|{label}[^\w\n]{{0,4}}(\d+))"
CHECKED = re.compile(_NUMBER_OF.format(label=r"(?:checked|verificat[eoai]|controllat[eoai])"), re.IGNORECASE)
FAILED = re.compile(_NUMBER_OF.format(label=r"(?:failed|fallit[eoai]|non superat[eoai]|errat[eoai])"), re.IGNORECASE)
FILE_MAX = 3000              # a memory folder with more files than this is not a memory folder
NAMES_IN_PROMPT = 80
MD_NAME = re.compile(r"`([^`\n]+?\.md)`")
BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+\S")
HEADING2 = re.compile(r"^##\s+(.*?)\s*:?\s*$")


def _path(c: Task) -> Path:
    return Path(c.folder).expanduser()


def _is_single(p: Path) -> bool:
    return p.is_file()


def _root(p: Path) -> Path:
    """Where the notes' relative names start: the folder itself, or the folder of a single file."""
    return p.parent if _is_single(p) else p


def _file(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file())


def notes(source: Path) -> list[str]:
    """Relative paths of the Markdown notes, sorted; hidden files and folders skipped. A single
    file is its own only note."""
    if _is_single(source):
        return [source.name]
    return [str(p.relative_to(source)) for p in sources.note_files(source)]


def snapshot(source: Path) -> dict[str, str]:
    """Relative path → sha256 of EVERY file in the folder (not only the notes); of a single-file
    source, that file alone (its folder is a whole project, and not ours to watch)."""
    files = [source] if _is_single(source) else _file(source)
    root = _root(source)
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}


def factcheck_file(work: Path) -> Path:
    work = Path(work)
    return work.parent / f"{work.name}.factcheck.json"


def _stale_days() -> int:
    try:
        return int(Config.load().memory_stale_days)
    except Exception:
        return factcheck.STALE_DAYS


def snapshot_file(work: Path) -> Path:
    work = Path(work)
    return work.parent / f"{work.name}.snapshot.json"


def differences(before: dict[str, str], after: dict[str, str]) -> list[str]:
    return sorted(n for n in set(before) | set(after) if before.get(n) != after.get(n))


@dataclasses.dataclass
class Watch:
    """What `<work>.snapshot.json` holds: the source as last seen, and what changed since the start."""
    files: dict[str, str]
    running: bool = False                 # between before_run and after_run: the model may be working
    during: list[str] = dataclasses.field(default_factory=list)     # changed while a run was open
    between: list[str] = dataclasses.field(default_factory=list)    # changed while none was

    @property
    def changed(self) -> list[str]:
        return sorted({*self.during, *self.between})

    def seen(self, current: dict[str, str], running: bool) -> "Watch":
        """The record after looking at the source again: what differs from the last look is filed
        under the kind of time that has passed since, and `running` says what starts now."""
        new = differences(self.files, current)
        return Watch(current, running,
                     sorted({*self.during, *new}) if self.running else self.during,
                     self.between if self.running else sorted({*self.between, *new}))


def read_watch(work: Path) -> Watch | None:
    """None when there is no usable record: the check then fails."""
    try:
        d = json.loads(snapshot_file(work).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(d, dict):
        return None
    if isinstance(d.get("files"), dict):
        try:
            return Watch(d["files"], bool(d["running"]), list(d["during"]), list(d["between"]))
        except (KeyError, TypeError):
            return None
    return Watch(d)             # written by an earlier version: the hashes alone


def write_watch(work: Path, watch: Watch) -> None:
    snapshot_file(work).write_text(json.dumps(dataclasses.asdict(watch), ensure_ascii=False, sort_keys=True))


def sections(text: str) -> dict[str, list[str]]:
    """Lower-cased `## title` → the lines under it (up to the next `## `)."""
    outcome: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        m = HEADING2.match(line)
        if m:
            current = outcome.setdefault(m.group(1).strip().lower(), [])
        elif current is not None:
            current.append(line)
    return outcome


def blocks(lines: list[str]) -> list[str]:
    """The bullets of a section, each with its continuation lines."""
    out: list[str] = []
    for line in lines:
        if BULLET.match(line):
            out.append(line)
        elif out and line.strip():
            out[-1] += "\n" + line
    return out


def entries(lines: list[str], known: set[str] | None = None) -> list[list[str]]:
    """The items of a section: for each bullet the notes it names. With `known`, only names in it
    count (a failing claim such as a missing `old/plan.md` is quoted in backticks, and is no note)."""
    out = []
    for b in blocks(lines):
        names = sorted(n for n in set(MD_NAME.findall(b)) - {OUTPUT_FILE} if known is None or n in known)
        if names:
            out.append(names)
    return out


def _flat(text: str) -> str:
    """For comparing quoted claims: backticks and runs of spaces do not matter."""
    return " ".join(text.replace("`", " ").split())


def unreported(failed: list[factcheck.Claim], outdated_lines: list[str]) -> list[factcheck.Claim]:
    """The failed claims that no item of "Possibly outdated" both names the note of and quotes."""
    items = [(set(MD_NAME.findall(b)), _flat(b)) for b in blocks(outdated_lines)]
    missing = []
    for c in failed:
        names = {c.note, Path(c.note).name}
        if not any(names & named and _flat(c.text) in flat for named, flat in items):
            missing.append(c)
    return missing


def stated_counts(lines: list[str]) -> tuple[int | None, int | None]:
    """(checked, failed) as written in the "Fact check" section; None for a number that is not there."""
    text = "\n".join(lines)

    def first(rx: re.Pattern) -> int | None:
        m = rx.search(text)
        return int(m.group(1) or m.group(2)) if m else None
    return first(CHECKED), first(FAILED)


def section_lines(found: dict[str, list[str]], section: str) -> list[str] | None:
    """The lines of a section under whichever of its accepted headings is there, None if missing."""
    for heading in SECTION_HEADINGS[section]:
        if heading in found:
            return found[heading]
    return None


class Memory(TaskHandler):
    type = TaskType.MEMORY
    final_state_ok = State.NEEDS_REVIEW
    file_output = OUTPUT_FILE

    def problems(self, c: Task) -> str:
        if not c.folder:
            return "the folder of memory notes is missing"
        p = _path(c)
        if p.is_file():
            return "" if p.suffix.lower() == ".md" else f"not a Markdown file: {c.folder}"
        if not p.is_dir():
            return f"the folder of notes does not exist: {c.folder}"
        if len(_file(p)) > FILE_MAX:
            return f"the folder {c.folder} has more than {FILE_MAX} files: it does not look like a folder of notes"
        if not notes(p):
            return f"there are no Markdown notes in {c.folder}: nothing to consolidate"
        return ""

    def readable(self, c: Task) -> list[Path]:
        """The notes are often under a folder the sandbox hides (a Claude Code memory dir is inside
        ~/.claude): without this the model would write its proposal without having read one note."""
        return [_path(c).resolve()]

    def prepare(self, c: Task, work: Path, now=None, tool=factcheck.find_tool) -> list[factcheck.Claim]:
        """Fact check first (it reads the notes), snapshot last. Returns the claims."""
        p = _path(c).resolve()
        days = _stale_days()
        claims = factcheck.check_source(_root(p), notes(p), single_file=_is_single(p), now=now,
                                        stale_days=days, tool=tool)
        (Path(work) / factcheck.REPORT_FILE).write_text(factcheck.report(claims, days), encoding="utf-8")
        factcheck_file(work).write_text(json.dumps(factcheck.to_json(claims), ensure_ascii=False))
        # a new fact check: what changed between the runs so far is in it. What changed DURING a run
        # stays on the record (the harness can be started with the full prompt again in the same working copy)
        current, old = snapshot(p), read_watch(work)
        write_watch(work, Watch(current, during=old.seen(current, False).during if old else []))
        return claims

    def _look(self, c: Task, work: Path, running: bool) -> None:
        """Bring the record up to date at the start or the end of a run of the harness. Without a record there
        is nothing to update (the check will fail for that); a source that cannot be read leaves the
        record as it is, so that whatever changed is still filed by the next look."""
        watch = read_watch(work)
        if watch is None:
            return
        try:
            write_watch(work, watch.seen(snapshot(_path(c).resolve()), running))
        except OSError:
            pass

    def before_run(self, c: Task, work: Path) -> None:
        self._look(c, work, running=True)

    def after_run(self, c: Task, work: Path) -> None:
        self._look(c, work, running=False)

    def prompt(self, c: Task, work: Path, output_language: str = "English") -> str:
        p = _path(c).resolve()
        claims = self.prepare(c, work)
        n = factcheck.counts(claims)
        names = notes(p)
        single = len(names) < 2
        listing = "\n".join(f"- {name}" for name in names[:NAMES_IN_PROMPT])
        if len(names) > NAMES_IN_PROMPT:
            listing += f"\n- … and {len(names) - NAMES_IN_PROMPT} more"
        if _is_single(p):
            what = (f"The file {p} holds the instructions and memory of a project, in Markdown (read-only: "
                    f"do NOT modify, rename or delete it). In your answer call it:")
        else:
            what = (f"The folder {p} contains memory notes in Markdown (read-only: do NOT modify, rename or "
                    f"delete them). The notes are:")
        merge_rule = ('- there is only one note, so "To merge" is "- none"; if nothing is wrong, the other sections '
                      'may be "- none" too;' if single else
                      '- an item of "To merge" names at least two files;\n'
                      '- if a section has no items write "- none"; at least one real item is needed in all;')
        extra = f"\nNotes from whoever asked for the task:\n{c.instructions.strip()}\n" if c.instructions.strip() else ""
        return f"""Task: {c.title}

{what}
{listing}

The current folder contains the file {factcheck.REPORT_FILE}, already prepared by code: every path,
link and command named in the notes was tested on this Mac (does the path exist, does the link lead
to a note, is the command installed), and the age of each note was measured. Read it first, then
read the notes, and write a PROPOSAL for tidying them up in the file {OUTPUT_FILE} in the current
folder, with exactly these four sections (keep the headings as they are, in English):

## To merge
- `note-a.md` + `note-b.md`: why they say the same thing

## Possibly outdated
- `note-c.md`: path `~/old/place` — does not exist. Your explanation: what the note says about it and what to do
- `note-d.md`: why it looks old or contradicted by another note

## Missing links
- `MEMORY.md` does not mention `note-e.md`

## Fact check
- Checked: {n['checked']}
- Failed: {n['failed']}

Format rules:
- every item is one line starting with "- " that names the files in backticks (`name.md`);
- use only names of files that really exist in the list above;
{merge_rule}
- every line under "Failed claims" in {factcheck.REPORT_FILE} MUST appear under "Possibly outdated": copy the
  line as it is (note name and failing claim), then add your explanation of what it means for that note;
- under "Fact check" copy the two numbers above exactly as they are (they come from {factcheck.REPORT_FILE});
  you may add a few lines explaining the results;
- do not write `{OUTPUT_FILE}` in backticks.
Write the result in {output_language}.
It is only a proposal: do not apply anything.

{RULES}
{extra}"""

    def check(self, c: Task, work: Path, workcopy: WorkCopy) -> tuple[bool, str]:
        f = Path(work) / OUTPUT_FILE
        if not f.is_file():
            return False, f"the file {OUTPUT_FILE} was not created"
        source = _path(c).resolve()
        watch = read_watch(work)
        if watch is None:
            return False, "the snapshot of the notes taken before the work is missing: cannot tell whether they were touched"
        try:
            watch = watch.seen(snapshot(source), watch.running)
        except OSError as e:
            return False, f"the notes can no longer be read: {e}"
        if watch.during and sandbox.can_write(workcopy.profile, source):
            return False, ("the notes were modified: " + ", ".join(watch.during[:5])
                           + " (while the model was working, in a folder the sandbox lets it write)")
        changed = watch.changed
        try:
            claims = factcheck.from_json(json.loads(factcheck_file(work).read_text()))
        except (OSError, ValueError, TypeError):
            return False, "the fact check made before the work is missing: cannot hold the proposal to it"
        text = f.read_text(errors="replace")
        found = sections(text)
        missing = [s for s in (*SECTIONS, FACT_SECTION) if section_lines(found, s) is None]
        if missing:
            return False, "missing sections: " + ", ".join(f"'## {s}'" for s in missing)
        existing = set(notes(source))
        # a note the user renamed or removed meanwhile is one the model may rightly name
        named = existing | {n for n in changed if n.lower().endswith(".md")}
        known = named | {Path(n).name for n in named}
        quoted = {t for cl in claims for t in (cl.text, Path(cl.text).name, cl.text.strip("[]"))}
        invented = sorted(n for n in set(MD_NAME.findall(text)) - {OUTPUT_FILE, factcheck.REPORT_FILE}
                          if n not in known and n not in quoted and _flat(n) not in quoted)
        if invented:
            return False, "it names notes that do not exist in the folder: " + ", ".join(invented[:5])
        by_section = {s: entries(section_lines(found, s), known) for s in SECTIONS}
        if any(len(names) < 2 for names in by_section["To merge"]):
            return False, "an item of 'To merge' names a single file: merging takes at least two"
        total = sum(len(v) for v in by_section.values())
        if total == 0 and len(existing) >= 2:
            return False, "no items: at least one proposal naming a note in backticks is needed"
        failed = factcheck.failures(claims)
        left_out = unreported(failed, section_lines(found, "Possibly outdated"))
        if left_out:
            shown = "; ".join(f"`{cl.note}`: {cl.kind} {cl.text}" for cl in left_out[:4])
            return False, (f"{len(left_out)} of the {len(failed)} failed claims of {factcheck.REPORT_FILE} are not under "
                           f"'Possibly outdated' (an item must name the note in backticks and quote the claim): {shown}")
        n = factcheck.counts(claims)
        checked, n_failed = stated_counts(section_lines(found, FACT_SECTION))
        if (checked, n_failed) != (n["checked"], n["failed"]):
            return False, (f"'## {FACT_SECTION}' must say 'Checked: {n['checked']}' and 'Failed: {n['failed']}' as in "
                           f"{factcheck.REPORT_FILE}; found checked={checked}, failed={n_failed}")
        counts = ", ".join(f"{len(by_section[s])} {s.lower()}" for s in SECTIONS)
        notes_state = "notes untouched."
        if changed:
            more = f" and {len(changed) - 5} more" if len(changed) > 5 else ""
            notes_state = (f"the notes changed meanwhile, not by the model ({', '.join(changed[:5])}{more}): "
                           f"the proposal may describe an older version of them.")
        return True, (f"Memory proposal with {total} items ({counts}); fact check: {n['checked']} claims checked, "
                      f"{n['failed']} failed, all reported; {notes_state}")


register(Memory())
