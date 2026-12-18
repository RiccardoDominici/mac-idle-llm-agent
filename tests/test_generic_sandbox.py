"""What a generic task is promised, checked for real: under a generated sandbox-exec profile, with the
clean environment plus the variables of execution/toolenv.py (exactly what the harness gets), dependencies
install inside the workspace and git works there. Needs the network: skipped when offline."""
import os
import shutil
import socket
import tempfile
import unittest
from pathlib import Path

from idle_agent.execution import sandbox, toolenv


def _online(host: str) -> bool:
    if os.environ.get("IDLE_AGENT_OFFLINE"):
        return False
    try:
        socket.create_connection((host, 443), timeout=5).close()
        return True
    except OSError:
        return False


@unittest.skipUnless(shutil.which("sandbox-exec"), "needs macOS")
class TestInstallsInTheWorkspace(unittest.TestCase):
    def setUp(self):
        # the workspace is in a temp dir, writable under any profile; what is proved here is that the tools
        # no longer need to write in the home folder (where they cannot): everything goes inside the workspace
        self.w = Path(tempfile.mkdtemp(prefix="idle-agent-generic-")).resolve()
        self.addCleanup(shutil.rmtree, self.w.parent / f"{self.w.name}.d", True)
        self.addCleanup(shutil.rmtree, self.w, True)
        self.profile = sandbox.write_profile(self.w.parent / f"{self.w.name}.d" / "p.sb", [self.w])
        self.env = toolenv.prepare(self.w)

    def run_in(self, command: str, timeout: float = 240) -> str:
        rc, out, timed_out = sandbox.run(self.profile, ["/bin/bash", "-c", command], self.w, timeout, self.env)
        self.assertFalse(timed_out, out[-1500:])
        self.assertEqual(rc, 0, out[-1500:])
        return out

    def test_git_works_with_its_own_identity(self):
        out = self.run_in("git init -q . && echo x > a.txt && git add a.txt && git commit -q -m first "
                          "&& git log --format='%an <%ae>' && git status --porcelain")
        self.assertEqual(out.strip(), "idle-agent <idle-agent@localhost>")     # and the tool folder is ignored
        self.assertIn("user.name=idle-agent", self.run_in("git config --global --list"))

    @unittest.skipUnless(_online("pypi.org"), "no network")
    def test_venv_and_pip_install(self):
        out = self.run_in("python3 -m venv .venv && .venv/bin/pip install six && .venv/bin/python -c 'import six; print(six.__file__)'")
        self.assertIn(str(self.w / ".venv"), out.strip().splitlines()[-1])
        self.assertTrue(any((self.w / toolenv.TOOLS_DIR / "pip").iterdir()))   # the cache is in the workspace

    @unittest.skipUnless(shutil.which("uv"), "uv not installed")
    @unittest.skipUnless(_online("pypi.org"), "no network")
    def test_uv_venv_and_install(self):
        self.run_in("uv venv .venv && uv pip install --python .venv/bin/python six && .venv/bin/python -c 'import six'")
        self.assertTrue(any((self.w / toolenv.TOOLS_DIR / "uv").iterdir()))

    @unittest.skipUnless(shutil.which("npm"), "npm not installed")
    @unittest.skipUnless(_online("registry.npmjs.org"), "no network")
    def test_npm_install(self):
        self.run_in("npm init -y >/dev/null && npm install left-pad && node -e \"require('left-pad')\"")
        self.assertTrue((self.w / "node_modules" / "left-pad").is_dir())
        self.assertTrue((self.w / toolenv.TOOLS_DIR / "npm").is_dir())

    def test_still_cannot_write_outside_or_read_secrets(self):
        probe = Path.home() / "idle-agent-generic-probe"
        rc, _, _ = sandbox.run(self.profile, ["/bin/bash", "-c", f"touch '{probe}'"], self.w, 20, self.env)
        self.assertNotEqual(rc, 0)
        self.assertFalse(probe.exists())
        if (Path.home() / ".ssh").exists():
            rc, _, _ = sandbox.run(self.profile, ["/bin/ls", str(Path.home() / ".ssh")], self.w, 20, self.env)
            self.assertNotEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
