"""The real runner with the real OpenHands SDK, under the real sandbox, against a fake model server
(tests/fake_openai.py). Skipped when there is no environment with the SDK: install.sh creates one, or
IDLE_AGENT_OPENHANDS_PYTHON names the Python of another."""
import json
import os
import shutil
import tempfile
import time
import unittest
import uuid
from pathlib import Path

from idle_agent.config import Config, ModelConfig
from idle_agent.execution import harness, sandbox
from tests.execution_helpers import HAS_SANDBOX
from tests.fake_openai import FakeOpenAI

PYTHON = os.environ.get("IDLE_AGENT_OPENHANDS_PYTHON") or str(harness.venv_python(Config()))


def run(command, **kw):
    return {"tool": ("terminal", {"command": command}), **kw}


DONE = {"tool": ("finish", {"message": "All done."})}


@unittest.skipUnless(HAS_SANDBOX and os.access(PYTHON, os.X_OK), "no environment with the OpenHands SDK")
class TestOpenHandsRunner(unittest.TestCase):
    def setUp(self):
        # in the home folder, as in production: temp folders are writable in the sandbox anyway
        self.base = Path(tempfile.mkdtemp(prefix=".idle-agent-test-", dir=Path.home())).resolve()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.work = self.base / "work"
        self.work.mkdir()
        self.cfg = Config(data_dir=self.base / "data", model=ModelConfig(
            model_id="m1", thinking="high", sampling={"temperature": 0.5, "top_k": 20, "min_p": 0.0}))
        self.session = str(uuid.uuid4())
        self.events = []

    def serve(self, *answers):
        self.model = FakeOpenAI(answers)
        self.addCleanup(self.model.close)
        self.cfg.model.server_url = self.model.url

    def launch(self, prompt="do it", **kw):
        profile = sandbox.write_profile(self.base / "p.sb", [self.work, harness.home_dir(self.cfg),
                                                              harness.sessions_dir(self.cfg, "c1")],
                                        model_port=self.cfg.model.port)
        return harness.run_harness("c1", prompt, self.work, self.cfg, profile, limit_s=90, session=self.session,
                                   harness_cmd=[PYTHON, "-I", str(harness.RUNNER)],
                                   on_event=lambda name, **f: self.events.append((name, f)), **kw)

    def results(self, es):
        lines = [json.loads(l) for l in es.log.read_text().splitlines()]
        return [l["result"] for l in lines if l["type"] == "tool_end"]

    def test_tools_request_and_accounting(self):
        existed = (Path.home() / ".openhands").exists()
        self.serve({"thinking": "let me look", **run("echo $((40 + 2)); head -1 ~/.zshrc")},
                   {"tool": ("file_editor", {"command": "create", "path": str(self.work / "a.txt"), "file_text": "hello"})},
                   DONE)
        es = self.launch()
        self.assertEqual((es.end_reason, es.steps, es.last_text), ("finished", 2, "All done."), es.detail)
        self.assertEqual((es.tok_in, es.tok_out, es.context), (300, 60, 120))
        self.assertEqual((self.work / "a.txt").read_text().strip(), "hello")
        first = self.results(es)[0]
        self.assertIn("42", first)
        self.assertIn("Operation not permitted", first)                      # the sandbox holds for the model's shell
        self.assertEqual([f["tool"] for _, f in self.events], ["terminal", "file_editor"])
        self.assertEqual(self.events[0][1]["command"], "echo $((40 + 2)); head -1 ~/.zshrc")
        sent = self.model.requests[0]
        self.assertEqual((sent["model"], sent["temperature"], sent["top_k"], sent["min_p"], sent["reasoning_effort"]),
                         ("m1", 0.5, 20, 0.0, "high"))
        self.assertEqual(sorted(t["function"]["name"] for t in sent["tools"]), ["file_editor", "finish", "terminal"])
        self.assertEqual(self.model.requests[1]["messages"][:2], sent["messages"])   # the prefix the server has cached
        self.assertEqual(self.model.requests[1]["messages"][2]["reasoning_content"].strip(), "let me look")
        self.assertEqual(set(self.model.paths), {"/v1/chat/completions"})
        self.assertEqual((Path.home() / ".openhands").exists(), existed)      # the user's home is left alone

    def test_thinking_off_is_not_sent(self):
        self.cfg.model.thinking = "off"
        self.serve({"text": "Nothing to do."})
        es = self.launch()
        self.assertEqual((es.end_reason, es.steps, es.last_text.strip()), ("finished", 0, "Nothing to do."), es.detail)
        self.assertNotIn("reasoning_effort", self.model.requests[0])

    def test_interrupted_then_resumed(self):
        self.serve({"thinking": "first", **run("echo one")}, run("echo once >> runs.txt; sleep 60"), {"text": "resumed"})

        def started():
            return (self.work / "runs.txt").exists()
        es = self.launch(should_stop=started, stop_interval=0.2)
        self.assertEqual(es.end_reason, "stopped", es.detail)
        self.assertTrue(harness.session_exists(self.cfg, "c1", self.session))
        self.assertFalse(harness.session_exists(self.cfg, "c1", str(uuid.uuid4())))
        before = self.model.requests[-1]["messages"]
        es = self.launch("go on")
        self.assertEqual((es.end_reason, es.steps), ("finished", 0), es.detail)
        after = self.model.requests[-1]["messages"]
        self.assertEqual(after[:len(before)], before)                        # what the KV checkpoint holds is reused
        self.assertIn("go on", json.dumps(after[-1]))
        self.assertEqual((self.work / "runs.txt").read_text(), "once\n")     # the interrupted command did not run again

    def test_a_silent_command_is_waited_for(self):
        self.serve(run("sleep 33; echo woke"), DONE)                         # the SDK's own limit would be 30 s
        es = self.launch()
        self.assertEqual((es.end_reason, es.steps), ("finished", 1), es.detail)
        self.assertIn("woke", self.results(es)[0])

    def test_a_command_over_the_limit_is_killed_and_the_next_one_works(self):
        self.cfg.tool_call_max_min = 1.5 / 60
        self.serve(run("sleep 60; touch after"), run("echo $((40 + 2))"), DONE)
        t0 = time.monotonic()
        es = self.launch()
        self.assertEqual((es.end_reason, es.steps), ("finished", 2), es.detail)
        self.assertLess(time.monotonic() - t0, 40)
        self.assertEqual([n for n, _ in self.events], ["tool_call", "tool_call_timeout", "tool_call"])
        self.assertFalse((self.work / "after").exists())
        self.assertIn("42", self.results(es)[1])

    def test_compaction_by_tokens(self):
        self.cfg.model.context_window, self.cfg.compaction_reserve = 30000, 15000
        long = [run(f"echo {i}; head -c 20000 /usr/share/dict/words") for i in range(2)]
        self.serve(*long, {"text": "SUMMARY of the work"}, DONE)
        es = self.launch()
        self.assertEqual((es.end_reason, es.compactions, es.compactions_failed), ("finished", 1, 0), es.detail)
        last = json.dumps(self.model.requests[-1]["messages"])
        self.assertIn("SUMMARY of the work", last)
        self.assertLess(len(last), len(json.dumps(self.model.requests[1]["messages"])))

    def test_model_error(self):
        self.serve({"status": 500})
        es = self.launch()
        self.assertEqual((es.end_reason, es.rc), ("error", 1))
        self.assertIn("InternalServerError", es.detail)


if __name__ == "__main__":
    unittest.main()
