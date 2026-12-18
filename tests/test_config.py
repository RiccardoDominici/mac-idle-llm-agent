"""Configuration: sections, validation, derived compaction, and what is generated from it (the harness's
request, the sandbox port, the Notion client)."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idle_agent.config import Config, ConfigError, ModelConfig, read_file
from idle_agent.execution import harness, sandbox
from idle_agent.queue import notion
from idle_agent.server import ModelServer
from idle_agent import leftovers

ROOT = Path(__file__).resolve().parents[1]


class TestLoading(unittest.TestCase):
    def test_defaults_are_generic(self):
        c = Config()
        self.assertEqual(c.status_file, c.data_dir / "status.json")
        self.assertEqual(c.model.server_cmd, [])                    # no model server is assumed
        self.assertEqual((c.model.server_url, c.model.model_id, c.model.port),
                         ("http://127.0.0.1:8099", "local-model", 8099))
        self.assertEqual((c.notion.data_source_id, c.notion.configured, c.report.notion_data_source_id), ("", False, ""))
        self.assertEqual((c.report.sender, c.output_language), ("mac-idle-llm-agent", "English"))

    def test_kv_resume_is_true_false_or_auto(self):
        self.assertEqual(Config().model.kv_resume, "auto")
        for value in (True, False, "auto"):
            self.assertIs(Config.from_dict({"model": {"kv_resume": value}}).model.kv_resume, value)
        for value in ("yes", "Auto", 1, 0, None, []):
            with self.assertRaises(ConfigError, msg=repr(value)) as e:
                Config.from_dict({"model": {"kv_resume": value}})
            self.assertIn('model.kv_resume\' must be true, false or "auto"', str(e.exception))

    def test_server_command_expands_home(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/someone", "MODELS": "/data/models"}):
            c = Config.from_dict({"model": {"server_cmd": ["~/bin/serve", "-m", "$HOME/models/m.gguf", "--lora", "${MODELS}/a",
                                                           "--port", 8099, "--alias", "a~b"]}})
            self.assertEqual(c.model.server_cmd, ["/home/someone/bin/serve", "-m", "/home/someone/models/m.gguf",
                                                  "--lora", "/data/models/a", "--port", "8099", "--alias", "a~b"])
            # what is launched and what doctor looks for are the same string
            from idle_agent import doctor, wiring
            from idle_agent.journal import Journal
            with tempfile.TemporaryDirectory() as d:
                c.data_dir = Path(d)
                # (a server that is not llama-server gets no extra flag: kv_resume is "auto")
                self.assertEqual(wiring._server(c, Journal(Path(d) / "journal")).cmd, c.model.server_cmd)
                self.assertFalse((Path(d) / "kv").exists())
                # with KV checkpoints on, the folder for them is added by the agent, and created
                c.model.kv_resume = True
                self.assertEqual(wiring._server(c, Journal(Path(d) / "journal")).cmd,
                                 c.model.server_cmd + ["--slot-save-path", str(Path(d) / "kv")])
                self.assertTrue((Path(d) / "kv").is_dir())
                c.model.kv_resume = "auto"
                seen = []
                probes = doctor.Probes(exists=lambda p: seen.append(str(p)) or True, which=lambda e: None,
                                       port_open=lambda h, p: False, launchd_loaded=lambda l: True, home=Path(d))
                check = {x.name: x for x in doctor.run_checks(c, probes=probes)}["model server command"]
                self.assertEqual((check.ok, check.detail), (True, "/home/someone/bin/serve"))
                self.assertIn("/home/someone/bin/serve", seen)

    def test_sections_paths_and_comments(self):
        c = Config.from_dict({
            "_comment": "ignored", "data_dir": "~/d", "idle_min": 10,
            "model": {"_comment": "ignored", "server_cmd": ["srv", "--port", "9000"], "server_url": "http://localhost:9000",
                      "model_id": "m1", "context_window": 32768, "sampling": {"temperature": 0.2}},
            "notion": {"token_file": "~/tok", "database_id": "db", "data_source_id": "ds",
                       "mapping": {"properties": {"title": "Titolo"}}},
            "report": {"notion_data_source_id": "board", "sender": "me", "mapping": {"due": "Due"}}})
        self.assertEqual(c.data_dir, Path.home() / "d")
        self.assertEqual(c.status_file, Path.home() / "d" / "status.json")
        self.assertEqual((c.idle_min, c.model.port, c.model.model_id, c.model.context_window), (10, 9000, "m1", 32768))
        self.assertEqual((c.notion.token_file, c.notion.configured), (Path.home() / "tok", True))
        self.assertEqual((c.report.notion_data_source_id, c.report.sender), ("board", "me"))

    def test_unknown_keys_are_rejected_with_the_valid_ones(self):
        with self.assertRaisesRegex(ConfigError, r"unknown configuration key 'idle_mins'.*idle_min"):
            Config.from_dict({"idle_mins": 3})
        with self.assertRaisesRegex(ConfigError, r"unknown key 'url' in section 'model'.*server_url"):
            Config.from_dict({"model": {"url": "x"}})
        for bad in ({"model": []}, {"idle_min": "30"}, {"proactive_memory_dirs": "x"}, {"model": {"server_cmd": "srv"}},
                    {"rehearsal_ignore_presence": 1}, {"notion": {"mapping": []}}, []):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                Config.from_dict(bad)

    def test_load_file_missing_broken_and_named_in_errors(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.json"
            with mock.patch.dict(os.environ, {"IDLE_AGENT_CONFIG": str(f)}):
                self.assertEqual(Config.load().idle_min, 30)             # no file: defaults
                f.write_text('{"idle_min": 7}')
                self.assertEqual(Config.load().idle_min, 7)
                f.write_text("{not json")
                with self.assertRaisesRegex(ConfigError, "not valid JSON"):
                    Config.load()
                f.write_text('{"nope": 1}')
                with self.assertRaisesRegex(ConfigError, "config.json.*'nope'"):
                    Config.load()

    def test_invalid_mappings_are_configuration_errors(self):
        for bad in ({"notion": {"mapping": {"states": {"Nope": "x"}}}}, {"notion": {"mapping": {"priorities": {"urgent": "x"}}}},
                    {"notion": {"mapping": {"properties": {"titel": "x"}}}}, {"report": {"mapping": {"titel": "x"}}},
                    {"notion": {"mapping": {"types": {"summary": "x"}}}}):       # a type that no longer exists
            with self.subTest(bad=bad), self.assertRaisesRegex(ConfigError, r"(notion|report)\.mapping is not valid"):
                Config.from_dict(bad)

    def test_cli_reports_a_broken_configuration_without_a_traceback(self):
        import contextlib, io
        from idle_agent import cli
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.json"
            f.write_text('{"idle_mins": 3}')
            err, out = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, {"IDLE_AGENT_CONFIG": str(f)}), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["list"]), 2)
                self.assertEqual(cli.main(["doctor"]), 1)               # doctor still runs and shows it as a failed check
            self.assertIn("Configuration error:", err.getvalue())
            self.assertIn("unknown configuration key 'idle_mins'", err.getvalue())
            self.assertIn("✗ configuration", out.getvalue())

    def test_example_file_is_valid_and_complete(self):
        data = json.loads((ROOT / "config.example.json").read_text())
        c = Config.from_dict(data)
        self.assertEqual(c.model.server_url, Config().model.server_url)
        documented = {k for k in data if not k.startswith("_")}
        optional = {"status_file", "compaction_reserve", "rehearsal_ignore_presence"}
        import dataclasses
        self.assertEqual(documented | optional, {f.name for f in dataclasses.fields(Config)})
        for section in ("model", "notion", "report"):
            keys = {k for k in data[section] if not k.startswith("_")}
            self.assertEqual(keys, {f.name for f in dataclasses.fields(type(getattr(c, section)))}, section)
        # the example shows the defaults, nothing else
        self.assertEqual(c, Config.from_dict({"data_dir": "~/.local/share/mac-idle-llm-agent",
                                              "work_dir": "~/idle-agent-work"}))
        self.assertEqual(c, Config())


class TestProactiveKeys(unittest.TestCase):
    def test_no_cap_by_default_and_null_is_accepted(self):
        self.assertEqual(Config().proactive_max_per_night, 0)
        self.assertIsNone(Config.from_dict({"proactive_max_per_night": None}).proactive_max_per_night)
        self.assertEqual(Config.from_dict({"proactive_max_per_night": 5}).proactive_max_per_night, 5)
        with self.assertRaises(ConfigError):
            Config.from_dict({"proactive_max_per_night": "many"})

    def test_memory_and_lessons_keys(self):
        c = Config.from_dict({"memory_stale_days": 30, "lessons_max_chars": 500,
                              "proactive_memory_dirs": ["~/notes/*/memory", "~/code/**/AGENTS.md"]})
        self.assertEqual((c.memory_stale_days, c.lessons_max_chars), (30, 500))
        self.assertEqual(c.proactive_memory_dirs, ["~/notes/*/memory", "~/code/**/AGENTS.md"])   # expanded later
        self.assertEqual((Config().memory_stale_days, Config().lessons_max_chars), (90, 2000))


class TestCompaction(unittest.TestCase):
    def test_derived_from_the_context_window(self):
        for ctx, expected in ((65536, (19661, 45875)), (131072, (39322, 91750)), (32768, (9830, 22938))):
            with self.subTest(ctx=ctx):
                c = Config(model=ModelConfig(context_window=ctx))
                self.assertEqual((c.compaction_reserve_tokens(), c.compact_at()), expected)

    def test_explicit_values_win(self):
        c = Config(model=ModelConfig(context_window=131072), compaction_reserve=20000)
        self.assertEqual((c.compaction_reserve_tokens(), c.compact_at()), (20000, 111072))
        self.assertEqual(Config(compaction_reserve=70000).compact_at(), 1)       # never zero or negative

    def test_warning_when_an_answer_plus_a_tool_result_do_not_fit(self):
        self.assertEqual(Config().compaction_warning(), "")                                  # 19661 >= 4096 + 10000
        self.assertEqual(Config(model=ModelConfig(max_tokens=9661)).compaction_warning(), "")    # exactly enough
        self.assertIn("below max_tokens + 10000 = 19662", Config(model=ModelConfig(max_tokens=9662)).compaction_warning())
        with self.assertLogs("idle_agent.config", level="WARNING") as cm:
            Config.from_dict({"model": {"context_window": 32768}})                               # 9830 < 14096
        self.assertIn("compaction reserve 9830", cm.output[0])
        with self.assertNoLogs("idle_agent.config", level="WARNING"):
            Config.from_dict({"model": {"context_window": 32768}, "compaction_reserve": 14096})


class TestOldKeys(unittest.TestCase):
    def test_a_file_written_for_the_pi_harness_still_works(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "config.json"
            f.write_text(json.dumps({"compaction_keep_recent": 9000, "idle_min": 7, "model": {
                "_comment": "kept", "pi_provider": "box", "pi_model_id": "m1", "pi_model_name": "Model One", "max_tokens": 99}}))
            c = Config.load(f)
            self.assertEqual((c.idle_min, c.model.model_id, c.model.max_tokens), (7, "m1", 99))
            self.assertEqual(read_file(f), {"idle_min": 7, "model": {"_comment": "kept", "model_id": "m1", "max_tokens": 99}})
            f.write_text(json.dumps({"model": {"pi_model_id": "old", "model_id": "new"}}))
            self.assertEqual(Config.load(f).model.model_id, "new")              # the new key wins
            f.write_text(json.dumps({"model": {"pi_modelid": "typo"}}))         # a typo is still an error
            with self.assertRaises(ConfigError):
                Config.load(f)


class TestHarnessRequest(unittest.TestCase):
    def test_everything_comes_from_the_configuration(self):
        cfg = Config.from_dict({"data_dir": "/data", "model": {
            "server_url": "http://127.0.0.1:9100/", "model_id": "m1", "context_window": 131072, "max_tokens": 8192,
            "thinking": "high", "sampling": {"temperature": 0.7, "top_k": 20}}})
        self.assertEqual(harness.request(cfg, "t1", "do it", Path("/w"), "s1"), {
            "prompt": "do it", "session": "s1", "work": "/w", "home": "/data/openhands/home",
            "sessions_dir": "/data/openhands/sessions/t1", "compact_at": 91750,
            "model": {"id": "m1", "base_url": "http://127.0.0.1:9100/v1", "max_tokens": 8192, "thinking": "high",
                      "sampling": {"temperature": 0.7, "top_k": 20}}})


class TestSandboxPort(unittest.TestCase):
    def test_only_the_configured_model_port_is_allowed(self):
        default = sandbox.profile_text([Path("/tmp/w")])
        self.assertIn('(allow network-outbound (remote ip "localhost:8099"))', default)
        custom = sandbox.profile_text([Path("/tmp/w")], model_port=Config.from_dict(
            {"model": {"server_url": "http://localhost:11434"}}).model.port)
        self.assertIn('(allow network-outbound (remote ip "localhost:11434"))', custom)
        self.assertNotIn("8099", custom)
        self.assertNotIn("@@", custom)
        self.assertLess(custom.index('(deny network-outbound (remote ip "localhost:*"))'), custom.index("localhost:11434"))
        # last match wins: nothing about network-outbound may follow the model port's allowance
        self.assertNotIn("network-outbound", custom[custom.index("localhost:11434"):])
        for bad in (0, 70000, "80) (allow default"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                sandbox.profile_text([Path("/tmp/w")], model_port=bad)

    def test_port_of_urls_without_one(self):
        self.assertEqual(ModelConfig(server_url="http://model.local").port, 80)
        self.assertEqual(ModelConfig(server_url="https://model.local/x").port, 443)


class TestNotionFromConfig(unittest.TestCase):
    def test_client_only_with_data_source_and_token(self):
        with tempfile.TemporaryDirectory() as d:
            token = Path(d) / "token"
            section = {"token_file": str(token), "data_source_id": "ds-1",
                       "mapping": {"properties": {"state": "Stato"}, "states": {"Queued": "In attesa"}}}
            self.assertIsNone(notion.client_from_config(Config.from_dict({"notion": section})))       # no token
            token.write_text("secret-token\n")
            token.chmod(0o600)
            self.assertIsNone(notion.client_from_config(Config.from_dict({"notion": {"token_file": str(token)}})))
            client = notion.client_from_config(Config.from_dict({"notion": section}))
            calls = []
            client._transport = lambda m, url, h, body, t: (calls.append((url, json.loads(body))) or
                                                             (200, {}, b'{"results": [], "has_more": false}'))
            client.query_queued()
            self.assertEqual(calls[0][0].split("?")[0], "https://api.notion.com/v1/data_sources/ds-1/query")
            self.assertIn("filter_properties=Stato", calls[0][0])
            self.assertEqual(calls[0][1]["filter"], {"property": "Stato", "select": {"equals": "In attesa"}})

    def test_queue_url_comes_from_the_database_id(self):
        from idle_agent.agent import Agent, Dependencies
        from idle_agent.queue.local import LocalQueue
        with tempfile.TemporaryDirectory() as d:
            cfg = Config.from_dict({"data_dir": d, "notion": {"database_id": "1234abcd-0000-1111-2222-333344445555"}})
            agent = Agent(cfg, LocalQueue(Path(d) / "q.sqlite"), Dependencies(sensors=None, run=None, server=None))
            self.assertEqual(agent.status["queue_url"], "https://www.notion.so/1234abcd000011112222333344445555")


class TestModelServer(unittest.TestCase):
    def test_no_command_configured_does_not_start(self):
        with tempfile.TemporaryDirectory() as d:
            srv = ModelServer([], "http://127.0.0.1:9", Path(d) / "s.log", data_dir=Path(d))
            self.assertFalse(srv.start())
            self.assertFalse(srv.running)

    def test_leftover_recognised_by_the_recorded_command_name(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d) / "start.sh"
            exe.write_text("#!/bin/sh\nsleep 300\n")
            exe.chmod(0o755)
            cmd = ["/bin/sh", str(exe)]                                  # a generic launcher: its name says nothing
            p = subprocess.Popen(cmd, start_new_session=True)
            try:
                leftovers.record(Path(d), "server", p.pid)                       # no signature: not ours
                self.assertEqual(leftovers.clean_up(Path(d)), [])
                # the pid of a crashed server reused by another /bin/sh: same launcher, another command line
                leftovers.record(Path(d), "server", p.pid, signature="/bin/sh /somewhere/else/start.sh")
                self.assertEqual(leftovers.clean_up(Path(d)), [])
                self.assertIsNone(p.poll())
                srv = ModelServer(cmd, "http://127.0.0.1:9", Path(d) / "s.log", data_dir=Path(d))
                with mock.patch.object(leftovers, "record") as record:      # what the server records for itself
                    with mock.patch("subprocess.Popen") as popen:
                        popen.return_value.pid, popen.return_value.poll.return_value = p.pid, 0
                        srv.start()
                self.assertEqual(record.call_args.kwargs["signature"], " ".join(cmd))
                leftovers.record(Path(d), "server", p.pid, signature=" ".join(cmd))
                self.assertEqual(len(leftovers.clean_up(Path(d))), 1)
                p.wait(10)
            finally:
                if p.poll() is None:
                    p.kill()


if __name__ == "__main__":
    unittest.main()
