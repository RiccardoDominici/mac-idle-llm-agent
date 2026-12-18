"""run_harness with the fake harness, under the real sandbox: counting, loop, time limit, external stop."""
import json
import os
import time
import unittest
from pathlib import Path
from unittest import mock

from idle_agent.config import Config
from idle_agent.execution import harness, sandbox
from tests.execution_helpers import FAKE_HARNESS, HAS_SANDBOX, Base


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestHarness(Base):
    def setUp(self):
        super().setUp()
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.profile = sandbox.write_profile(self.tmp / "p.sb", [self.work, harness.home_dir(self.cfg),
                                                                  harness.sessions_dir(self.cfg, "c1")])

    def launch(self, **kw):
        kw.setdefault("limit_s", 30)
        return harness.run_harness("c1", "test prompt", self.work, self.cfg, self.profile,
                            harness_cmd=FAKE_HARNESS, kill_grace=1, **kw)

    def test_finished_counts_steps_and_tokens(self):
        self.fake("ok", {"a.txt": "one", "b/c.txt": "due"})
        es = self.launch()
        self.assertEqual((es.end_reason, es.steps, es.rc), ("finished", 2, 0))
        self.assertEqual((es.tok_in, es.tok_out), (3 * 150, 3 * 20))      # 2 tool calls + final text
        self.assertEqual(es.last_text, "Done.")
        self.assertEqual((self.work / "b/c.txt").read_text(), "due")
        self.assertEqual(es.log, self.cfg.data_dir / "journal" / "tasks" / "c1" / "harness-1.jsonl")
        self.assertIn('"type": "end"', es.log.read_text())

    def test_progress_reports_the_generation_speed(self):
        self.fake("ok", {"a.txt": "one"})
        rates = []
        es = self.launch(progress=rates.append)
        self.assertEqual(es.end_reason, "finished")
        self.assertTrue(rates)
        self.assertTrue(all(isinstance(r, float) and r > 0 for r in rates), rates)

    def test_command_request_and_environment(self):
        """What the real runner gets: the request on stdin, a clean environment, no arguments."""
        spy = self.tmp / "spy.py"
        spy.write_text("import sys, json, os\nopen('seen.json','w').write(json.dumps("
                       "[sys.argv[1:], json.load(sys.stdin), sorted(os.environ)]))\n")
        harness.run_harness("c1", "PROMPT \u00e8", self.work, self.cfg, self.profile, limit_s=20,
                            harness_cmd=[FAKE_HARNESS[0], str(spy)], session="1234", env_extra={"GOPATH": "/x"})
        argv, request, env = json.loads((self.work / "seen.json").read_text())
        self.assertEqual(argv, [])
        self.assertEqual(request, harness.request(self.cfg, "c1", "PROMPT \u00e8", self.work, "1234"))
        allowed = {"PATH", "HOME", "LANG", "TMPDIR", "__CF_USER_TEXT_ENCODING", "LC_CTYPE", "GOPATH"}
        self.assertFalse([k for k in env if not k.startswith("HARNESS_") and k not in allowed], env)

    def test_default_command_is_isolated_python_with_the_runner(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("IDLE_AGENT_HARNESS_CMD", None)
            self.assertEqual(harness.harness_command(self.cfg), [
                str(self.cfg.data_dir / "openhands/venv/bin/python"), "-I", str(harness.RUNNER)])
        self.assertTrue(harness.RUNNER.is_file())
        self.assertRegex(harness.sdk_version(), r"^\d+\.\d+\.\d+$")

    def test_the_sdk_environment_is_not_writable_for_the_model(self):
        cfg = Config(data_dir=Path("/Users/someone/data"))
        profile = sandbox.write_profile(self.tmp / "real.sb", [harness.home_dir(cfg), harness.sessions_dir(cfg, "c1")])
        self.assertTrue(sandbox.can_write(profile, harness.home_dir(cfg)))
        self.assertFalse(sandbox.can_write(profile, harness.venv_python(cfg).parents[1]))

    def test_environment_without_secrets(self):
        from unittest import mock
        from idle_agent.execution.processes import clean_env
        with mock.patch.dict(os.environ, {"NOTION_TOKEN": "x", "ANTHROPIC_API_KEY": "y", "HARNESS_FOO": "z"}):
            env = clean_env()
        self.assertNotIn("NOTION_TOKEN", env)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual(env["HARNESS_FOO"], "z")

    def test_loop_in_a_row_killed(self):
        self.fake("loop")
        t0 = time.time()
        es = self.launch()
        self.assertEqual(es.end_reason, "loop")
        self.assertIn("in a row", es.detail)
        self.assertGreaterEqual(es.steps, self.cfg.loop_in_a_row)
        self.assertLess(time.time() - t0, 10)

    def test_loop_total_killed(self):
        self.fake("loop_spread")
        es = self.launch()
        self.assertEqual(es.end_reason, "loop")
        self.assertIn("5 times in total", es.detail)

    def test_time_limit_kills_the_children_too(self):
        pidfile = self.work / "pid"
        self.fake("slow", HARNESS_FAKE_PID=str(pidfile))
        es = self.launch(limit_s=1.5)
        self.assertEqual(es.end_reason, "time")
        self.assertLess(es.seconds, 8)
        time.sleep(0.2)
        self.assertFalse(alive(int(pidfile.read_text())), "the harness's child survived")

    def test_external_stop(self):
        pidfile = self.work / "pid"
        self.fake("slow", HARNESS_FAKE_PID=str(pidfile))
        calls = []

        def should_stop():
            calls.append(time.time())
            return len(calls) >= 3

        es = self.launch(should_stop=should_stop, stop_interval=0.3)
        self.assertEqual(es.end_reason, "stopped")
        self.assertEqual(len(calls), 3)
        self.assertGreaterEqual(calls[2] - calls[0], 0.55)       # polled at the interval, not busy
        self.assertLess(es.seconds, 8)
        time.sleep(0.2)
        self.assertFalse(alive(int(pidfile.read_text())))

    def test_a_tool_call_over_its_limit_is_killed_and_the_harness_goes_on(self):
        pidfile = self.work / "pid"
        self.fake("hang", {"a.txt": "written after the failed command"}, HARNESS_FAKE_PID=str(pidfile))
        self.cfg.tool_call_max_min = 0.5 / 60
        events = []
        es = self.launch(on_event=lambda name, **f: events.append((name, f)))
        self.assertEqual((es.end_reason, es.rc), ("finished", 0), es.detail)        # the harness itself was not touched
        self.assertLess(es.seconds, 10)
        self.assertFalse(alive(int(pidfile.read_text())), "the command survived")
        self.assertFalse((self.work / "after-the-kill").exists(), "the shell went on to the next command")
        self.assertEqual((self.work / "a.txt").read_text(), "written after the failed command")
        names = [n for n, _ in events]
        self.assertEqual(names, ["tool_call", "tool_call_timeout", "tool_call"])
        self.assertEqual(events[0][1], {"tool": "terminal", "command": "sleep 300; touch after-the-kill"})
        timeout = events[1][1]
        self.assertEqual((timeout["tool"], timeout["command"]), ("terminal", "sleep 300; touch after-the-kill"))
        self.assertGreaterEqual(timeout["killed"], 2)                              # the shell and its sleep

    def test_no_limit_leaves_a_long_tool_call_alone(self):
        pidfile = self.work / "pid"
        self.fake("hang", HARNESS_FAKE_PID=str(pidfile))
        self.cfg.tool_call_max_min = 0
        es = self.launch(limit_s=1.5)
        self.assertEqual(es.end_reason, "time")

    def test_a_tool_call_with_nothing_to_kill_ends_the_run(self):
        self.fake("hang_inside")
        self.cfg.tool_call_max_min = 0.3 / 60
        events = []
        es = self.launch(on_event=lambda name, **f: events.append((name, f)), tool_give_up_s=0.5)
        self.assertEqual(es.end_reason, "tool")
        self.assertIn("the file_editor call", es.detail)
        self.assertIn("did not end", es.detail)
        self.assertLess(es.seconds, 10)
        self.assertEqual([(n, f.get("killed")) for n, f in events], [("tool_call", None), ("tool_call_timeout", 0)])

    def crawl(self, **how):
        self.fake("crawl", HARNESS_FAKE_CRAWL=json.dumps(how))
        self.cfg.min_generation_tps, self.cfg.slow_window_s = 5.0, 1.0

    def test_slow_generation_stops_the_harness(self):
        self.crawl(every_s=0.5)                                   # 2 deltas per second, 5 wanted
        es = self.launch()
        self.assertEqual(es.end_reason, "slow", es.detail)
        self.assertLessEqual(es.slow_tps, 3.0)
        self.assertIn("tokens/s over the last 1 s, minimum 5", es.detail)
        self.assertLess(es.seconds, 8)                            # about one window after the first delta

    def test_fast_generation_after_a_long_prefill_is_not_slow(self):
        self.crawl(deltas=100, every_s=0.02, prefill_s=2.5)       # silence for 2.5 windows, then 50 per second
        es = self.launch()
        self.assertEqual((es.end_reason, es.slow_tps), ("finished", None), es.detail)

    def test_slow_check_can_be_disabled(self):
        self.crawl(deltas=5, every_s=0.5)
        self.cfg.min_generation_tps = 0
        self.assertEqual(self.launch().end_reason, "finished")

    def test_model_error(self):
        self.fake("error")
        es = self.launch()
        self.assertEqual(es.end_reason, "error")
        self.assertIn("ECONNREFUSED", es.detail)

    def test_dying_without_finishing(self):
        self.fake("silent")
        es = self.launch()
        self.assertEqual((es.end_reason, es.rc), ("error", 3))


if __name__ == "__main__":
    unittest.main()
