"""Guard scenarios: a table of cases for can_start / user_back."""
from __future__ import annotations

import dataclasses
import datetime as dt
import unittest

from idle_agent.config import Config
from idle_agent.guard import can_start, user_back
from idle_agent.presence import Sensors

DAY = dt.datetime(2026, 12, 9, 14, 0)
NIGHT = dt.datetime(2026, 12, 9, 3, 0)

BASE = Sensors(
    idle_s=3600.0,
    on_ac_power=True,
    low_power_mode=False,
    lid_closed=False,
    thermal_alarm=False,
    free_pct=80,
    swap_mb=2000,
    llama_running=False,
)


def sensors(**mod) -> Sensors:
    return dataclasses.replace(BASE, **mod)


# (name, sensors, now, dont_start, our_server, ok_expected, word_in_the_reasons | None)
SCENARIOS = [
    ("day, user away for 1 h", sensors(), DAY, False, False, True, None),
    ("day, idle 10 min (below 30)", sensors(idle_s=600.0), DAY, False, False, False, "active"),
    ("day, idle exactly 30 min", sensors(idle_s=1800.0), DAY, False, False, True, None),
    ("night, idle 6 min (above 5)", sensors(idle_s=360.0), NIGHT, False, False, True, None),
    ("night, idle 2 min", sensors(idle_s=120.0), NIGHT, False, False, False, "active"),
    ("day, idle 6 min is not enough", sensors(idle_s=360.0), DAY, False, False, False, "active"),
    ("night lower bound 01:00 with idle 5 min", sensors(idle_s=300.0),
     dt.datetime(2026, 12, 9, 1, 0), False, False, True, None),
    ("07:00 is no longer night", sensors(idle_s=360.0),
     dt.datetime(2026, 12, 9, 7, 0), False, False, False, "active"),
    ("battery", sensors(on_ac_power=False), DAY, False, False, False, "battery"),
    ("power source unknown", sensors(on_ac_power=None), DAY, False, False, False, "unknown"),
    ("low power mode on", sensors(low_power_mode=True), DAY, False, False, False, "Low Power"),
    ("low power mode unknown: ok", sensors(low_power_mode=None), DAY, False, False, True, None),
    ("lid closed: does not block", sensors(lid_closed=True), DAY, False, False, True, None),
    ("lid unknown: does not block", sensors(lid_closed=None), DAY, False, False, True, None),
    ("thermal alarm", sensors(thermal_alarm=True), DAY, False, False, False, "thermal"),
    ("thermal state unknown", sensors(thermal_alarm=None), DAY, False, False, False, "thermal"),
    ("swap above the threshold", sensors(swap_mb=13000), DAY, False, False, False, "swap"),
    ("swap exactly at the threshold", sensors(swap_mb=12000), DAY, False, False, True, None),
    ("swap unknown", sensors(swap_mb=None), DAY, False, False, False, "swap"),
    ("another llama-server running", sensors(llama_running=True), DAY, False, False, False, "llama-server"),
    ("our server running: does not block", sensors(llama_running=True), DAY, False, True, True, None),
    ("dont_start active", sensors(), DAY, True, False, False, "don't start"),
    ("idle unknown", sensors(idle_s=None), DAY, False, False, False, "idle time"),
    ("several reasons together", sensors(on_ac_power=False, lid_closed=True), DAY, False, False, False, "battery"),
]


class GuardTest(unittest.TestCase):

    def test_scenarios(self):
        cfg = Config()
        for name, s, now, dont_start, ours, ok_expected, word in SCENARIOS:
            with self.subTest(scenario=name):
                ok, reasons = can_start(s, cfg, now, dont_start, our_server_running=ours)
                self.assertEqual(ok, ok_expected, reasons)
                self.assertEqual(ok, not reasons)
                if word is None:
                    self.assertEqual(reasons, [])
                else:
                    self.assertTrue(any(word in m for m in reasons), reasons)

    def test_night_window_across_midnight(self):
        cfg = Config(night_start=22, night_end=7)
        at = lambda h: dt.datetime(2026, 12, 9, h, 0)
        short = sensors(idle_s=360.0)                                   # 6 min: enough only at night
        for hour, expected in ((21, False), (22, True), (23, True), (0, True), (3, True), (6, True), (7, False), (14, False)):
            with self.subTest(hour=hour):
                self.assertEqual(cfg.is_night(hour), expected)
                ok, reasons = can_start(short, cfg, at(hour), False)
                self.assertEqual(ok, expected, reasons)
                if not expected:
                    self.assertNotIn("night", reasons[0])
        self.assertIn("(night: 5 min needed)", can_start(sensors(idle_s=120.0), cfg, at(23), False)[1][0])
        # the plain window still excludes its end, and an empty window is never night
        self.assertEqual([Config().is_night(h) for h in (0, 1, 6, 7)], [False, True, True, False])
        self.assertFalse(any(Config(night_start=5, night_end=5).is_night(h) for h in range(24)))

    def test_reasons_are_english_strings(self):
        ok, reasons = can_start(sensors(on_ac_power=False, thermal_alarm=True),
                                 Config(), DAY, False)
        self.assertFalse(ok)
        self.assertTrue(all(isinstance(m, str) and m for m in reasons))
        self.assertEqual(len(reasons), 2)

    def test_user_back(self):
        self.assertTrue(user_back(sensors(idle_s=2.0)))
        self.assertFalse(user_back(sensors(idle_s=5.0)))
        self.assertFalse(user_back(sensors(idle_s=None)))
        self.assertTrue(user_back(sensors(idle_s=9.0), threshold_s=10))


if __name__ == "__main__":
    unittest.main()
