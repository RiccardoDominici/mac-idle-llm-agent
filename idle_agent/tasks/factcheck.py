"""Fact check of memory notes (docs/design.md §6): before the model reads a note, our code pulls out
of it the claims that can be verified on this Mac without the network and verifies them. The model
gets the results as a file; the `memory` check then holds the model to them.

Kinds of claim:
- path     an absolute or `~/` path, in backticks or in plain text: does it exist? For a single
           file that lives in a project (AGENTS.md), also a relative path in backticks whose first
           part exists in that project;
- link     `[[name]]` must match a note (file name or `name:` of its front matter); a relative
           Markdown link `[text](file)` must lead to a file;
- command  a command line in backticks (`tool --flag`, `tool subcommand`): is the tool installed?
- age      when the note was last modified and the newest date (YYYY-MM-DD) written in it.

Results: "ok", "failed", "unverifiable" (no permission, volume not mounted, a file missing from a
temporary folder that the system empties anyway); for age "old" or
"recent". Only path, link and command claims are counted as checked / failed: age is information
for the model, an old note is not a wrong note.

The extractor is deliberately conservative, because every failed claim becomes an item the model
MUST report: it prefers to miss a claim rather than to call a sound note outdated. So fenced code
blocks are not read, a "path" must start in a folder that exists at the top of the disk (`/v1/chat`
and `/help` are not paths), anything with wildcards or placeholders is skipped, and a missing
command counts only when the text is clearly a command line (it has a flag, or starts with `$ `).
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import os
import re
import shutil
from pathlib import Path
from typing import Callable

REPORT_FILE = "FACTCHECK.md"
STALE_DAYS = 90
PER_NOTE_MAX = 60                   # claims kept per note: beyond this a note is a log, not a memory
OK, FAILED, UNVERIFIABLE, OLD, RECENT = "ok", "failed", "unverifiable", "old", "recent"
VERIFIABLE = ("path", "link", "command")
# launchd gives the agent a short PATH: look where tools are usually installed too, or a tool the
# user runs every day would be "missing" every night
EXTRA_PATH = ("/opt/homebrew/bin", "/opt/homebrew/sbin", "/usr/local/bin", "~/.local/bin", "~/bin",
              "~/.cargo/bin", "~/go/bin", "~/.bun/bin", "~/.deno/bin", "~/.npm-global/bin",
              "~/.pyenv/shims", "~/.rbenv/shims", "~/.volta/bin", "~/miniforge3/bin", "~/miniconda3/bin",
              "~/anaconda3/bin", "/opt/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
# names that an environment manager or an alias usually provides: the versioned tool is as good
SAME_TOOL = {"python": "python3", "pip": "pip3"}

FENCE = re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.MULTILINE | re.DOTALL)
SPAN = re.compile(r"`([^`\n]+)`")
FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.DOTALL)
NAME_LINE = re.compile(r"^name\s*:\s*(.+?)\s*$", re.MULTILINE)
# wildcards and placeholders stay in the match, so that PLACEHOLDER can throw the whole path away
PLAIN_PATH = re.compile(r"(?<![\w:/.~\\@#=*>}-])(~/|/)[^\s`'\"()\[\]|,;!\\]+")
WIKI_LINK = re.compile(r"\[\[([^\[\]\n|#]+)(?:[|#][^\[\]\n]*)?\]\]")
MD_LINK = re.compile(r"(?<!!)\[[^\]\n]*\]\(([^)\s]+)\)")
DATE = re.compile(r"(?<![\d-])(20\d\d)-(\d\d)-(\d\d)(?![\d-])")
LINE_SUFFIX = re.compile(r":\d+(?::\d+)?$")
RELATIVE = re.compile(r"^[\w.@+-]+(?:/[\w.@+-]+)+/?$")
COMMAND_NAME = re.compile(r"^[a-z][a-z0-9+_.-]+$")
FLAG = re.compile(r"^--?[A-Za-z][\w-]*(?:=.*)?$")
PLACEHOLDER = re.compile(r"[*?<>{}$|…%]|\.\.\.|\bpath/to\b|/\.\.?(/|$)|YYYY|XXX|NNN|(?<![a-z])(foo|bar|example)(?![a-z])",
                         re.IGNORECASE)
# first words that are shell syntax or prefixes, not tools one can look up
NOT_A_TOOL = frozenset("""cd export source echo alias set unset if then else elif fi for while do done case esac
function return exit eval exec read test true false null none time wait trap local sudo env command builtin
type which until select repeat in""".split())
# folders the system empties by itself: a file missing there is expected, not a sign of an old note
TEMPORARY = ("/tmp/", "/private/tmp/", "/var/folders/", "/private/var/folders/", "/var/tmp/", "/private/var/tmp/")


@dataclasses.dataclass(frozen=True)
class Claim:
    note: str          # the note's path relative to the source
    kind: str          # path | link | command | age
    text: str          # the claim as written in the note
    result: str        # ok | failed | unverifiable — or old | recent for age
    detail: str = ""   # one line for a person: why it failed, how old it is


# ---------------------------------------------------------------- verifying
def path_result(text: str, base: Path | None = None) -> str | None:
    """ok / failed / unverifiable for a path as written; None when it cannot be judged."""
    try:
        p = Path(os.path.expanduser(text))
        if not p.is_absolute():
            if base is None:
                return None
            p = base / p
        if p.parts[:2] == ("/", "Volumes") and len(p.parts) > 2 and not os.path.lexists(Path(*p.parts[:3])):
            return UNVERIFIABLE                     # a disk that is not plugged in says nothing
        os.lstat(p)
        return OK
    except (FileNotFoundError, NotADirectoryError):
        return UNVERIFIABLE if str(p).startswith(TEMPORARY) else FAILED
    except PermissionError:
        return UNVERIFIABLE
    except (OSError, ValueError, RuntimeError):
        return None


def _rooted(text: str) -> bool:
    """Whether an absolute path starts in a folder that exists at the top of the disk. `/v1/pages`,
    `/health` or a slash command do not, and are not claims about this Mac."""
    if text.startswith("~/"):
        return len(text) > 2
    parts = Path(text).parts
    return len(parts) >= 2 and os.path.isdir(os.path.join("/", parts[1]))


def _clean_path(text: str) -> str:
    t = LINE_SUFFIX.sub("", text.strip().rstrip(".,:;"))
    return t if len(t) <= 1 else t.rstrip("/") or "/"


def _cut_at_space(text: str) -> bool:
    """Whether a missing path is probably the first half of a name with a space in it
    (`~/Library/Application Support` read up to the space): its folder holds "<last part> …"."""
    p = Path(os.path.expanduser(text))
    try:
        with os.scandir(p.parent) as it:
            return any(e.name.startswith(p.name + " ") for e in it)
    except OSError:
        return False


def find_tool(name: str) -> bool:
    path = os.pathsep.join([os.environ.get("PATH", ""), *(os.path.expanduser(d) for d in EXTRA_PATH)])
    return any(shutil.which(n, path=path) is not None for n in (name, SAME_TOOL.get(name, name)))


# ---------------------------------------------------------------- extracting
def _span_path(span: str) -> tuple[str, str] | None:
    """(path text, result) for a backticked span that starts like an absolute path. A span may be
    a path with spaces or a command line: the longest leading part that exists is the path; when
    nothing exists the first word is the claim."""
    if PLACEHOLDER.search(span):
        return None
    words = span.split()
    if not words or not _rooted(words[0]):
        return None
    for n in range(len(words), 0, -1):
        candidate = _clean_path(" ".join(words[:n]))
        if path_result(candidate) == OK:
            return candidate, OK
    candidate = _clean_path(words[0])
    result = path_result(candidate)
    if result == FAILED and len(words) > 1 and _cut_at_space(candidate):
        return None
    return (candidate, result) if result else None


def _span_command(span: str, tool: Callable[[str], bool]) -> tuple[str, str] | None:
    """(tool name, result) for a backticked span that reads as a command line. A tool that is
    installed counts when it is followed by something; a missing one only with a flag or `$ `."""
    prompt = span.startswith("$ ")
    words = (span[2:] if prompt else span).split()
    if not words:
        return None
    name = words[0]
    if not COMMAND_NAME.match(name) or name in NOT_A_TOOL or "/" in name:
        return None
    if re.search(r"\.[a-z]{1,5}$", name) and not tool(name):
        return None                                  # `notes.md --x`, `app.py`: a file name, not a tool
    evident = prompt or any(FLAG.match(w) for w in words[1:])
    if tool(name):
        return (name, OK) if (evident or len(words) > 1) else None
    return (name, FAILED) if evident else None


def claims_of(note: str, text: str, names: set[str], *, note_dir: Path | None = None,
              project: Path | None = None, wiki_links: bool = True,
              tool: Callable[[str], bool] = find_tool) -> list[Claim]:
    """The verifiable claims of one note, each verified, in the order they appear (no repeats).
    `names`: lower-cased names a `[[link]]` may resolve to. `note_dir`: where relative Markdown
    links start. `project`: the project folder of a single-file source, for relative paths."""
    found: dict[tuple[str, str], Claim] = {}

    def add(kind: str, claim: str, result: str | None, detail: str = "") -> None:
        if result and (kind, claim) not in found and len(found) < PER_NOTE_MAX:
            found[(kind, claim)] = Claim(note, kind, claim, result, detail)

    body = FENCE.sub("\n", FRONT_MATTER.sub("", text, count=1))
    for span in (s.strip() for s in SPAN.findall(body)):
        if span.startswith(("~/", "/")):
            hit = _span_path(span)
            if hit:
                add("path", hit[0], hit[1], "does not exist" if hit[1] == FAILED else "")
            continue
        first = _clean_path(span.split()[0]) if span.split() else ""
        if project is not None and " " not in span and RELATIVE.match(first) and not PLACEHOLDER.search(first):
            # only when the first part is really a folder of the project: `and/or`, `a/b` are not paths
            if os.path.isdir(project / first.split("/")[0]):
                result = path_result(first, project)
                add("path", first, result, f"does not exist in {project.name}/" if result == FAILED else "")
                continue
        hit = _span_command(span, tool)
        if hit:
            add("command", hit[0], hit[1], "not installed on this Mac" if hit[1] == FAILED else "")
    plain = SPAN.sub(" ", body)
    for m in PLAIN_PATH.finditer(plain):
        candidate = _clean_path(m.group(0))
        if PLACEHOLDER.search(candidate) or not _rooted(candidate):
            continue
        result = path_result(candidate)
        if result == FAILED and _cut_at_space(candidate):
            continue
        add("path", candidate, result, "does not exist" if result == FAILED else "")
    if wiki_links:
        for m in WIKI_LINK.finditer(plain):
            target = m.group(1).strip()
            if not target or target[0] in "-$!(=" or target != m.group(1):
                continue                             # `[[ -f x ]]` is shell, not a link
            key = link_key(target)
            ok = key in names or key.removesuffix(".md") in names
            add("link", f"[[{target}]]", OK if ok else FAILED, "" if ok else "matches no note")
    if note_dir is not None:
        for m in MD_LINK.finditer(plain):
            target = m.group(1).split("#")[0]
            if not target or re.match(r"^[a-z][a-z0-9+.-]*:", target, re.IGNORECASE) \
                    or target.startswith(("/", "~", "<")) or PLACEHOLDER.search(target):
                continue
            result = path_result(target.replace("%20", " "), note_dir)
            add("link", target, result, "the linked file does not exist" if result == FAILED else "")
    return list(found.values())


def age_claims(note: str, text: str, mtime: float, now: dt.datetime, stale_days: int) -> list[Claim]:
    today = now.date()
    out: list[Claim] = []
    modified = dt.datetime.fromtimestamp(mtime).date()
    days = (today - modified).days
    out.append(Claim(note, "age", f"last modified {modified.isoformat()}", OLD if days > stale_days else RECENT,
                     f"{days} days ago"))
    dates: list[dt.date] = []
    for y, m, d in DATE.findall(text):
        try:
            date = dt.date(int(y), int(m), int(d))
        except ValueError:
            continue
        if date <= today:
            dates.append(date)
    if dates:
        newest = max(dates)
        days = (today - newest).days
        out.append(Claim(note, "age", f"newest date written in it {newest.isoformat()}",
                         OLD if days > stale_days else RECENT, f"{days} days ago"))
    return out


def link_key(name: str) -> str:
    """How link targets and note names are compared: case, and `-` / `_` / space, do not matter
    (a note saved as `mac_limits.md` is what `[[mac-limits]]` means)."""
    return re.sub(r"[\s_-]+", "-", name.strip().lower())


def link_names(notes: dict[str, str]) -> set[str]:
    """The keys (see link_key) a `[[link]]` can point to: every note's path, file name and stem,
    and the `name:` of its front matter."""
    names: set[str] = set()
    for rel, text in notes.items():
        p = Path(rel)
        names |= {link_key(x) for x in (rel, p.name, p.stem, str(p.with_suffix("")))}
        fm = FRONT_MATTER.match(text)
        if fm:
            names |= {link_key(n.strip("\"' ")) for n in NAME_LINE.findall(fm.group(1))}
    return names - {""}


def check_source(root: Path, names: list[str], *, single_file: bool = False, now: dt.datetime | None = None,
                 stale_days: int = STALE_DAYS, tool: Callable[[str], bool] = find_tool) -> list[Claim]:
    """Every claim of the notes `names` (paths relative to `root`), verified. Reads only."""
    now = now or dt.datetime.now()
    texts: dict[str, str] = {}
    for n in names:
        try:
            texts[n] = (root / n).read_text(errors="replace")
        except OSError:
            continue
    known = link_names(texts)
    memo: dict[str, bool] = {}

    def cached_tool(name: str) -> bool:
        if name not in memo:
            memo[name] = tool(name)
        return memo[name]

    out: list[Claim] = []
    for n, text in texts.items():
        out += claims_of(n, text, known, note_dir=(root / n).parent, project=root if single_file else None,
                         wiki_links=not single_file, tool=cached_tool)
        try:
            out += age_claims(n, text, (root / n).stat().st_mtime, now, stale_days)
        except OSError:
            pass
    return out


# ---------------------------------------------------------------- reporting
def counts(claims: list[Claim]) -> dict[str, int]:
    v = [c for c in claims if c.kind in VERIFIABLE]
    return {"checked": sum(1 for c in v if c.result in (OK, FAILED)),
            "failed": sum(1 for c in v if c.result == FAILED),
            "unverifiable": sum(1 for c in v if c.result == UNVERIFIABLE),
            "old_notes": len({c.note for c in claims if c.kind == "age" and c.result == OLD})}


def failures(claims: list[Claim]) -> list[Claim]:
    return [c for c in claims if c.kind in VERIFIABLE and c.result == FAILED]


def failure_line(c: Claim) -> str:
    """The line the model is asked to copy under "Possibly outdated" for one failed claim."""
    shown = c.text if c.kind == "link" and c.text.startswith("[[") else f"`{c.text}`"
    return f"- `{c.note}`: {c.kind} {shown} — {c.detail or 'failed'}"


def report(claims: list[Claim], stale_days: int = STALE_DAYS) -> str:
    """FACTCHECK.md: the numbers, the failed claims as lines ready to copy, the old notes, then
    everything that was checked, note by note."""
    n = counts(claims)
    lines = ["# Fact check", "",
             "Made by code before you started, offline, on this Mac. These results are facts: do not redo them.",
             "", f"- Checked: {n['checked']}", f"- Failed: {n['failed']}",
             f"- Could not be verified: {n['unverifiable']}",
             f"- Notes older than {stale_days} days: {n['old_notes']}", "",
             "## Failed claims", ""]
    failed = failures(claims)
    if failed:
        lines += ["Each of these MUST appear under \"## Possibly outdated\": copy the line, then add your "
                  "explanation after it.", ""] + [failure_line(c) for c in failed]
    else:
        lines.append("- none")
    lines += ["", "## Old notes", "",
              "Old is not the same as outdated: read the note and judge.", ""]
    old: dict[str, list[str]] = {}
    for c in claims:
        if c.kind == "age" and c.result == OLD:
            old.setdefault(c.note, []).append(f"{c.text} ({c.detail})")
    lines += [f"- `{note}`: {'; '.join(parts)}" for note, parts in old.items()] or ["- none"]
    lines += ["", "## Everything that was checked", ""]
    by_note: dict[str, list[Claim]] = {}
    for c in claims:
        if c.kind in VERIFIABLE:
            by_note.setdefault(c.note, []).append(c)
    for note, items in by_note.items():
        lines.append(f"### `{note}`")
        lines += [f"- {c.kind} `{c.text}`: {c.result}{' — ' + c.detail if c.detail else ''}" for c in items]
        lines.append("")
    if not by_note:
        lines.append("- no path, link or command found in the notes")
    return "\n".join(lines).rstrip() + "\n"


def to_json(claims: list[Claim]) -> list[dict]:
    return [dataclasses.asdict(c) for c in claims]


def from_json(data: list[dict]) -> list[Claim]:
    return [Claim(**d) for d in data]
