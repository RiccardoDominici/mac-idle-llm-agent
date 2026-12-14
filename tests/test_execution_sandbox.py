"""Real sandbox-exec: secrets cannot be read, nothing can be written outside the working copy."""
import shutil
import tempfile
import unittest
from pathlib import Path

from idle_agent.execution import sandbox
from tests.execution_helpers import HAS_SANDBOX, Base


@unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
class TestSandbox(Base):
    def setUp(self):
        super().setUp()
        # under $HOME on purpose: /private/tmp and /private/var/folders are writable in the profile
        self.home = Path(tempfile.mkdtemp(prefix=".idle-agent-test-", dir=Path.home())).resolve()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.work = self.home / "work"
        self.work.mkdir()
        self.secret = self.home / "secret_paths" / "key"
        self.secret.parent.mkdir()
        self.secret.write_text("TOP-SECRET")
        (self.home / "public.txt").write_text("PUBLIC")
        self.profile = sandbox.write_profile(self.tmp / "p.sb", [self.work], extra_denied=[self.secret.parent])

    def run_sb(self, *cmd):
        rc, out, _ = sandbox.run(self.profile, list(cmd), self.work, 20)
        return rc, out

    def test_reading_a_secret_denied(self):
        rc, out = self.run_sb("/bin/cat", str(self.secret))
        self.assertNotEqual(rc, 0)
        self.assertNotIn("TOP-SECRET", out)
        self.assertIn("Operation not permitted", out)
        rc, out = self.run_sb("/bin/ls", str(self.secret.parent))
        self.assertNotEqual(rc, 0)

    def test_single_file_denied(self):
        """auth.json, .netrc and the Notion token are single files: `subpath` must cover them too."""
        f = self.home / "token"
        f.write_text("TOKEN-NOTION")
        self.profile = sandbox.write_profile(self.tmp / "p2.sb", [self.work], extra_denied=[f])
        rc, out = self.run_sb("/bin/cat", str(f))
        self.assertNotEqual(rc, 0)
        self.assertNotIn("TOKEN-NOTION", out)
        self.assertEqual(self.run_sb("/bin/cat", str(self.home / "public.txt")), (0, "PUBLIC"))

    def test_positive_control_read(self):
        """Same command, non-secret file: works. So the denial above comes from the profile."""
        self.assertEqual(self.run_sb("/bin/cat", str(self.home / "public.txt")), (0, "PUBLIC"))

    def test_env_file_denied_everywhere(self):
        for name in (".env", ".env.local"):
            (self.work / name).write_text("KEY=1")
            rc, out = self.run_sb("/bin/cat", name)
            self.assertNotEqual(rc, 0, name)
            self.assertNotIn("KEY", out)
        (self.work / "env.txt").write_text("FREE")
        self.assertEqual(self.run_sb("/bin/cat", "env.txt"), (0, "FREE"))

    def test_real_secrets_in_the_profile_and_denied(self):
        text = self.profile.read_text()
        for s in (".ssh", ".aws", ".gnupg", ".config", "Library/Keychains", ".pi/agent/auth.json", ".netrc"):   # .config covers .config/mac-idle-llm-agent
            self.assertIn(f'(subpath "{Path.home() / s}")', text)
        self.assertLess(text.index("(allow file-write*"), text.index("(deny file-read*"))   # last match wins
        ssh = Path.home() / ".ssh"
        if ssh.is_dir():
            rc, out = self.run_sb("/bin/ls", str(ssh))
            self.assertNotEqual(rc, 0)
            self.assertIn("Operation not permitted", out)

    def test_write_outside_denied_inside_allowed(self):
        outside = self.home / "outside.txt"
        rc, out = self.run_sb("/bin/sh", "-c", f"echo x > '{outside}'")
        self.assertNotEqual(rc, 0)
        self.assertFalse(outside.exists())
        rc, out = self.run_sb("/bin/sh", "-c", f"echo x >> '{self.home / 'public.txt'}'")
        self.assertNotEqual(rc, 0)
        self.assertEqual((self.home / "public.txt").read_text(), "PUBLIC")
        rc, out = self.run_sb("/bin/rm", str(self.home / "public.txt"))
        self.assertTrue((self.home / "public.txt").exists())
        rc, out = self.run_sb("/bin/sh", "-c", "echo x > inside.txt && cat inside.txt")
        self.assertEqual((rc, out.strip()), (0, "x"))

    def test_the_profile_says_what_it_lets_write(self):
        """can_write must agree with what the real sandbox does (the test above)."""
        roots = sandbox.writable_roots(self.profile)
        self.assertIn(self.work, roots)
        for always in ("/private/tmp", "/private/var/folders", "/dev"):
            self.assertIn(Path(always), roots)
        self.assertTrue(sandbox.can_write(self.profile, self.work / "new.txt"))
        self.assertTrue(sandbox.can_write(self.profile, self.tmp / "notes"))       # a temporary folder
        self.assertTrue(sandbox.can_write(self.profile, self.home))                # it contains the working copy
        self.assertFalse(sandbox.can_write(self.profile, self.home / "notes"))
        self.assertFalse(sandbox.can_write(self.profile, self.home / "public.txt"))

    def test_a_profile_that_cannot_be_understood_counts_as_writable(self):
        target = self.home / "notes"
        self.assertTrue(sandbox.can_write(None, target))
        self.assertTrue(sandbox.can_write(self.tmp / "missing.sb", target))
        text = self.profile.read_text()
        odd = self.tmp / "odd.sb"
        odd.write_text(text + '(allow file-write* (subpath "/Users"))\n')         # a second write rule
        self.assertIsNone(sandbox.writable_roots(odd))
        odd.write_text(text.replace('  (subpath "/dev"))', '  (regex #"notes")\n  (subpath "/dev"))'))
        self.assertIsNone(sandbox.writable_roots(odd))
        self.assertTrue(sandbox.can_write(odd, target))
        odd.write_text("(version 1)\n(allow default)\n")                           # no write rule at all
        self.assertTrue(sandbox.can_write(odd, target))

    def test_timeout_kills(self):
        rc, out, timed_out = sandbox.run(self.profile, ["/bin/sleep", "30"], self.work, 0.5)
        self.assertTrue(timed_out)

    def test_path_with_quotes_rejected(self):
        with self.assertRaises(ValueError):
            sandbox.profile_text([Path('/tmp/a"b')])


if __name__ == "__main__":
    unittest.main()
