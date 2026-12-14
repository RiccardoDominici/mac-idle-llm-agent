"""Where the agent freezes and thaws (fake freezer), plus the CLI, doctor and report sides."""
import argparse
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from idle_agent import cli, doctor, report, status as st
from idle_agent.agent import Agent, Dependencies
from idle_agent.config import Config
from idle_agent.freeze import never, state
from idle_agent.freeze.freezer import Freezer
from idle_agent.journal import Journal
from idle_agent.model import State, Task, TaskType
from idle_agent.queue.local import LocalQueue
from tests.freeze_helpers import FakeKill, app, snap
from tests.test_agent import FakeServer, sensors


class FakeFreezer:
    def __init__(self, log):
        self.log, self.is_frozen, self.fail_freeze = log, False, False

    def freeze(self, idle_s):
        self.log.append(("freeze", idle_s))
        if self.fail_freeze:
            raise RuntimeError("ps exploded")
        self.is_frozen = True

    def thaw(self, reason):
        if self.is_frozen:
            self.log.append(("thaw", reason))
        self.is_frozen = False

    def status(self):
        return {"enabled": True, "builtin_never": ["Docker"], "config_never": ["Spotify"],
                "frozen": ["Browser9"] if self.is_frozen else []}

    def sample(self, when):
        self.log.append(("sample", when))


class LoggingServer(FakeServer):
    def __init__(self, log):
        super().__init__()
        self.log = log

    def start(self, should_stop):
        self.log.append(("server.start",))
        return super().start(should_stop)

    def stop(self):
        self.log.append(("server.stop",))
        super().stop()


class TestAgentFreezes(unittest.TestCase):
    def setUp(self):
        d = Path(tempfile.mkdtemp())
        self.cfg = Config(data_dir=d, status_file=d / "status.json")
        self.queue = LocalQueue(d / "queue.sqlite")
        self.s = sensors()
        self.log = []
        self.server = LoggingServer(self.log)
        self.freezer = FakeFreezer(self.log)
        self.idle = 4000
        self.during_run = lambda should_stop: None

        def run(c, cfg, should_stop):
            self.log.append(("run", c.id))
            self.during_run(should_stop)
            c.state = State.DONE
            return c
        self.deps = Dependencies(sensors=lambda: self.s, run=run, server=self.server, freezer=self.freezer,
                                 now=lambda: dt.datetime(2026, 12, 10, 3, 0), sleep=lambda s: None,
                                 idle=lambda: self.idle)
        self.agent = Agent(self.cfg, self.queue, self.deps)

    def put(self):
        return self.queue.add(Task("t", TaskType.CLEANUP, "x"))

    def kinds(self):
        return [e[0] for e in self.log]

    def test_freezes_right_before_the_model_and_once_per_load(self):
        self.put(), self.put()
        self.agent.step()
        self.assertEqual(self.kinds()[:4], ["freeze", "server.start", "sample", "run"])
        self.assertEqual(self.log[0], ("freeze", 4000))
        self.assertEqual(st.read(self.cfg.status_file)["freeze"],
                         {"enabled": True, "builtin_never": ["Docker"], "config_never": ["Spotify"], "frozen": ["Browser9"]})
        self.agent.step()                                   # second task, same model load
        self.assertEqual(self.kinds().count("freeze"), 1)

    def test_thaws_when_the_session_ends_after_the_model_stopped(self):
        self.put()
        self.agent.step()
        self.assertEqual(self.agent.step(), "queue empty")
        self.assertEqual(self.log[-2:], [("server.stop",), ("thaw", "queue empty")])
        self.assertEqual(st.read(self.cfg.status_file)["freeze"]["frozen"], [])

    def test_user_input_thaws_before_the_model_is_stopped(self):
        self.put()

        def user_returns(should_stop):
            self.idle = 1
            self.assertTrue(should_stop())
            self.log.append(("should_stop returned",))
        self.during_run = user_returns
        self.assertEqual(self.agent.step(), "interrupted")
        after_run = self.log[self.kinds().index("run") + 1:]
        self.assertEqual(after_run[0], ("thaw", "user input"))
        self.assertLess(after_run.index(("thaw", "user input")), after_run.index(("server.stop",)))
        self.assertEqual(self.server.early_stops, 1)

    def test_stop_now_thaws_at_once(self):
        self.put()

        def stop_pressed(should_stop):
            st.stop_now_file(self.cfg.data_dir).touch()
            should_stop()
        self.during_run = stop_pressed
        self.agent.step()
        self.assertIn(("thaw", "Stop now"), self.log)

    def test_start_now_input_thaws_but_the_work_goes_on(self):
        self.put()
        st.start_now_file(self.cfg.data_dir).touch()
        self.s = sensors(idle_s=20)

        def user_types(should_stop):
            self.idle = 0.5
            self.assertFalse(should_stop())
        self.during_run = user_types
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertIn(("thaw", "user input"), self.log)
        self.assertNotIn(("server.stop",), self.log)

    def test_swap_stop_thaws_only_after_the_model_is_gone(self):
        self.put()

        def swap_grows(should_stop):
            self.s = sensors(swap_mb=20000)
            self.agent._last_full_check = 0
            self.assertTrue(should_stop())
        self.during_run = swap_grows
        self.agent.step()
        tail = self.log[self.kinds().index("run") + 1:]
        self.assertEqual([e[0] for e in tail], ["server.stop", "thaw"])

    def test_failed_start_and_exceptions_thaw(self):
        self.put()
        self.server.starts_ok = False
        self.assertEqual(self.agent.step(), "start failed")
        self.assertEqual(self.log[-1][0], "thaw")
        self.server.starts_ok = True
        self.during_run = lambda should_stop: 1 / 0
        self.put()
        self.agent._loop(max_steps=1)
        self.assertEqual(self.log[-1], ("thaw", "internal error, see the log"))

    def test_apps_are_thawed_even_when_the_model_cannot_be_stopped(self):
        """Seen on a real night: server.stop raised, the thaw after it never ran, and the error handler
        that called _shutdown again raised too and took the agent down."""
        self.put()

        def stop():
            self.log.append(("server.stop",))
            raise PermissionError(1, "Operation not permitted")
        self.server.stop = stop
        self.during_run = lambda should_stop: 1 / 0
        self.agent._loop(max_steps=1)                      # the loop survives
        self.assertFalse(self.freezer.is_frozen)
        self.assertEqual(self.log[-1][0], "thaw")
        events = [r["event"] for r in self.agent.journal.read()]
        self.assertIn("loop_error", events)
        self.assertIn("shutdown_error", events)

    def test_a_freeze_error_never_stops_the_work(self):
        self.put()
        self.freezer.fail_freeze = True
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertEqual([r["event"] for r in self.agent.journal.read() if "freeze" in r["event"]], ["freeze_error"])

    def test_recover_idle_steps_and_exit_thaw_leftovers(self):
        self.freezer.is_frozen = True
        self.agent.recover()
        self.assertEqual(self.log, [("thaw", "agent started: apps left frozen by a previous run")])
        self.freezer.is_frozen = True
        self.s = sensors(idle_s=1)
        self.assertEqual(self.agent.step(), "waiting")
        self.assertEqual(self.log[-1], ("thaw", "agent idle"))
        self.agent._loop = lambda max_steps: setattr(self.freezer, "is_frozen", True)     # dies with apps frozen
        self.agent.run(max_steps=0)
        self.assertIn(("thaw", "agent stopping"), self.log)

    def test_without_a_freezer_nothing_changes(self):
        self.deps.freezer = None
        self.put()
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertEqual(st.read(self.cfg.status_file)["freeze"], st.empty()["freeze"])


class TestCliDoctorReport(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.cfg = Config(data_dir=self.dir, freeze_apps=True, freeze_never=["Chat"], freeze_also=["Tray"])
        self.procs = app("Browser9", 100, helpers=1) + app("Chat", 200) + app("Docker", 300) + app("Mail9", 400)
        self.kill = FakeKill(self.procs)
        self.freezer = Freezer(self.cfg, Journal(self.dir / "journal"), kill=self.kill, procs=self.kill.procs,
                               start_watchdog=lambda *a: True, sleep=lambda s: None,
                               read_snapshot=lambda: snap(self.kill.procs(), foreground=[100, 200, 300, 400]))

    def test_dry_run_lists_what_and_why_with_the_source_of_each_entry(self):
        (self.dir / never.APP_LIST_FILE).write_text(json.dumps({"apps": [{"name": "Mail9", "bundle_id": "", "path": ""}]}))
        lines = []
        rc = cli._cmd_freeze(argparse.Namespace(dry_run=True), self.cfg, out=lines.append, freezer=self.freezer)
        text = "\n".join(lines)
        self.assertEqual(rc, 0)
        self.assertEqual(self.kill.sent, [])                         # a dry run signals nothing
        self.assertIn("Would be frozen (1 apps, 2 processes", text)
        self.assertRegex(text, r"Browser9 +2 processes")
        self.assertRegex(text, r"Chat +1 processes +\d+ MB  never-freeze list \(config: Chat\)")
        self.assertRegex(text, r"Docker .*never-freeze list \(builtin: Docker, containers and virtual machines\)")
        self.assertRegex(text, r"Mail9 .*never-freeze list \(app list: Mail9\)")
        sections = text.split("Never-freeze list:")[1]
        self.assertRegex(sections, r"built in:\n    mac-idle-llm-agent")
        self.assertRegex(sections, r"configuration \(freeze_never\):\n    Chat")
        self.assertRegex(sections, r"menu bar app \(freeze-never.json\):\n    Mail9")
        self.assertIn("freeze_also): Tray", sections)

    def test_freeze_without_dry_run_refuses(self):
        self.assertEqual(cli._cmd_freeze(argparse.Namespace(dry_run=False), self.cfg, freezer=self.freezer), 2)
        self.assertEqual(self.kill.sent, [])

    def test_thaw_command(self):
        lines = []
        self.assertEqual(cli._cmd_thaw(self.dir, out=lines.append, kill=self.kill, procs=self.kill.procs), 0)
        self.assertEqual(lines, ["Nothing is frozen."])
        self.freezer.freeze(600)
        self.assertEqual(self.kill.stopped(), [100, 101, 400])
        self.assertEqual(cli._cmd_thaw(self.dir, out=lines.append, kill=self.kill, procs=self.kill.procs,
                                       sleep=lambda s: None), 0)
        self.assertEqual(lines[-1], "Thawed 3 processes (Browser9, Mail9).")
        self.assertEqual(self.kill.stopped(), [])

    def test_doctor_warns_about_frozen_apps_while_idle(self):
        check = doctor._freeze(self.cfg)
        self.assertTrue(check.ok)
        self.assertIn("on: 1 entries in freeze_never", check.detail)
        self.assertIn("off", doctor._freeze(Config(data_dir=self.dir)).detail)
        self.freezer.freeze(600)
        check = doctor._freeze(self.cfg)                              # no fresh "working" status: the agent is idle
        self.assertFalse(check.ok)
        self.assertIn("3 processes are recorded as frozen while the agent is idle (Browser9, Mail9)", check.detail)
        self.assertIn("idle-agent thaw", check.hint)
        st.write(self.cfg.status_file, {**st.empty(), "phase": "working"})
        check = doctor._freeze(self.cfg)
        self.assertTrue(check.ok)
        self.assertIn("frozen now: Browser9, Mail9", check.detail)

    def test_report_line(self):
        self.freezer.freeze(600)
        self.freezer.thaw("watchdog: user input")
        now = dt.datetime.now()

        class NoQueue:
            def read(self, id_):
                return None
        facts = report.collect(NoQueue(), self.freezer.journal, now - dt.timedelta(hours=1), now + dt.timedelta(hours=1))
        self.assertEqual(facts["freezes"][0]["apps"], ["Browser9", "Mail9"])
        text = report.render(facts)
        self.assertIn("## Memory", text)
        self.assertIn("- apps frozen 1 time while the model worked: Browser9, Mail9; their resident memory went "
                      "from 3 MB to 3 MB; thawed 1 time (1 by the watchdog)", text)
        facts["thaws"] = []
        self.assertIn("idle-agent thaw", report.render(facts))
        self.assertEqual(report._frozen_line([], []), "")

    def test_report_line_gives_the_memory_per_freeze_not_the_sum_of_the_night(self):
        """A night with 34 freezes of 150-470 MB each was reported as "from 8143 MB to 227 MB", as if
        8 GB of apps had been frozen at once."""
        freezes = [{"apps": ["Dia"], "count": 26, "rss_mb": mb} for mb in (150, 192, 468)]
        thaws = [{"reason": "queue empty", "rss_mb_at_freeze": mb, "rss_mb_at_thaw": left}
                 for mb, left in ((150, 4), (192, 7), (468, 10))]
        line = report._frozen_line(freezes, thaws)
        self.assertIn("apps frozen 3 times", line)
        self.assertIn("each time their resident memory went from about 270 MB (at most 468 MB) to about 7 MB", line)
        self.assertNotIn("810", line)                              # the sum says nothing true
        self.assertNotIn("21 MB", line)


if __name__ == "__main__":
    unittest.main()
