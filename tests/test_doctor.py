"""`idle-agent doctor` and `idle-agent notion-setup`, with fake probes and a fake Notion transport."""
import io
import json
import contextlib
import tempfile
import unittest
from pathlib import Path

from idle_agent import cli, doctor
from idle_agent.config import APP_BUNDLE, LAUNCHD_LABELS, Config
from idle_agent.execution import harness
from idle_agent.model import State, TaskType
from idle_agent.queue import notion


def good_probes(home: Path, **overrides) -> doctor.Probes:
    """A machine where everything is installed; `overrides` break one thing at a time."""
    present = {Path("/usr/bin/sandbox-exec"), home / "Applications" / APP_BUNDLE, home / "config.json",
               Path("/opt/models/serve")}
    values = dict(python_version=(3, 12, 1), which=lambda exe: f"/usr/local/bin/{exe}",
                  exists=lambda p: Path(p) in present, port_open=lambda host, port: False,
                  healthy=lambda url: False, sdk_version=lambda python: harness.sdk_version(), launchd_loaded=lambda label: True, home=home,
                  config_file=home / "config.json", notion_transport=None, harness_cmd="")
    values.update(overrides)
    return doctor.Probes(**values)


class FakeNotionApi:
    """GET /v1/data_sources/<id> answers from `sources`; POST /v1/databases records the request."""

    def __init__(self, sources=None, status=200, refuse_unique_id=False):
        self.sources, self.status, self.calls = sources or {}, status, []
        self.refuse_unique_id = refuse_unique_id

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, json.loads(body) if body else None))
        if self.status != 200:
            return self.status, {}, json.dumps({"code": "unauthorized", "message": "API token is invalid."}).encode()
        if method == "GET" and "/v1/data_sources/" in url:
            ds = url.rsplit("/", 1)[-1]
            if ds not in self.sources:
                return 404, {}, json.dumps({"code": "object_not_found", "message": "not found"}).encode()
            return 200, {}, json.dumps({"id": ds, "properties": self.sources[ds]}).encode()
        if method == "POST" and url.endswith("/v1/databases"):
            props = self.calls[-1][2]["initial_data_source"]["properties"]
            if self.refuse_unique_id and any("unique_id" in spec for spec in props.values()):
                return 400, {}, json.dumps({"code": "validation_error", "message": "unique_id is not supported"}).encode()
            return 200, {}, json.dumps({"id": "db-new", "url": "https://www.notion.so/dbnew",
                                        "data_sources": [{"id": "ds-new", "name": "Queue"}]}).encode()
        return 404, {}, b"{}"


def as_retrieved(schema: dict) -> dict:
    """The properties of a data source as Notion returns them (each with its `type`)."""
    return {name: {"type": next(iter(spec)), **spec} for name, spec in schema.items()}


class DoctorBase(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.token = self.home / "token"
        self.token.write_text("secret-token")
        self.token.chmod(0o600)

    def cfg(self, **sections) -> Config:
        base = {"model": {"server_cmd": ["/opt/models/serve", "--port", "8099"]}, "data_dir": str(self.home / "data")}
        base.update(sections)
        return Config.from_dict(base)

    def by_name(self, checks):
        return {c.name: c for c in checks}


class TestDoctor(DoctorBase):
    def test_everything_in_place(self):
        lines = []
        rc = doctor.main(self.cfg(), probes=good_probes(self.home), out=lines.append)
        self.assertEqual(rc, 0, lines)
        self.assertTrue(all(l.startswith("✓") for l in lines[:-1]), lines)
        self.assertEqual(lines[-1], "\n13 of 13 checks passed.")
        names = [l.split(":")[0] for l in lines[:-1]]
        self.assertEqual(names, ["✓ Python", "✓ configuration", "✓ OpenHands SDK", "✓ sandbox-exec", "✓ model server command",
                                 "✓ model server port", "✓ compaction", "✓ KV checkpoints", "✓ Notion", "✓ app freezing", "✓ menu bar app",
                                 *(f"✓ LaunchAgent {label}" for label in LAUNCHD_LABELS)])

    def test_each_missing_piece_fails_with_a_hint(self):
        cases = {
            "Python": (dict(python_version=(3, 9, 6)), self.cfg(), "3.10 or newer"),
            "OpenHands SDK": (dict(which=lambda exe: None if "openhands" in exe else "/x/" + exe), self.cfg(), "install.sh"),
            "sandbox-exec": (dict(exists=lambda p: False), self.cfg(), "macOS"),
            "model server command": (dict(), Config(), "server_cmd"),
            "model server port": (dict(port_open=lambda h, p: True), self.cfg(), "another port"),
            "menu bar app": (dict(exists=lambda p: "Applications" not in str(p)), self.cfg(), "install.sh"),
            f"LaunchAgent {LAUNCHD_LABELS[0]}": (dict(launchd_loaded=lambda label: label != LAUNCHD_LABELS[0]),
                                                 self.cfg(), "install.sh"),
        }
        for name, (broken, cfg, hint) in cases.items():
            with self.subTest(check=name):
                checks = doctor.run_checks(cfg, probes=good_probes(self.home, **broken))
                c = self.by_name(checks)[name]
                self.assertFalse(c.ok)
                self.assertIn(hint, c.hint)
                self.assertIn("    fix: ", c.line())
                self.assertTrue(c.line().startswith("✗ " + name))
                out = []
                self.assertEqual(doctor.main(cfg, probes=good_probes(self.home, **broken), out=out.append), 1)

    def test_wrong_or_broken_sdk_and_a_replaced_harness(self):
        def check(**broken):
            return self.by_name(doctor.run_checks(self.cfg(), probes=good_probes(self.home, **broken)))["OpenHands SDK"]
        self.assertEqual((check().ok, check().detail), (True, harness.sdk_version()))
        old = check(sdk_version=lambda python: "1.0.0")
        self.assertEqual((old.ok, old.detail), (False, "1.0.0"))
        self.assertIn(harness.sdk_version(), old.hint)
        self.assertFalse(check(sdk_version=lambda python: "").ok)
        replaced = check(harness_cmd="my-harness --x", sdk_version=lambda python: "")
        self.assertTrue(replaced.ok)
        self.assertIn("IDLE_AGENT_HARNESS_CMD", replaced.detail)

    def test_model_command_on_path_or_missing_and_port_in_use_by_a_model_server(self):
        cfg = Config.from_dict({"model": {"server_cmd": ["llama-server", "-m", "x.gguf"]}})
        found = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home)))["model server command"]
        self.assertEqual((found.ok, found.detail), (True, "/usr/local/bin/llama-server"))
        missing = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home, which=lambda e: None)))
        self.assertIn("'llama-server' not found", missing["model server command"].detail)
        ours = self.by_name(doctor.run_checks(cfg, probes=good_probes(
            self.home, port_open=lambda h, p: (h, p) == ("127.0.0.1", 8099), healthy=lambda url: True)))
        self.assertEqual((ours["model server port"].ok, ours["model server port"].detail),
                         (True, "a model server already answers on http://127.0.0.1:8099"))

    def test_invalid_configuration_is_reported_and_the_rest_still_runs(self):
        checks = doctor.run_checks(Config(), config_error="config.json: unknown configuration key 'idle_mins'",
                                   probes=good_probes(self.home))
        c = self.by_name(checks)["configuration"]
        self.assertFalse(c.ok)
        self.assertIn("idle_mins", c.line())
        self.assertEqual(len(checks), 13)
        missing = self.by_name(doctor.run_checks(self.cfg(), probes=good_probes(self.home, exists=lambda p: False)))
        self.assertTrue(missing["configuration"].ok)
        self.assertIn("using the defaults", missing["configuration"].detail)

    def test_small_context_window_is_a_warning_not_a_failure(self):
        cfg = self.cfg(model={"server_cmd": ["/opt/models/serve"], "context_window": 32768})
        c = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home)))["compaction"]
        self.assertTrue(c.ok)
        self.assertIn("warning: compaction reserve 9830", c.detail)

    def test_kv_checkpoints_line_says_what_the_agent_adds_or_why_they_are_off(self):
        def line(**model):
            cfg = self.cfg(model={"server_cmd": ["/opt/bin/llama-server", "--port", "8099"], **model})
            c = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home)))["KV checkpoints"]
            self.assertTrue(c.ok)                      # never a failure: resume works without, only slower
            return cfg, c.detail
        cfg, detail = line()
        self.assertIn(f"the agent adds --slot-save-path {cfg.data_dir / 'kv'} to the server command", detail)
        self.assertIn("saved at most every 300 s while a task runs, when the conversation grew by 8000 tokens", detail)
        self.assertIn("at most 8000 MB", detail)
        self.assertIn("warning: the server command has no -np 1", detail)
        _, detail = line(server_cmd=["/opt/bin/llama-server", "-np", "1", "--slot-save-path", "/data/slots"])
        self.assertIn("in the --slot-save-path of the server command, /data/slots", detail)
        self.assertNotIn("warning", detail)
        _, detail = line(server_cmd=["/opt/bin/llama-server", "--parallel", "4"])
        self.assertIn("warning: off, the server command has -np 4", detail)
        _, detail = line(kv_resume=False)
        self.assertTrue(detail.startswith("off (model.kv_resume is false)"), detail)
        _, detail = line(kv_resume=False, server_cmd=["/opt/bin/llama-server", "-np", "4"])
        self.assertTrue(detail.startswith("off (model.kv_resume is false)"), detail)     # not wanted: no warning
        # "auto" (the default): another server works untouched, and the line says why nothing is saved
        _, detail = line(server_cmd=["/opt/bin/lamq", "serve"])
        self.assertEqual(detail, "off (model.kv_resume is \"auto\" and the server executable is 'lamq', not "
                                 "llama-server): a resumed task reads its conversation again")
        cfg, detail = line(server_cmd=["/opt/bin/start-model.sh"], kv_resume=True)       # forced on
        self.assertIn(f"the agent adds --slot-save-path {cfg.data_dir / 'kv'}", detail)

    def test_notion_queue_reachable_and_matching(self):
        api = FakeNotionApi({"ds-1": as_retrieved(notion.database_schema())})
        cfg = self.cfg(notion={"token_file": str(self.token), "data_source_id": "ds-1"})
        c = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home, notion_transport=api)))["Notion queue"]
        self.assertEqual((c.ok, c.detail), (True, "reachable, schema matches the mapping"))
        self.assertEqual(api.calls[0][:2], ("GET", "https://api.notion.com/v1/data_sources/ds-1"))

    def test_notion_schema_differences_are_listed(self):
        props = as_retrieved(notion.database_schema())
        del props["Outcome"]
        props["Attempts"] = {"type": "rich_text", "rich_text": {}}
        props["State"]["select"]["options"] = [{"name": "Queued"}, {"name": "Done"}]
        api = FakeNotionApi({"ds-1": props})
        cfg = self.cfg(notion={"token_file": str(self.token), "data_source_id": "ds-1"})
        c = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home, notion_transport=api)))["Notion queue"]
        self.assertFalse(c.ok)
        for expected in ("property 'Outcome' (rich_text) is missing", "property 'Attempts' is of type rich_text, expected number",
                         "property 'State' lacks the options: Running, Failed, Needs review, Cancelled"):
            self.assertIn(expected, c.detail)
        self.assertIn("notion-setup", c.hint)
        # the same database is fine once the mapping says what its names are
        italian = {"properties": {"state": "Stato"}, "states": {"Queued": "In attesa"}}
        props = as_retrieved(notion.database_schema(notion.NotionMapping.from_dict(italian)))
        cfg = self.cfg(notion={"token_file": str(self.token), "data_source_id": "ds-1", "mapping": italian})
        c = self.by_name(doctor.run_checks(cfg, probes=good_probes(
            self.home, notion_transport=FakeNotionApi({"ds-1": props}))))["Notion queue"]
        self.assertTrue(c.ok, c.detail)

    def test_notion_unreachable_missing_token_and_bad_mapping(self):
        cfg = self.cfg(notion={"token_file": str(self.token), "data_source_id": "ds-1"})
        denied = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home, notion_transport=FakeNotionApi(status=401))))
        self.assertFalse(denied["Notion queue"].ok)
        self.assertIn("HTTP 401", denied["Notion queue"].detail)
        self.assertNotIn("secret-token", denied["Notion queue"].line())
        cfg = self.cfg(notion={"token_file": str(self.home / "nope"), "data_source_id": "ds-1"})
        no_token = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home, notion_transport=FakeNotionApi())))
        self.assertFalse(no_token["Notion token"].ok)
        self.assertIn("chmod 600", no_token["Notion token"].hint)
        cfg = self.cfg(notion={"token_file": str(self.token), "data_source_id": "ds-1"})
        cfg.notion.mapping = {"states": {"Nope": "x"}}          # the loader refuses this; doctor must not crash on it either
        bad = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home, notion_transport=FakeNotionApi())))
        self.assertFalse(bad["Notion mapping"].ok)

    def test_report_board_columns(self):
        api = FakeNotionApi({"board": {"Title": {"type": "title"}, "Kind": {"type": "select"}}})
        cfg = self.cfg(notion={"token_file": str(self.token)},
                       report={"notion_data_source_id": "board", "mapping": {"select": {"Kind": "Info"}}})
        checks = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home, notion_transport=api)))
        self.assertTrue(checks["Notion queue"].ok)                       # queue not configured: local only
        self.assertEqual((checks["Notion report"].ok, checks["Notion report"].detail), (True, "reachable, columns found"))
        cfg = self.cfg(notion={"token_file": str(self.token)},
                       report={"notion_data_source_id": "board", "mapping": {"due": "Due", "text": {"Team": "x"}}})
        c = self.by_name(doctor.run_checks(cfg, probes=good_probes(self.home, notion_transport=api)))["Notion report"]
        self.assertEqual((c.ok, c.detail), (False, "missing properties: Due, Team"))


class TestNotionSetup(DoctorBase):
    def test_schema_follows_the_mapping(self):
        schema = notion.database_schema()
        self.assertEqual(list(schema), ["Title", "Type", "Instructions", "Folder", "Priority", "State", "Requested by",
                                        "Outcome", "Result", "Duration (min)", "Attempts", "Proactive", "Local ID", "Code"])
        self.assertEqual(schema["Title"], {"title": {}})
        self.assertEqual(schema["Type"], {"select": {"options": [{"name": t.value} for t in TaskType]}})
        self.assertEqual(schema["State"], {"select": {"options": [{"name": s.value} for s in State]}})
        self.assertEqual(schema["Priority"], {"select": {"options": [{"name": n} for n in ("High", "Normal", "Low")]}})
        self.assertEqual((schema["Instructions"], schema["Attempts"], schema["Proactive"], schema["Code"]),
                         ({"rich_text": {}}, {"number": {"format": "number"}}, {"checkbox": {}}, {"unique_id": {"prefix": "TASK"}}))
        self.assertEqual(notion.schema_problems(as_retrieved(schema)), [])
        # every property a task is written with exists in the schema with the type it is written as
        from idle_agent.model import Task
        written = notion.properties_from_task(Task("t", TaskType.CLEANUP, "i"))
        for name, value in written.items():
            self.assertEqual(list(value), list(schema[name]), name)

    def test_creates_the_database_and_prints_the_ids(self):
        api = FakeNotionApi()
        cfg = self.cfg(notion={"token_file": str(self.token), "mapping": {"properties": {"title": "Titolo"},
                                                                         "priorities": {"high": "Alta"}}})
        out = []
        rc = cli.notion_setup(cfg, "https://www.notion.so/My-page-0123456789abcdef0123456789ABCDEF?pvs=4", "Night queue",
                              transport=api, out=out.append)
        self.assertEqual(rc, 0)
        method, url, body = api.calls[0]
        self.assertEqual((method, url), ("POST", "https://api.notion.com/v1/databases"))
        self.assertEqual(body["parent"], {"type": "page_id", "page_id": "0123456789abcdef0123456789abcdef"})
        self.assertEqual(body["title"][0]["text"]["content"], "Night queue")
        props = body["initial_data_source"]["properties"]
        self.assertEqual(props, notion.database_schema(notion.NotionMapping.from_dict(cfg.notion.mapping)))
        self.assertIn("Titolo", props)
        self.assertEqual(props["Priority"]["select"]["options"][0], {"name": "Alta"})
        text = "\n".join(out)
        self.assertIn('"database_id": "db-new"', text)
        self.assertIn('"data_source_id": "ds-new"', text)

    def test_falls_back_without_the_unique_id_column_when_notion_refuses_it(self):
        api = FakeNotionApi(refuse_unique_id=True)
        cfg = self.cfg(notion={"token_file": str(self.token)})
        out = []
        self.assertEqual(cli.notion_setup(cfg, "0123456789abcdef0123456789abcdef", transport=api, out=out.append), 0)
        first, second = (c[2]["initial_data_source"]["properties"] for c in api.calls)
        self.assertIn("Code", first)
        self.assertEqual(second, {k: v for k, v in first.items() if k != "Code"})
        text = "\n".join(out)
        self.assertIn("add an ID property named 'Code'", text)
        self.assertIn('"data_source_id": "ds-new"', text)

    def test_refuses_without_token_or_page_id_and_reports_notion_errors(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            no_token = self.cfg(notion={"token_file": str(self.home / "nope")})
            self.assertEqual(cli.notion_setup(no_token, "0123456789abcdef0123456789abcdef", transport=FakeNotionApi()), 1)
            cfg = self.cfg(notion={"token_file": str(self.token)})
            api = FakeNotionApi()
            self.assertEqual(cli.notion_setup(cfg, "not-a-page", transport=api), 1)
            self.assertEqual(api.calls, [])
            self.assertEqual(cli.notion_setup(cfg, "0123456789abcdef0123456789abcdef", transport=FakeNotionApi(status=401)), 1)
        self.assertIn("No Notion token", err.getvalue())
        self.assertIn("does not contain a Notion page id", err.getvalue())
        self.assertIn("HTTP 401", err.getvalue())
        self.assertNotIn("secret-token", err.getvalue())


if __name__ == "__main__":
    unittest.main()
