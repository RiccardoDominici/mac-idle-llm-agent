"""run_pi with the fake pi, under the real sandbox: counting, loop, time limit, external stop."""
import json
import os
import time
import unittest

from idle_agent.execution import pi, sandbox
from tests.execution_helpers import FAKE_PI, HAS_SANDBOX, Base


def alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestPi(Base):
    def setUp(self):
        super().setUp()
        self.work = self.tmp / "work"
        self.work.mkdir()
        self.profile = sandbox.write_profile(self.tmp / "p.sb", [self.work, pi.agent_dir(self.cfg),
                                                                  pi.sessions_dir(self.cfg, "c1")])

    def launch(self, **kw):
        kw.setdefault("limit_s", 30)
        return pi.run_pi("c1", "test prompt", self.work, self.cfg, self.profile,
                            pi_cmd=FAKE_PI, kill_grace=1, **kw)

    def test_finished_counts_steps_and_tokens(self):
        self.fake("ok", {"a.txt": "one", "b/c.txt": "due"})
        es = self.launch()
        self.assertEqual((es.end_reason, es.steps, es.rc), ("finished", 2, 0))
        self.assertEqual((es.tok_in, es.tok_out), (3 * 150, 3 * 20))      # 2 tool calls + final text
        self.assertEqual(es.last_text, "Done.")
        self.assertEqual((self.work / "b/c.txt").read_text(), "due")
        self.assertEqual(es.log, self.cfg.data_dir / "journal" / "tasks" / "c1" / "pi-1.jsonl")
        self.assertIn('"agent_settled"', es.log.read_text())

    def test_progress_reports_the_generation_speed(self):
        self.fake("ok", {"a.txt": "one"})
        rates = []
        es = self.launch(progress=rates.append)
        self.assertEqual(es.end_reason, "finished")
        self.assertTrue(rates)
        self.assertTrue(all(isinstance(r, float) and r > 0 for r in rates), rates)

    def test_real_pi_command(self):
        """The fake receives exactly the flags required for the real pi."""
        spy = self.tmp / "argv.py"
        spy.write_text("import sys, json, os\nopen('argv.json','w').write(json.dumps([sys.argv[1:], sorted(os.environ)]))\n")
        pi.run_pi("c1", "PROMPT", self.work, self.cfg, self.profile, limit_s=20, pi_cmd=[FAKE_PI[0], str(spy)])
        import json
        argv, env = json.loads((self.work / "argv.json").read_text())
        self.assertEqual(argv[:10], ["-p", "--mode", "json", "-nc", "-ne", "-ns", "-np",
                                     "--no-mcp", "--no-approve", "--no-themes"])
        self.assertEqual(argv[10:], ["--thinking", "off", "--model", "local/local-model", "--session-dir",
                                     str(pi.sessions_dir(self.cfg, "c1")), "PROMPT"])
        self.assertIn("PI_CODING_AGENT_DIR", env)
        allowed = {"PATH", "HOME", "LANG", "TMPDIR", "__CF_USER_TEXT_ENCODING", "LC_CTYPE"}
        self.assertFalse([k for k in env if not k.startswith("PI_") and k not in allowed], env)

    def test_thinking_level_is_passed_and_marks_a_reasoning_model(self):
        import dataclasses, json
        spy = self.tmp / "argv.py"
        spy.write_text("import sys, json\nopen('argv.json','w').write(json.dumps(sys.argv[1:]))\n")
        cfg = dataclasses.replace(self.cfg, model=dataclasses.replace(self.cfg.model, thinking="high"))
        pi.run_pi("c1", "PROMPT", self.work, cfg, self.profile, limit_s=20, pi_cmd=[FAKE_PI[0], str(spy)])
        argv = json.loads((self.work / "argv.json").read_text())
        self.assertEqual(argv[argv.index("--thinking") + 1], "high")
        self.assertTrue(pi.models_json(cfg)["providers"]["local"]["models"][0]["reasoning"])
        self.assertEqual(pi.settings_json(cfg)["defaultThinkingLevel"], "high")
        self.assertFalse(pi.models_json(self.cfg)["providers"]["local"]["models"][0]["reasoning"])

    def test_environment_without_secrets(self):
        from unittest import mock
        from idle_agent.execution.processes import clean_env
        with mock.patch.dict(os.environ, {"NOTION_TOKEN": "x", "ANTHROPIC_API_KEY": "y", "PI_FOO": "z"}):
            env = clean_env()
        self.assertNotIn("NOTION_TOKEN", env)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertEqual(env["PI_FOO"], "z")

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
        self.fake("slow", PI_FAKE_PID=str(pidfile))
        es = self.launch(limit_s=1.5)
        self.assertEqual(es.end_reason, "time")
        self.assertLess(es.seconds, 8)
        time.sleep(0.2)
        self.assertFalse(alive(int(pidfile.read_text())), "pi's child survived")

    def test_external_stop(self):
        pidfile = self.work / "pid"
        self.fake("slow", PI_FAKE_PID=str(pidfile))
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

    def test_a_tool_call_over_its_limit_is_killed_and_pi_goes_on(self):
        pidfile = self.work / "pid"
        self.fake("hang", {"a.txt": "written after the failed command"}, PI_FAKE_PID=str(pidfile))
        self.cfg.tool_call_max_min = 0.5 / 60
        events = []
        es = self.launch(on_event=lambda name, **f: events.append((name, f)))
        self.assertEqual((es.end_reason, es.rc), ("finished", 0), es.detail)        # pi itself was not touched
        self.assertLess(es.seconds, 10)
        self.assertFalse(alive(int(pidfile.read_text())), "the command survived")
        self.assertFalse((self.work / "after-the-kill").exists(), "the shell went on to the next command")
        self.assertEqual((self.work / "a.txt").read_text(), "written after the failed command")
        names = [n for n, _ in events]
        self.assertEqual(names, ["tool_call", "tool_call_timeout", "tool_call"])
        self.assertEqual(events[0][1], {"tool": "bash", "command": "sleep 300; touch after-the-kill"})
        timeout = events[1][1]
        self.assertEqual((timeout["tool"], timeout["command"]), ("bash", "sleep 300; touch after-the-kill"))
        self.assertGreaterEqual(timeout["killed"], 2)                              # the shell and its sleep

    def test_no_limit_leaves_a_long_tool_call_alone(self):
        pidfile = self.work / "pid"
        self.fake("hang", PI_FAKE_PID=str(pidfile))
        self.cfg.tool_call_max_min = 0
        es = self.launch(limit_s=1.5)
        self.assertEqual(es.end_reason, "time")

    def test_a_tool_call_with_nothing_to_kill_ends_the_run(self):
        self.fake("hang_inside")
        self.cfg.tool_call_max_min = 0.3 / 60
        events = []
        es = self.launch(on_event=lambda name, **f: events.append((name, f)), tool_give_up_s=0.5)
        self.assertEqual(es.end_reason, "tool")
        self.assertIn("the read call", es.detail)
        self.assertIn("did not end", es.detail)
        self.assertLess(es.seconds, 10)
        self.assertEqual([(n, f.get("killed")) for n, f in events], [("tool_call", None), ("tool_call_timeout", 0)])

    def crawl(self, **how):
        self.fake("crawl", PI_FAKE_CRAWL=json.dumps(how))
        self.cfg.min_generation_tps, self.cfg.slow_window_s = 5.0, 1.0

    def test_slow_generation_stops_pi(self):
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

    def test_pi_dying_without_finishing(self):
        self.fake("silent")
        es = self.launch()
        self.assertEqual((es.end_reason, es.rc), ("error", 3))

    def test_private_agent_dir_without_auth(self):
        dest = pi.prepare_agent_dir(self.cfg)
        self.assertEqual(sorted(p.name for p in dest.iterdir()), ["models.json", "settings.json"])
        # written from the config alone: a stale or hand-edited file is replaced at the next run
        (dest / "models.json").write_text("{}")
        (dest / "auth.json").write_text("{}")
        pi.prepare_agent_dir(self.cfg)
        self.assertEqual(json.loads((dest / "models.json").read_text()), pi.models_json(self.cfg))


if __name__ == "__main__":
    unittest.main()
