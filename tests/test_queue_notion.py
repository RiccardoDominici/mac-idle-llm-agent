"""Tests for idle_agent.queue.notion. No network: NotionClient gets a fake transport and the mirror is an
in-memory fake (LocalQueue may not exist yet)."""
from __future__ import annotations

import copy
import json
import logging
import tempfile
import unittest
import urllib.parse
import uuid
from pathlib import Path

from idle_agent.queue.notion import (
    NotionMapping,
    NotionQueue,
    NotionClient,
    NotionError,
    load_token,
    task_from_page,
    properties_from_task,
    text_from_rich,
    rich_text,
    DEFAULT_MAPPING,
    PROPERTY_FIELDS,
)
from idle_agent.model import Task, State, TaskType

DATA_SOURCE_ID = "ds-queue-test"


# ---------------------------------------------------------------- fakes

class FakeMirror:
    """In-memory stand-in for LocalQueue (upsert / by_notion_id / read / update / next_task ...)."""

    def __init__(self):
        self.lines: dict[str, Task] = {}
        self.log: list[str] = []

    def upsert(self, c: Task) -> None:
        self.log.append(f"upsert:{c.id}")
        self.lines[c.id] = copy.deepcopy(c)

    def update(self, c: Task) -> None:
        self.log.append(f"update:{c.id}")
        self.lines[c.id] = copy.deepcopy(c)

    def by_notion_id(self, nid: str) -> Task | None:
        for c in self.lines.values():
            if c.notion_id == nid:
                return copy.deepcopy(c)
        return None

    def read(self, id_: str) -> Task | None:
        c = self.lines.get(id_)
        return copy.deepcopy(c) if c else None

    def next_task(self) -> Task | None:
        active = [c for c in self.lines.values() if c.state == State.QUEUED]
        active.sort(key=lambda c: (c.proactive, c.priority, c.created))
        return copy.deepcopy(active[0]) if active else None

    def list_tasks(self, states=None, limit=100):
        return [copy.deepcopy(c) for c in self.lines.values() if not states or c.state in states][:limit]

    def add(self, c):  # not used by NotionQueue, kept for interface completeness
        self.upsert(c)
        return c


class FakeNotion:
    """Fake HTTP transport that behaves like the Notion endpoints used by the module.
    `scripted` holds (status, headers, body) tuples returned first, before normal behaviour.
    `down` makes every call raise OSError (network outage)."""

    def __init__(self):
        self.pages: dict[str, dict] = {}
        self.calls: list[tuple[str, str, dict, object]] = []
        self.scripted: list[tuple[int, dict, bytes]] = []
        self.down = False
        self.before_call = None   # optional hook, e.g. to inspect the mirror at call time
        self._number = 0

    def __call__(self, method, url, headers, body, timeout):
        payload = json.loads(body) if body else None
        self.calls.append((method, url, headers, payload))
        if self.before_call:
            self.before_call(method, url, payload)
        if self.down:
            raise OSError("no network")
        if self.scripted:
            status, hdrs, raw = self.scripted.pop(0)
            return status, hdrs, raw
        if method == "POST" and url.split("?")[0].endswith("/query"):
            query_filter = payload["filter"]["select"]["equals"]
            results = [p for p in self.pages.values()
                         if p["properties"]["State"]["select"]["name"] == query_filter]
            return 200, {}, _json({"object": "list", "results": results, "has_more": False, "next_cursor": None})
        if method == "POST" and url.endswith("/v1/pages"):
            self._number += 1
            pid = str(uuid.uuid4())
            props = dict(payload["properties"])
            props["Code"] = {"type": "unique_id", "unique_id": {"prefix": "NOT", "number": 100 + self._number}}
            page = {"id": pid, "created_time": "2026-12-09T10:00:00.000Z",
                      "last_edited_time": "2026-12-09T10:00:00.000Z", "properties": props}
            self.pages[pid] = page
            return 200, {}, _json(page)
        if method == "GET" and "/v1/pages/" in url:
            pid = url.rsplit("/", 1)[-1]
            if pid not in self.pages:
                return 404, {}, _json({"code": "object_not_found", "message": "no such page"})
            return 200, {}, _json(self.pages[pid])
        if method == "PATCH":
            pid = url.rsplit("/", 1)[-1]
            if pid not in self.pages:
                return 404, {}, _json({"code": "object_not_found", "message": "no such page"})
            self.pages[pid]["properties"].update(payload["properties"])
            return 200, {}, _json(self.pages[pid])
        return 404, {}, _json({"code": "not_found", "message": url})

    def last(self, method: str) -> dict:
        return [c for c in self.calls if c[0] == method][-1][3]


def _json(obj) -> bytes:
    return json.dumps(obj).encode("utf-8")


def _sleep_recorder():
    calls: list[float] = []
    return calls, calls.append


def _page(pid: str, number: int, c: Task) -> dict:
    """Notion-like page built from a Task, for seeding the fake."""
    props = properties_from_task(c)
    props["Code"] = {"type": "unique_id", "unique_id": {"prefix": "NOT", "number": number}}
    return {"id": pid, "created_time": "2026-12-09T09:00:00.000Z",
            "last_edited_time": "2026-12-09T09:00:00.000Z", "properties": props}


def _task(**kw) -> Task:
    base = dict(title="Cleanup of the week", type=TaskType.CLEANUP, instructions="Tidy the folder")
    base.update(kw)
    return Task(**base)


def _client(fake: FakeNotion, sleep=None, jitter=lambda: 0.0) -> NotionClient:
    return NotionClient("test-secret", data_source_id=DATA_SOURCE_ID, transport=fake,
                        sleep=sleep or (lambda s: None), jitter=jitter)


# ---------------------------------------------------------------- conversions

class TestRichText(unittest.TestCase):
    def test_accents_stay_intact(self):
        text = "perché è già the harnessù città, à è ì ò ù — niente «virgolette»"
        items = rich_text(text)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["text"]["content"], text)
        self.assertEqual(text_from_rich(items), text)

    def test_long_text_split_into_2000_unit_objects(self):
        text = "a" * 4500
        items = rich_text(text)
        self.assertEqual([len(i["text"]["content"]) for i in items], [2000, 2000, 500])
        self.assertEqual(text_from_rich(items), text)

    def test_emoji_count_as_two_utf16_units(self):
        text = "😀" * 1500           # 3000 UTF-16 units
        items = rich_text(text)
        self.assertGreaterEqual(len(items), 2)
        for it in items:
            units = len(it["text"]["content"].encode("utf-16-le")) // 2
            self.assertLessEqual(units, 2000)
        self.assertEqual(text_from_rich(items), text)   # no character split in half

    def test_beyond_100_objects_truncated_with_marker(self):
        items = rich_text("x" * 300_000)
        self.assertLessEqual(len(items), 100)
        for it in items:
            self.assertLessEqual(len(it["text"]["content"].encode("utf-16-le")) // 2, 2000)
        self.assertTrue(text_from_rich(items).endswith("[truncated]"))

    def test_empty(self):
        self.assertEqual(rich_text(""), [])
        self.assertEqual(text_from_rich([]), "")


class TestTaskConversions(unittest.TestCase):
    def test_round_trip(self):
        c = _task(
            title="Città & perché: the harnessù «test»",
            type=TaskType.RESEARCH,
            instructions="x" * 2500,
            folder="/home/someone/projects/àèìòù",
            priority=1,
            requested_by="the user",
            state=State.QUEUED,
            outcome="",
            result="branch/idle-agent-1",
            duration_min=2.5,
            attempts=1,
            proactive=True,
            id="n42",
        )
        page = _page("pg-1", 42, c)
        back = task_from_page(page)
        self.assertEqual(back.title, c.title)
        self.assertEqual(back.instructions, c.instructions)      # long text survives the split
        self.assertEqual(back.folder, c.folder)
        self.assertEqual(back.type, TaskType.RESEARCH)
        self.assertEqual(back.priority, 1)
        self.assertEqual(back.state, State.QUEUED)
        self.assertEqual(back.duration_min, 2.5)
        self.assertEqual(back.attempts, 1)
        self.assertTrue(back.proactive)
        self.assertEqual(back.id, "n42")
        self.assertEqual(back.notion_id, "pg-1")

    def test_code_and_read_only_columns_not_sent(self):
        props = properties_from_task(_task())
        for name in ("Code", "Created", "Modified"):
            self.assertNotIn(name, props)
        self.assertEqual(props["Priority"], {"select": {"name": "Normal"}})

    def test_local_id_wins_over_code(self):
        c = _task(id="abc12345")
        page = _page("pg-2", 7, c)
        self.assertEqual(task_from_page(page).id, "abc12345")

    def test_without_local_id_uses_n_code(self):
        page = _page("pg-3", 9, _task(id="x"))
        page["properties"]["Local ID"] = {"rich_text": []}
        self.assertEqual(task_from_page(page).id, "n9")


# ---------------------------------------------------------------- client: HTTP behaviour

class TestNotionClient(unittest.TestCase):
    def test_headers_and_query_endpoint(self):
        fake = FakeNotion()
        _client(fake).query_queued()
        method, url, headers, body = fake.calls[0]
        self.assertEqual(method, "POST")
        base, _, qs = url.partition("?")
        self.assertEqual(base, f"https://api.notion.com/v1/data_sources/{DATA_SOURCE_ID}/query")
        # API 2026-12-01 returns only the title unless every needed property is named
        names = [urllib.parse.unquote(v) for k, v in (kv.split("=") for kv in qs.split("&"))
                 if k == "filter_properties"]
        self.assertEqual(sorted(names), sorted({DEFAULT_MAPPING.prop(f) for f in PROPERTY_FIELDS}))
        self.assertEqual(headers["Notion-Version"], "2026-12-01")
        self.assertEqual(headers["Authorization"], "Bearer test-secret")
        self.assertEqual(body["filter"], {"property": "State", "select": {"equals": "Queued"}})

    def test_create_page_uses_data_source_parent(self):
        fake = FakeNotion()
        _client(fake).create_page(properties_from_task(_task()))
        body = fake.last("POST")
        self.assertEqual(body["parent"], {"type": "data_source_id", "data_source_id": DATA_SOURCE_ID})

    def test_retry_after_respected(self):
        fake = FakeNotion()
        fake.scripted = [(429, {"retry-after": "7"}, b'{"code":"rate_limited"}'), (200, {}, _json({"results": [], "has_more": False}))]
        sleeps, sleep = _sleep_recorder()
        self.assertEqual(_client(fake, sleep=sleep).query_queued(), [])
        self.assertEqual(sleeps, [7.0])
        self.assertEqual(len(fake.calls), 2)

    def test_retry_after_in_body_when_header_missing(self):
        fake = FakeNotion()
        fake.scripted = [(429, {}, b'{"code":"rate_limited","additional_data":{"retry_after":"3"}}'),
                         (200, {}, _json({"results": [], "has_more": False}))]
        sleeps, sleep = _sleep_recorder()
        _client(fake, sleep=sleep).query_queued()
        self.assertEqual(sleeps, [3.0])

    def test_exponential_backoff_without_retry_after(self):
        fake = FakeNotion()
        fake.scripted = [(503, {}, b"{}"), (529, {}, b"{}"), (200, {}, _json({"results": [], "has_more": False}))]
        sleeps, sleep = _sleep_recorder()
        _client(fake, sleep=sleep, jitter=lambda: 0.0).query_queued()
        self.assertEqual(sleeps, [0.5, 1.0])

    def test_at_most_five_attempts(self):
        fake = FakeNotion()
        fake.scripted = [(429, {"retry-after": "1"}, b"{}")] * 10
        sleeps, sleep = _sleep_recorder()
        with self.assertRaises(NotionError) as cm:
            _client(fake, sleep=sleep).query_queued()
        self.assertEqual(cm.exception.status, 429)
        self.assertEqual(len(fake.calls), 5)
        self.assertEqual(len(sleeps), 4)

    def test_error_400_not_retried(self):
        fake = FakeNotion()
        fake.scripted = [(400, {}, _json({"code": "validation_error", "message": "bad"}))]
        sleeps, sleep = _sleep_recorder()
        with self.assertRaises(NotionError) as cm:
            _client(fake, sleep=sleep).create_page({})
        self.assertEqual(cm.exception.status, 400)
        self.assertEqual(len(fake.calls), 1)
        self.assertEqual(sleeps, [])

    def test_public_api_request_blocked_not_retried(self):
        fake = FakeNotion()
        fake.scripted = [(429, {"retry-after": "1"}, _json({"code": "public_api_request_blocked"}))]
        sleeps, sleep = _sleep_recorder()
        with self.assertRaises(NotionError):
            _client(fake, sleep=sleep).query_queued()
        self.assertEqual(len(fake.calls), 1)

    def test_no_network_after_retries(self):
        fake = FakeNotion()
        fake.down = True
        sleeps, sleep = _sleep_recorder()
        with self.assertRaises(NotionError):
            _client(fake, sleep=sleep).query_queued()
        self.assertEqual(len(fake.calls), 5)

    def test_token_not_in_repr(self):
        self.assertNotIn("secret", repr(_client(FakeNotion())))

    def test_query_pagination(self):
        fake = FakeNotion()
        pag1 = {"results": [_page("p1", 1, _task(id="n1"))], "has_more": True, "next_cursor": "cur-2"}
        pag2 = {"results": [_page("p2", 2, _task(id="n2"))], "has_more": False, "next_cursor": None}
        fake.scripted = [(200, {}, _json(pag1)), (200, {}, _json(pag2))]
        pages = _client(fake).query_queued()
        self.assertEqual([p["id"] for p in pages], ["p1", "p2"])
        self.assertEqual(fake.calls[1][3]["start_cursor"], "cur-2")


class TestTokenFile(unittest.TestCase):
    def test_wide_permissions_warn_without_logging_the_token(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "notion_token"
            f.write_text("secret_token_value\n")
            f.chmod(0o644)
            with self.assertLogs("idle_agent.queue.notion", level=logging.WARNING) as cm:
                self.assertEqual(load_token(f), "secret_token_value")
            self.assertFalse(any("secret_token_value" in m for m in cm.output))

    def test_permissions_600_no_warning(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "notion_token"
            f.write_text("tok")
            f.chmod(0o600)
            with self.assertNoLogs("idle_agent.queue.notion", level=logging.WARNING):
                self.assertEqual(load_token(f), "tok")

    def test_missing_file_gives_none(self):
        self.assertIsNone(load_token(Path("/nonexistent/idle-agent/token")))


# ---------------------------------------------------------------- NotionQueue

class TestCodaNotionSync(unittest.TestCase):
    def setUp(self):
        self.fake = FakeNotion()
        self.mirror = FakeMirror()
        self.client = _client(self.fake)
        self.queue = NotionQueue(self.mirror, self.client, clock=lambda: 0.0)

    def test_pull_imports_only_queued(self):
        # Created in Notion: no 'Local ID', so the local id must come from Code (n1, n2).
        self.fake.pages["p1"] = _page("p1", 1, _task(id="", title="One", state=State.QUEUED))
        self.fake.pages["p2"] = _page("p2", 2, _task(id="", title="Two", state=State.QUEUED))
        self.fake.pages["p3"] = _page("p3", 3, _task(id="", title="Three", state=State.DONE))
        self.queue.sync()
        self.assertEqual(set(self.mirror.lines), {"n1", "n2"})
        self.assertEqual(self.mirror.lines["n1"].notion_id, "p1")
        self.assertEqual(self.mirror.lines["n1"].title, "One")

    def test_pull_does_not_overwrite_pending_local_changes(self):
        self.fake.pages["p1"] = _page("p1", 1, _task(id="n1", title="Old"))
        self.mirror.upsert(_task(id="n1", title="Local", notion_id="p1"))
        self.queue._mark("n1")
        self.fake.down = True                      # push will fail, pull will fail too
        with self.assertRaises(NotionError):
            self.queue.sync()
        self.assertEqual(self.mirror.lines["n1"].title, "Local")

    def test_update_writes_mirror_before_notion(self):
        self.fake.pages["p1"] = _page("p1", 1, _task(id="n1", title="T", notion_id=""))
        self.mirror.upsert(_task(id="n1", title="T", notion_id="p1"))
        seen = []

        def spy(method, url, payload):
            if method == "PATCH":
                seen.append(self.mirror.lines["n1"].state)
        self.fake.before_call = spy

        c = self.mirror.read("n1")
        c.state = State.DONE
        self.queue.update(c)
        self.assertEqual(seen, [State.DONE])     # mirror already had the new state at push time
        self.assertEqual(self.fake.pages["p1"]["properties"]["State"], {"select": {"name": "Done"}})
        self.assertEqual(self.mirror.lines["n1"].state, State.DONE)
        self.assertNotIn("n1", self.queue._pending)

    def test_push_after_failure_and_recovery_at_sync(self):
        self.fake.pages["p1"] = _page("p1", 1, _task(id="n1", title="T"))
        self.mirror.upsert(_task(id="n1", title="T", notion_id="p1"))
        self.fake.down = True
        c = self.mirror.read("n1")
        c.outcome = "well done"
        self.queue.update(c)                      # Notion down: mirror updated, task pending
        self.assertEqual(self.mirror.lines["n1"].outcome, "well done")
        self.assertIn("n1", self.queue._pending)

        self.fake.down = False
        self.fake.pages["p1"]["properties"]["Outcome"] = {"rich_text": []}
        self.queue.sync()
        self.assertEqual(self.fake.pages["p1"]["properties"]["Outcome"]["rich_text"][0]["text"]["content"], "well done")
        self.assertNotIn("n1", self.queue._pending)

    def test_add_with_notion_creates_page_and_mirrors(self):
        c = self.queue.add(_task(title="New", id="loc1"))
        self.assertEqual(len(self.fake.pages), 1)
        self.assertEqual(c.notion_id, next(iter(self.fake.pages)))
        self.assertEqual(self.mirror.lines["loc1"].notion_id, c.notion_id)
        self.assertEqual(self.queue._pending, set())

    def test_add_offline_then_push_at_sync(self):
        self.fake.down = True
        c = self.queue.add(_task(title="Offline", id="loc2"))
        self.assertEqual(c.notion_id, "")
        self.assertIn("loc2", self.mirror.lines)
        self.assertIn("loc2", self.queue._pending)
        self.assertEqual(self.fake.pages, {})

        self.fake.down = False
        # Notion is back: the pending creation goes out at the next sync.
        self.queue.sync()
        self.assertEqual(len(self.fake.pages), 1)
        self.assertTrue(self.mirror.lines["loc2"].notion_id)
        self.assertEqual(self.queue._pending, set())

    def test_pending_file_shared_between_processes_is_merged_not_overwritten(self):
        """The loop holds a NotionQueue for hours; a CLI `add` in between writes the same file."""
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "pending.json"
            self.fake.down = True
            loop = NotionQueue(self.mirror, client=_client(self.fake), pending_file=f)
            loop.add(_task(id="loop1"))                                  # Notion down: pending
            cli = NotionQueue(self.mirror, client=_client(self.fake), pending_file=f)
            cli.add(_task(id="cli1"))                                    # another process, same file
            loop.update(self.mirror.read("loop1"))                       # the loop saves its set again
            self.assertEqual(set(json.loads(f.read_text())), {"loop1", "cli1"})
            self.fake.down = False
            loop.sync()                                                  # and pushes what the CLI left
            self.assertEqual(json.loads(f.read_text()), [])
            self.assertTrue(self.mirror.read("cli1").notion_id)
            self.assertTrue(self.mirror.read("loop1").notion_id)

    def test_sync_stops_at_first_push_error(self):
        self.mirror.upsert(_task(id="a", notion_id=""))
        self.mirror.upsert(_task(id="b", notion_id=""))
        self.queue._mark("a")
        self.queue._mark("b")
        self.fake.down = True
        with self.assertRaises(NotionError):
            self.queue.sync()               # pull fails after push fails
        self.assertEqual(self.queue._pending, {"a", "b"})

    def test_pending_persist_on_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "pending.json"
            before = NotionQueue(self.mirror, None, pending_file=f)
            before.add(_task(title="Persistent", id="loc3"))
            after = NotionQueue(self.mirror, None, pending_file=f)
            self.assertEqual(after._pending, {"loc3"})


class TestNextAndOrder(unittest.TestCase):
    def test_sync_at_most_once_every_60_seconds(self):
        fake = FakeNotion()
        now = [0.0]
        queue = NotionQueue(FakeMirror(), _client(fake), clock=lambda: now[0])
        queue.next_task()
        queue.next_task()
        self.assertEqual(len([c for c in fake.calls if c[1].split("?")[0].endswith("/query")]), 1)
        now[0] = 61.0
        queue.next_task()
        self.assertEqual(len([c for c in fake.calls if c[1].split("?")[0].endswith("/query")]), 2)

    def test_next_delegates_to_mirror_in_priority_order(self):
        mirror = FakeMirror()
        mirror.upsert(_task(id="low", priority=3, created="2026-01-01"))
        mirror.upsert(_task(id="high", priority=1, created="2026-01-02"))
        mirror.upsert(_task(id="pro", priority=1, proactive=True, created="2025-01-01"))
        queue = NotionQueue(mirror, None)
        self.assertEqual(queue.next_task().id, "high")

    def test_notion_down_next_uses_local_mirror(self):
        fake = FakeNotion()
        fake.down = True
        mirror = FakeMirror()
        mirror.upsert(_task(id="local", priority=2))
        queue = NotionQueue(mirror, _client(fake), clock=lambda: 0.0)
        c = queue.next_task()                         # must not raise
        self.assertEqual(c.id, "local")

    def test_without_client_no_calls(self):
        mirror = FakeMirror()
        mirror.upsert(_task(id="x"))
        queue = NotionQueue(mirror, None)
        self.assertEqual(queue.next_task().id, "x")
        queue.sync()                          # no-op, no error



class TestCancelledOnNotion(unittest.TestCase):
    def test_task_cancelled_on_notion_does_not_stay_queued(self):
        fake = FakeNotion()
        c = _task(id="n7")
        fake.pages["p7"] = _page("p7", 7, c)
        mirror = FakeMirror()
        queue = NotionQueue(mirror, client=_client(fake))
        queue.sync()
        self.assertEqual(mirror.read("n7").state, State.QUEUED)
        # the user cancels it on Notion: the query no longer returns it
        fake.pages["p7"]["properties"]["State"] = {"select": {"name": "Cancelled"}}
        queue.sync()
        self.assertEqual(mirror.read("n7").state, State.CANCELLED)
        self.assertIsNone(queue._mirror.next_task())


# ---------------------------------------------------------------- a database with its own names

# The names of the Italian database the project started with: every property and every select value.
ITALIAN = {
    "properties": {"title": "Titolo", "type": "Tipo", "instructions": "Istruzioni", "folder": "Cartella",
                   "priority": "Priorità", "state": "Stato", "requested_by": "Richiesto da", "outcome": "Esito",
                   "result": "Risultato", "duration_min": "Durata (min)", "attempts": "Tentativi",
                   "proactive": "Proattivo", "local_id": "ID locale", "code": "Codice"},
    "states": {"Queued": "In coda", "Running": "In corso", "Done": "Fatto", "Failed": "Fallito",
               "Needs review": "Da approvare", "Cancelled": "Annullato"},
    "types": {"memory": "memoria", "cleanup": "pulizia",
              "self_improvement": "automiglioramento", "tests": "test", "docs": "doc", "research": "ricerca",
              "generic": "generico"},
    "priorities": {"high": "Alta", "normal": "Normale", "low": "Bassa"},
}


class TestItalianMapping(unittest.TestCase):
    def test_round_trip_with_italian_names(self):
        """Page with Italian names -> Task with our English values -> properties with Italian names."""
        m = NotionMapping.from_dict(ITALIAN)
        names = ITALIAN["properties"]
        for state, tipo, level, priorita in [
                (s, t, lv, p) for s in State for t, (lv, p) in zip(
                    TaskType, [(1, "Alta"), (2, "Normale"), (3, "Bassa")] * 3)]:
            with self.subTest(state=state, type=tipo, priority=level):
                page = {"id": "pg-it", "created_time": "2026-12-09T09:00:00.000Z",
                        "last_edited_time": "2026-12-09T09:30:00.000Z", "properties": {
                            "Titolo": {"title": rich_text("Pulizia della settimana")},
                            "Tipo": {"select": {"name": ITALIAN["types"][tipo.value]}},
                            "Istruzioni": {"rich_text": rich_text("Riassumi l'attività")},
                            "Cartella": {"rich_text": rich_text("/tmp/x")},
                            "Priorità": {"select": {"name": priorita}},
                            "Stato": {"select": {"name": ITALIAN["states"][state.value]}},
                            "Richiesto da": {"rich_text": rich_text("utente")},
                            "Esito": {"rich_text": rich_text("fatto bene")},
                            "Risultato": {"rich_text": rich_text("/tmp/x/out.md")},
                            "Durata (min)": {"number": 3.5},
                            "Tentativi": {"number": 2},
                            "Proattivo": {"checkbox": True},
                            "ID locale": {"rich_text": rich_text("abc12345")},
                            "Codice": {"type": "unique_id", "unique_id": {"prefix": "NOT", "number": 7}}}}
                c = task_from_page(page, m)
                self.assertEqual((c.title, c.type, c.state, c.priority), ("Pulizia della settimana", tipo, state, level))
                self.assertEqual((c.instructions, c.folder, c.requested_by, c.outcome, c.result),
                                 ("Riassumi l'attività", "/tmp/x", "utente", "fatto bene", "/tmp/x/out.md"))
                self.assertEqual((c.duration_min, c.attempts, c.proactive, c.id, c.notion_id),
                                 (3.5, 2, True, "abc12345", "pg-it"))
                props = properties_from_task(c, m)
                sent = {k: v for k, v in page["properties"].items() if k != "Codice"}    # read-only, never sent
                self.assertEqual(set(props), set(sent))
                self.assertEqual(set(props), set(names.values()) - {"Codice"})
                for name in ("Tipo", "Stato", "Priorità", "Durata (min)", "Tentativi", "Proattivo"):
                    self.assertEqual(props[name], sent[name])
                for name in ("Titolo", "Istruzioni", "Cartella", "Richiesto da", "Esito", "Risultato", "ID locale"):
                    self.assertEqual(text_from_rich(next(iter(props[name].values()))),
                                     text_from_rich(next(iter(sent[name].values()))))
        # the English names are not understood by this database, and the default mapping does not read Italian
        english = _page("pg-en", 8, _task(id="n8"))
        with self.assertRaises(ValueError):
            task_from_page(english, m)
        with self.assertRaises(ValueError):
            task_from_page(page)
        # the queue query filters on the database's own column and value
        fake = FakeNotion()
        NotionClient("test-secret", transport=fake, mapping=m).query_queued()
        self.assertEqual(fake.last("POST")["filter"], {"property": "Stato", "select": {"equals": "In coda"}})
        self.assertIn("filter_properties=Priorit%C3%A0", fake.calls[-1][1])
        self.assertIn("filter_properties=Durata%20%28min%29", fake.calls[-1][1])
        # a partial mapping keeps the English defaults for the rest
        partial = NotionMapping.from_dict({"properties": {"title": "Titolo"}})
        self.assertEqual((partial.prop("title"), partial.prop("state"), partial.state_name(State.DONE)),
                         ("Titolo", "State", "Done"))


if __name__ == "__main__":
    unittest.main()
