"""'Start now' (menu): work now even with the user at the Mac, until the queue is empty."""
import datetime as dt
import os
import time
import unittest

from idle_agent import status as st
from idle_agent.agent import START_NOW_EXPIRY_S
from tests import test_agent as base
from tests.test_agent import sensors


class TestStartNow(unittest.TestCase):
    setUp, put = base.TestAgent.setUp, base.TestAgent.put     # same fakes, without its tests

    def press(self):
        st.start_now_file(self.cfg.data_dir).write_text("x")

    def test_starts_with_user_present_and_by_day(self):
        c = self.put()
        self.s = sensors(idle_s=1)
        self.deps.now = lambda: dt.datetime(2026, 12, 10, 15, 0)
        self.press()
        self.assertEqual(self.agent.step(), "ran:Done")
        self.assertEqual(self.ran, [c.id])
        self.assertTrue(st.read(self.cfg.status_file)["manual"])

    def test_user_present_does_not_stop_it(self):
        self.s = sensors(idle_s=1)
        self.press()
        self.assertFalse(self.agent.should_stop())

    def test_wins_over_dont_start_but_not_over_safety(self):
        self.put()
        st.dont_start_file(self.cfg.data_dir).write_text("x")
        self.s = sensors(idle_s=1, on_ac_power=False)
        self.press()
        self.assertEqual(self.agent.step(), "waiting")
        self.s = sensors(idle_s=1)
        self.assertEqual(self.agent.step(), "ran:Done")

    def test_ends_when_queue_empty(self):
        self.put()
        self.s = sensors(idle_s=1)
        self.deps.now = lambda: dt.datetime(2026, 12, 10, 15, 0)
        self.press()
        self.agent.step()
        self.assertEqual(self.agent.step(), "queue empty")
        self.assertFalse(st.start_now_file(self.cfg.data_dir).exists())
        self.assertFalse(self.server.running)
        self.assertFalse(st.read(self.cfg.status_file)["manual"])
        self.put("after")
        self.assertEqual(self.agent.step(), "waiting")      # back to normal: user present

    def test_stop_now_cancels(self):
        self.put()
        self.s = sensors(idle_s=1)
        self.press()
        st.stop_now_file(self.cfg.data_dir).write_text("x")
        self.assertEqual(self.agent.step(), "waiting")
        self.assertFalse(st.start_now_file(self.cfg.data_dir).exists())
        self.assertFalse(st.stop_now_file(self.cfg.data_dir).exists())    # user present: consumed at once

    def test_expires_if_it_cannot_start(self):
        self.put()
        self.s = sensors(idle_s=1, on_ac_power=False)
        self.press()
        old = time.time() - START_NOW_EXPIRY_S - 5
        os.utime(st.start_now_file(self.cfg.data_dir), (old, old))
        self.assertEqual(self.agent.step(), "waiting")
        self.assertFalse(st.start_now_file(self.cfg.data_dir).exists())
        self.s = sensors(idle_s=1)
        self.assertEqual(self.agent.step(), "waiting")      # plugging in later does not start it


if __name__ == "__main__":
    unittest.main()
