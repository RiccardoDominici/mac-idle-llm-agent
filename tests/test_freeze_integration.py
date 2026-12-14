"""Real signals, but only to dummy processes this test starts itself: /bin/sleep started through links inside a
made-up "<tmp>/Applications/FreezeDummy.app", orphaned so that launchd is their parent like a real app.
Everything real on the Mac is outside the made-up home's Applications folder, so it cannot be selected."""
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from idle_agent.config import Config
from idle_agent.freeze import never, snapshot, state
from idle_agent.freeze.freezer import Freezer
from idle_agent.journal import Journal

REPO = Path(__file__).resolve().parents[1]


def _stat(pid: int) -> str:
    r = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return r.stdout.strip()


def _wait(condition, seconds=10.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.1)
    return condition()


@unittest.skipUnless(sys.platform == "darwin" and Path("/bin/sleep").exists(), "needs macOS")
class TestFreezeDummyProcesses(unittest.TestCase):
    def setUp(self):
        self.home = Path(os.path.realpath(tempfile.mkdtemp(prefix="freeze-it-")))
        self.addCleanup(shutil.rmtree, self.home, ignore_errors=True)
        macos = self.home / "Applications" / "FreezeDummy.app" / "Contents" / "MacOS"
        macos.mkdir(parents=True)
        self.exe = macos / "FreezeDummy"
        self.exe.symlink_to("/bin/sleep")          # ps shows the path it was started by; a copy would be killed (code signing)
        self.helper = macos / "FreezeDummy Helper"
        self.helper.symlink_to("/bin/sleep")
        self.pids: list[int] = []
        self.addCleanup(self._kill_all)
        self.data = self.home / "data"
        self.cfg = Config(data_dir=self.data, status_file=self.data / "status.json", freeze_apps=True)
        self.journal = Journal(self.data / "journal")
        self.main = self._orphan(self.exe)
        self.child = self._orphan(self.helper)

    def _orphan(self, exe: Path) -> int:
        """Start `exe 120` so that its parent exits at once: launchd adopts it, as it does real apps."""
        out = subprocess.run(["/bin/sh", "-c", f'"{exe}" 120 >/dev/null 2>&1 & echo $!'],
                             capture_output=True, text=True, check=True)
        pid = int(out.stdout.strip())
        self.pids.append(pid)
        self.assertTrue(_wait(lambda: self._row(pid) is not None and self._row(pid).ppid == 1), "dummy not adopted")
        return pid

    def _row(self, pid: int):
        return next((p for p in snapshot.read_procs() or [] if p.pid == pid), None)

    def _kill_all(self):
        for pid in self.pids:
            for sig in (signal.SIGCONT, signal.SIGKILL):
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    break

    def _snapshot(self) -> snapshot.Snapshot:
        """The real process table, seen from the made-up home; only the dummy counts as a GUI app."""
        return snapshot.Snapshot(procs=snapshot.read_procs(), app_types={self.main: "Foreground"}, tap_pids=set(),
                                 busy_pids=set(), home=str(self.home))

    def _only_dummies(self, pid, sig):
        self.assertIn(pid, self.pids, "the test tried to signal a process that is not its own dummy")
        os.kill(pid, sig)

    def _freezer(self, start_watchdog) -> Freezer:
        return Freezer(self.cfg, self.journal, kill=self._only_dummies, read_snapshot=self._snapshot,
                       start_watchdog=start_watchdog)

    def test_selection_freeze_and_thaw_on_real_processes(self):
        f = self._freezer(lambda *a: True)
        plan = f.plan()
        # /Applications of the real Mac is still a root: whatever it holds must be excluded here, since
        # nothing but the dummy is registered as a GUI app in this snapshot
        self.assertEqual([a.name for a in plan.freeze], ["FreezeDummy"])
        self.assertEqual(sorted(p.pid for p in plan.freeze[0].procs), sorted([self.main, self.child]))
        record = f.freeze(idle_s=600)
        self.assertEqual((record["count"], record["apps"]), (2, ["FreezeDummy"]))
        self.assertTrue(_wait(lambda: _stat(self.main).startswith("T") and _stat(self.child).startswith("T")))
        recorded = state.read(self.data)["processes"]
        self.assertEqual(sorted(p["pid"] for p in recorded), sorted([self.main, self.child]))
        self.assertEqual({p["start"] for p in recorded}, {self._row(self.main).start, self._row(self.child).start})
        done = f.thaw("test")
        self.assertEqual((done["count"], done["still_stopped"]), (2, 0))
        self.assertFalse(_stat(self.main).startswith("T") or _stat(self.child).startswith("T"))
        self.assertFalse(state.state_file(self.data).exists())
        self.assertIsNone(f.thaw("again"))

    def _watchdog(self, idle_expr: str):
        """A real detached watchdog process for this freeze, with a scripted idle time and thawing
        through the ordinary thaw (it can only touch what the state file records: the dummies)."""
        def start(cfg, freeze_id, owner_pid):
            code = ("import sys, time; from pathlib import Path; from idle_agent.freeze import watchdog; "
                    "from idle_agent.journal import Journal; d = Path(sys.argv[1]); t0 = time.time(); "
                    f"watchdog.watch(d, sys.argv[2], int(sys.argv[3]), Path(sys.argv[4]), idle=lambda: {idle_expr}, "
                    "journal=Journal(d / 'journal'))")
            proc = subprocess.Popen([sys.executable, "-c", code, str(cfg.data_dir), freeze_id, str(self.owner),
                                     str(cfg.status_file)], start_new_session=True, cwd="/",
                                    env={**os.environ, "PYTHONPATH": str(REPO)})
            self.watchdog = proc
            self.addCleanup(proc.wait, 10)
            self.addCleanup(proc.kill)
            return proc.poll() is None
        return start

    def _frozen_with_watchdog(self, idle_expr: str):
        self.cfg.status_file.parent.mkdir(parents=True, exist_ok=True)
        self.cfg.status_file.write_text("{}")
        self.owner = self._orphan(self.exe.parent / "FreezeDummy Helper")       # stands in for the agent process
        self.pids.remove(self.owner)
        self.addCleanup(lambda: self._silently_kill(self.owner))
        f = self._freezer(self._watchdog(idle_expr))
        plan_pids = sorted([self.main, self.child, self.owner])
        self.pids.append(self.owner)        # the stand-in lives in the dummy bundle, so it is frozen too
        self.assertEqual(f.freeze(idle_s=600)["count"], len(plan_pids))
        self.assertTrue(_wait(lambda: _stat(self.main).startswith("T")))
        return f

    def _silently_kill(self, pid):
        for sig in (signal.SIGCONT, signal.SIGKILL):
            try:
                os.kill(pid, sig)
            except ProcessLookupError:
                return

    def test_watchdog_thaws_when_the_agent_is_killed(self):
        self._frozen_with_watchdog("9999")
        time.sleep(2.5)                                      # a couple of ticks: all is well, still frozen
        self.assertTrue(_stat(self.main).startswith("T"))
        os.kill(self.owner, signal.SIGKILL)                  # the "agent" dies hard, nobody cleans up
        self.assertTrue(_wait(lambda: not _stat(self.main).startswith("T") and not _stat(self.child).startswith("T"), 10),
                        "the watchdog did not thaw after the owner was killed")
        self.assertTrue(_wait(lambda: not state.state_file(self.data).exists()))
        thaws = [r for r in self.journal.read() if r["event"] == "thaw"]
        self.assertEqual(thaws[-1]["reason"], "watchdog: the agent process is gone")
        self.assertEqual(self.watchdog.wait(10), 0)

    def test_watchdog_thaws_on_user_input_within_two_seconds(self):
        self._frozen_with_watchdog("9999 if time.time() - t0 < 2 else 0.3")     # "input" two seconds in
        t0 = time.time()
        self.assertTrue(_wait(lambda: not _stat(self.main).startswith("T") and not _stat(self.child).startswith("T"), 10))
        self.assertLess(time.time() - t0, 2 + 2.5)
        self.assertTrue(_wait(lambda: not state.state_file(self.data).exists()))
        self.assertEqual([r["reason"] for r in self.journal.read() if r["event"] == "thaw"][-1], "watchdog: user input")

    def test_the_real_watchdog_module_starts_detached_and_leaves_when_the_freeze_is_over(self):
        from idle_agent.freeze import watchdog
        self.cfg.status_file.parent.mkdir(parents=True, exist_ok=True)
        self.cfg.status_file.write_text("{}")
        running = lambda: subprocess.run(["pgrep", "-f", f"idle_agent.freeze.watchdog {self.data}"],
                                         capture_output=True).returncode == 0
        self.addCleanup(subprocess.run, ["pkill", "-f", f"idle_agent.freeze.watchdog {self.data}"])
        state.write(self.data, {"id": "abc", "processes": []})       # nothing recorded: nothing it could signal
        self.assertFalse(watchdog.start(self.cfg, "not this freeze", os.getpid()))   # it leaves at once: not running
        self.assertTrue(watchdog.start(self.cfg, "abc", os.getpid()))
        # the person at this Mac may be typing right now: then it "thaws" (clears the empty record) by itself
        state.clear(self.data)
        self.assertTrue(_wait(lambda: not running(), 10))
        self.assertFalse(watchdog.ready_file(self.data).exists())


if __name__ == "__main__":
    unittest.main()
