"""Freeze and thaw with a fake process table and a fake kill: no real process is ever signalled."""
import dataclasses
import json
import os
import signal
import tempfile
import time
import unittest
from pathlib import Path

from idle_agent.config import Config
from idle_agent.freeze import never, state, watchdog
from idle_agent.freeze.freezer import Freezer, thaw
from idle_agent.journal import Journal
from tests.freeze_helpers import FakeKill, app, proc, snap


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.cfg = Config(data_dir=self.dir, freeze_apps=True)
        self.journal = Journal(self.dir / "journal")
        self.procs = app("Browser9", 100, helpers=2, rss_kb=512_000) + app("Chat", 200, rss_kb=102_400) + app("Docker", 300)
        self.kill = FakeKill(self.procs)
        self.watchdogs = []
        self.watchdog_ok = True

    def freezer(self, **kw):
        def start_watchdog(cfg, freeze_id, owner_pid):
            # the record is on disk before the watchdog starts, and nothing is stopped yet
            self.watchdogs.append((freeze_id, owner_pid, state.read(self.dir), self.kill.stopped()))
            return self.watchdog_ok
        args = dict(kill=self.kill, procs=self.kill.procs, start_watchdog=start_watchdog, sleep=lambda s: None,
                    read_snapshot=lambda: snap(self.kill.procs(), foreground=[100, 200, 300]))
        args.update(kw)
        return Freezer(self.cfg, self.journal, **args)

    def events(self, name):
        return [r for r in self.journal.read() if r["event"] == name]


class TestFreeze(Base):
    def test_freezes_the_plan_and_records_it_first(self):
        record = self.freezer().freeze(idle_s=600)
        self.assertEqual(record, {"count": 4, "apps": ["Browser9", "Chat"], "rss_mb": 1600, "excluded": 1})
        self.assertEqual(self.kill.stopped(), [100, 101, 102, 200])
        self.assertEqual({sig for _, sig in self.kill.sent}, {signal.SIGSTOP})
        freeze_id, owner, recorded_before, stopped_before = self.watchdogs[0]
        self.assertEqual(stopped_before, [])                                   # state file and watchdog come first
        self.assertEqual([p["pid"] for p in recorded_before["processes"]], [100, 101, 102, 200])
        data = state.read(self.dir)
        self.assertEqual(data["id"], freeze_id)
        self.assertEqual(data["processes"][0], {"pid": 100, "start": self.procs[0].start, "app": "Browser9", "name": "Browser9"})
        self.assertEqual(self.events("freeze")[0]["apps"], ["Browser9", "Chat"])
        self.assertEqual(self.freezer().frozen(), ["Browser9", "Chat"])

    def test_off_by_default_and_skipped_while_the_user_is_there(self):
        self.assertIsNone(Freezer(Config(data_dir=self.dir), self.journal, kill=self.kill, start_watchdog=lambda *a: True).freeze(600))
        for idle in (None, 0.5, 14):
            self.assertIsNone(self.freezer().freeze(idle))
        self.assertEqual(self.kill.sent, [])
        self.assertIsNone(state.read(self.dir))
        self.assertEqual(len(self.events("freeze_skipped")), 3)

    def test_no_watchdog_no_freeze(self):
        self.watchdog_ok = False
        self.assertIsNone(self.freezer().freeze(600))
        self.assertEqual(self.kill.stopped(), [])
        self.assertIsNone(state.read(self.dir))
        self.assertIn("watchdog", self.events("freeze_failed")[0]["error"])

    def test_an_error_half_way_thaws_what_was_stopped(self):
        def kill(pid, sig):
            if pid == 102 and sig == signal.SIGSTOP:
                raise OSError("boom")
            self.kill(pid, sig)
        self.assertIsNone(self.freezer(kill=kill).freeze(600))
        self.assertEqual(self.kill.stopped(), [])
        self.assertIsNone(state.read(self.dir))

    def test_blocked_or_nothing_to_freeze(self):
        blocked = snap(self.procs, foreground=[100, 200, 300])
        blocked.tap_pids = None
        self.assertIsNone(self.freezer(read_snapshot=lambda: blocked).freeze(600))
        self.assertIsNone(self.freezer(read_snapshot=lambda: snap(app("Docker", 300), foreground=[300])).freeze(600))
        self.assertEqual(self.kill.sent, [])
        self.assertEqual([e["reason"] for e in self.events("freeze_skipped")],
                         ["the event taps cannot be read (CoreGraphics)", "no app to freeze"])

    def test_a_pid_reused_since_the_snapshot_is_not_stopped(self):
        stale = snap(self.procs, foreground=[100, 200])
        self.kill.table[200] = dataclasses.replace(self.kill.table[200], start="Sat Dec 12 02:02:02 2026", exe="/usr/bin/other")
        self.freezer(read_snapshot=lambda: stale).freeze(600)
        self.assertEqual(self.kill.stopped(), [100, 101, 102])

    def test_a_helper_born_during_the_freeze_is_recorded_and_stopped(self):
        f = self.freezer()
        real_kill = self.kill

        def kill(pid, sig):
            real_kill(pid, sig)
            if pid == 100 and 150 not in real_kill.table:      # a renderer appears just as its parent stops
                real_kill.table[150] = proc(150, "/Applications/Browser9.app/Contents/MacOS/late", ppid=101)
        f.kill = kill
        f.freeze(600)
        self.assertIn(150, self.kill.stopped())
        self.assertIn({"pid": 150, "start": proc(150, "x").start, "app": "Browser9", "name": "late"},
                      state.read(self.dir)["processes"])

    def test_a_protected_programs_helper_under_a_frozen_app_is_never_stopped(self):
        native = proc(150, "/Applications/Claude.app/Contents/Helpers/chrome-native-host", ppid=100)
        self.kill.table[150] = native
        record = self.freezer().freeze(600)
        self.assertEqual(record["apps"], ["Browser9", "Chat"])
        self.assertEqual(self.kill.stopped(), [100, 101, 102, 200])
        self.assertNotIn(150, [p["pid"] for p in state.read(self.dir)["processes"]])

    def test_the_app_list_of_the_menu_bar_app_is_read_at_every_freeze(self):
        f = self.freezer()
        (self.dir / never.APP_LIST_FILE).write_text(json.dumps({"apps": [{"name": "Chat", "bundle_id": "", "path": ""}]}))
        self.assertEqual(f.freeze(600)["apps"], ["Browser9"])
        f.thaw("test")
        (self.dir / never.APP_LIST_FILE).unlink()
        self.assertEqual(f.freeze(600)["apps"], ["Browser9", "Chat"])

    def test_status_for_the_menu_bar_app(self):
        self.cfg.freeze_never = ["Spotify", "com.example.*"]
        f = self.freezer()
        self.assertEqual(f.status(), {"enabled": True, "builtin_never": list(never.BUILTIN),
                                      "config_never": ["Spotify", "com.example.*"], "frozen": []})
        f.freeze(600)
        self.assertEqual(f.status()["frozen"], ["Browser9", "Chat"])


class TestThaw(Base):
    def test_thaws_exactly_what_was_recorded_and_clears_the_state(self):
        f = self.freezer()
        f.freeze(600)
        self.kill.table[300] = dataclasses.replace(self.kill.table[300], stat="T")     # stopped by someone else
        self.kill.sent.clear()
        done = f.thaw("user input")
        self.assertEqual(sorted(self.kill.sent), [(p, signal.SIGCONT) for p in (100, 101, 102, 200)])
        self.assertEqual(self.kill.stopped(), [300])
        self.assertFalse(state.state_file(self.dir).exists())
        self.assertEqual((done["count"], done["apps"], done["reason"], done["still_stopped"]),
                         (4, ["Browser9", "Chat"], "user input", 0))
        self.assertEqual((done["rss_mb_at_freeze"], done["rss_mb_at_thaw"]), (1600, 1600))
        self.assertEqual(self.events("thaw")[0]["reason"], "user input")

    def test_nothing_recorded_is_a_cheap_no_op_any_number_of_times(self):
        f = self.freezer(procs=lambda: self.fail("no process table is needed when nothing is frozen"))
        self.assertIsNone(f.thaw("again"))
        self.assertIsNone(f.thaw("and again"))
        self.assertEqual(self.events("thaw"), [])

    def test_a_reused_pid_is_not_continued(self):
        f = self.freezer()
        f.freeze(600)
        self.kill.table[200] = proc(200, "/usr/bin/unrelated", stat="T", start="Sat Dec 12 03:03:03 2026")
        self.kill.sent.clear()
        done = f.thaw("test")
        self.assertNotIn((200, signal.SIGCONT), self.kill.sent)
        self.assertEqual(self.kill.stopped(), [200])
        self.assertEqual(done["count"], 3)

    def test_gone_processes_are_fine(self):
        f = self.freezer()
        f.freeze(600)
        del self.kill.table[101]
        self.assertEqual(f.thaw("test")["count"], 3)
        self.assertEqual(self.kill.stopped(), [])

    def test_a_process_that_stays_stopped_is_retried_and_reported(self):
        f = self.freezer()
        f.freeze(600)
        deaf = []

        def kill(pid, sig):
            if pid == 102:
                deaf.append(sig)
            else:
                self.kill(pid, sig)
        done = thaw(self.dir, "test", self.journal, kill, self.kill.procs, lambda s: None)
        self.assertGreater(len(deaf), 2)
        self.assertEqual(done["still_stopped"], 1)
        self.assertFalse(state.state_file(self.dir).exists())

    def test_without_a_process_table_every_recorded_pid_is_continued(self):
        f = self.freezer()
        f.freeze(600)
        self.kill.sent.clear()
        thaw(self.dir, "test", None, self.kill, lambda: None, lambda s: None)
        self.assertEqual(sorted(p for p, _ in self.kill.sent), [100, 101, 102, 200])
        self.assertEqual(self.kill.stopped(), [])

    def test_an_unreadable_state_file_is_cleared(self):
        state.state_file(self.dir).write_text("{half a file")
        done = self.freezer().thaw("test")
        self.assertEqual(done["count"], 0)
        self.assertFalse(state.state_file(self.dir).exists())

    def test_a_new_freeze_first_thaws_what_an_old_one_left(self):
        f = self.freezer()
        f.freeze(600)
        first = state.read(self.dir)["id"]
        f.freeze(600)
        self.assertNotEqual(state.read(self.dir)["id"], first)
        self.assertEqual(self.events("thaw")[0]["reason"], "left over before a new freeze")
        self.assertEqual(self.kill.stopped(), [100, 101, 102, 200])

    def test_memory_sample(self):
        f = self.freezer()
        f.sample("nothing frozen")
        f.freeze(600)
        for pid in (100, 101, 102):
            self.kill.table[pid] = dataclasses.replace(self.kill.table[pid], rss_kb=10_240)
        f.sample("model loaded")
        self.assertEqual([(e["when"], e["rss_mb_at_freeze"], e["rss_mb"]) for e in self.events("freeze_memory")],
                         [("model loaded", 1600, 130)])
        self.assertEqual(f.thaw("test")["rss_mb_at_thaw"], 130)


class TestWatchdog(Base):
    def test_reasons(self):
        r = watchdog.reason_to_thaw
        self.assertEqual(r(True, 10, 900), "")
        self.assertEqual(r(True, None, None), "")
        self.assertIn("gone", r(False, 10, 900))
        self.assertIn("user input", r(True, 10, 2))
        self.assertIn("no heartbeat", r(True, watchdog.HEARTBEAT_MAX_S + 1, 900))

    def watch(self, freeze_id=None, **kw):
        thawed = []
        args = dict(idle=lambda: 900, sleep=lambda s: None, alive=lambda pid: True, max_ticks=5,
                    do_thaw=lambda d, reason, journal: thawed.append(reason))
        args.update(kw)
        self.cfg.status_file.write_text("{}")
        got = watchdog.watch(self.dir, freeze_id or state.read(self.dir)["id"], 4242, self.cfg.status_file, **args)
        return got, thawed

    def test_waits_while_all_is_well_and_leaves_when_the_freeze_is_over(self):
        self.freezer().freeze(600)
        self.assertEqual(self.watch(), ("", []))
        self.assertEqual(self.watch(freeze_id="an older freeze"), ("", []))
        state.clear(self.dir)
        self.assertEqual(self.watch(freeze_id="x"), ("", []))

    def test_thaws_on_input_dead_agent_and_stale_heartbeat(self):
        self.freezer().freeze(600)
        self.assertEqual(self.watch(idle=lambda: 1)[1], ["watchdog: user input"])
        self.assertEqual(self.watch(alive=lambda pid: False)[1], ["watchdog: the agent process is gone"])
        self.cfg.status_file.write_text("{}")
        old = time.time() - watchdog.HEARTBEAT_MAX_S - 60
        thawed = []
        os.utime(self.cfg.status_file, (old, old))
        reason = watchdog.watch(self.dir, state.read(self.dir)["id"], 4242, self.cfg.status_file, idle=lambda: 900,
                                sleep=lambda s: None, alive=lambda pid: True, max_ticks=2,
                                do_thaw=lambda d, r, j: thawed.append(r))
        self.assertIn("no heartbeat", reason)
        self.assertEqual(len(thawed), 1)

    def test_real_thaw_through_the_watchdog(self):
        self.freezer().freeze(600)
        do = lambda d, reason, journal: thaw(d, reason, self.journal, self.kill, self.kill.procs, lambda s: None)
        self.watch(idle=lambda: 0.2, do_thaw=do)
        self.assertEqual(self.kill.stopped(), [])
        self.assertEqual(self.events("thaw")[0]["reason"], "watchdog: user input")


if __name__ == "__main__":
    unittest.main()
