"""KV checkpoints (execution/kv.py) against a fake llama-server: the server command, the periodic save
with its atomic rename, the restore on resume, the clean-up, the disk limit."""
import json
import shutil
import threading
import time
import unittest
import unittest.mock

from idle_agent.config import Config, ModelConfig
from idle_agent.execution import harness, kv, resume, sandbox
from idle_agent.execution.run_task import RESUME_PROMPT, run_task
from idle_agent.journal import Journal
from idle_agent.model import State
from tests.execution_helpers import FAKE_HARNESS, HAS_SANDBOX, GOOD_CLEANUP, Base


def wait_for(condition, seconds=5.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


class TestServerCommand(unittest.TestCase):
    def cfg(self, *cmd, **model):
        return Config(data_dir="/data/agent", model=ModelConfig(server_cmd=list(cmd), **model))

    def test_the_agent_adds_the_slot_save_path(self):
        c = self.cfg("llama-server", "-m", "m.gguf", "-np", "1")
        self.assertEqual(kv.server_cmd(c), ["llama-server", "-m", "m.gguf", "-np", "1",
                                            "--slot-save-path", "/data/agent/kv"])
        self.assertEqual(c.model.server_cmd, ["llama-server", "-m", "m.gguf", "-np", "1"])   # config untouched
        self.assertTrue(kv.enabled(c) and kv.own_directory(c))

    def test_a_slot_save_path_of_the_user_is_kept_and_used(self):
        for given in (["--slot-save-path", "/data/slots"], ["--slot-save-path=/data/slots"]):
            c = self.cfg("llama-server", *given)
            self.assertEqual(kv.server_cmd(c), ["llama-server", *given])
            self.assertEqual(str(kv.directory(c)), "/data/slots")
            self.assertFalse(kv.own_directory(c))

    def test_auto_is_on_only_for_an_executable_called_llama_server(self):
        """Another OpenAI-compatible server must start untouched: it would not know --slot-save-path."""
        for cmd in (["lamq", "serve"], ["/opt/bin/mlx_lm.server", "--port", "8099"], ["python3", "llama-server.py"],
                    ["/opt/llama-server/bin/serve"]):
            c = self.cfg(*cmd)
            self.assertFalse(kv.enabled(c), cmd)
            self.assertEqual(kv.server_cmd(c), cmd)
            self.assertIn("not llama-server", kv.disabled_reason(c))
            forced = self.cfg(*cmd, kv_resume=True)                           # e.g. a wrapper script around it
            self.assertEqual(kv.server_cmd(forced), [*cmd, "--slot-save-path", "/data/agent/kv"])
        self.assertFalse(kv.enabled(self.cfg()))
        self.assertTrue(kv.enabled(self.cfg(kv_resume=True)))

    def test_off_by_configuration_or_with_more_than_one_slot(self):
        c = self.cfg("llama-server", kv_resume=False)
        self.assertEqual((kv.enabled(c), kv.server_cmd(c)), (False, ["llama-server"]))
        self.assertTrue(kv.enabled(self.cfg("/opt/homebrew/bin/llama-server")))  # "auto" is the default
        for flag in (["-np", "2"], ["--parallel", "4"], ["--parallel=3"]):
            c = self.cfg("llama-server", *flag)
            self.assertFalse(kv.enabled(c), flag)
            self.assertIn("-np", kv.disabled_reason(c))
            self.assertEqual(kv.server_cmd(c), ["llama-server", *flag])       # no flag added either
        for flag in ([], ["-np", "1"], ["--parallel", "1"], ["-np", "auto"]):
            self.assertTrue(kv.enabled(self.cfg("llama-server", *flag)), flag)
        self.assertEqual(kv.server_cmd(self.cfg()), [])                       # no server configured


class KvBase(Base):
    def setUp(self):
        super().setUp()
        self.use_kv()
        self.journal = Journal(self.cfg.data_dir / "journal")
        self.clock = [0.0]
        kv._measured["bytes_per_token"] = None
        self.addCleanup(kv._measured.update, bytes_per_token=None)

    def saver(self, task="t1", **kw):
        return kv.Checkpointer(self.cfg, task, self.journal, clock=lambda: self.clock[0], **kw)

    def files(self):
        return sorted(f.name for f in kv.directory(self.cfg).glob("*")) if kv.directory(self.cfg).exists() else []


class TestCheckpointer(KvBase):
    def test_first_save_after_one_interval_then_every_interval(self):
        s = self.saver()
        self.assertFalse(s.tick())                              # not at the start
        self.clock[0] = 0.29
        self.assertFalse(s.tick())
        self.clock[0] = 0.3
        self.assertTrue(s.tick(1000))
        self.assertTrue(wait_for(lambda: not s.saving))
        self.assertEqual(self.files(), ["t1.bin"])              # renamed: no .tmp left
        self.assertEqual(self.llama.requests, [("save", "t1.tmp.bin")])
        self.assertFalse(s.tick())                              # the next one is an interval away
        self.clock[0] = 0.61
        self.assertTrue(s.tick(1000))
        self.assertTrue(wait_for(lambda: not s.saving))
        saved = self.events("kv_saved")
        self.assertEqual(len(saved), 2)
        self.assertEqual((saved[0]["task"], saved[0]["tokens"], saved[0]["mb"], saved[0]["write_ms"]),
                         ("t1", 1000, 0.0, 1))
        self.assertIn("seconds", saved[0])
        self.assertEqual(kv._measured["bytes_per_token"], 10)

    def test_saves_only_when_the_conversation_has_grown_enough(self):
        """A checkpoint is gigabytes and a minute of writing: not for tokens re-read in less time."""
        self.cfg.model.kv_min_new_tokens = 8000
        s = self.saver()

        def due(at, tokens):
            self.clock[0] = at
            started = s.tick(tokens)
            self.assertTrue(wait_for(lambda: not s.saving))
            return started
        self.assertFalse(due(1, 0))                             # nothing known yet about the conversation
        self.assertFalse(due(2, 7999))                          # small: re-read in about a minute anyway
        self.llama.tokens = 8000
        self.assertTrue(due(2.1, 8000))                         # saved as soon as it is big enough…
        self.assertFalse(due(2.2, 30000))                       # …but never closer than the interval
        self.assertFalse(due(3, 15999))                         # grown by 7999 since the save: not yet
        self.llama.tokens = 16500
        self.assertTrue(due(3.1, 16000))
        self.assertFalse(due(4, 24000))                         # the server said 16500 were saved: 7500 new
        self.assertTrue(due(4.1, 24500))
        self.llama.tokens = 9000
        self.assertFalse(due(5, 5000))                          # compacted: starts counting again from nothing
        self.assertTrue(due(6, 9000))
        self.assertEqual(len(self.llama.requests), 4)
        # a resumed task starts from the size of the checkpoint it just restored
        s = self.saver("t2", saved_tokens=20000)
        self.assertFalse(due(100, 27000))
        self.assertTrue(due(101, 28000))

    def test_one_save_at_a_time_and_the_real_file_is_never_half_written(self):
        """A busy slot makes the server hold the request: meanwhile the old checkpoint stays as it is."""
        kv.directory(self.cfg).mkdir(parents=True)
        kv.checkpoint_file(self.cfg, "t1").write_bytes(b"previous checkpoint")
        self.llama.hold.clear()
        s = self.saver()
        self.clock[0] = 1
        self.assertTrue(s.tick())
        self.assertTrue(wait_for(lambda: self.llama.requests))
        for self.clock[0] in (2, 3, 4):
            self.assertFalse(s.tick())                          # still in flight: no second request
        self.assertEqual(len(self.llama.requests), 1)
        self.assertEqual(kv.checkpoint_file(self.cfg, "t1").read_bytes(), b"previous checkpoint")
        self.llama.hold.set()
        self.assertTrue(wait_for(lambda: not s.saving))
        self.assertEqual(kv.checkpoint_file(self.cfg, "t1").stat().st_size, 10000)
        self.assertEqual(self.files(), ["t1.bin"])

    def test_a_failing_save_is_journalled_and_ignored(self):
        kv.directory(self.cfg).mkdir(parents=True)
        kv.checkpoint_file(self.cfg, "t1").write_bytes(b"previous checkpoint")
        s = self.saver()
        self.llama.status, self.llama.half_file = 500, True     # the server fails, leaving a partial file
        self.clock[0] = 1
        self.assertTrue(s.tick())
        self.assertTrue(wait_for(lambda: self.events("kv_save_failed")))
        self.assertTrue(wait_for(lambda: not s.saving))
        self.assertEqual(self.files(), ["t1.bin"])              # the partial .tmp is gone
        self.assertEqual(kv.checkpoint_file(self.cfg, "t1").read_bytes(), b"previous checkpoint")
        self.assertIn("500", self.events("kv_save_failed")[0]["error"])
        self.llama.status, self.llama.tokens = 200, 0           # an empty slot is not a checkpoint
        self.clock[0] = 2
        self.assertTrue(s.tick())
        self.assertTrue(wait_for(lambda: len(self.events("kv_save_failed")) == 2))
        self.assertIn("0 tokens", self.events("kv_save_failed")[1]["error"])
        self.llama.close()                                      # the server is gone (killed)
        self.clock[0] = 3
        self.assertTrue(s.tick())
        self.assertTrue(wait_for(lambda: len(self.events("kv_save_failed")) == 3))
        self.assertEqual(self.events("kv_saved"), [])
        self.assertEqual(kv.checkpoint_file(self.cfg, "t1").read_bytes(), b"previous checkpoint")

    def test_timeout_of_the_request_is_a_failure(self):
        def slow_post(url, action, filename, timeout):
            raise TimeoutError("timed out")
        s = self.saver(post=slow_post)
        self.clock[0] = 1
        s.tick()
        self.assertTrue(wait_for(lambda: self.events("kv_save_failed")))
        self.assertEqual(self.files(), [])

    def test_closed_saver_starts_nothing_and_drops_a_save_still_in_flight(self):
        self.llama.hold.clear()
        s = self.saver()
        self.clock[0] = 1
        self.assertTrue(s.tick())
        self.assertTrue(wait_for(lambda: self.llama.requests))
        s.close()                                               # the harness ended; returns at once
        self.clock[0] = 10
        self.assertFalse(s.tick())
        self.llama.hold.set()
        self.assertTrue(wait_for(lambda: not s.saving))
        self.assertEqual(self.files(), [])                      # the late file did not become the checkpoint
        self.assertEqual(self.events("kv_saved") + self.events("kv_save_failed"), [])

    def test_disk_limit_skips_the_save(self):
        kv.directory(self.cfg).mkdir(parents=True)
        (kv.directory(self.cfg) / "other.bin").write_bytes(b"x" * 600_000)
        kv.checkpoint_file(self.cfg, "t1").write_bytes(b"x" * 300_000)      # replaced by the save: not counted
        self.cfg.model.kv_max_disk_mb = 1
        s = self.saver()
        self.clock[0] = 1
        self.assertTrue(s.tick(4))                              # 0.6 MB + 4 tokens x 80 KB = 0.92 MB: fits
        self.assertTrue(wait_for(lambda: not s.saving))
        self.assertEqual(kv._measured["bytes_per_token"], 10)   # measured now: 10 bytes per token
        self.clock[0] = 2
        self.assertFalse(s.tick(40_001))                        # 0.6 MB + 0.40001 MB: over
        self.clock[0] = 3
        self.assertFalse(s.tick(40_001))
        skipped = self.events("kv_save_skipped")
        self.assertEqual(len(skipped), 1)                       # journalled once, not at every interval
        self.assertEqual((skipped[0]["limit_mb"], skipped[0]["used_mb"]), (1, 1))
        self.clock[0] = 4
        self.assertTrue(s.tick(40_000))                         # exactly at the limit: fine
        self.assertTrue(wait_for(lambda: len(self.llama.requests) == 2))

    def test_off_means_no_request_at_all(self):
        self.cfg.model.kv_resume = False
        s = self.saver()
        self.clock[0] = 100
        self.assertFalse(s.tick())
        self.cfg.model.kv_resume = True
        s = self.saver("../outside")                            # an id that is not a file name: no checkpoint
        self.clock[0] = 200
        self.assertFalse(s.tick())
        self.assertEqual(self.llama.requests, [])


class TestRestoreAndCleanUp(KvBase):
    def checkpoint(self, task="t1", size=5000):
        kv.directory(self.cfg).mkdir(parents=True, exist_ok=True)
        kv.checkpoint_file(self.cfg, task).write_bytes(b"k" * size)

    def test_restore_journals_tokens_and_seconds(self):
        self.assertFalse(kv.restore(self.cfg, "t1", self.journal))          # no file: no request
        self.assertEqual(self.llama.requests, [])
        self.checkpoint()
        self.assertEqual(kv.restore(self.cfg, "t1", self.journal), 500)     # the tokens restored
        self.assertEqual(self.llama.requests, [("restore", "t1.bin")])
        e = self.events("kv_restored")[0]
        self.assertEqual((e["task"], e["tokens"]), ("t1", 500))
        self.assertIn("seconds", e)
        self.assertEqual(self.files(), ["t1.bin"])              # kept: the next interruption may need it

    def test_failed_restore_is_journalled_and_ignored(self):
        self.checkpoint()
        self.llama.status = 400                                 # the server refuses the file
        self.assertFalse(kv.restore(self.cfg, "t1", self.journal))
        self.assertIn("400", self.events("kv_restore_failed")[0]["error"])
        self.assertEqual(self.files(), [])                      # it would be refused again: dropped
        self.checkpoint()
        self.llama.close()                                      # server not answering: the file may be fine
        self.assertFalse(kv.restore(self.cfg, "t1", self.journal))
        self.assertEqual(len(self.events("kv_restore_failed")), 2)
        self.assertEqual(self.files(), ["t1.bin"])

    def test_restore_does_not_keep_a_stop_waiting(self):
        self.checkpoint()
        release = threading.Event()
        self.addCleanup(release.set)

        def hanging_post(*a):
            release.wait(30)
            return {"n_restored": 1}
        t0 = time.monotonic()
        self.assertFalse(kv.restore(self.cfg, "t1", self.journal, lambda: True, stop_interval=0.1, post=hanging_post))
        self.assertLess(time.monotonic() - t0, 2)

    def test_remove_and_sweep(self):
        for task in ("queued1", "done1", "gone1"):
            self.checkpoint(task)
        (kv.directory(self.cfg) / "gone1.tmp.bin").write_bytes(b"half")
        (kv.directory(self.cfg) / "notes.txt").write_text("not a checkpoint")
        kv.remove(self.cfg, "done1")
        kv.remove(self.cfg, "never-existed")
        self.assertEqual(self.files(), ["gone1.bin", "gone1.tmp.bin", "notes.txt", "queued1.bin"])
        self.assertEqual(kv.sweep(self.cfg, live=["queued1"]), ["gone1.bin", "gone1.tmp.bin"])
        self.assertEqual(self.files(), ["notes.txt", "queued1.bin"])

    def test_sweep_in_a_folder_of_the_user_only_removes_known_tasks(self):
        mine = self.tmp / "slots"
        mine.mkdir()
        self.cfg.model.server_cmd = ["llama-server", "--slot-save-path", str(mine)]
        for name in ("queued1.bin", "done1.bin", "my-own-experiment.bin"):
            (mine / name).write_bytes(b"k")
        self.assertEqual(kv.sweep(self.cfg, live=["queued1"], finished=["done1"]), ["done1.bin"])
        self.assertEqual(sorted(f.name for f in mine.iterdir()), ["my-own-experiment.bin", "queued1.bin"])


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestWithTheHarness(KvBase):
    """The whole path with the fake harness: saved while the harness works, restored before the harness resumes, deleted at the end."""

    def test_saved_while_pi_works_and_never_after_a_stop(self):
        work = self.tmp / "work"
        work.mkdir()
        profile = sandbox.write_profile(self.tmp / "p.sb", [work, harness.home_dir(self.cfg), harness.sessions_dir(self.cfg, "c1")])
        self.fake("crawl", HARNESS_FAKE_CRAWL=json.dumps({"deltas": 30, "every_s": 0.05}))
        polls = []
        es = harness.run_harness("c1", "prompt", work, self.cfg, profile, limit_s=30, harness_cmd=FAKE_HARNESS, kill_grace=1,
                       should_stop=lambda: polls.append(1) and False, stop_interval=0.1,
                       checkpoint=kv.Checkpointer(self.cfg, "c1", self.journal))
        self.assertEqual(es.end_reason, "finished")
        self.assertGreaterEqual(len(self.events("kv_saved")), 2)            # ~1.5 s of work, one every 0.3 s
        self.assertGreater(len(polls), len(self.llama.requests))            # the poll never waited for a save
        self.assertTrue(kv.checkpoint_file(self.cfg, "c1").exists())
        # a stop seen at the first poll: the harness is stopped and no save is ever asked for
        before = len(self.llama.requests)
        self.fake("crawl", HARNESS_FAKE_CRAWL=json.dumps({"every_s": 0.05}))
        self.cfg.model.kv_save_interval_s = 0.001
        es = harness.run_harness("c1", "prompt", work, self.cfg, profile, limit_s=30, harness_cmd=FAKE_HARNESS, kill_grace=1,
                       should_stop=lambda: True, stop_interval=0.1,
                       checkpoint=kv.Checkpointer(self.cfg, "c1", self.journal))
        self.assertEqual(es.end_reason, "stopped")
        self.assertEqual(len(self.llama.requests), before)

    def interrupted(self, c):
        argv = self.tmp / "argv.jsonl"
        self.fake("slow", HARNESS_FAKE_PID=str(self.tmp / "pid"), HARNESS_FAKE_REQUESTS=str(argv))
        t0 = time.monotonic()
        c = run_task(c, self.cfg, harness_cmd=FAKE_HARNESS, stop_interval=0.1,
                     should_stop=lambda: time.monotonic() - t0 > 1.5)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 0), c.outcome)
        return c

    def test_interrupted_task_keeps_its_checkpoint_and_resume_restores_it_before_the_harness(self):
        c = self.interrupted(self.make_cleanup_task())
        self.assertEqual(self.files(), [f"{c.id}.bin"])
        self.assertTrue(self.events("kv_saved"))
        self.assertNotIn("restore", self.llama.actions())                   # first run: nothing to restore
        argv = self.tmp / "argv.jsonl"
        seen = {}

        def post(url, action, filename, timeout):                           # was the harness already running?
            seen[action] = len(argv.read_text().splitlines())
            return kv.post(url, action, filename, timeout)
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP}, HARNESS_FAKE_REQUESTS=str(argv))
        with unittest.mock.patch.object(kv.restore, "__kwdefaults__", {**kv.restore.__kwdefaults__, "post": post}):
            c = run_task(c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertEqual(seen, {"restore": 1})                              # one run of the harness so far: the first
        self.assertEqual(json.loads(argv.read_text().splitlines()[1])["prompt"], RESUME_PROMPT)
        restored = self.events("kv_restored")
        self.assertEqual([(r["task"], r["tokens"]) for r in restored], [(c.id, 1000)])
        self.assertEqual(self.files(), [])                                  # attempt counted: checkpoint deleted
        self.assertIsNone(resume.read(self.cfg.data_dir, c.id))

    def test_failed_restore_does_not_stop_the_resume(self):
        c = self.interrupted(self.make_cleanup_task())
        self.llama.status = 500
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        c = run_task(c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual(c.state, State.DONE, c.outcome)
        self.assertEqual(len(self.events("kv_restore_failed")), 1)

    def test_slow_stop_keeps_the_checkpoint_and_a_failed_attempt_deletes_it(self):
        c = self.make_cleanup_task()
        self.cfg.min_generation_tps, self.cfg.slow_window_s = 5.0, 1.0
        self.fake("crawl", HARNESS_FAKE_CRAWL=json.dumps({"every_s": 0.5}))
        c = run_task(c, self.cfg, harness_cmd=FAKE_HARNESS, stop_interval=0.1)
        self.assertIn("Model too slow", c.outcome)
        self.assertEqual(self.files(), [f"{c.id}.bin"])
        self.fake("ok")                                                     # resumes, writes nothing: check fails
        c = run_task(c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual((c.state, c.attempts), (State.QUEUED, 1), c.outcome)
        self.assertIn("restore", self.llama.actions())
        self.assertEqual(self.files(), [])                                  # the retry is a new conversation

    def test_no_restore_without_the_session_or_when_only_the_check_is_left(self):
        c = self.interrupted(self.make_cleanup_task())
        shutil.rmtree(harness.sessions_dir(self.cfg, c.id))                 # session lost: original prompt again
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        c = run_task(c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual(c.state, State.DONE, c.outcome)
        self.assertNotIn("restore", self.llama.actions())
        self.assertEqual(self.files(), [])
        # the harness finished, the user came back before the check: the checkpoint is of no use any more
        c = self.make_cleanup_task()
        self.fake("crawl", HARNESS_FAKE_CRAWL=json.dumps({"deltas": 20, "every_s": 0.05}))
        existed, back = [], {"now": False}

        def remove(cfg, task):               # 1st call: new attempt. 2nd: the harness has ended, and the user is "back"
            existed.append(self.files())
            back["now"] = len(existed) >= 2
            original_remove(cfg, task)
        with unittest.mock.patch.object(kv, "remove", side_effect=remove):
            c = run_task(c, self.cfg, harness_cmd=FAKE_HARNESS, stop_interval=0.1, should_stop=lambda: back["now"])
        self.assertIn("only the check will run", c.outcome)
        self.assertEqual(resume.read(self.cfg.data_dir, c.id).phase, "check")
        self.assertIn([f"{c.id}.bin"], existed)                             # there was one, saved while the harness worked
        self.assertEqual(self.files(), [])                                  # gone, though the record is kept
        before = len(self.llama.requests)
        self.fake("error")                                                  # the harness must not run again
        c = run_task(c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual(c.attempts, 1)                                     # only the check ran (and failed:
        self.assertIn("CLEANUP.md was not created", c.outcome)              # this fake harness wrote no result)
        self.assertEqual(len(self.llama.requests), before)                  # and nothing is restored


original_remove = kv.remove


if __name__ == "__main__":
    unittest.main()
