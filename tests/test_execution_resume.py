import dataclasses
import math
"""An interrupted task resumes on the same copy and the same pi session (docs/design.md §5-bis)."""
import json
import time
import shutil
import unittest
from pathlib import Path
from unittest import mock

from idle_agent.tasks.base import handler_for
from idle_agent.execution import pi, resume
from idle_agent.execution.run_task import RESUME_PROMPT, run_task
from idle_agent.execution.stream import PiStream
from idle_agent.model import State
from tests.execution_helpers import FAKE_PI, HAS_SANDBOX, GOOD_CLEANUP, Base


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestResume(Base):
    def setUp(self):
        super().setUp()
        self.argv = self.tmp / "argv.jsonl"

    def execute(self, c, **kw):
        return run_task(c, self.cfg, pi_cmd=FAKE_PI, **kw)

    def calls(self):
        return [json.loads(l) for l in self.argv.read_text().splitlines()] if self.argv.exists() else []

    def interrupt(self, c):
        self.fake("slow", PI_FAKE_PID=str(self.tmp / "pid"), PI_FAKE_ARGV=str(self.argv))
        t0 = time.monotonic()        # stop after pi has really started (argv written, session created)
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
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, PI_FAKE_ARGV=str(self.argv))
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertFalse((self.cfg.work_dir / c.id / "work-2").exists())       # same copy
        self.assertTrue((self.cfg.work_dir / c.id / "work" / "notes.txt").exists())
        before, after = self.calls()
        id_prima = before[before.index("--session-id") + 1]
        self.assertEqual(id_prima, after[after.index("--session-id") + 1])     # same pi session
        self.assertNotEqual(before[-1], RESUME_PROMPT)
        self.assertEqual(after[-1], RESUME_PROMPT)
        self.assertIsNone(resume.read(self.cfg.data_dir, c.id))
        folder = self.cfg.data_dir / "journal" / "tasks" / c.id
        self.assertTrue((folder / "prompt-1-resume-1.txt").exists())
        journal = "".join(p.read_text() for p in (self.cfg.data_dir / "journal").glob("*.jsonl"))
        self.assertIn('"resume"', journal)

    def test_slow_generation_requeues_without_counting_and_resumes(self):
        """A thrashing model is stopped like an interruption: no attempt counted, same copy and session."""
        c = self.make_cleanup_task()
        self.cfg.min_generation_tps, self.cfg.slow_window_s = 5.0, 1.0
        self.fake("crawl", PI_FAKE_CRAWL=json.dumps({"every_s": 0.5}), PI_FAKE_ARGV=str(self.argv))
        seen = []
        c = self.execute(c, on_slow=seen.append)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 0), c.outcome)
        self.assertIn("Model too slow (likely memory pressure): requeued", c.outcome)
        self.assertEqual(len(seen), 1)
        self.assertLess(seen[0], 5.0)
        rec = resume.read(self.cfg.data_dir, c.id)
        self.assertEqual((rec.phase, rec.interruptions), ("pi", 0))
        events = {r["event"]: r for r in self.events()}
        self.assertEqual(events["slow_generation"]["task"], c.id)
        self.assertNotIn("check", events)                          # no check after a slow stop
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, PI_FAKE_ARGV=str(self.argv))
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        before, after = self.calls()
        self.assertEqual(before[before.index("--session-id") + 1], after[after.index("--session-id") + 1])
        self.assertEqual(after[-1], RESUME_PROMPT)

    def test_time_limit_reduced_by_time_already_spent(self):
        c = self.interrupt(self.make_cleanup_task())
        rec = resume.read(self.cfg.data_dir, c.id)
        rec.seconds = 600
        resume.save(self.cfg.data_dir, rec)
        visto = {}
        real = pi.run_pi

        def spy(*a, **kw):
            visto["limit"] = kw["limit_s"]
            return real(*a, **kw)
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        with mock.patch.object(pi, "run_pi", spy):
            self.execute(c)
        self.assertEqual(visto["limit"], math.inf)                 # no time limit by default
        c = self.interrupt(self.make_cleanup_task())
        rec = resume.read(self.cfg.data_dir, c.id)
        rec.seconds = 600
        resume.save(self.cfg.data_dir, rec)
        self.cfg = dataclasses.replace(self.cfg, task_limit_min=20)   # a cap, when set, still counts the time spent
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        with mock.patch.object(pi, "run_pi", spy):
            self.execute(c)
        self.assertEqual(visto["limit"], 20 * 60 - 600)

    def test_lost_session_sends_the_original_prompt_again(self):
        c = self.interrupt(self.make_cleanup_task())
        shutil.rmtree(pi.sessions_dir(self.cfg, c.id))
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, PI_FAKE_ARGV=str(self.argv))
        c = self.execute(c)
        self.assertEqual(c.state, State.DONE, c.outcome)
        self.assertNotEqual(self.calls()[-1][-1], RESUME_PROMPT)

    def test_workcopy_deleted_by_hand_starts_over(self):
        c = self.interrupt(self.make_cleanup_task())
        shutil.rmtree(self.cfg.work_dir / c.id / "work")
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, PI_FAKE_ARGV=str(self.argv))
        c = self.execute(c)
        self.assertEqual(c.state, State.DONE, c.outcome)
        self.assertTrue((self.cfg.work_dir / c.id / "work").is_dir())
        before, after = self.calls()
        self.assertNotEqual(before[before.index("--session-id") + 1], after[after.index("--session-id") + 1])

    def test_back_before_the_check_then_only_the_check(self):
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, PI_FAKE_ARGV=str(self.argv))
        responses = iter([False, True])
        c = self.execute(self.make_cleanup_task(), should_stop=lambda: next(responses, True), stop_interval=60)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 0))
        self.assertIn("only the check will run", c.outcome)
        self.fake("error", PI_FAKE_ARGV=str(self.argv))      # pi must not run again
        c = self.execute(c)
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertEqual(len(self.calls()), 1)

    def test_counted_attempt_restarts_on_a_new_workcopy(self):
        self.fake("ok", {"CLEANUP.md": "too little"}, PI_FAKE_ARGV=str(self.argv))
        c = self.execute(self.make_cleanup_task())
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1))
        self.assertIsNone(resume.read(self.cfg.data_dir, c.id))
        self.execute(c)
        before, after = self.calls()
        self.assertNotEqual(before[before.index("--session-id") + 1], after[after.index("--session-id") + 1])
        self.assertTrue((self.cfg.work_dir / c.id / "work-2").is_dir())

    def test_compaction_in_the_journal(self):
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, PI_FAKE_COMPACT="1")
        c = self.execute(self.make_cleanup_task())
        self.assertEqual(c.state, State.DONE, c.outcome)
        journal = "".join(p.read_text() for p in (self.cfg.data_dir / "journal").glob("*.jsonl"))
        self.assertIn('"compaction"', journal)


class TestCompaction(Base):
    def test_forced_settings(self):
        dest = pi.agent_dir(self.cfg)
        dest.mkdir(parents=True)
        (dest / "settings.json").write_text(json.dumps(          # whatever was there before is overwritten
            {"defaultModel": "other", "compaction": {"enabled": False, "reserveTokens": 100}}))
        self.cfg.compaction_reserve, self.cfg.compaction_keep_recent = 20000, 10000
        pi.prepare_agent_dir(self.cfg)
        s = json.loads((dest / "settings.json").read_text())
        self.assertEqual((s["defaultProvider"], s["defaultModel"], s["defaultThinkingLevel"]),
                         ("local", "local-model", "off"))
        self.assertEqual(s["compaction"], {"enabled": True, "reserveTokens": 20000, "keepRecentTokens": 10000})

    def test_threshold_leaves_room_for_an_answer_and_a_result(self):
        # threshold + maxTokens (4096) + largest tool result (50 KB ≈ 13K tokens) must fit in 64K
        reserve, keep_recent = self.cfg.compaction()             # derived from the 64K default window
        self.assertEqual((reserve, keep_recent), (19661, 9830))
        self.assertLessEqual(65536 - reserve + 4096 + 13000, 65536)
        self.assertEqual(self.cfg.compaction_warning(), "")

    def test_stream_counts_compactions(self):
        f = PiStream()
        f.line(json.dumps({"type": "compaction_end", "result": {"summary": "x"}, "aborted": False}))
        f.line(json.dumps({"type": "compaction_end", "aborted": False, "errorMessage": "no"}))
        f.line(json.dumps({"type": "compaction_end", "aborted": True}))
        self.assertEqual((f.compactions, f.compactions_failed), (1, 1))


if __name__ == "__main__":
    unittest.main()
