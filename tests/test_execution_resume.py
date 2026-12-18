import dataclasses
import math
"""An interrupted task resumes on the same copy and the same session of the harness (docs/design.md §5-bis)."""
import json
import time
import shutil
import unittest
from pathlib import Path
from unittest import mock

from idle_agent.tasks.base import handler_for
from idle_agent.execution import harness, resume
from idle_agent.execution.run_task import RESUME_PROMPT, run_task
from idle_agent.execution.stream import HarnessStream
from idle_agent.model import State
from tests.execution_helpers import FAKE_HARNESS, HAS_SANDBOX, GOOD_CLEANUP, Base


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestResume(Base):
    def setUp(self):
        super().setUp()
        self.requests = self.tmp / "requests.jsonl"

    def execute(self, c, **kw):
        return run_task(c, self.cfg, harness_cmd=FAKE_HARNESS, **kw)

    def calls(self):
        return [json.loads(l) for l in self.requests.read_text().splitlines()] if self.requests.exists() else []

    def interrupt(self, c):
        self.fake("slow", HARNESS_FAKE_PID=str(self.tmp / "pid"), HARNESS_FAKE_REQUESTS=str(self.requests))
        t0 = time.monotonic()        # stop after the harness has really started (request written, session created)
        c = self.execute(c, should_stop=lambda: time.monotonic() - t0 > 1.5, stop_interval=0.2)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 0), c.outcome)
        self.assertIn("it will resume from where it stopped", c.outcome)
        return c

    def test_resumes_same_workcopy_and_same_session(self):
        c = self.interrupt(self.make_cleanup_task())
        rec = resume.read(self.cfg.data_dir, c.id)
        self.assertIsNotNone(rec)
        self.assertGreater(rec.seconds, 0)
        (self.cfg.work_dir / c.id / "work" / "notes.txt").write_text("work already done")
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, HARNESS_FAKE_REQUESTS=str(self.requests))
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertFalse((self.cfg.work_dir / c.id / "work-2").exists())       # same copy
        self.assertTrue((self.cfg.work_dir / c.id / "work" / "notes.txt").exists())
        before, after = self.calls()
        id_prima = before["session"]
        self.assertEqual(id_prima, after["session"])     # same session of the harness
        self.assertNotEqual(before["prompt"], RESUME_PROMPT)
        self.assertEqual(after["prompt"], RESUME_PROMPT)
        self.assertIsNone(resume.read(self.cfg.data_dir, c.id))
        folder = self.cfg.data_dir / "journal" / "tasks" / c.id
        self.assertTrue((folder / "prompt-1-resume-1.txt").exists())
        journal = "".join(p.read_text() for p in (self.cfg.data_dir / "journal").glob("*.jsonl"))
        self.assertIn('"resume"', journal)

    def test_slow_generation_requeues_without_counting_and_resumes(self):
        """A thrashing model is stopped like an interruption: no attempt counted, same copy and session."""
        c = self.make_cleanup_task()
        self.cfg.min_generation_tps, self.cfg.slow_window_s = 5.0, 1.0
        self.fake("crawl", HARNESS_FAKE_CRAWL=json.dumps({"every_s": 0.5}), HARNESS_FAKE_REQUESTS=str(self.requests))
        seen = []
        c = self.execute(c, on_slow=seen.append)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 0), c.outcome)
        self.assertIn("Model too slow (likely memory pressure): requeued", c.outcome)
        self.assertEqual(len(seen), 1)
        self.assertLess(seen[0], 5.0)
        rec = resume.read(self.cfg.data_dir, c.id)
        self.assertEqual((rec.phase, rec.interruptions), ("work", 0))
        events = {r["event"]: r for r in self.events()}
        self.assertEqual(events["slow_generation"]["task"], c.id)
        self.assertNotIn("check", events)                          # no check after a slow stop
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, HARNESS_FAKE_REQUESTS=str(self.requests))
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        before, after = self.calls()
        self.assertEqual(before["session"], after["session"])
        self.assertEqual(after["prompt"], RESUME_PROMPT)

    def test_time_limit_reduced_by_time_already_spent(self):
        c = self.interrupt(self.make_cleanup_task())
        rec = resume.read(self.cfg.data_dir, c.id)
        rec.seconds = 600
        resume.save(self.cfg.data_dir, rec)
        visto = {}
        real = harness.run_harness

        def spy(*a, **kw):
            visto["limit"] = kw["limit_s"]
            return real(*a, **kw)
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        with mock.patch.object(harness, "run_harness", spy):
            self.execute(c)
        self.assertEqual(visto["limit"], math.inf)                 # no time limit by default
        c = self.interrupt(self.make_cleanup_task())
        rec = resume.read(self.cfg.data_dir, c.id)
        rec.seconds = 600
        resume.save(self.cfg.data_dir, rec)
        self.cfg = dataclasses.replace(self.cfg, task_limit_min=20)   # a cap, when set, still counts the time spent
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        with mock.patch.object(harness, "run_harness", spy):
            self.execute(c)
        self.assertEqual(visto["limit"], 20 * 60 - 600)

    def test_lost_session_sends_the_original_prompt_again(self):
        c = self.interrupt(self.make_cleanup_task())
        shutil.rmtree(harness.sessions_dir(self.cfg, c.id))
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, HARNESS_FAKE_REQUESTS=str(self.requests))
        c = self.execute(c)
        self.assertEqual(c.state, State.DONE, c.outcome)
        self.assertNotEqual(self.calls()[-1]["prompt"], RESUME_PROMPT)

    def test_workcopy_deleted_by_hand_starts_over(self):
        c = self.interrupt(self.make_cleanup_task())
        shutil.rmtree(self.cfg.work_dir / c.id / "work")
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, HARNESS_FAKE_REQUESTS=str(self.requests))
        c = self.execute(c)
        self.assertEqual(c.state, State.DONE, c.outcome)
        self.assertTrue((self.cfg.work_dir / c.id / "work").is_dir())
        before, after = self.calls()
        self.assertNotEqual(before["session"], after["session"])

    def test_back_before_the_check_then_only_the_check(self):
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, HARNESS_FAKE_REQUESTS=str(self.requests))
        responses = iter([False, True])
        c = self.execute(self.make_cleanup_task(), should_stop=lambda: next(responses, True), stop_interval=60)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 0))
        self.assertIn("only the check will run", c.outcome)
        self.fake("error", HARNESS_FAKE_REQUESTS=str(self.requests))      # the harness must not run again
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertEqual(len(self.calls()), 1)

    def test_counted_attempt_restarts_on_a_new_workcopy(self):
        self.fake("ok", {"CLEANUP.md": "too little"}, HARNESS_FAKE_REQUESTS=str(self.requests))
        c = self.execute(self.make_cleanup_task())
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1))
        self.assertIsNone(resume.read(self.cfg.data_dir, c.id))
        self.execute(c)
        before, after = self.calls()
        self.assertNotEqual(before["session"], after["session"])
        self.assertTrue((self.cfg.work_dir / c.id / "work-2").is_dir())

    def test_compaction_in_the_journal(self):
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, HARNESS_FAKE_COMPACT="1")
        c = self.execute(self.make_cleanup_task())
        self.assertEqual(c.state, State.DONE, c.outcome)
        journal = "".join(p.read_text() for p in (self.cfg.data_dir / "journal").glob("*.jsonl"))
        self.assertIn('"compaction"', journal)


class TestCompaction(Base):
    def test_threshold_leaves_room_for_an_answer_and_a_result(self):
        # threshold + maxTokens (4096) + largest tool result (30,000 characters, 10K tokens at worst) must fit in 64K
        self.assertEqual(self.cfg.compact_at(), 65536 - 19661)   # derived from the 64K default window
        self.assertLessEqual(self.cfg.compact_at() + 4096 + 10000, 65536)
        self.assertEqual(self.cfg.compaction_warning(), "")

    def test_stream_counts_compactions(self):
        f = HarnessStream()
        f.line(json.dumps({"type": "compaction", "ok": True, "usage": {"input": 900, "output": 80}}))
        f.line(json.dumps({"type": "compaction", "ok": False, "error": "no"}))
        self.assertEqual((f.tok_in, f.tok_out, f.context), (900, 80, 0))        # counted, but not the conversation's size
        self.assertEqual((f.compactions, f.compactions_failed), (1, 1))


if __name__ == "__main__":
    unittest.main()
