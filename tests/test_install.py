"""install.sh against a throw-away HOME, with launchctl replaced by a stub on PATH and the app build
skipped: nothing of the real user is touched and no service is loaded."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LABELS = ("io.github.mac-idle-llm-agent.agent", "io.github.mac-idle-llm-agent.app")


@unittest.skipUnless(shutil.which("plutil") and shutil.which("bash"), "needs macOS (plutil)")
class TestInstall(unittest.TestCase):
    def setUp(self):
        self.home = Path(tempfile.mkdtemp(prefix="idle-agent-install-")).resolve()
        self.addCleanup(shutil.rmtree, self.home, True)
        stubs = self.home / "stubs"
        stubs.mkdir()
        self.calls = self.home / "launchctl.calls"
        (stubs / "launchctl").write_text(f'#!/bin/sh\necho "$@" >> "{self.calls}"\n')
        (stubs / "launchctl").chmod(0o755)
        self.env = {"HOME": str(self.home), "PATH": f"{stubs}:/usr/bin:/bin:/usr/sbin:/sbin",
                    "PYTHON": sys.executable, "IDLE_AGENT_SKIP_APP": "1",
                    "IDLE_AGENT_SKIP_HARNESS": "1",              # no 500 MB download in a test
                    # never the real /Applications: the default when it is writable
                    "IDLE_AGENT_APP_DIR": str(self.home / "Applications")}

    def install(self, *args, **env):
        return subprocess.run(["/bin/bash", str(ROOT / "install.sh"), *args], env={**self.env, **env},
                              capture_output=True, text=True, timeout=120)

    def test_install_rerun_and_remove(self):
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        wrapper = self.home / ".local/bin/idle-agent"
        config = self.home / ".config/mac-idle-llm-agent/config.json"
        plist = self.home / "Library/LaunchAgents" / f"{LABELS[0]}.plist"
        self.assertTrue(os.access(wrapper, os.X_OK))
        self.assertIn(f'PYTHONPATH="{ROOT}" "{sys.executable}" -m idle_agent.cli', wrapper.read_text())
        self.assertEqual(config.read_text(), (ROOT / "config.example.json").read_text())
        text = plist.read_text()
        self.assertIn(f"<string>{self.home}/.local/bin/idle-agent</string><string>run</string>", text)
        self.assertIn(f"<string>{LABELS[0]}</string>", text)
        self.assertIn(f"{self.home}/.local/share/mac-idle-llm-agent/journal/launchd.err.log", text)
        self.assertNotIn("__", text)                                    # every placeholder filled in
        self.assertFalse((self.home / "Library/LaunchAgents" / f"{LABELS[1]}.plist").exists())   # app skipped
        uid = os.getuid()
        self.assertEqual(self.calls.read_text().splitlines(),
                         [f"bootout gui/{uid}/{LABELS[0]}", f"bootstrap gui/{uid} {plist}"])
        # the installed command works in that HOME, with the copied example configuration
        run = subprocess.run([str(wrapper), "list"], env={**self.env, "IDLE_AGENT_CONFIG": str(config)},
                             capture_output=True, text=True, timeout=60)
        self.assertEqual((run.returncode, run.stdout.strip()), (0, "No tasks."), run.stderr)

        config.write_text('{"idle_min": 5}')                            # the user's configuration is never overwritten
        r = self.install()
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(config.read_text(), '{"idle_min": 5}')
        self.assertIn("kept as it is", r.stdout)

        r = self.install("--remove")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse(wrapper.exists() or plist.exists())
        self.assertTrue(config.exists())                                # configuration and data are kept
        self.assertTrue((self.home / ".local/share/mac-idle-llm-agent").is_dir())
        self.assertEqual(self.calls.read_text().splitlines()[-2:],
                         [f"bootout gui/{uid}/{LABELS[0]}", f"bootout gui/{uid}/{LABELS[1]}"])

    def test_app_follows_the_data_dir_of_the_configuration(self):
        config = self.home / ".config/mac-idle-llm-agent/config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"data_dir": "~/elsewhere/agent-data"}')
        prebuilt = self.home / "prebuilt" / "IdleAgent.app"
        (prebuilt / "Contents/MacOS").mkdir(parents=True)
        (prebuilt / "Contents/MacOS/IdleAgent").write_text("#!/bin/sh\n")
        r = self.install(IDLE_AGENT_SKIP_APP="", IDLE_AGENT_APP=str(prebuilt))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue((self.home / "Applications/IdleAgent.app/Contents/MacOS/IdleAgent").is_file())
        text = (self.home / "Library/LaunchAgents" / f"{LABELS[1]}.plist").read_text()
        self.assertIn(f"<key>IDLE_AGENT_DATA_DIR</key><string>{self.home}/elsewhere/agent-data</string>", text)
        self.assertIn(f"<string>{self.home}/Applications/IdleAgent.app/Contents/MacOS/IdleAgent</string>", text)
        self.assertNotIn("__", text)
        self.assertTrue((self.home / "elsewhere/agent-data/journal").is_dir())
        agent = (self.home / "Library/LaunchAgents" / f"{LABELS[0]}.plist").read_text()
        self.assertIn(f"<string>{self.home}/elsewhere/agent-data/journal/launchd.out.log</string>", agent)
        uid = os.getuid()
        self.assertEqual(self.calls.read_text().splitlines()[-1],
                         f"bootstrap gui/{uid} {self.home}/Library/LaunchAgents/{LABELS[1]}.plist")
        self.assertEqual(self.install("--remove").returncode, 0)
        self.assertFalse((self.home / "Applications/IdleAgent.app").exists())

    def test_invalid_configuration_stops_before_anything_is_loaded(self):
        config = self.home / ".config/mac-idle-llm-agent/config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"data_dirr": "x"}')
        r = self.install()
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("is not valid", r.stderr)
        self.assertIn("unknown configuration key 'data_dirr'", r.stderr)
        self.assertFalse(self.calls.exists())

    def test_python_too_old_or_missing_is_refused(self):
        old = self.home / "stubs" / "python-old"
        old.write_text("#!/bin/sh\nexit 1\n")
        old.chmod(0o755)
        r = self.install(PYTHON=str(old))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("not Python 3.10 or newer", r.stderr)
        self.assertFalse((self.home / ".local/bin/idle-agent").exists())
        self.assertFalse(self.calls.exists())                           # nothing was loaded

    def fake_uv(self, rc=0):
        uv = self.home / "stubs" / "uv"
        uv.write_text(f'''#!/bin/bash
echo "$*" >> "{self.home}/uv.calls"
if [ "$1" = venv ]; then mkdir -p "${{@: -1}}/bin"; printf '#!/bin/sh\\n' > "${{@: -1}}/bin/python"; chmod +x "${{@: -1}}/bin/python"; fi
if [ "$1" = pip ]; then exit {rc}; fi
''')
        uv.chmod(0o755)

    def uv_calls(self):
        f = self.home / "uv.calls"
        return f.read_text().splitlines() if f.exists() else []

    def test_the_sdk_is_installed_once_and_again_when_the_requirements_change(self):
        self.fake_uv()
        venv = self.home / ".local/share/mac-idle-llm-agent/openhands/venv"
        self.assertEqual(self.install(IDLE_AGENT_SKIP_HARNESS="").returncode, 0)
        self.assertEqual(len(self.uv_calls()), 2)
        self.assertIn(f"--python 3.12 {venv}", self.uv_calls()[0])
        self.assertIn(str(ROOT / "idle_agent/runner/requirements.txt"), self.uv_calls()[1])
        r = self.install(IDLE_AGENT_SKIP_HARNESS="")
        self.assertIn("up to date", r.stdout)
        self.assertEqual(len(self.uv_calls()), 2)
        (venv / "installed-requirements.txt").write_text("openhands-sdk==0.0.1\n")
        self.assertEqual(self.install(IDLE_AGENT_SKIP_HARNESS="").returncode, 0)
        self.assertEqual(len(self.uv_calls()), 4)

    def test_a_failed_sdk_installation_loads_nothing_and_is_tried_again(self):
        self.fake_uv(rc=1)
        r = self.install(IDLE_AGENT_SKIP_HARNESS="")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("nothing was loaded", r.stderr)
        self.assertFalse(self.calls.exists())
        self.install(IDLE_AGENT_SKIP_HARNESS="")
        self.assertEqual(len(self.uv_calls()), 4)

    def test_labels_match_the_ones_doctor_checks(self):
        from idle_agent.config import LAUNCHD_LABELS
        self.assertEqual(LAUNCHD_LABELS, LABELS)
        for label in LABELS:
            self.assertIn(f"<string>{label}</string>", (ROOT / "launchd" / f"{label}.plist.tmpl").read_text())


if __name__ == "__main__":
    unittest.main()
