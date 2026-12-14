"""Notion backend for the queue (docs/design.md §3): REST client, conversions, and a NotionQueue
that keeps a local SQLite mirror in sync. Stdlib only (urllib, json).

Sources (developers.notion.com, checked 2026-12-09):
- Query a data source: POST /v1/data_sources/{data_source_id}/query?filter_properties=… (every mapped
  column: since 2026-12-01 only the title is returned otherwise), body filter/sorts/start_cursor/
  page_size, response results/has_more/next_cursor
  https://developers.notion.com/reference/query-a-data-source
- Create a page under a data source: POST /v1/pages with
  parent {"type": "data_source_id", "data_source_id": "..."} and properties
  https://developers.notion.com/reference/post-page
- Update page properties: PATCH /v1/pages/{page_id}, body {"properties": {...}}; omitted properties
  keep their value, arrays replace the whole array
  https://developers.notion.com/reference/patch-page
- Header Notion-Version: "2026-12-01" (latest listed; "2026-03-11" also accepted)
- Rate limits: 180 requests/min (about 3/s) per connection, about 3/s for data source queries;
  429 carries Retry-After in whole seconds (body additional_data.retry_after as fallback);
  retry 429 and 529 with backoff; public_api_request_blocked is not retryable
  https://developers.notion.com/reference/request-limits
- Rich text: text.content max 2000 characters per object; arrays max 100 elements
  https://developers.notion.com/reference/request-limits (size limits section)
"""
from __future__ import annotations

import dataclasses
import json
import logging
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from idle_agent import atomic
from idle_agent.queue.base import Queue
from idle_agent.model import Task, State, TaskType, UnknownType

if TYPE_CHECKING:  # only for type hints; avoids a runtime dependency on config
    from idle_agent.config import Config

log = logging.getLogger(__name__)

NOTION_BASE = "https://api.notion.com"
NOTION_VERSION = "2026-12-01"
MAX_RICH_UNITS = 2000        # text.content limit (UTF-16 units, the stricter count)
MAX_RICH_ITEMS = 100         # rich_text array limit
MAX_TRIES = 5
TIMEOUT_S = 30
BACKOFF_BASE_S = 0.5
BACKOFF_CAP_S = 60.0
SYNC_MIN_INTERVAL_S = 60.0

# (method, url, headers, body bytes or None, timeout) -> (status, lowercase headers, raw body)
Transport = Callable[[str, str, dict, "bytes | None", float], "tuple[int, dict, bytes]"]


class NotionError(Exception):
    """Notion returned an error or stayed unreachable after all retries."""

    def __init__(self, msg: str, status: int | None = None, code: str | None = None):
        super().__init__(msg)
        self.status = status
        self.code = code


# ---------------------------------------------------------------- names used by the database

PROPERTY_FIELDS = ("title", "type", "instructions", "folder", "priority", "state", "requested_by", "outcome",
                   "result", "duration_min", "attempts", "proactive", "local_id", "code")


@dataclasses.dataclass(frozen=True)
class NotionMapping:
    """The Notion database's own names: one property name per task field, and the select option that
    stands for every state, task type and priority. The agent only ever uses its own (English) values;
    this object translates on the way in and on the way out, so a database in another language, or
    with other column names, only needs another mapping (see `from_dict`).

    `code` is the database's unique-id column and `local_id` the text column that carries our task id.
    """
    properties: dict = dataclasses.field(default_factory=lambda: {
        "title": "Title", "type": "Type", "instructions": "Instructions", "folder": "Folder",
        "priority": "Priority", "state": "State", "requested_by": "Requested by", "outcome": "Outcome",
        "result": "Result", "duration_min": "Duration (min)", "attempts": "Attempts",
        "proactive": "Proactive", "local_id": "Local ID", "code": "Code"})
    states: dict = dataclasses.field(default_factory=lambda: {s: s.value for s in State})
    types: dict = dataclasses.field(default_factory=lambda: {t: t.value for t in TaskType})
    priorities: dict = dataclasses.field(default_factory=lambda: {1: "High", 2: "Normal", 3: "Low"})

    @classmethod
    def from_dict(cls, d: dict | None) -> "NotionMapping":
        """Mapping from plain data (JSON-friendly, so it can live in the config file); whatever is
        missing keeps its English default. Shape:
        {"properties": {"title": "Titolo", …}, "states": {"Queued": "In attesa", …},
         "types": {"research": "ricerca", …}, "priorities": {"high": "Alta", "normal": …, "low": …}}"""
        d = d or {}
        base = cls()
        unknown = set(d.get("properties", {})) - set(PROPERTY_FIELDS)
        if unknown:
            raise ValueError(f"unknown Notion property fields: {', '.join(sorted(unknown))}")
        levels = {"high": 1, "normal": 2, "low": 3}
        valid = {t.value for t in TaskType}
        stale = sorted(set(d.get("types", {})) - valid)
        if stale:                      # also a type that existed once: remove its line from the mapping
            raise ValueError(f"not task types: {', '.join(stale)} (the types are: {', '.join(sorted(valid))})")
        return cls(
            properties={**base.properties, **d.get("properties", {})},
            states={**base.states, **{State(k): v for k, v in d.get("states", {}).items()}},
            types={**base.types, **{TaskType(k): v for k, v in d.get("types", {}).items()}},
            priorities={**base.priorities, **{levels[k]: v for k, v in d.get("priorities", {}).items()}})

    def prop(self, field: str) -> str:
        return self.properties[field]

    def state_name(self, state: State) -> str:
        return self.states[state]

    def state_from(self, name: str) -> State:
        for state, n in self.states.items():
            if n == name:
                return state
        raise ValueError(f"'{name}' is not a state of the Notion database")

    def type_name(self, task_type: TaskType) -> str:
        return self.types[task_type]

    def type_from(self, name: str) -> TaskType | UnknownType:
        """The type behind a select option. An option that stands for no type (the option of a type
        removed since, or one added by hand) gives an UnknownType with the option's own name: the
        page is still read, and if it is queued the task fails with a clear outcome instead of
        waiting in the queue for ever. No option at all raises ValueError: the row is still being
        filled in, and the caller skips it."""
        for task_type, n in self.types.items():
            if n == name:
                return task_type
        if not name:
            raise ValueError("the page has no task type yet")
        return UnknownType(name)

    def priority_name(self, priority: int) -> str:
        return self.priorities.get(priority, self.priorities[2])

    def priority_from(self, name: str) -> int:
        for priority, n in self.priorities.items():
            if n == name:
                return priority
        return 2


DEFAULT_MAPPING = NotionMapping()


def page_url(id_: str) -> str:
    """Where Notion shows the page or database with this id; "" without an id."""
    bare = str(id_ or "").replace("-", "").strip()
    return f"https://www.notion.so/{bare}" if bare else ""


# ---------------------------------------------------------------- token

def load_token(path: Path) -> str | None:
    """Read the integration token from a file. Warns if the file is readable by group or others.
    The token is never logged."""
    if not path.exists():
        return None
    if path.stat().st_mode & 0o077:
        log.warning("The Notion token file %s is readable by group or others: run chmod 600.", path)
    token = path.read_text().strip()
    return token or None


def client_from_config(cfg: "Config") -> "NotionClient | None":
    """NotionClient for the queue's data source, with the database's names from the config. None when
    Notion is not configured (no data source id) or there is no token: local-only mode."""
    if not cfg.notion.configured:
        return None
    token = load_token(cfg.notion.token_file)
    if not token:
        return None
    return NotionClient(token, data_source_id=cfg.notion.data_source_id,
                        mapping=NotionMapping.from_dict(cfg.notion.mapping))


# ---------------------------------------------------------------- HTTP client

def _transport_urllib(method: str, url: str, headers: dict, body: bytes | None, timeout: float):
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read()
    except urllib.error.HTTPError as e:   # must come before OSError (HTTPError is a URLError)
        return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read()


def _error_body(raw: bytes) -> tuple[str, str]:
    try:
        d = json.loads(raw or b"{}")
        return str(d.get("code", "")), str(d.get("message", ""))
    except (ValueError, AttributeError):
        return "", raw[:200].decode("utf-8", "replace")


def _retry_after(headers: dict | None, raw: bytes | None) -> float | None:
    """Seconds requested by Notion: Retry-After header first, then additional_data.retry_after."""
    if headers and headers.get("retry-after") is not None:
        try:
            return max(0.0, float(headers["retry-after"]))
        except ValueError:
            pass
    if raw:
        try:
            v = json.loads(raw).get("additional_data", {}).get("retry_after")
            return max(0.0, float(v)) if v is not None else None
        except (ValueError, TypeError, AttributeError):
            return None
    return None


class NotionClient:
    def __init__(
        self,
        token: str,
        version: str = NOTION_VERSION,
        data_source_id: str = "",
        transport: Transport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        jitter: Callable[[], float] = random.random,
        mapping: NotionMapping = DEFAULT_MAPPING,
    ):
        if not token:
            raise ValueError("empty Notion token")
        self._token = token
        self.version = version
        self._ds = data_source_id
        self._transport = transport or _transport_urllib
        self._sleep = sleep
        self._jitter = jitter
        self.mapping = mapping

    def __repr__(self) -> str:
        return "NotionClient(token=<redacted>)"

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self._token}",
            "Notion-Version": self.version,
            "Content-Type": "application/json",
        }

    def _wait(self, attempt: int, headers: dict | None, raw: bytes | None) -> None:
        seconds = _retry_after(headers, raw)
        if seconds is None:   # exponential backoff with jitter
            seconds = min(BACKOFF_BASE_S * 2 ** (attempt - 1), BACKOFF_CAP_S) + self._jitter() * BACKOFF_BASE_S
        self._sleep(seconds)

    def _request(self, method: str, path: str, body: dict | None = None) -> dict:
        url = NOTION_BASE + path
        data = json.dumps(body).encode("utf-8") if body is not None else None
        for attempt in range(1, MAX_TRIES + 1):
            try:
                status, headers, raw = self._transport(method, url, self._headers(), data, TIMEOUT_S)
            except OSError as e:   # network error or timeout
                if attempt == MAX_TRIES:
                    raise NotionError(f"Notion unreachable ({e.__class__.__name__}) after {MAX_TRIES} attempts") from e
                self._wait(attempt, None, None)
                continue
            if 200 <= status < 300:
                return json.loads(raw or b"{}")
            code, msg = _error_body(raw)
            retryable = (status in (429, 529) or 500 <= status < 600) and code != "public_api_request_blocked"
            if not retryable or attempt == MAX_TRIES:
                raise NotionError(f"HTTP {status} {code}: {msg}", status, code)
            log.info("Notion HTTP %s, retrying (%d/%d)", status, attempt + 1, MAX_TRIES)
            self._wait(attempt, headers, raw)
        raise AssertionError("unreachable")

    # public API -------------------------------------------------------

    def _properties_qs(self) -> str:
        """`?filter_properties=…` naming every mapped column. Since API version 2026-12-01 a query returns
        only each page's title unless the properties are named; there is no "all" value."""
        names = dict.fromkeys(self.mapping.prop(f) for f in PROPERTY_FIELDS)
        return "?" + "&".join("filter_properties=" + urllib.parse.quote(n, safe="") for n in names)

    def query_queued(self) -> list[dict]:
        """All pages of the data source whose state is Queued (paginated)."""
        query = {"filter": {"property": self.mapping.prop("state"),
                            "select": {"equals": self.mapping.state_name(State.QUEUED)}}}
        pages: list[dict] = []
        cursor = None
        while True:
            body = dict(query, page_size=100)
            if cursor:
                body["start_cursor"] = cursor
            r = self._request("POST", f"/v1/data_sources/{self._ds}/query{self._properties_qs()}", body)
            pages.extend(r.get("results", []))
            cursor = r.get("next_cursor")
            if not r.get("has_more") or not cursor:
                return pages

    def create_page(self, props: dict) -> dict:
        return self._request("POST", "/v1/pages", {
            "parent": {"type": "data_source_id", "data_source_id": self._ds},
            "properties": props,
        })

    def update_page(self, page_id: str, props: dict) -> dict:
        return self._request("PATCH", f"/v1/pages/{page_id}", {"properties": props})

    def read_page(self, page_id: str) -> dict:
        return self._request("GET", f"/v1/pages/{page_id}")

    def read_data_source(self, data_source_id: str | None = None) -> dict:
        """The data source object, with its `properties` schema ({name: {"type": ..., ...}})."""
        return self._request("GET", f"/v1/data_sources/{data_source_id or self._ds}")

    def create_database(self, parent_page_id: str, title: str, properties: dict) -> dict:
        """Create a database (with its first data source) under a page the integration can edit."""
        return self._request("POST", "/v1/databases", {
            "parent": {"type": "page_id", "page_id": parent_page_id},
            "title": rich_text(title),
            "initial_data_source": {"properties": properties},
        })


# ---------------------------------------------------------------- conversions

def _split(text: str, limit: int) -> list[str]:
    """Split text into chunks of at most `limit` UTF-16 units, never splitting a character."""
    out: list[str] = []
    cur: list[str] = []
    n = 0
    for ch in text:
        w = 2 if ord(ch) > 0xFFFF else 1
        if n + w > limit:
            out.append("".join(cur))
            cur, n = [], 0
        cur.append(ch)
        n += w
    if cur:
        out.append("".join(cur))
    return out


def rich_text(text: str) -> list[dict]:
    """Text -> Notion rich_text array. Long text is split into several objects of <= 2000 units;
    beyond 100 objects (about 200k chars) the tail is cut and marked."""
    if not text:
        return []
    chunks = _split(text, MAX_RICH_UNITS)
    if len(chunks) > MAX_RICH_ITEMS:
        marker = " [truncated]"
        budget = MAX_RICH_ITEMS * (MAX_RICH_UNITS - 1) - len(marker)
        prefix = []
        n = 0
        for ch in text:
            w = 2 if ord(ch) > 0xFFFF else 1
            if n + w > budget:
                break
            prefix.append(ch)
            n += w
        chunks = _split("".join(prefix) + marker, MAX_RICH_UNITS)
    return [{"type": "text", "text": {"content": p}} for p in chunks]


def text_from_rich(items: list[dict] | None) -> str:
    return "".join(
        it.get("plain_text") or it.get("text", {}).get("content", "")
        for it in (items or [])
    )


def _prop_text(prop: dict | None) -> str:
    if not prop:
        return ""
    return text_from_rich(prop.get("title") or prop.get("rich_text") or [])


def _sel(prop: dict | None) -> str:
    sel = (prop or {}).get("select")
    return sel["name"] if sel else ""


def _num(prop: dict | None) -> float:
    v = (prop or {}).get("number")
    return float(v) if v is not None else 0.0


def _chk(prop: dict | None) -> bool:
    return bool((prop or {}).get("checkbox", False))


def task_from_page(page: dict, mapping: NotionMapping = DEFAULT_MAPPING) -> Task:
    """Notion page -> Task. Local id = the local-id property if set, else 'n' + the unique-id number.
    An unknown state name or an empty type raises ValueError: the caller skips that page. An unknown
    type name does not (see NotionMapping.type_from)."""
    p = page.get("properties", {})
    prop = lambda field: p.get(mapping.prop(field))
    notion_id = page["id"]
    number = ((prop("code") or {}).get("unique_id") or {}).get("number")
    local_id = _prop_text(prop("local_id")).strip()
    if not local_id:
        if number is None:
            raise ValueError(f"page {notion_id} has neither '{mapping.prop('code')}' nor '{mapping.prop('local_id')}'")
        local_id = f"n{number}"
    return Task(
        title=_prop_text(prop("title")),
        type=mapping.type_from(_sel(prop("type"))),
        instructions=_prop_text(prop("instructions")),
        folder=_prop_text(prop("folder")),
        priority=mapping.priority_from(_sel(prop("priority"))),
        requested_by=_prop_text(prop("requested_by")),
        state=mapping.state_from(_sel(prop("state"))),
        outcome=_prop_text(prop("outcome")),
        result=_prop_text(prop("result")),
        duration_min=_num(prop("duration_min")),
        attempts=int(_num(prop("attempts"))),
        proactive=_chk(prop("proactive")),
        id=local_id,
        notion_id=notion_id,
        created=page.get("created_time", ""),
        modified=page.get("last_edited_time", ""),
    )


def properties_from_task(c: Task, mapping: NotionMapping = DEFAULT_MAPPING) -> dict:
    """Task -> Notion properties. Read-only columns (unique id, created, last edited) are never sent."""
    name = mapping.prop
    properties = {
        name("title"): {"title": rich_text(c.title)},
        name("instructions"): {"rich_text": rich_text(c.instructions)},
        name("folder"): {"rich_text": rich_text(c.folder)},
        name("priority"): {"select": {"name": mapping.priority_name(c.priority)}},
        name("state"): {"select": {"name": mapping.state_name(c.state)}},
        name("requested_by"): {"rich_text": rich_text(c.requested_by)},
        name("outcome"): {"rich_text": rich_text(c.outcome)},
        name("result"): {"rich_text": rich_text(c.result)},
        name("duration_min"): {"number": float(c.duration_min)},
        name("attempts"): {"number": int(c.attempts)},
        name("proactive"): {"checkbox": bool(c.proactive)},
        name("local_id"): {"rich_text": rich_text(c.id)},
    }
    # A type this version does not have is never written: the page keeps the option it already has
    # (sending a name would make Notion create a new select option).
    if isinstance(c.type, TaskType):
        properties[name("type")] = {"select": {"name": mapping.type_name(c.type)}}
    return properties


# ---------------------------------------------------------------- schema of the queue database

# Notion property type of every task field (what task_from_page reads and properties_from_task writes)
PROPERTY_TYPES = {"title": "title", "type": "select", "instructions": "rich_text", "folder": "rich_text",
                  "priority": "select", "state": "select", "requested_by": "rich_text", "outcome": "rich_text",
                  "result": "rich_text", "duration_min": "number", "attempts": "number", "proactive": "checkbox",
                  "local_id": "rich_text", "code": "unique_id"}


def select_options(mapping: NotionMapping = DEFAULT_MAPPING) -> dict[str, list[str]]:
    """The options each select field must offer, by field, in the database's own names."""
    return {"type": [mapping.type_name(t) for t in TaskType],
            "state": [mapping.state_name(s) for s in State],
            "priority": [mapping.priority_name(p) for p in (1, 2, 3)]}


def database_schema(mapping: NotionMapping = DEFAULT_MAPPING, code_prefix: str = "TASK") -> dict:
    """The `properties` object that creates a queue database matching the mapping."""
    options = select_options(mapping)
    schema: dict = {}
    for field in PROPERTY_FIELDS:
        kind = PROPERTY_TYPES[field]
        if kind == "select":
            spec = {"select": {"options": [{"name": n} for n in options[field]]}}
        elif kind == "number":
            spec = {"number": {"format": "number"}}
        elif kind == "unique_id":
            spec = {"unique_id": {"prefix": code_prefix}}
        else:
            spec = {kind: {}}
        schema[mapping.prop(field)] = spec
    return schema


def schema_problems(properties: dict, mapping: NotionMapping = DEFAULT_MAPPING) -> list[str]:
    """What a data source's `properties` lack to work as the queue: missing properties, wrong types,
    missing select options. Empty list = the database matches the mapping."""
    problems = []
    options = select_options(mapping)
    for field in PROPERTY_FIELDS:
        name, kind = mapping.prop(field), PROPERTY_TYPES[field]
        prop = properties.get(name)
        if prop is None:
            problems.append(f"property '{name}' ({kind}) is missing")
            continue
        if prop.get("type") != kind:
            problems.append(f"property '{name}' is of type {prop.get('type')}, expected {kind}")
            continue
        if kind == "select":
            have = {o.get("name") for o in (prop.get("select") or {}).get("options", [])}
            missing = [n for n in options[field] if n not in have]
            if missing:
                problems.append(f"property '{name}' lacks the options: {', '.join(missing)}")
    return problems


def missing_properties(properties: dict, mapping: NotionMapping = DEFAULT_MAPPING) -> list[str]:
    """Names of the mapped columns a data source does not have at all (a subset of schema_problems)."""
    return [mapping.prop(f) for f in PROPERTY_FIELDS if mapping.prop(f) not in properties]


# ---------------------------------------------------------------- queue backend

class NotionQueue(Queue):
    """Queue backed by Notion, reading and writing through a local mirror (docs/design.md §3).

    The mirror is written first; tasks whose Notion write failed are kept in a pending set
    (persisted to `pending_file` when given) and pushed at the next sync. With client=None
    everything stays local until a client is supplied.
    """

    def __init__(self, mirror: Queue, client: NotionClient | None = None,
                 pending_file: Path | None = None, clock: Callable[[], float] = time.monotonic):
        self._mirror = mirror
        self._client = client
        # the client carries the names of its database; a fake client without them gets the defaults
        self._mapping: NotionMapping = getattr(client, "mapping", None) or DEFAULT_MAPPING
        self._file = pending_file
        self._clock = clock
        self._last_sync: float | None = None
        self._pending: set[str] = self._load_pending()

    # pending set --------------------------------------------------------

    def _load_pending(self) -> set[str]:
        if self._file and self._file.exists():
            try:
                return set(json.loads(self._file.read_text()))
            except (ValueError, TypeError):
                log.warning("The file of tasks waiting to be synced cannot be read: %s", self._file)
        return set()

    def _merge_pending(self) -> None:
        """Another process (a CLI `add` while the loop runs) may have added ids to the file since we read
        it: take them in, so that saving our set never drops theirs."""
        self._pending |= self._load_pending()

    def _save_pending(self) -> None:
        if not self._file:
            return
        atomic.write(self._file, json.dumps(sorted(self._pending)))

    def _mark(self, id_: str) -> None:
        self._merge_pending()
        self._pending.add(id_)
        self._save_pending()

    def _unmark(self, id_: str) -> None:
        self._merge_pending()
        self._pending.discard(id_)
        self._save_pending()

    # Notion writes -------------------------------------------------------

    def _send(self, c: Task) -> None:
        """Push one task. Raises NotionError on failure. Creates the page if it has no notion_id."""
        assert self._client is not None
        if c.notion_id:
            self._client.update_page(c.notion_id, properties_from_task(c, self._mapping))
        else:
            page = self._client.create_page(properties_from_task(c, self._mapping))
            c.notion_id = page["id"]
            self._mirror.upsert(c)

    def _push(self) -> None:
        self._merge_pending()
        for id_ in sorted(self._pending):
            c = self._mirror.read(id_)
            if c is None:
                self._unmark(id_)
                continue
            try:
                self._send(c)
            except NotionError as e:
                # Likely an outage or rate limit: stop here, keep the rest pending for next time.
                log.warning("Notion sync postponed (%s): %s", id_, e)
                return
            self._unmark(id_)

    def _try_send(self, id_: str) -> None:
        if self._client is None:
            return
        c = self._mirror.read(id_)
        if c is None:
            return
        try:
            self._send(c)
        except NotionError as e:
            log.warning("Notion unreachable, task %s stays waiting to be synced: %s", id_, e)
            return
        self._unmark(id_)

    # sync ---------------------------------------------------------------

    def _pull(self) -> None:
        """Pull Queued pages into the mirror. Local pending changes win over Notion."""
        assert self._client is not None
        pages = self._client.query_queued()
        for page in pages:
            try:
                c = task_from_page(page, self._mapping)
            except (KeyError, ValueError) as e:
                log.warning("Notion page ignored: %s", e)
                continue
            existing = self._mirror.by_notion_id(c.notion_id)
            if existing is not None:
                c.id = existing.id
            if c.id in self._pending:
                continue
            self._mirror.upsert(c)
        # A task can leave the Queued state on Notion (cancelled, edited by hand): the query above no longer
        # returns it, so re-read those pages one by one, otherwise the mirror would still run them.
        seen = {p.get("id") for p in pages}
        for local in self._mirror.list_tasks([State.QUEUED], limit=1000):
            if not local.notion_id or local.notion_id in seen or local.id in self._pending:
                continue
            try:
                remote = task_from_page(self._client.read_page(local.notion_id), self._mapping)
            except (NotionError, KeyError, ValueError) as e:
                log.warning("Notion page %s could not be re-read: %s", local.notion_id, e)
                continue
            if remote.state != local.state:
                local.state = remote.state
                self._mirror.upsert(local)

    def sync(self) -> None:
        """Push pending local changes, then pull Queued pages. No-op without a client.
        Raises NotionError only if the pull fails; push failures stay pending."""
        if self._client is None:
            return
        self._push()
        self._pull()

    # Queue interface -----------------------------------------------------

    def next_task(self) -> Task | None:
        now = self._clock()
        if self._last_sync is None or now - self._last_sync >= SYNC_MIN_INTERVAL_S:
            self._last_sync = now
            try:
                self.sync()
            except NotionError as e:
                log.warning("Notion unreachable, using the local mirror: %s", e)
        return self._mirror.next_task()

    def update(self, c: Task) -> None:
        self._mirror.update(c)
        self._mark(c.id)
        self._try_send(c.id)

    def add(self, c: Task) -> Task:
        """Create in Notion first (so a later pull recovers it if the mirror write is lost),
        then mirror. If Notion is down, the task is kept locally and pushed later."""
        self._mark(c.id)
        if self._client is not None:
            try:
                self._send(c)          # sets c.notion_id and mirrors it on success
            except NotionError as e:
                log.warning("Notion unreachable, the task stays local: %s", e)
                self._mirror.upsert(c)
            else:
                self._unmark(c.id)
                return self._mirror.read(c.id) or c
        else:
            self._mirror.upsert(c)
        return self._mirror.read(c.id) or c

    def list_tasks(self, states: list[State] | None = None, limit: int = 100) -> list[Task]:
        return self._mirror.list_tasks(states, limit)

    def read(self, id_: str) -> Task | None:
        return self._mirror.read(id_)
