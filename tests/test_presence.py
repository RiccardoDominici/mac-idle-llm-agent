"""Sensor parsers on sample output (captured on macOS 26, locale it_IT)."""
from __future__ import annotations

import unittest

from idle_agent import presence as p

IDLE = '''    | |   "HIDIdleTime" = 192113035708
'''
BATT_AC = """Now drawing from 'AC Power'
 -InternalBattery-0 (id=40566883)\t100%; charged; 0:00 remaining present: true
"""
BATT_BAT = """Now drawing from 'Battery Power'
 -InternalBattery-0 (id=40566883)\t63%; discharging; 3:10 remaining present: true
"""
PMSET_G = """System-wide power settings:
Currently in use:
 lowpowermode         0
 sleep                1
"""
PMSET_G_LPM = PMSET_G.replace("lowpowermode         0", "lowpowermode         1")
CLAM_OPEN = '  |   "AppleClamshellState" = No\n'
CLAM_CLOSED = '  |   "AppleClamshellState" = Yes\n'
THERM_OK = """Note: No thermal warning level has been recorded
Note: No performance warning level has been recorded
Note: No CPU power status has been recorded
"""
THERM_WARN = """Note: Thermal warning level has been recorded
Note: No performance warning level has been recorded
Note: No CPU power status has been recorded
"""
THERM_LIMIT = "CPU_Speed_Limit = 74\n" + THERM_OK
MEM = "System-wide memory free percentage: 80%\n"
SWAP_IT = "total = 3072,00M  used = 2151,56M  free = 920,44M  (encrypted)\n"
SWAP_BIG = "total = 16384,00M  used = 12288,25M  free = 4095,75M  (encrypted)\n"
SWAP_GIGA = "total = 4,00G  used = 1,50G  free = 2,50G  (encrypted)\n"
SWAP_POINT = "total = 3072.00M  used = 3990.25M  free = 1.00M\n"
PGREP_HIT = "4321 /opt/homebrew/bin/llama-server -m model.gguf\n"


class ParserTest(unittest.TestCase):

    def test_idle_nanoseconds_to_seconds(self):
        self.assertAlmostEqual(p._parse_idle(IDLE), 192.113035708)

    def test_idle_missing(self):
        self.assertIsNone(p._parse_idle("no data"))
        self.assertIsNone(p._parse_idle(None))
        self.assertIsNone(p._parse_idle(""))

    def test_su_corrente(self):
        self.assertIs(p._parse_ac_power(BATT_AC), True)
        self.assertIs(p._parse_ac_power(BATT_BAT), False)
        self.assertIsNone(p._parse_ac_power("dunno"))
        self.assertIsNone(p._parse_ac_power(None))

    def test_low_power_mode(self):
        self.assertIs(p._parse_low_power(PMSET_G), False)
        self.assertIs(p._parse_low_power(PMSET_G_LPM), True)
        self.assertIsNone(p._parse_low_power("sleep 1\n"))
        self.assertIsNone(p._parse_low_power(None))

    def test_lid(self):
        self.assertIs(p._parse_lid(CLAM_OPEN), False)
        self.assertIs(p._parse_lid(CLAM_CLOSED), True)
        self.assertIs(p._parse_lid("nothing"), False)      # the probe ran, no such key: a Mac without a lid
        self.assertIs(p._parse_lid(""), False)             # what ioreg prints on a desktop Mac
        self.assertIsNone(p._parse_lid(None))              # the probe itself failed: unknown, fail safe

    def test_lid_probe_failure_stays_unknown(self):
        from unittest import mock
        import subprocess
        done = lambda rc, out: subprocess.CompletedProcess([], rc, stdout=out, stderr="")
        with mock.patch("subprocess.run", return_value=done(0, "")):
            self.assertIs(p.lid_closed(), False)                               # desktop: open
        with mock.patch("subprocess.run", return_value=done(1, "")):
            self.assertIsNone(p.lid_closed())                                   # ioreg exited with an error
        with mock.patch("subprocess.run", side_effect=FileNotFoundError("ioreg")):
            self.assertIsNone(p.lid_closed())
        with mock.patch("subprocess.run", return_value=done(0, CLAM_CLOSED)):
            self.assertIs(p.lid_closed(), True)

    def test_thermal(self):
        self.assertIs(p._parse_thermal(THERM_OK), False)
        self.assertIs(p._parse_thermal(THERM_WARN), True)
        self.assertIs(p._parse_thermal(THERM_LIMIT), True)
        self.assertIs(p._parse_thermal("CPU_Speed_Limit = 100\n" + THERM_OK), False)
        self.assertIsNone(p._parse_thermal(None))

    def test_memory_pressure(self):
        self.assertEqual(p._parse_memory_pressure(MEM), 80)
        self.assertIsNone(p._parse_memory_pressure("other"))

    def test_swap_italian_decimal_comma(self):
        self.assertEqual(p._parse_swap(SWAP_IT), 2151)
        self.assertEqual(p._parse_swap(SWAP_BIG), 12288)

    def test_swap_gigabytes(self):
        self.assertEqual(p._parse_swap(SWAP_GIGA), 1536)

    def test_swap_decimal_point(self):
        self.assertEqual(p._parse_swap(SWAP_POINT), 3990)

    def test_swap_missing(self):
        self.assertIsNone(p._parse_swap("dunno"))
        self.assertIsNone(p._parse_swap(None))

    def test_llama(self):
        self.assertIs(p._parse_llama(PGREP_HIT), True)
        self.assertIs(p._parse_llama(""), False)
        self.assertIsNone(p._parse_llama(None))


class SmokeTest(unittest.TestCase):

    def test_read_sensors_for_real(self):
        from idle_agent.config import Config
        s = p.read_sensors(Config())
        self.assertIsInstance(s, p.Sensors)
        self.assertTrue(s.idle_s is None or isinstance(s.idle_s, float))
        self.assertTrue(s.on_ac_power is None or isinstance(s.on_ac_power, bool))
        self.assertTrue(s.low_power_mode is None or isinstance(s.low_power_mode, bool))
        self.assertTrue(s.lid_closed is None or isinstance(s.lid_closed, bool))
        self.assertTrue(s.thermal_alarm is None or isinstance(s.thermal_alarm, bool))
        self.assertTrue(s.free_pct is None or isinstance(s.free_pct, int))
        self.assertTrue(s.swap_mb is None or isinstance(s.swap_mb, int))
        self.assertIsInstance(s.llama_running, bool)


if __name__ == "__main__":
    unittest.main()


class TestServerByName(unittest.TestCase):
    def test_a_shell_mentioning_llama_server_is_not_a_server(self):
        import subprocess
        from idle_agent.presence import llama_running
        p = subprocess.Popen(["/bin/sh", "-c", "sleep 5 # llama-server"])
        try:
            self.assertFalse(llama_running(("llama-server",)))
        finally:
            p.kill()
            p.wait()

    def test_configured_executable_name_counts(self):
        import subprocess
        from idle_agent.presence import llama_running
        p = subprocess.Popen(["/bin/sleep", "5"])
        try:
            self.assertTrue(llama_running(("llama-server", "sleep")))
        finally:
            p.kill()
            p.wait()
