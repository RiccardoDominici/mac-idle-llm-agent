"""`idle-agent api`: every command, through the real entry point (cli.main), against a configuration,
a queue and a data directory in a temp folder. launchctl and the Notion transport are fakes: no test
can restart the installed agent or reach the network."""
import contextlib
import dataclasses
import datetime as dt
import io
import json
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idle_agent import cli, launchd, status as st
from idle_agent.api import configfile, fields, settings, system, tasks as api_tasks
from idle_agent.config import Config
from idle_agent.model import State, Task, TaskType, now_iso
from idle_agent.queue import notion
from idle_agent.queue.local import LocalQueue
from tests.freeze_helpers import app, snap
from tests.test_doctor import FakeNotionApi, as_retrieved
from tests.test_lessons import PROPOSALS

TOKEN = "ntn_" + "s3cr3t" * 6


class FakeLaunchctl:
    def __init__(self, pid=4242, kickstart_code=0):
        self.pid, self.kickstart_code, self.calls = pid, kickstart_code, []

    def __call__(self, *args):
        self.calls.append(args)
        if args[0] == "print":
            if self.pid is None:
                return subprocess.CompletedProcess(args, 113, "", "Could not find service")
            return subprocess.CompletedProcess(args, 0, f"svc = {{\n\tstate = running\n\tpid = {self.pid}\n}}\n", "")
        return subprocess.CompletedProcess(args, self.kickstart_code, "", "boom" if self.kickstart_code else "")


def config_keys() -> set:
    """Every key of the configuration dataclasses, dotted — what fields.FIELDS must cover exactly."""
    out = set()
    for section, cls in fields._CLASSES.items():
        for f in dataclasses.fields(cls):
            if not (section == "" and f.name in fields._CLASSES):
                out.add(f"{section}.{f.name}" if section else f.name)
    return out


def no_network(*a, **kw):
    raise AssertionError("a test tried to reach Notion")


class ApiBase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(os.path.realpath(tmp.name))
        self.data = self.tmp / "data"
        self.token_file = self.tmp / "secrets" / "notion_token"
        self.config_file = self.tmp / "config.json"
        self.write_config({"_comment": "kept", "data_dir": str(self.data), "idle_min": 30,
                           "model": {"_comment": "kept too", "server_cmd": ["~/bin/serve", "--port", "8099"]},
                           "notion": {"token_file": str(self.token_file)}})
        self.db = self.tmp / "queue.sqlite"
        self.launchctl = FakeLaunchctl()
        for patch in (mock.patch.dict(os.environ, {"IDLE_AGENT_CONFIG": str(self.config_file),
                                                   "IDLE_AGENT_DB": str(self.db)}),
                      mock.patch.object(launchd, "launchctl", self.launchctl),
                      mock.patch.object(settings, "NOTION_TRANSPORT", no_network)):
            patch.start()
            self.addCleanup(patch.stop)
        os.environ.pop("IDLE_AGENT_JOURNAL", None)

    def write_config(self, data, mode=0o640):
        self.config_file.write_text(json.dumps(data, indent=2))
        os.chmod(self.config_file, mode)

    def raw_config(self):
        return json.loads(self.config_file.read_text())

    def api(self, *argv, stdin=None, code=0):
        """Run `idle-agent api …`; returns the one JSON object it printed."""
        out, err = io.StringIO(), io.StringIO()
        text = "" if stdin is None else (stdin if isinstance(stdin, str) else json.dumps(stdin))
        with mock.patch("sys.stdin", io.StringIO(text)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            got = cli.main(["api", *argv])
        lines = out.getvalue().splitlines()
        self.assertEqual(len(lines), 1, out.getvalue())
        result = json.loads(lines[0])
        self.assertIsInstance(result, dict)
        self.assertEqual(got, code, result)
        self.assertEqual("error" in result, code == 1)
        self.assertNotIn(TOKEN, out.getvalue() + err.getvalue())
        return result

    def queue(self):
        return LocalQueue(self.db)

    def task(self, **kw):
        values = dict(title="Sample", type=TaskType.RESEARCH, instructions="what is the capital of France")
        values.update(kw)
        return self.queue().add(Task(**values))

    def journal_line(self, day: dt.date, **record):
        d = self.data / "journal"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / f"{day.isoformat()}.jsonl", "a") as f:
            f.write(json.dumps(record) + "\n")


class EnvelopeTest(ApiBase):
    def test_errors_are_one_json_object_and_exit_1(self):
        self.assertIn("invalid choice", self.api("nonsense", code=1)["error"])
        self.assertIn("which command", self.api(code=1)["error"])
        self.assertIn("not valid JSON", self.api("add", stdin="{oops", code=1)["error"])
        self.assertIn("one JSON object", self.api("add", stdin="[1]", code=1)["error"])
        self.assertIn("id", self.api("task", code=1)["error"])

    def test_a_broken_configuration_is_an_error_for_the_queue_but_not_for_status_and_config(self):
        self.config_file.write_text('{"idle_minn": 3}')
        self.assertIn("unknown configuration key 'idle_minn'", self.api("tasks", code=1)["error"])
        self.assertIn("idle_minn", self.api("status")["config_error"])
        got = self.api("config")
        self.assertIn("idle_minn", got["config_error"])
        self.assertEqual(got["config"], {"idle_minn": 3})

    def test_what_a_command_prints_does_not_reach_stdout(self):
        def chatty(args, payload):
            print("noise")
            return {"ok": True}
        with mock.patch.object(api_tasks, "types", chatty):
            self.assertEqual(self.api("types"), {"ok": True})


class StatusTest(ApiBase):
    def test_status_file_pid_and_paths(self):
        got = self.api("status")
        self.assertIsNone(got["status"])
        self.assertEqual((got["agent_running"], got["agent_pid"]), (True, 4242))
        self.assertEqual(got["config_path"], str(self.config_file))
        self.assertEqual(got["data_dir"], str(self.data))
        self.assertRegex(got["app_version"], r"^\d+\.\d+")
        self.assertIsNone(got["config_error"])
        self.assertEqual(self.launchctl.calls, [("print", f"gui/{os.getuid()}/io.github.mac-idle-llm-agent.agent")])

        st.write(self.data / "status.json", {**st.empty(), "phase": "working", "message": "busy"})
        self.launchctl.pid = None
        got = self.api("status")
        self.assertEqual((got["status"]["phase"], got["status"]["message"]), ("working", "busy"))
        self.assertEqual((got["agent_running"], got["agent_pid"]), (False, None))


class TasksTest(ApiBase):
    KEYS = {"id", "title", "type", "state", "priority", "instructions", "folder", "outcome", "result", "attempts",
            "duration_min", "created", "modified", "proactive", "requested_by", "notion_url"}

    def test_default_list_is_the_active_tasks_then_the_last_50_finished(self):
        self.assertEqual(self.api("tasks"), {"tasks": []})
        for i in range(55):
            self.task(title=f"done {i}", state=State.DONE, created=f"2026-12-01T00:00:{i:02d}+00:00")
        waiting = self.task(title="waiting", priority=1, notion_id="0a1b2c3d-0000-4000-8000-00000000abcd")
        review = self.task(title="to review", state=State.NEEDS_REVIEW, priority=3)
        rows = self.api("tasks")["tasks"]
        self.assertEqual(len(rows), 52)
        self.assertEqual({r["id"] for r in rows[:2]}, {waiting.id, review.id})
        self.assertEqual(rows[2]["title"], "done 54")
        self.assertEqual(set(rows[0]), self.KEYS)
        by_id = {r["id"]: r for r in rows}
        self.assertEqual(by_id[waiting.id]["priority"], "high")
        self.assertEqual(by_id[review.id]["priority"], "low")
        self.assertEqual(by_id[waiting.id]["notion_url"], "https://www.notion.so/0a1b2c3d000040008000 00000000abcd".replace(" ", ""))
        self.assertIsNone(by_id[review.id]["notion_url"])
        self.assertIs(by_id[waiting.id]["proactive"], False)
        self.assertEqual(len(self.api("tasks", "--all")["tasks"]), 57)

    def test_task_with_its_result_text_and_journal_tail(self):
        result = self.tmp / "RESEARCH.md"
        result.write_text("# Answer\n" + "x" * 30000)
        c = self.task(state=State.DONE, result=str(result))
        yesterday = dt.date.today() - dt.timedelta(days=1)
        self.journal_line(yesterday, time=f"{yesterday}T03:00:00+00:00", event="task_taken", task=c.id)
        for n in range(40):
            self.journal_line(dt.date.today(), time=f"{dt.date.today()}T03:00:{n:02d}+00:00", event="check", task=c.id, n=n)
        self.journal_line(dt.date.today(), time=f"{dt.date.today()}T04:00:00+00:00", event="check", task="other")
        got = self.api("task", c.id)
        self.assertEqual(got["task"]["id"], c.id)
        self.assertEqual(len(got["result_text"]), 20000)
        self.assertTrue(got["result_text"].startswith("# Answer"))
        self.assertEqual(len(got["log_tail"]), 30)
        self.assertIn("n=39", got["log_tail"][-1])
        self.assertNotIn("other", "".join(got["log_tail"]))

        branch = self.task(result="idle-agent/abc-tests")
        got = self.api("task", branch.id)
        self.assertIsNone(got["result_text"])
        self.assertEqual(got["log_tail"], [])
        self.assertIn("not found", self.api("task", "nope", code=1)["error"])

    def test_task_never_shows_the_token_file_as_a_result(self):
        self.token_file.parent.mkdir()
        self.token_file.write_text(TOKEN)
        link = self.tmp / "RESULT.md"
        link.symlink_to(self.token_file)
        for result in (str(self.token_file), str(link)):
            self.assertIsNone(self.api("task", self.task(result=result).id)["result_text"])

    def test_add(self):
        got = self.api("add", stdin={"title": " Capital ", "type": "research", "priority": "low", "folder": "",
                                     "instructions": "what is the capital of France"})
        c = self.queue().read(got["id"])
        self.assertEqual((c.title, c.type, c.priority, c.state, c.requested_by),
                         ("Capital", TaskType.RESEARCH, 3, State.QUEUED, "user"))
        folder = self.tmp / "notes"
        folder.mkdir()
        got = self.api("add", stdin={"title": "Tidy", "type": "cleanup", "instructions": "", "folder": str(folder)})
        self.assertEqual(self.queue().read(got["id"]).priority, 2)

    def test_add_refuses_what_could_not_be_a_task(self):
        ok = {"title": "T", "type": "research", "instructions": "what is the capital of France"}
        for change, field in (({"title": " "}, "title"), ({"type": "summary"}, "type"), ({"priority": "urgent"}, "priority"),
                              ({"instructions": 5}, "instructions"), ({"instructions": "why"}, "instructions"),
                              ({"type": "cleanup", "folder": str(self.tmp / "missing")}, "folder")):
            with self.subTest(change=change):
                got = self.api("add", stdin={**ok, **change}, code=1)
                self.assertEqual(got["field"], field, got)
        self.assertEqual(self.queue().list_tasks(), [])

    def test_cancel(self):
        c = self.task()
        self.assertEqual(self.api("cancel", c.id), {"ok": True})
        self.assertEqual(self.queue().read(c.id).state, State.CANCELLED)
        self.assertIn("only 'Queued'", self.api("cancel", c.id, code=1)["error"])
        self.assertIn("not found", self.api("cancel", "nope", code=1)["error"])

    def test_review_accept_reject_and_the_states_it_refuses(self):
        a, b, queued = self.task(state=State.NEEDS_REVIEW), self.task(state=State.NEEDS_REVIEW, outcome="ok."), self.task()
        self.assertEqual(self.api("review", a.id, stdin={"verdict": "accept", "note": " merged \n it "}),
                         {"ok": True, "lessons_created": 0})
        got = self.queue().read(a.id)
        self.assertEqual((got.state, got.outcome), (State.DONE, "[Accepted in review: merged it]"))
        self.api("review", b.id, stdin={"verdict": "reject"})
        got = self.queue().read(b.id)
        self.assertEqual((got.state, got.outcome), (State.CANCELLED, "ok. [Rejected in review]"))
        self.assertIn("only 'Needs review'", self.api("review", queued.id, stdin={"verdict": "accept"}, code=1)["error"])
        self.assertEqual(self.api("review", a.id, stdin={"verdict": "maybe"}, code=1)["field"], "verdict")
        self.assertEqual(self.api("review", a.id, code=1)["field"], "verdict")

    def test_accepting_a_self_improvement_task_creates_lessons(self):
        f = self.tmp / "PROPOSALS.md"
        f.write_text(PROPOSALS)
        c = self.task(type=TaskType.SELF_IMPROVEMENT, state=State.NEEDS_REVIEW, result=str(f), id="aa11bb22")
        got = self.api("review", c.id, stdin={"verdict": "accept", "note": ""})
        self.assertEqual(got, {"ok": True, "lessons_created": 2})
        self.assertEqual(sorted(p.name for p in (self.data / "lessons").glob("*.md")), ["aa11bb22-1.md", "aa11bb22-2.md"])

    def test_types_cover_every_task_type(self):
        self.assertEqual(set(api_tasks.TYPE_INFO), set(TaskType))
        rows = {r["name"]: r for r in self.api("types")["types"]}
        self.assertEqual(set(rows), {t.value for t in TaskType})
        for r in rows.values():
            self.assertEqual(set(r), {"name", "label", "folder", "folder_required", "folder_help", "folder_git",
                                      "folder_file", "instructions_required", "instructions_min_words",
                                      "instructions_help", "instructions_example", "description", "output",
                                      "final_state", "user_can_add"})
            self.assertTrue(r["label"] and r["description"] and r["folder_help"] and r["output"])
            self.assertTrue(r["instructions_help"])
            self.assertIn(r["folder"], ("none", "optional", "required"))
            self.assertEqual(r["folder_required"], r["folder"] == "required")      # the older key agrees
            self.assertEqual(r["instructions_required"], r["instructions_min_words"] > 0)
        self.assertEqual((rows["research"]["folder_required"], rows["research"]["output"], rows["research"]["final_state"]),
                         (False, "RESEARCH.md", "Done"))
        self.assertEqual((rows["tests"]["folder_required"], rows["tests"]["output"], rows["tests"]["final_state"]),
                         (True, "a git branch", "Needs review"))
        self.assertEqual([n for n, r in rows.items() if not r["user_can_add"]], ["self_improvement"])
        self.assertEqual({n: r["folder"] for n, r in rows.items() if r["user_can_add"]},
                         {"research": "none", "generic": "optional", "tests": "required", "docs": "required",
                          "memory": "required", "cleanup": "required"})
        self.assertEqual(sorted(n for n, r in rows.items() if r["folder_git"]), ["docs", "tests"])
        self.assertEqual(sorted(n for n, r in rows.items() if r["folder_file"]), ["memory", "self_improvement"])

    def test_types_say_what_add_refuses(self):
        """The wizard asks for what `api types` declares required: it must be what `api add` refuses, or
        the user would be let through to an error, or stopped for nothing."""
        folder = self.tmp / "notes"
        folder.mkdir(exist_ok=True)
        (folder / "a.md").write_text("# A note\n")
        for r in self.api("types")["types"]:
            if not r["user_can_add"]:
                continue
            ok = {"title": "t", "type": r["name"], "instructions": r["instructions_example"],
                  "folder": "" if r["folder"] == "none" else str(folder)}
            self.assertTrue(r["instructions_example"], r["name"])
            self.assertIn("id", self.api("add", stdin=ok), r["name"])        # its own example is accepted

            def refused(expected: bool, **changed):
                got = self.api("add", stdin={**ok, **changed}, code=1 if expected else 0)
                self.assertEqual("error" in got, expected, (r["name"], changed))

            refused(r["instructions_required"], instructions="")
            refused(r["instructions_min_words"] > 1, instructions="x")
            refused(r["folder"] == "required", folder="")
            if r["folder"] != "none":
                refused(True, folder=str(self.tmp / "nowhere"))


class ConfigTest(ApiBase):
    def test_fields_describe_exactly_the_keys_of_the_configuration(self):
        self.assertEqual(set(fields.BY_KEY), config_keys())
        self.assertEqual(len(fields.BY_KEY), len(fields.FIELDS))
        for f in fields.FIELDS:
            with self.subTest(key=f.key):
                self.assertEqual(fields.check_value(f, f.default), "")       # every default is a valid value
                self.assertTrue(f.doc.endswith(".") or f.doc.endswith(")"), f.doc)
        # the file with every key at its default is accepted by the agent's own validation
        full = {}
        for f in fields.FIELDS:
            section, _, name = f.key.rpartition(".")
            (full.setdefault(section, {}) if section else full)[name] = f.default
        Config.from_dict(full)

    def test_config_returns_the_file_as_written_without_comments(self):
        got = self.api("config")
        self.assertEqual(got["path"], str(self.config_file))
        self.assertIsNone(got["config_error"])
        self.assertEqual(got["config"], {"data_dir": str(self.data), "idle_min": 30,
                                         "model": {"server_cmd": ["~/bin/serve", "--port", "8099"]},
                                         "notion": {"token_file": str(self.token_file)}})
        by_key = {f["key"]: f for f in got["fields"]}
        self.assertEqual(set(by_key), config_keys())
        cmd = by_key["model.server_cmd"]
        self.assertEqual(set(cmd), {"key", "section", "label", "type", "choices", "default", "doc", "restart_needed",
                                    "advanced", "min", "max"})
        self.assertEqual((cmd["type"], cmd["section"], cmd["default"], cmd["advanced"], cmd["restart_needed"]),
                         ("command", "Model", [], False, True))
        self.assertEqual(by_key["model.thinking"]["choices"], ["off", "minimal", "low", "medium", "high", "xhigh"])
        self.assertEqual(by_key["model.kv_resume"]["choices"], ["auto", True, False])
        self.assertEqual((by_key["notion.mapping"]["type"], by_key["notion.mapping"]["advanced"]), ("mapping", True))
        self.assertEqual((by_key["model.sampling"]["type"], by_key["model.sampling"]["choices"][:2]),
                         ("object", ["temperature", "top_p"]))
        self.assertEqual(by_key["data_dir"]["default"], "~/.local/share/mac-idle-llm-agent")
        self.assertIs(by_key["memory_stale_days"]["restart_needed"], False)
        self.assertEqual({f["section"] for f in got["fields"]}, set(fields.SECTIONS))
        self.assertTrue(all(f["type"] in fields.TYPES for f in got["fields"]))

    def test_a_missing_file_is_an_empty_configuration(self):
        self.config_file.unlink()
        got = self.api("config")
        self.assertEqual((got["config"], got["config_error"]), ({}, None))

    def test_config_set_changes_only_the_named_keys(self):
        got = self.api("config-set", stdin={"changes": {"idle_min": 12, "model.thinking": "low", "night_start": 22.0,
                                                        "report.sender": "me", "model.server_cmd": ["srv", "-c", "1"],
                                                        "freeze_never": ["Spotify"], "model.kv_resume": False}})
        self.assertIs(got["ok"], True)
        self.assertIs(got["restart_needed"], True)
        raw = self.raw_config()
        self.assertEqual(list(raw), ["_comment", "data_dir", "idle_min", "model", "notion", "night_start", "report",
                                     "freeze_never"])
        self.assertEqual(raw["_comment"], "kept")
        self.assertEqual(raw["model"], {"_comment": "kept too", "server_cmd": ["srv", "-c", "1"], "thinking": "low",
                                        "kv_resume": False})
        self.assertEqual((raw["idle_min"], raw["night_start"], raw["report"]), (12, 22, {"sender": "me"}))
        self.assertIsInstance(raw["night_start"], int)
        self.assertEqual(got["config"], configfile.without_comments(raw))
        Config.load()                                                # what was written is a valid configuration

    def test_config_set_keeps_the_mode_and_one_backup_and_leaves_no_temp_file(self):
        before = self.config_file.read_text()
        self.api("config-set", stdin={"changes": {"idle_min": 12}})
        backup = self.tmp / "config.json.bak-app"
        self.assertEqual(backup.read_text(), before)
        for f in (self.config_file, backup):
            self.assertEqual(stat.S_IMODE(f.stat().st_mode), 0o640)
        second = self.config_file.read_text()
        self.api("config-set", stdin={"changes": {"idle_min": 13}})
        self.assertEqual(backup.read_text(), second)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir() if p.name.startswith(".")), [])

    def test_null_removes_a_key_and_an_unchanged_value_writes_nothing(self):
        got = self.api("config-set", stdin={"changes": {"idle_min": None, "night_end": None}})
        self.assertEqual(got["changed"], ["idle_min"])
        self.assertNotIn("idle_min", self.raw_config())
        mtime = self.config_file.stat().st_mtime_ns
        got = self.api("config-set", stdin={"changes": {"data_dir": str(self.data)}})
        self.assertEqual((got["changed"], got["restart_needed"]), ([], False))
        self.assertEqual(self.config_file.stat().st_mtime_ns, mtime)
        self.assertIs(self.api("config-set", stdin={"changes": {"memory_stale_days": 30}})["restart_needed"], False)

    def test_config_set_refuses_and_writes_nothing(self):
        before = self.config_file.read_text()
        cases = (
            ({"idle_minn": 3}, "idle_minn", "unknown configuration key"),
            ({"_comment": "x"}, "_comment", "unknown"),
            ({"model": {"thinking": "low"}}, "model", "unknown"),
            ({"idle_min": 5, "model.thinking": "loud"}, "model.thinking", "must be one of"),
            ({"idle_min": "5"}, "idle_min", "whole number"),
            ({"idle_min": 2.5}, "idle_min", "whole number"),
            ({"idle_min": True}, "idle_min", "whole number"),
            ({"night_start": 24}, "night_start", "at most 23"),
            ({"swap_max_mb": -1}, "swap_max_mb", "at least 0"),
            ({"freeze_apps": "yes"}, "freeze_apps", "true or false"),
            ({"model.server_cmd": "llama-server -m x"}, "model.server_cmd", "list of strings"),
            ({"freeze_never": ["a", 1]}, "freeze_never", "list of strings"),
            ({"model.kv_resume": "yes"}, "model.kv_resume", "must be one of"),
            ({"output_language": 3}, "output_language", "string"),
            ({"notion.mapping": {"states": {"Sleeping": "x"}}}, "notion.mapping", "notion.mapping is not valid"),
            ({"report.mapping": []}, "report.mapping", "object"),
        )
        for changes, field, text in cases:
            with self.subTest(changes=changes):
                got = self.api("config-set", stdin={"changes": changes}, code=1)
                self.assertEqual(got["field"], field, got)
                self.assertIn(text, got["error"])
        self.assertIn("changes", self.api("config-set", stdin={}, code=1)["error"])
        self.assertEqual(self.config_file.read_text(), before)
        self.assertFalse((self.tmp / "config.json.bak-app").exists())

    def test_config_set_creates_a_missing_file_private_and_follows_a_symlink(self):
        self.config_file.unlink()
        self.api("config-set", stdin={"changes": {"idle_min": 9}})
        self.assertEqual(self.raw_config(), {"idle_min": 9})
        self.assertEqual(stat.S_IMODE(self.config_file.stat().st_mode), 0o600)

        real = self.tmp / "dotfiles" / "agent.json"
        real.parent.mkdir()
        real.write_text('{"idle_min": 1}')
        self.config_file.unlink()
        self.config_file.symlink_to(real)
        self.api("config-set", stdin={"changes": {"idle_min": 2}})
        self.assertTrue(self.config_file.is_symlink())
        self.assertEqual(json.loads(real.read_text()), {"idle_min": 2})

    def test_config_set_does_not_touch_a_file_it_cannot_parse(self):
        self.config_file.write_text("{not json")
        self.assertIn("not valid JSON", self.api("config-set", stdin={"changes": {"idle_min": 9}}, code=1)["error"])
        self.assertEqual(self.config_file.read_text(), "{not json")


class NotionTest(ApiBase):
    def configure(self, **notion_section):
        raw = self.raw_config()
        raw["notion"].update({"data_source_id": "ds1", **notion_section})
        self.write_config(raw)

    def test_token_set_writes_only_the_token_file_privately(self):
        before = self.config_file.read_text()
        self.assertEqual(self.api("notion-token-set", stdin={"token": f"  {TOKEN}\n"}), {"ok": True})
        self.assertEqual(self.token_file.read_text(), TOKEN + "\n")
        self.assertEqual(stat.S_IMODE(self.token_file.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.token_file.parent.stat().st_mode), 0o700)
        self.assertEqual(notion.load_token(self.token_file), TOKEN)
        self.assertEqual(self.config_file.read_text(), before)
        self.assertEqual([p.name for p in self.token_file.parent.iterdir()], ["notion_token"])
        os.chmod(self.token_file, 0o644)                      # an existing, too open file is replaced by a private one
        self.api("notion-token-set", stdin={"token": TOKEN + "2"})
        self.assertEqual(stat.S_IMODE(self.token_file.stat().st_mode), 0o600)
        for bad in ({}, {"token": ""}, {"token": 5}, {"token": "a b"}):
            self.assertEqual(self.api("notion-token-set", stdin=bad, code=1)["field"], "token")

    def test_no_command_ever_shows_the_token(self):
        self.api("notion-token-set", stdin={"token": TOKEN})
        self.configure()
        with mock.patch.object(settings, "NOTION_TRANSPORT", FakeNotionApi(status=401)):
            for argv in (["config"], ["status"], ["notion-test"]):
                self.assertNotIn(TOKEN, json.dumps(self.api(*argv)))       # api() also checks stdout and stderr

    def test_notion_test(self):
        got = self.api("notion-test")
        self.assertEqual((got["ok"], got["token_present"], got["database_title"], got["missing_columns"]),
                         (False, False, None, []))
        self.assertIn("no token", got["message"])

        self.token_file.parent.mkdir()
        self.token_file.write_text(TOKEN)
        os.chmod(self.token_file, 0o600)
        got = self.api("notion-test")
        self.assertEqual((got["ok"], got["token_present"]), (False, True))
        self.assertIn("not configured", got["message"])

        self.configure()
        schema = as_retrieved(notion.database_schema())
        fake = FakeNotionApi({"ds1": schema})
        with mock.patch.object(settings, "NOTION_TRANSPORT", fake):
            got = self.api("notion-test")
        self.assertEqual((got["ok"], got["token_present"], got["missing_columns"]), (True, True, []))
        self.assertEqual([c[0] for c in fake.calls], ["GET"])                  # one read, no write

        partial = {k: v for k, v in schema.items() if k not in ("Folder", "Attempts")}
        with mock.patch.object(settings, "NOTION_TRANSPORT", FakeNotionApi({"ds1": partial})):
            got = self.api("notion-test")
        self.assertEqual((got["ok"], got["missing_columns"]), (False, ["Folder", "Attempts"]))
        self.assertIn("property 'Folder' (rich_text) is missing", got["message"])

        with mock.patch.object(settings, "NOTION_TRANSPORT", FakeNotionApi(status=401)):
            got = self.api("notion-test")
        self.assertEqual((got["ok"], got["token_present"], got["database_title"]), (False, True, None))
        self.assertIn("cannot read the data source", got["message"])

    def test_notion_test_gives_the_database_title(self):
        self.api("notion-token-set", stdin={"token": TOKEN})
        self.configure()

        def transport(method, url, headers, body, timeout):
            return 200, {}, json.dumps({"title": [{"plain_text": "Night "}, {"plain_text": "queue"}],
                                        "properties": as_retrieved(notion.database_schema())}).encode()
        with mock.patch.object(settings, "NOTION_TRANSPORT", transport):
            self.assertEqual(self.api("notion-test")["database_title"], "Night queue")


class LessonsTest(ApiBase):
    def lesson(self, name, kind="research", created="2026-12-05T00:00:00+00:00"):
        d = self.data / "lessons"
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{name}.md").write_text(f"---\nid: {name}\ntype: {kind}\ncreated: {created}\nsource_task: ab12\n---\nCite real sources.\n\nWhy: it failed\n")

    def test_lessons_with_their_counts_and_remove(self):
        self.assertEqual(self.api("lessons"), {"lessons": []})
        self.lesson("ab12-1")
        self.lesson("old-1", kind="summary")
        for day, ok in (("2026-12-01", False), ("2026-12-02", False), ("2026-12-03", True),
                        ("2026-12-06", True), ("2026-12-07", True), ("2026-12-08", True)):
            self.journal_line(dt.date.fromisoformat(day), time=f"{day}T03:00:00+00:00", event="check",
                              task="t" + day, type="research", attempt=1, ok=ok)
        rows = {r["id"]: r for r in self.api("lessons")["lessons"]}
        got = rows["ab12-1"]
        self.assertEqual(set(got), {"id", "type", "created", "source_task", "text", "active", "before", "after", "verdict"})
        self.assertEqual((got["type"], got["source_task"], got["text"], got["active"]),
                         ("research", "ab12", "Cite real sources.", True))
        self.assertEqual((got["before"], got["after"]), ({"passed": 1, "total": 3}, {"passed": 3, "total": 3}))
        self.assertIn("better", got["verdict"])
        old = rows["old-1"]
        self.assertEqual((old["active"], old["before"], old["after"]),
                         (False, {"passed": 0, "total": 0}, {"passed": 0, "total": 0}))
        self.assertIn("no longer exists", old["verdict"])

        self.assertEqual(self.api("lessons-remove", "ab12-1"), {"ok": True})
        self.assertFalse((self.data / "lessons" / "ab12-1.md").exists())
        self.assertIn("not found", self.api("lessons-remove", "ab12-1", code=1)["error"])


class FreezeTest(ApiBase):
    def test_freeze_plan_from_a_fake_snapshot(self):
        raw = self.raw_config()
        raw.update({"freeze_apps": True, "freeze_never": ["Spotify"]})
        self.write_config(raw)
        procs = app("Notes", 100, helpers=2) + app("Spotify", 200) + app("Terminal", 300) + app("Bar", 400)
        shot = snap(procs, foreground=(100, 200, 300), background=(400,),
                    bundle_ids={"/Applications/Notes.app": "com.apple.Notes"})
        from idle_agent.freeze.freezer import Freezer
        signals = []
        fake = lambda cfg: Freezer(cfg, kill=lambda *a: signals.append(a), read_snapshot=lambda: shot)   # noqa: E731
        with mock.patch.object(system, "_freezer", fake):
            got = self.api("freeze-plan")
        self.assertEqual(signals, [])
        self.assertIs(got["enabled"], True)
        self.assertEqual(got["blocked"], "")
        self.assertEqual(got["freeze"], [{"app": "Notes", "bundle_id": "com.apple.Notes", "processes": 3, "rss_mb": 3}])
        keep = {k["app"]: k for k in got["keep"]}
        self.assertEqual(set(keep["Spotify"]), {"app", "bundle_id", "processes", "rss_mb", "reason", "source"})
        self.assertEqual({n: k["source"] for n, k in keep.items()}, {"Spotify": "config", "Terminal": "builtin", "Bar": "rule"})
        self.assertIn("never-freeze list", keep["Spotify"]["reason"])
        self.assertIn("no Dock icon", keep["Bar"]["reason"])

    def test_thaw(self):
        self.assertEqual(self.api("thaw"), {"ok": True, "thawed": 0, "still_stopped": 0})
        self.config_file.write_text("{broken")               # frozen apps do not wait for a valid configuration
        done = {"count": 7, "apps": ["Notes"], "still_stopped": 0}
        with mock.patch("idle_agent.freeze.freezer.thaw", return_value=done) as thaw:
            self.assertEqual(self.api("thaw"), {"ok": True, "thawed": 7, "still_stopped": 0})
        self.assertEqual(thaw.call_args[0][0], Config().data_dir)
        with mock.patch("idle_agent.freeze.freezer.thaw", return_value={**done, "still_stopped": 2}):
            self.assertEqual(self.api("thaw"), {"ok": False, "thawed": 7, "still_stopped": 2})


class RestartTest(ApiBase):
    KICK = ("kickstart", "-k", f"gui/{os.getuid()}/io.github.mac-idle-llm-agent.agent")

    def working(self, updated=None):
        d = {**st.empty(), "phase": "working", "task": {"id": "ab", "title": "Long one", "type": "research", "started": now_iso()}}
        st.write(self.data / "status.json", d)
        if updated:
            f = self.data / "status.json"
            f.write_text(json.dumps({**json.loads(f.read_text()), "updated": updated}))

    def test_restart_when_idle(self):
        got = self.api("restart", stdin={"force": False})
        self.assertEqual(got, {"ok": True, "message": "Agent restarted."})
        self.assertEqual(self.launchctl.calls, [self.KICK])
        self.assertIs(self.api("restart")["ok"], True)               # no input at all = not forced

    def test_restart_is_refused_while_the_agent_works_unless_forced(self):
        self.working()
        got = self.api("restart", stdin={"force": False})
        self.assertIs(got["ok"], False)
        self.assertIn("working (Long one)", got["message"])
        self.assertEqual(self.launchctl.calls, [])
        got = self.api("restart", stdin={"force": True})
        self.assertIs(got["ok"], True)
        self.assertIn("goes back to the queue", got["message"])
        self.assertEqual(self.launchctl.calls, [self.KICK])

    def test_a_stale_status_does_not_block_and_launchctl_failures_are_reported(self):
        self.working(updated="2026-01-01T00:00:00+00:00")             # the agent that wrote it is gone
        self.assertIs(self.api("restart", stdin={})["ok"], True)
        self.launchctl.kickstart_code = 113
        got = self.api("restart", stdin={})
        self.assertIs(got["ok"], False)
        self.assertIn("boom", got["message"])
        self.assertEqual(self.api("restart", stdin={"force": "yes"}, code=1)["field"], "force")

    def test_a_forced_restart_requeues_the_running_task_when_the_agent_starts_again(self):
        """What `force` promises: the killed agent's task is Queued again by the next start (Agent.recover)."""
        from idle_agent.agent import Agent, Dependencies
        from idle_agent.journal import Journal
        c = self.task(state=State.RUNNING, attempts=1)
        cfg = Config.load()
        deps = Dependencies(sensors=lambda: None, run=None, server=mock.Mock(), report=lambda *a, **k: None,
                            idle=lambda: None)
        with mock.patch("idle_agent.leftovers.clean_up", return_value=[]):
            Agent(cfg, self.queue(), deps, Journal(self.data / "journal")).recover()
        got = self.queue().read(c.id)
        self.assertEqual((got.state, got.attempts), (State.QUEUED, 1))
        self.assertIn("Requeued", got.outcome)


class ControlTest(ApiBase):
    def files(self):
        return sorted(p.name for p in self.data.iterdir()) if self.data.exists() else []

    def test_the_four_requests_of_the_menu(self):
        self.assertEqual(self.api("control", stdin={"action": "start_now"}), {"ok": True})
        self.assertEqual(self.files(), ["START_NOW"])
        self.api("control", stdin={"action": "stop_now"})
        self.assertEqual(self.files(), ["STOP_NOW"])
        self.api("control", stdin={"action": "start_now"})
        self.assertEqual(self.files(), ["START_NOW"])
        self.api("control", stdin={"action": "dont_start_tonight"})
        self.assertEqual(self.files(), ["DONT_START", "START_NOW"])
        self.api("control", stdin={"action": "allow_tonight"})
        self.api("control", stdin={"action": "allow_tonight"})
        self.assertEqual(self.files(), ["START_NOW"])
        self.assertEqual(self.api("control", stdin={"action": "sleep"}, code=1)["field"], "action")
        self.assertEqual(self.api("control", code=1)["field"], "action")

    def test_an_existing_file_keeps_its_age(self):
        self.api("control", stdin={"action": "start_now"})
        f = self.data / "START_NOW"
        os.utime(f, (1000, 1000))
        self.api("control", stdin={"action": "start_now"})
        self.assertEqual(f.stat().st_mtime, 1000)


class JournalTest(ApiBase):
    def test_events_since_and_limit(self):
        self.assertEqual(self.api("journal"), {"events": []})
        for day in ("2026-12-08", "2026-12-09", "2026-12-10"):
            for hour in (1, 2, 3):
                self.journal_line(dt.date.fromisoformat(day), time=f"{day}T0{hour}:00:00+00:00", event="tick", n=f"{day}/{hour}")
        with open(self.data / "journal" / "2026-12-10.jsonl", "a") as f:
            f.write("not json\n")
        (self.data / "journal" / "agent.log").write_text("ignored")
        events = self.api("journal")["events"]
        self.assertEqual(len(events), 9)
        self.assertEqual((events[0]["n"], events[-1]["n"]), ("2026-12-08/1", "2026-12-10/3"))
        self.assertEqual([e["n"] for e in self.api("journal", "--limit", "4")["events"]],
                         ["2026-12-09/3", "2026-12-10/1", "2026-12-10/2", "2026-12-10/3"])
        self.assertEqual([e["n"] for e in self.api("journal", "--since", "2026-12-10T02:00:00Z")["events"]],
                         ["2026-12-10/2", "2026-12-10/3"])
        self.assertEqual([e["n"] for e in self.api("journal", "--since", "2026-12-09T03:00:00+00:00", "--limit", "2")["events"]],
                         ["2026-12-10/2", "2026-12-10/3"])
        self.assertEqual(self.api("journal", "--limit", "0"), {"events": []})
        self.assertIn("ISO-8601", self.api("journal", "--since", "yesterday", code=1)["error"])
        self.assertIn("--limit", self.api("journal", "--limit", "x", code=1)["error"])


if __name__ == "__main__":
    unittest.main()
