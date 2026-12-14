"""The guarantees given to the user, checked for real under the generated sandbox-exec profile:
the model's commands cannot reach Docker or other local services, cannot read
credentials or shell/Claude config, cannot run system tools — but can reach the internet and the model."""
import http.server
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from idle_agent.config import Config
from idle_agent.execution import sandbox

HOME = Path.home()


class _Ok(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *args):
        pass


def _serve() -> http.server.ThreadingHTTPServer:
    """A tiny local HTTP service on a free port, as a stand-in for the model server or for anything else."""
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Ok)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


@unittest.skipUnless(shutil.which("sandbox-exec"), "needs macOS")
class TestBoundaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.w = Path(tempfile.mkdtemp(dir="/private/tmp"))
        cls.model, cls.others = _serve(), [_serve(), _serve()]
        cls.addClassCleanup(lambda: [(s.shutdown(), s.server_close()) for s in (cls.model, *cls.others)])
        # the allowed port is the one of the configured model.server_url, nothing else
        cls.cfg = Config.from_dict({"model": {"server_url": f"http://127.0.0.1:{cls.model.server_port}"}})
        cls.profile = sandbox.write_profile(cls.w / "p.sb", [cls.w], model_port=cls.cfg.model.port)

    def succeeds(self, command: str) -> bool:
        r = subprocess.run(["sandbox-exec", "-f", str(self.profile), "/bin/bash", "-c", command],
                           cwd=self.w, stdin=subprocess.DEVNULL, capture_output=True, timeout=30)
        return r.returncode == 0

    def test_secret_files_unreadable(self):
        for p in (".zshrc", ".claude.json", ".config", ".ssh", ".npmrc", "Library/Application Support"):
            if (HOME / p).exists():
                with self.subTest(p=p):
                    self.assertFalse(self.succeeds(f"ls '{HOME / p}' && head -c1 '{HOME / p}' 2>/dev/null || ls '{HOME / p}'"))

    def test_writes_only_in_the_workcopy(self):
        self.assertTrue(self.succeeds(f"touch '{self.w}/ok'"))
        self.assertFalse(self.succeeds(f"touch '{HOME}/idle-agent-sandbox-probe'"))

    def test_system_programs_forbidden(self):
        for cmd in ("launchctl list", "osascript -e 'return 1'", "docker ps", "security list-keychains"):
            with self.subTest(cmd=cmd):
                self.assertFalse(self.succeeds(cmd))

    def test_local_services_forbidden(self):
        for port in (s.server_port for s in self.others):          # reachable from outside the sandbox…
            with self.subTest(port=port):
                self.assertEqual(subprocess.run(["curl", "-s", "-m", "5", "-o", "/dev/null", f"http://127.0.0.1:{port}/"],
                                                timeout=20).returncode, 0)
                # …but not from inside, by either name
                self.assertFalse(self.succeeds(f"curl -s -m 5 -o /dev/null http://127.0.0.1:{port}/"))
                self.assertFalse(self.succeeds(f"curl -s -m 5 -o /dev/null http://localhost:{port}/"))
        if Path("/var/run/docker.sock").exists():
            self.assertFalse(self.succeeds("curl -s -m 3 --unix-socket /var/run/docker.sock http://x/_ping"))

    def test_model_reachable_from_the_profile(self):
        url = f"{self.cfg.model.server_url}/health"
        r = subprocess.run(["sandbox-exec", "-f", str(self.profile), "curl", "-s", "-m", "5", url],
                           capture_output=True, text=True, timeout=20)
        self.assertEqual((r.returncode, r.stdout), (0, "ok"), r.stderr)
        # whatever the port: each of these gets its own profile and must be reachable through it (some ports
        # used to be refused although allowed, because of the order of the rules in the profile)
        for port in (9002, 18099, 18101, 28111, 38383, 48484):
            try:
                server = http.server.ThreadingHTTPServer(("127.0.0.1", port), _Ok)
            except OSError:
                continue                                    # in use on this machine: skip that one
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with self.subTest(port=port):
                    profile = sandbox.write_profile(self.w / f"port-{port}.sb", [self.w], model_port=port)
                    r = subprocess.run(["sandbox-exec", "-f", str(profile), "curl", "-s", "-m", "5",
                                        f"http://127.0.0.1:{port}/health"], capture_output=True, text=True, timeout=20)
                    self.assertEqual((r.returncode, r.stdout), (0, "ok"), r.stderr)
            finally:
                server.shutdown()
                server.server_close()
        # a profile for another model port does not let this one through
        other = sandbox.write_profile(self.w / "other.sb", [self.w], model_port=self.others[0].server_port)
        r = subprocess.run(["sandbox-exec", "-f", str(other), "curl", "-s", "-m", "5", url],
                           capture_output=True, text=True, timeout=20)
        self.assertNotEqual(r.returncode, 0)

    @unittest.skipIf(os.environ.get("IDLE_AGENT_OFFLINE"), "no network")
    def test_internet_allowed(self):
        self.assertTrue(self.succeeds("curl -s -m 10 -o /dev/null https://www.python.org"))


if __name__ == "__main__":
    unittest.main()
