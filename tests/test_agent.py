"""Main loop tests with fake sensors, fake server and fake executor (no model, no Notion)."""
import dataclasses
import datetime as dt
import tempfile
import unittest
from pathlib import Path

from idle_agent import status as st
from idle_agent.agent import Agent, Dependencies
from idle_agent.queue.local import LocalQueue
from idle_agent.config import Config
from idle_agent.model import Task, State, TaskType
from idle_agent.presence import Sensors


def sensors(**kw):
    base = dict(idle_s=4000, on_ac_power=True, low_power_mode=False, lid_closed=False,
                thermal_alarm=False, free_pct=60, swap_mb=2000, llama_running=False)
    base.update(kw)
    return Sensors(**base)


class FakeServer:
    def __init__(self, starts_ok=True):
        self.running, self.starts_ok, self.starts, self.stops = False, starts_ok, 0, 0

    def start(self, should_stop):
        self.starts += 1
        self.running = self.starts_ok
        return self.starts_ok

    def stop(self):
        self.stops += 1
        self.running = False

    def begin_stop(self):
        self.early_stops = getattr(self, "early_stops", 0) + 1


class TestAgent(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.cfg = Config(data_dir=d, status_file=d / "status.json")
        self.queue = LocalQueue(d / "queue.sqlite")
        self.s = sensors()
        self.server = FakeServer()
        self.ran = []

        def run(c, cfg, should_stop):
            self.ran.append(c.id)
            c.state = State.DONE
            return c
        self.deps = Dependencies(sensors=lambda: self.s, run=run, server=self.server,
                              now=lambda: dt.datetime(2026, 12, 10, 3, 0), sleep=lambda s: None)
        self.agent = Agent(self.cfg, self.queue, self.deps)

    def put(self, title="t", **kw):
        return self.queue.add(Task(title, TaskType.CLEANUP, "x", **kw))

    def test_user_present_does_not_start(self):
        self.put()
        self.s = sensors(idle_s=1)
        self.assertEqual(self.agent.step(), "waiting")
        self.assertEqual(self.server.starts, 0)
        self.assertEqual(st.read(self.cfg.status_file)["phase"], "idle")

    def test_runs_and_counts(self):
        c = self.put()
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertEqual(self.ran, [c.id])
        self.assertEqual(self.queue.read(c.id).state, State.DONE)
        status = st.read(self.cfg.status_file)
        self.assertEqual(status["session"]["done"], 1)
        self.assertEqual(status["queue_url"], "")               # no Notion database configured

    def test_empty_queue_stops_the_model(self):
        c = self.put()
        self.agent.step()
        self.assertTrue(self.server.running)
        self.assertEqual(self.agent.step(), "queue empty")
        self.assertFalse(self.server.running)

    def test_user_back_stops_everything(self):
        self.put()

        def run(c, cfg, should_stop):
            self.s = sensors(idle_s=0.5)          # the user touches the mouse mid-task
            self.assertTrue(should_stop())
            c.state = State.QUEUED                # executor puts it back, no attempt counted
            return c
        self.deps.run = run
        self.assertEqual(self.agent.step(), "interrupted")
        self.assertFalse(self.server.running)
        self.assertEqual(st.read(self.cfg.status_file)["phase"], "idle")

    def test_model_signalled_as_soon_as_the_stop_is_seen(self):
        """Memory first: SIGTERM to the server at the first positive check, once, before the harness is cleaned up."""
        self.put()
        seen = {}

        def run(c, cfg, should_stop):
            st.stop_now_file(self.cfg.data_dir).touch()
            self.assertTrue(should_stop())
            self.assertTrue(should_stop())
            seen["early"] = getattr(self.server, "early_stops", 0)
            seen["stops_meanwhile"] = self.server.stops
            c.state = State.QUEUED
            return c
        self.deps.run = run
        self.assertEqual(self.agent.step(), "interrupted")
        self.assertEqual(seen, {"early": 1, "stops_meanwhile": 0})
        self.assertEqual(self.server.stops, 1)
        journal = "".join(p.read_text() for p in (self.cfg.data_dir / "journal").glob("*.jsonl"))
        self.assertIn('"stop_detected"', journal)

    def test_stop_now_and_dont_start(self):
        self.put()
        st.dont_start_file(self.cfg.data_dir).touch()
        self.assertEqual(self.agent.step(), "waiting")
        st.dont_start_file(self.cfg.data_dir).unlink()
        st.stop_now_file(self.cfg.data_dir).touch()
        self.assertEqual(self.agent.step(), "waiting")            # still away: stays stopped
        self.assertTrue(st.stop_now_file(self.cfg.data_dir).exists())
        self.s = sensors(idle_s=10)                                 # the user back at the keyboard
        self.agent.step()
        self.assertFalse(st.stop_now_file(self.cfg.data_dir).exists())   # consumed
        self.s = sensors()                                          # away again later
        self.assertEqual(self.agent.step(), "ran:Done")

    def test_high_swap_stops_during_work(self):
        """Memory protection: above cfg.swap_max_mb the work stops, not only refuses to start."""
        limit = self.cfg.swap_max_mb
        for swap, expected in ((limit + 1, True), (limit, False), (2000, False), (None, False)):
            with self.subTest(swap=swap):
                self.s = sensors(swap_mb=swap)
                self.assertIs(self.agent.should_stop(), expected)
        self.s = sensors(swap_mb=limit + 1)
        self.assertTrue(self.agent.should_stop())
        self.assertEqual(self.agent._stop_detected_reason, f"swap too high ({limit + 1} MB)")

    def test_the_stop_reason_is_the_reading_that_stopped_not_a_second_one(self):
        """Seen on a real night (22:12, 02:33, 04:50): swap crossed the limit for one reading, the
        reason was worked out from a second reading that was back under it, and the journal said
        "stop requested": no memory pause, and the model was loaded again two minutes later."""
        self.put()
        self.put("second")
        limit = self.cfg.swap_max_mb
        readings = []

        def flickering():
            readings.append(1)
            return self.s

        def run(task, cfg, should_stop):
            self.deps.sensors = flickering
            self.s = sensors(swap_mb=limit + 50)
            self.agent._last_full_check = 0
            before = len(readings)
            self.s_after = sensors(swap_mb=limit - 50)
            original = self.agent._should_stop

            def one_reading_over_the_limit():
                answer = original()
                self.s = self.s_after                              # whoever reads again sees it lower
                return answer
            self.agent._should_stop = one_reading_over_the_limit
            self.assertTrue(should_stop())
            self.assertEqual(len(readings) - before, 1)            # the sensors were read once
            return task
        self.deps.run = run
        self.assertEqual(self.agent.step(), "interrupted")
        events = self.agent.journal.read()
        detected = [r["reason"] for r in events if r["event"] == "stop_detected"]
        self.assertEqual(detected, [f"swap too high ({limit + 50} MB)"])
        self.assertEqual([r["reason"] for r in events if r["event"] == "interruption"], detected)
        self.assertIn("memory_pause", [r["event"] for r in events])
        starts = self.server.starts
        self.assertEqual(self.agent.step(), "waiting")             # paused: no reload
        self.assertEqual(self.server.starts, starts)

    def test_swap_growth_reason_says_how_much_it_grew(self):
        self.put()
        self.s = sensors(swap_mb=5000)

        def run(task, cfg, should_stop):
            self.s = sensors(swap_mb=5000 + self.cfg.swap_growth_max_mb + 10)
            self.agent._last_full_check = 0
            self.assertTrue(should_stop())
            return task
        self.deps.run = run
        self.agent.step()
        reason = [r["reason"] for r in self.agent.journal.read() if r["event"] == "stop_detected"][0]
        self.assertTrue(reason.startswith("swap too high ("), reason)
        self.assertIn(f"{self.cfg.swap_growth_max_mb + 10} MB more", reason)

    def test_high_swap_interrupts_the_running_task(self):
        c = self.put()

        def run(task, cfg, should_stop):
            self.s = sensors(swap_mb=self.cfg.swap_max_mb + 500)    # memory fills up mid-task
            self.assertTrue(should_stop())
            return task
        self.deps.run = run
        self.assertEqual(self.agent.step(), "interrupted")
        self.assertFalse(self.server.running)
        events = [r for r in self.agent.journal.read() if r.get("event") == "interruption"]
        self.assertIn("swap too high", events[-1]["reason"])
        self.assertIn("swap too high", st.read(self.cfg.status_file)["message"])
        self.assertEqual(self.agent.step(), "waiting")             # and the guard keeps it stopped

    def test_swap_growth_since_model_start_stops_and_pauses(self):
        """A Mac already swapping before the start thrashes long before the absolute ceiling."""
        self.put()
        self.put("second")
        self.s = sensors(swap_mb=5400)                             # swapping already, below the ceiling

        def run(task, cfg, should_stop):
            self.s = sensors(swap_mb=5400 + self.cfg.swap_growth_max_mb)
            self.agent._last_full_check = 0
            self.assertFalse(should_stop())                        # growth exactly at the limit: fine
            self.s = sensors(swap_mb=5400 + self.cfg.swap_growth_max_mb + 1)
            self.agent._last_full_check = 0
            self.assertTrue(should_stop())
            return task
        self.deps.run = run
        self.assertEqual(self.agent.step(), "interrupted")
        events = [r.get("event") for r in self.agent.journal.read()]
        self.assertIn("memory_pause", events)
        self.s = sensors(swap_mb=5000)                             # swap back down: still paused
        self.assertEqual(self.agent.step(), "waiting")
        self.agent._memory_pause_until = 0                         # pause over: starts again
        self.deps.run = lambda task, cfg, should_stop: task
        self.assertTrue(self.agent.step().startswith("ran:"))

    def test_swap_stop_pauses_even_when_swap_falls_back_before_the_task_ends(self):
        """Seen on a real night: stopping the model frees memory, so by the time the task returned the
        swap was low again; the agent found no reason, skipped the pause and reloaded the model."""
        self.put()
        self.put("second")
        self.s = sensors(swap_mb=5400)

        def run(task, cfg, should_stop):
            self.s = sensors(swap_mb=5400 + self.cfg.swap_growth_max_mb + 1)
            self.agent._last_full_check = 0
            self.assertTrue(should_stop())
            self.s = sensors(swap_mb=5000)                         # the model is exiting: swap drops
            self.agent._last_full_check = 0
            return task
        self.deps.run = run
        self.assertEqual(self.agent.step(), "interrupted")
        self.assertIn("memory_pause", [r.get("event") for r in self.agent.journal.read()])
        starts = self.server.starts
        self.assertEqual(self.agent.step(), "waiting")             # no immediate reload
        self.assertEqual(self.server.starts, starts)

    def test_swap_growth_is_measured_from_the_loaded_model_not_from_before_loading(self):
        """Loading the weights alone pushes gigabytes of other programs to swap: that must not stop
        the run, while the same growth after the load must."""
        self.put()
        self.put("second")
        self.s = sensors(swap_mb=1000)
        loaded = 1000 + self.cfg.swap_growth_max_mb + 900          # what macOS evicted to fit the model
        start = self.server.start

        def start_and_swap(should_stop):
            self.s = sensors(swap_mb=loaded)
            return start(should_stop)
        self.server.start = start_and_swap
        seen = []

        def run(task, cfg, should_stop):
            self.agent._last_full_check = 0
            seen.append(should_stop())                             # growth happened while loading: fine
            if len(seen) == 2:                                     # second task, same model load
                self.s = sensors(swap_mb=loaded + self.cfg.swap_growth_max_mb + 1)
                self.agent._last_full_check = 0
                seen.append(should_stop())
            return task
        self.deps.run = run
        self.assertTrue(self.agent.step().startswith("ran:"))
        self.assertEqual(self.agent._swap_baseline, loaded)
        self.s = sensors(swap_mb=loaded + 2000)                    # creeping up during the first task…
        self.assertEqual(self.agent.step(), "interrupted")         # …still counts for the second one
        self.assertEqual(seen, [False, False, True])
        loads = [r for r in self.agent.journal.read() if r["event"] == "model_loaded"]
        self.assertEqual([r["swap_mb"] for r in loads], [loaded])  # one baseline per model load
        self.assertIsNone(self.agent._swap_baseline)               # model stopped: next load, new baseline

    def test_slow_generation_stops_the_model_and_pauses(self):
        """The executor reports a crawling model: same treatment as a swap stop."""
        task = self.put()
        self.put("second")

        def run(c, cfg, should_stop, on_slow=None):
            on_slow(0.66)
            c.state = State.QUEUED
            return c
        self.deps.run = run
        self.assertEqual(self.agent.step(), "interrupted")
        self.assertEqual(self.server.early_stops, 1)               # SIGTERM as soon as it is known
        self.assertEqual((self.server.running, self.server.stops), (False, 1))
        events = self.agent.journal.read()
        reasons = [r["reason"] for r in events if r["event"] == "interruption"]
        self.assertEqual(reasons, ["slow generation (0.7 tok/s)"])
        self.assertIn("memory_pause", [r["event"] for r in events])
        self.assertIn("slow generation", st.read(self.cfg.status_file)["message"])
        self.assertEqual(self.queue.read(task.id).state, State.QUEUED)
        self.assertEqual(self.agent.step(), "waiting")             # paused: the task is not retaken at once
        self.agent._memory_pause_until = 0
        self.deps.run = lambda c, cfg, should_stop: c              # an executor without on_slow still works
        self.assertTrue(self.agent.step().startswith("ran:"))
        self.assertEqual(len([r for r in self.agent.journal.read() if r["event"] == "interruption"]), 1)

    def _swap_stop_every_time(self):
        """A task that is stopped for swap whenever it runs, and stays queued (as when it resumes)."""
        def run(task, cfg, should_stop):
            self.s = sensors(swap_mb=self.cfg.swap_max_mb + 100)
            self.agent._last_full_check = 0
            self.assertTrue(should_stop())
            task.state = State.QUEUED
            return task
        self.deps.run = run

    def _stop_and_wait_out_the_pause(self):
        self.s = sensors(idle_s=10 ** 6)                           # nobody has touched the Mac for days
        self.assertEqual(self.agent.step(), "interrupted")
        self.s = sensors(idle_s=10 ** 6)
        self.agent._memory_pause_until = 0                         # half an hour later

    def test_after_three_memory_stops_in_a_row_it_gives_up_for_the_night(self):
        """A real night: the model loaded 36 times for the same task, every half hour, and each time
        swap passed the limit within minutes. Nothing was ever going to finish."""
        import time
        self.put()
        self._swap_stop_every_time()
        for _ in range(self.cfg.memory_stops_max):
            self.assertIsNone(self.agent._memory_backoff_at)
            self._stop_and_wait_out_the_pause()
        events = self.agent.journal.read()
        self.assertEqual([r["stops"] for r in events if r["event"] == "memory_backoff"], [3])
        starts = self.server.starts
        for _ in range(5):                                         # pause long over, swap low, user away
            self.s = sensors()
            self.assertEqual(self.agent.step(), "waiting")
        self.assertEqual(self.server.starts, starts)
        message = st.read(self.cfg.status_file)["message"]
        self.assertEqual(message, "stopped for tonight: memory ran short 3 times in a row")
        self.assertNotIn(";", message)                             # the menu splits reasons at "; "
        # the user comes back and uses the Mac, then leaves again: one more try
        self.agent._memory_backoff_at = time.monotonic() - 3600
        self.s = sensors(idle_s=4000)                              # no input since it gave up
        self.assertEqual(self.agent.step(), "waiting")
        self.s = sensors(idle_s=1900)                              # input half an hour after it gave up
        self.assertEqual(self.agent.step(), "interrupted")
        self.assertEqual(self.server.starts, starts + 1)
        self.assertEqual((self.agent._memory_stops, self.agent._memory_backoff_at), (1, None))
        lifted = [r for r in self.agent.journal.read() if r["event"] == "memory_backoff_lifted"]
        self.assertEqual(len(lifted), 1)

    def test_memory_backoff_ends_by_itself_the_next_day_and_with_start_now(self):
        import time
        from idle_agent.agent import MEMORY_BACKOFF_MAX_S
        self.put()
        self._swap_stop_every_time()
        for _ in range(3):
            self._stop_and_wait_out_the_pause()
        self.assertEqual(self.agent.step(), "waiting")
        self.agent._memory_backoff_at = time.monotonic() - MEMORY_BACKOFF_MAX_S - 1
        self._stop_and_wait_out_the_pause()                        # it tries again…
        for _ in range(2):
            self._stop_and_wait_out_the_pause()
        self.assertEqual(self.agent.step(), "waiting")             # three in a row again
        st.start_now_file(self.cfg.data_dir).write_text("")        # an explicit request wins
        self.assertEqual(self.agent.step(), "interrupted")

    def test_a_finished_task_or_another_kind_of_stop_does_not_count(self):
        first = self.put()
        self.put("second")
        self.put("third")
        self._swap_stop_every_time()
        self._stop_and_wait_out_the_pause()
        self._stop_and_wait_out_the_pause()
        self.assertEqual(self.agent._memory_stops, 2)

        def finishes(task, cfg, should_stop):
            task.state = State.DONE
            return task
        self.deps.run = finishes
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertEqual(self.queue.read(first.id).state, State.DONE)
        self.assertEqual(self.agent._memory_stops, 0)
        self._swap_stop_every_time()
        self._stop_and_wait_out_the_pause()
        self._stop_and_wait_out_the_pause()
        self.assertIsNone(self.agent._memory_backoff_at)           # 2 + 2 with a task done in between
        self.assertTrue(self.agent.step() in ("interrupted",))     # the third in a row
        self.assertIsNotNone(self.agent._memory_backoff_at)

    def test_memory_stops_max_zero_keeps_trying(self):
        self.cfg.memory_stops_max = 0
        self.put()
        self._swap_stop_every_time()
        for _ in range(6):
            self._stop_and_wait_out_the_pause()
        self.assertIsNone(self.agent._memory_backoff_at)

    def test_startup_deletes_kv_checkpoints_of_tasks_that_will_not_resume(self):
        queued, running, done = self.put("q"), self.put("r"), self.put("d")
        running.state, done.state = State.RUNNING, State.DONE
        self.queue.update(running)
        self.queue.update(done)
        folder = Path(self.cfg.data_dir) / "kv"
        folder.mkdir()
        for name in (queued.id, running.id, done.id, "deleted-task"):
            (folder / f"{name}.bin").write_bytes(b"k")
        (folder / f"{done.id}.tmp.bin").write_bytes(b"half")
        self.agent.recover()
        self.assertEqual(sorted(f.name for f in folder.iterdir()), sorted([f"{queued.id}.bin", f"{running.id}.bin"]))
        removed = [r["files"] for r in self.agent.journal.read() if r["event"] == "kv_removed"]
        self.assertEqual(removed, [sorted([f"{done.id}.bin", f"{done.id}.tmp.bin", "deleted-task.bin"])])
        self.agent.recover()                                       # nothing left to remove: no event
        self.assertEqual(len([r for r in self.agent.journal.read() if r["event"] == "kv_removed"]), 1)
        # also before every model load: a task cancelled meanwhile must not keep gigabytes on disk
        queued.state = State.CANCELLED
        self.queue.update(queued)
        self.agent.step()
        self.assertEqual(self.server.starts, 1)
        self.assertEqual([f.name for f in folder.iterdir()], [f"{running.id}.bin"])

    def test_high_swap_does_not_start(self):
        self.put()
        self.s = sensors(swap_mb=self.cfg.swap_max_mb + 1)
        self.assertEqual(self.agent.step(), "waiting")

    def test_server_does_not_start(self):
        self.put()
        self.server.starts_ok = False
        self.assertEqual(self.agent.step(), "start failed")
        self.assertEqual(self.ran, [])

    def test_a_load_stopped_for_swap_says_so_and_pauses(self):
        """Seen on a real night: four `model_start_failed` after 63-68 s, far from the 900 s timeout.
        The once-a-minute sweep found swap above the limit while the weights were loading and the
        start was abandoned, but the flag of the previous interruption hid the reason, there was no
        memory pause, and the model was started again two minutes later (three times in a row)."""
        self.put()
        self.agent._stop_signalled = True                          # left by an earlier interruption
        limit = self.cfg.swap_max_mb

        def start(should_stop):
            self.server.starts += 1
            self.server.running = True
            self.s = sensors(swap_mb=limit + 300)                  # the load pushes swap over the limit
            self.agent._last_full_check = 0
            if should_stop():
                self.server.stop()
                return False
            return True
        self.server.start = start
        self.assertEqual(self.agent.step(), "start failed")
        events = self.agent.journal.read()
        self.assertEqual([r["reason"] for r in events if r["event"] == "stop_detected"],
                         [f"swap too high ({limit + 300} MB)"])
        failed = [r for r in events if r["event"] == "model_start_failed"]
        self.assertEqual(failed[0]["reason"], f"swap too high ({limit + 300} MB)")
        self.assertIn("memory_pause", [r["event"] for r in events])
        self.assertIn("swap too high while the model was loading", st.read(self.cfg.status_file)["message"])
        self.s = sensors()                                         # swap back down a minute later
        self.assertEqual(self.agent.step(), "waiting")             # paused: not started again at once
        self.assertEqual(self.server.starts, 1)

    def test_a_server_that_does_not_come_up_is_not_a_memory_stop(self):
        self.put()
        self.server.starts_ok = False
        self.assertEqual(self.agent.step(), "start failed")
        events = self.agent.journal.read()
        self.assertIn("server log", [r for r in events if r["event"] == "model_start_failed"][0]["reason"])
        self.assertNotIn("memory_pause", [r["event"] for r in events])
        self.assertEqual(self.agent.step(), "start failed")        # tried again, as before

    def test_error_does_not_kill_the_loop(self):
        self.put()

        def explodes(c, cfg, f):
            raise RuntimeError("boom")
        self.deps.run = explodes
        self.agent.run(max_steps=2)
        self.assertFalse(self.server.running)


    def test_dont_start_lapses_at_the_end_of_the_next_night_window(self):
        import os
        self.put()
        f = st.dont_start_file(self.cfg.data_dir)
        f.touch()
        asked = dt.datetime(2026, 12, 9, 21, 0).timestamp()              # the evening before the fake "now" (03:00)
        os.utime(f, (asked, asked))
        self.assertEqual(self.agent.step(), "waiting")                   # that night: respected
        self.assertTrue(f.exists())
        self.deps.now = lambda: dt.datetime(2026, 12, 10, 6, 59)
        self.assertEqual(self.agent.step(), "waiting")
        self.deps.now = lambda: dt.datetime(2026, 12, 10, 7, 0)          # the night window is over: it lapses
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertFalse(f.exists())
        events = [r for r in self.agent.journal.read() if r["event"] == "dont_start_expired"]
        self.assertEqual([e["asked"] for e in events], ["2026-12-09T21:00:00"])

    def test_dont_start_expiry_times(self):
        at = lambda d, h, m=0: dt.datetime(2026, 12, d, h, m)
        self.assertEqual(st.dont_start_expiry(at(9, 21), 7), at(10, 7))      # asked in the evening: until morning
        self.assertEqual(st.dont_start_expiry(at(10, 3), 7), at(10, 7))      # asked during the night: the rest of it
        self.assertEqual(st.dont_start_expiry(at(10, 7), 7), at(11, 7))      # asked at the end: the next night
        self.assertEqual(st.dont_start_expiry(at(10, 9, 30), 7), at(11, 7))


class TestProactive(TestAgent):
    def test_creates_in_a_night_window_across_midnight(self):
        from unittest import mock
        from idle_agent import proactive
        self.cfg.night_start, self.cfg.night_end = 22, 7
        with mock.patch.object(proactive, "generate", return_value=[]) as g:
            for hour, expected in ((21, 0), (22, 1), (23, 2), (2, 3), (7, 3)):
                self.deps.now = lambda h=hour: dt.datetime(2026, 12, 10, h, 30)
                self.assertEqual(self.agent.step(), "queue empty")
                self.assertEqual(g.call_count, expected, hour)

    def test_creates_at_night_and_not_by_day(self):
        from unittest import mock
        from idle_agent import proactive
        new_task = Task("Memory of the week", TaskType.CLEANUP, "x", proactive=True, priority=3)
        with mock.patch.object(proactive, "generate", return_value=[new_task]) as g:
            self.deps.now = lambda: dt.datetime(2026, 12, 10, 14, 0)     # afternoon absence
            self.assertEqual(self.agent.step(), "queue empty")
            g.assert_not_called()
            self.deps.now = lambda: dt.datetime(2026, 12, 10, 3, 0)      # night
            self.assertEqual(self.agent.step(), "ran:Done")
            self.assertEqual(self.ran, [new_task.id])
        events = [r["event"] for r in self.agent.journal.read()]
        self.assertIn("proactive_created", events)


if __name__ == "__main__":
    unittest.main()
