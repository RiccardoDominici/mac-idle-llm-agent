"""Morning report (docs/design.md §8): deterministic facts of the night from the journal and the queue,
a short Markdown text saved in the journal, optional publication as a row of a Notion data source
(config section `report`), and the rule that says when to publish. Stdlib only. The journal already masks secrets; nothing here adds any.

Notion: POST /v1/pages with parent {"type": "data_source_id", ...}; blocks go in "children" (max 100).
"""
from __future__ import annotations

import dataclasses
import datetime as dt

from idle_agent.queue.base import Queue
from idle_agent.queue.notion import NotionClient, load_token, page_url, rich_text
from idle_agent.journal import Journal
from idle_agent.model import State

MAX_BULLETS = 8                 # bullets per section before "and N more"
MAX_OUTCOME = 160               # characters of outcome/error shown in the text
MAX_BLOCKS = 100                # Notion accepts at most 100 children per request


# ---------------------------------------------------------------- facts

def _aware(d: dt.datetime) -> dt.datetime:
    """Naive datetimes are local time (as the journal writes them)."""
    return d if d.tzinfo is not None else d.astimezone()


def _short(s: str, n: int = MAX_OUTCOME) -> str:
    s = " ".join(str(s).split())          # one line: a bullet must not break the Markdown
    return s if len(s) <= n else s[: n - 1] + "…"


def _events(journal: Journal, since: dt.datetime, until: dt.datetime) -> list[tuple[dt.datetime, dict]]:
    """Journal events with since <= time < until, in time order. Reads one file per day the window touches."""
    start, end = _aware(since), _aware(until)
    out: list[tuple[dt.datetime, dict]] = []
    day = since.date()
    while day <= until.date():
        for r in journal.read(day):
            try:
                when = _aware(dt.datetime.fromisoformat(r["time"]))
            except (KeyError, TypeError, ValueError):
                continue
            if start <= when < end:
                out.append((when, r))
        day += dt.timedelta(days=1)
    out.sort(key=lambda x: x[0])
    return out


def collect(queue: Queue, journal: Journal, start: dt.datetime, end: dt.datetime) -> dict:
    """Facts of the night between start (included) and end (excluded). Pure reading: no writes."""
    taken: dict[str, dict] = {}       # last task_taken per task id
    finished: dict[str, dict] = {}      # last task_finished per task id
    interruptions: list[str] = []
    lessons_cut: set[str] = set()       # ids of lessons that the size cap kept out of a prompt
    errors: list[str] = []
    freezes: list[dict] = []            # apps frozen while the model worked, and how they were thawed
    thaws: list[dict] = []
    swap_max: int | None = None
    gave_up: list[dict] = []            # memory_backoff: the agent stopped trying for the night
    model_seconds = 0.0
    on_since: dt.datetime | None = None

    for when, r in _events(journal, start, end):
        event = r.get("event")
        if event == "task_taken":
            taken[r.get("task")] = r
        elif event == "task_finished":
            finished[r.get("task")] = r
        elif event == "model_start":
            if on_since is None:
                on_since = when
        elif event == "model_stopped":
            since = on_since if on_since is not None else _aware(start)
            model_seconds += max(0.0, (when - since).total_seconds())
            on_since = None
        elif event == "interruption":
            interruptions.append(str(r.get("reason", "")))
        elif event == "lessons":
            lessons_cut |= {str(i) for i in r.get("left_out") or []}
        elif event == "freeze":
            freezes.append({"apps": list(r.get("apps") or []), "count": r.get("count"), "rss_mb": r.get("rss_mb")})
        elif event == "thaw":
            thaws.append({"reason": str(r.get("reason", "")), "rss_mb_at_freeze": r.get("rss_mb_at_freeze"),
                          "rss_mb_at_thaw": r.get("rss_mb_at_thaw")})
        elif event == "memory_backoff":
            gave_up.append({"at": when.strftime("%H:%M"), "stops": r.get("stops")})
        elif event == "guard":
            sensors = r.get("sensors") or {}
            if sensors.get("swap_mb") is not None:
                swap = int(sensors["swap_mb"])
                swap_max = swap if swap_max is None else max(swap_max, swap)
        if "error" in r:
            errors.append(_short(r["error"]))
    if on_since is not None:         # still on at the end of the window
        model_seconds += max(0.0, (_aware(end) - on_since).total_seconds())

    done: list[dict] = []
    needs_review: list[dict] = []
    failed: list[dict] = []
    requeued = 0
    for id_, ev in finished.items():
        if not id_:
            continue
        c = queue.read(id_)           # the queue holds the current title, result and outcome
        title = c.title if c else taken.get(id_, {}).get("title", "")
        state = ev.get("state")
        if state == State.DONE.value:
            done.append({"id": id_, "title": title,
                          "proactive": bool(taken.get(id_, {}).get("proactive", False))})
        elif state == State.NEEDS_REVIEW.value:
            needs_review.append({"id": id_, "title": title,
                                 "result": (c.result if c else ev.get("result", "")) or ""})
        elif state == State.FAILED.value:
            failed.append({"id": id_, "title": title,
                            "outcome": _short((c.outcome if c else ev.get("outcome", "")) or "")})
        elif state == State.QUEUED.value:
            requeued += 1

    proactive = sum(1 for r in taken.values() if r.get("proactive"))

    return {
        "from": _aware(start).isoformat(timespec="seconds"),
        "to": _aware(end).isoformat(timespec="seconds"),
        "done": done,
        "needs_review": needs_review,
        "failed": failed,
        "requeued": requeued,
        "proactive_tasks": proactive,
        "queued_tasks": len(taken) - proactive,
        "model_minutes": int(model_seconds // 60),
        "interruptions": interruptions,
        "errors": errors,
        "swap_mb_max": swap_max,
        "memory_backoffs": gave_up,
        "freezes": freezes,
        "thaws": thaws,
        "lessons_left_out": sorted(lessons_cut),
        "lessons": [],                  # filled by the Reporter (lessons.summary needs the config)
    }


# ---------------------------------------------------------------- text

def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _duration(minutes: int) -> str:
    hours, mins = divmod(int(minutes), 60)
    return f"{hours} h {mins} min" if hours else f"{mins} min"


def _bullets(entries: list[str]) -> list[str]:
    """First MAX_BULLETS bullets, then a count of the rest."""
    if len(entries) <= MAX_BULLETS:
        return [f"- {v}" for v in entries]
    return [f"- {v}" for v in entries[:MAX_BULLETS]] + [f"- and {len(entries) - MAX_BULLETS} more"]


def _section(title: str, entries: list[str]) -> list[str]:
    return [f"## {title}", *_bullets(entries)]


def _frozen_line(freezes: list[dict], thaws: list[dict]) -> str:
    """One line on the apps frozen while the model worked: how often, which, the memory they let go."""
    if not freezes:
        return ""
    apps = sorted({a for f in freezes for a in f["apps"]})
    line = f"apps frozen {_plural(len(freezes), 'time', 'times')} while the model worked: {_short(', '.join(apps), 160)}"
    pairs = [(t["rss_mb_at_freeze"], t["rss_mb_at_thaw"]) for t in thaws
             if isinstance(t.get("rss_mb_at_freeze"), (int, float)) and isinstance(t.get("rss_mb_at_thaw"), (int, float))]
    if len(pairs) == 1:
        line += f"; their resident memory went from {round(pairs[0][0])} MB to {round(pairs[0][1])} MB"
    elif pairs:
        # per freeze, never a total: the same apps are frozen again at every model load, and 34 freezes
        # of 240 MB summed read as if 8 GB had been frozen at once
        before, after = [p[0] for p in pairs], [p[1] for p in pairs]
        line += (f"; each time their resident memory went from about {round(sum(before) / len(pairs))} MB "
                 f"(at most {round(max(before))} MB) to about {round(sum(after) / len(pairs))} MB")
    by_watchdog = sum(1 for t in thaws if t["reason"].startswith("watchdog"))
    if thaws:
        line += f"; thawed {_plural(len(thaws), 'time', 'times')}" + (f" ({by_watchdog} by the watchdog)" if by_watchdog else "")
    if len(thaws) < len(freezes):
        line += "; a freeze has no thaw in the journal: run `idle-agent thaw` if an app does not respond"
    return line


def render(facts: dict) -> str:
    """Short plain Markdown: a summary sentence, then only the non-empty sections."""
    n_done = len(facts["done"])
    n_review = len(facts["needs_review"])
    n_failed = len(facts["failed"])
    line = (f"Last night: {_plural(n_done, 'task done', 'tasks done')}, {n_review} to review, "
            f"{n_failed} failed; model running for {_duration(facts['model_minutes'])}.")
    lines: list[str] = [line]

    if facts["needs_review"]:
        lines += [""] + _section("Needs review", [
            f"{_short(x['title'], 120)}: {_short(x['result']) or 'no file given'}"
            for x in facts["needs_review"]])

    if facts["failed"]:
        lines += [""] + _section("Failed", [
            f"{_short(x['title'], 120)}: {_short(x['outcome']) or 'reason not recorded'}"
            for x in facts["failed"]])

    interruption_items = [_short(m) for m in facts["interruptions"]]
    if facts["requeued"]:
        interruption_items.append(f"{_plural(facts['requeued'], 'task requeued', 'tasks requeued')} "
                                  "for another attempt")
    if interruption_items:
        lines += [""] + _section("Interruptions", interruption_items)

    memory_items = [f"peak swap {facts['swap_mb_max']} MB"] if facts.get("swap_mb_max") is not None else []
    memory_items += [f"stopped trying for the night at {x['at']}: memory ran short {x['stops']} times in a row "
                     "with no task finished in between" for x in facts.get("memory_backoffs") or []]
    frozen_line = _frozen_line(facts.get("freezes") or [], facts.get("thaws") or [])
    if frozen_line:
        memory_items.append(frozen_line)
    if memory_items:
        lines += [""] + _section("Memory", memory_items)

    lesson_items = [f"{x['id']} ({x['type']}): {x['stats_text']}" for x in facts.get("lessons") or []]
    if facts.get("lessons_left_out"):
        lesson_items.append(f"left out of the prompts by the size cap (lessons_max_chars): "
                            f"{', '.join(facts['lessons_left_out'])}")
    if lesson_items:
        lines += [""] + _section("Lessons", lesson_items)

    if facts["errors"]:
        last = facts["errors"][-3:]
        lines += [""] + _section("Errors", [
            f"{_plural(len(facts['errors']), 'error recorded', 'errors recorded')}; latest:"] +
            [_short(e) for e in last])

    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- Notion

def _blocks(body: str) -> list[dict]:
    """Markdown lines -> Notion blocks: '#' -> heading_2, '- ' -> bulleted_list_item, else paragraph."""
    blocks: list[dict] = []
    for line in body.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("#"):
            kind, t = "heading_2", line.lstrip("#").strip()
        elif line.startswith("- "):
            kind, t = "bulleted_list_item", line[2:].strip()
        else:
            kind, t = "paragraph", line
        blocks.append({"object": "block", "type": kind, kind: {"rich_text": rich_text(t)}})
    if len(blocks) > MAX_BLOCKS:
        blocks = blocks[: MAX_BLOCKS - 1] + [{"object": "block", "type": "paragraph", "paragraph": {
            "rich_text": rich_text("[report truncated]")}}]
    return blocks


@dataclasses.dataclass(frozen=True)
class BoardMapping:
    """How the report becomes a row of the user's Notion data source: which property is the title, and
    what else the row must carry. Only the title is sent by default; everything else is opt-in, because
    every board has its own columns."""
    title: str = "Title"                                         # the title property
    due: str = ""                                                # date property: one week after the report
    sender: str = ""                                             # rich-text property: the sender name
    select: dict = dataclasses.field(default_factory=dict)       # fixed select values, {property: option}
    text: dict = dataclasses.field(default_factory=dict)         # fixed rich-text values, {property: text}

    @classmethod
    def from_dict(cls, d: dict | None) -> "BoardMapping":
        d = {k: v for k, v in (d or {}).items() if not k.startswith("_")}
        unknown = set(d) - {f.name for f in dataclasses.fields(cls)}
        if unknown:
            raise ValueError(f"unknown report mapping keys: {', '.join(sorted(unknown))}")
        return cls(**d)


def _properties(title: str, due: dt.date, sender: str, mapping: BoardMapping) -> dict:
    props: dict = {mapping.title: {"title": rich_text(title)}}
    if mapping.due:
        props[mapping.due] = {"date": {"start": due.isoformat()}}
    if mapping.sender:
        props[mapping.sender] = {"rich_text": rich_text(sender)}
    for name, option in mapping.select.items():
        props[name] = {"select": {"name": option}}
    for name, text in mapping.text.items():
        props[name] = {"rich_text": rich_text(text)}
    return props


def publish(client: NotionClient, data_source_id: str, title: str, body: str, due: dt.date,
            sender: str = "", mapping: BoardMapping = BoardMapping()) -> str:
    """Create a row in the given data source with the report as page body. Returns the page URL."""
    page = client._request("POST", "/v1/pages", {
        "parent": {"type": "data_source_id", "data_source_id": data_source_id},
        "properties": _properties(title, due, sender, mapping),
        "children": _blocks(body),
    })
    return page.get("url") or page_url(page.get("id", ""))


def client_from_config(cfg) -> NotionClient | None:
    """A client for publishing the report, None unless a report data source and a token are configured."""
    if not cfg.report.notion_data_source_id:
        return None
    token = load_token(cfg.notion.token_file)
    return NotionClient(token) if token else None


# ---------------------------------------------------------------- when

def should_publish(now: dt.datetime, last_report: dt.date | None, worked: bool, report_hour: int = 7,
                   is_night=None) -> bool:
    """True once per morning: at/after `report_hour` local (the end of the night window, cfg.night_end)
    and not inside the night window (`is_night(hour)`, for windows that start in the evening), the agent
    worked since the previous report, and no report was published today."""
    local = _aware(now).astimezone()
    if not worked or local.hour < report_hour or (is_night is not None and is_night(local.hour)):
        return False
    return last_report != local.date()


class Reporter:
    """Decides and publishes the morning report (docs/design.md §8). Remembers the last report in a small
    JSON file in the data dir; always saves the text locally, and also publishes it to Notion when the
    `report` section of the config names a data source and Notion works."""

    def __init__(self, cfg, queue: Queue, journal: Journal, client: NotionClient | None):
        import json
        from pathlib import Path
        self._json, self.cfg, self.queue, self.journal, self.client = json, cfg, queue, journal, client
        self.file = Path(cfg.data_dir) / "report_state.json"

    def _read(self) -> dict:
        try:
            return self._json.loads(self.file.read_text())
        except (FileNotFoundError, ValueError):
            return {}

    def maybe_publish(self, now: dt.datetime) -> str | None:
        """Publish if it is time. Returns the Notion URL or local path, or None if nothing was done."""
        st = self._read()
        last = dt.date.fromisoformat(st["day"]) if st.get("day") else None
        since = dt.datetime.fromisoformat(st["until"]) if st.get("until") else now - dt.timedelta(hours=24)
        facts = collect(self.queue, self.journal, since, now)
        worked = bool(facts["done"] or facts["needs_review"] or facts["failed"]
                           or facts["requeued"] or facts["model_minutes"])
        if not should_publish(now, last, worked, self.cfg.night_end, self.cfg.is_night):
            return None
        try:
            from idle_agent import lessons
            facts["lessons"] = lessons.summary(self.cfg, self.journal.folder)
        except Exception as e:       # the lessons are an extra: never lose the report for them
            self.journal.error("report_lessons_failed", e)
        body = render(facts)
        sender = self.cfg.report.sender
        title = f"Night report {now.date().isoformat()} ({sender})"
        local = self.journal.save_task_file("reports", f"{now.date().isoformat()}.md", f"# {title}\n\n{body}\n")
        where = str(local)
        if self.client is not None and self.cfg.report.notion_data_source_id:
            try:
                where = publish(self.client, self.cfg.report.notion_data_source_id, title, body,
                                now.date() + dt.timedelta(days=7), sender,
                                BoardMapping.from_dict(self.cfg.report.mapping))
            except Exception as e:   # Notion down: the local copy stays, try again is not needed
                self.journal.error("report_notion_failed", e)
        self.file.write_text(self._json.dumps({"day": now.date().isoformat(), "until": now.isoformat()}))
        self.journal.write("report", where=where)
        return where
