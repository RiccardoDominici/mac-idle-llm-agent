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

    def notes_inside_a_hidden_folder(self):
        """A made-up ~/.claude: credentials, a project with its memory notes, and a profile that hides it all."""
        hidden = self.home / ".claude"
        notes = hidden / "projects" / "p" / "memory"
        notes.mkdir(parents=True)
        (hidden / "credentials.json").write_text("TOKEN")
        (hidden / "projects" / "p" / "session.jsonl").write_text("A CONVERSATION")
        (notes / "MEMORY.md").write_text("THE INDEX")
        (notes / "sub").mkdir()
        (notes / "sub" / "note.md").write_text("A NOTE")
        (notes / ".env").write_text("KEY=1")
        return hidden, notes

    def test_the_source_of_a_task_is_readable_inside_a_hidden_folder_and_nothing_else_is(self):
        hidden, notes = self.notes_inside_a_hidden_folder()
        self.profile = sandbox.write_profile(self.tmp / "p3.sb", [self.work], extra_denied=[hidden])
        self.assertNotIn("(allow file-read*", self.profile.read_text())
        self.assertNotEqual(self.run_sb("/bin/cat", str(notes / "MEMORY.md"))[0], 0)      # as it was: hidden
        self.profile = sandbox.write_profile(self.tmp / "p3.sb", [self.work],
                                             extra_denied=[hidden, self.secret.parent], readable=[notes])
        self.assertEqual(self.run_sb("/bin/cat", str(notes / "MEMORY.md")), (0, "THE INDEX"))
        self.assertEqual(self.run_sb("/bin/cat", str(notes / "sub" / "note.md")), (0, "A NOTE"))
        rc, out = self.run_sb("/bin/ls", str(notes))
        self.assertEqual((rc, out.split()), (0, ["MEMORY.md", "sub"]))
        for secret in (hidden / "credentials.json", hidden / "projects" / "p" / "session.jsonl", notes / ".env",
                       self.secret):
            rc, out = self.run_sb("/bin/cat", str(secret))
            self.assertNotEqual(rc, 0, secret)
            self.assertIn("Operation not permitted", out)
        for folder in (hidden, hidden / "projects", hidden / "projects" / "p"):
            self.assertNotEqual(self.run_sb("/bin/ls", str(folder))[0], 0, folder)
        rc, out = self.run_sb("/bin/sh", "-c", f"echo x >> '{notes / 'MEMORY.md'}'")       # readable, not writable
        self.assertNotEqual(rc, 0)
        self.assertEqual((notes / "MEMORY.md").read_text(), "THE INDEX")
        self.run_sb("/bin/sh", "-c", f"echo x > '{notes / 'new.md'}'; rm '{notes / 'sub' / 'note.md'}'")
        self.assertEqual(sorted(p.name for p in notes.iterdir()), [".env", "MEMORY.md", "sub"])
        self.assertTrue((notes / "sub" / "note.md").exists())

    def test_a_single_file_source_opens_that_file_only(self):
        hidden, notes = self.notes_inside_a_hidden_folder()
        self.profile = sandbox.write_profile(self.tmp / "p4.sb", [self.work], extra_denied=[hidden],
                                             readable=[notes / "MEMORY.md"])
        self.assertIn(f'(literal "{notes / "MEMORY.md"}")', self.profile.read_text())
        self.assertEqual(self.run_sb("/bin/cat", str(notes / "MEMORY.md")), (0, "THE INDEX"))
        self.assertNotEqual(self.run_sb("/bin/cat", str(notes / "sub" / "note.md"))[0], 0)
        self.assertNotEqual(self.run_sb("/bin/cat", str(hidden / "credentials.json"))[0], 0)

    def test_a_source_that_is_or_contains_a_secret_is_refused(self):
        hidden, notes = self.notes_inside_a_hidden_folder()
        denied = [hidden, self.secret.parent]
        self.assertEqual(sandbox.read_exception_problem(notes, denied), "")
        self.assertEqual(sandbox.read_exception_problem(self.home / "public.txt", denied), "")
        for bad in (hidden, self.home, self.home.parent, self.secret.parent, notes / ".env"):
            self.assertTrue(sandbox.read_exception_problem(bad, denied), bad)
            with self.assertRaises(ValueError):
                sandbox.profile_text([self.work], extra_denied=denied, readable=[bad])
        for real in (Path.home(), Path.home() / ".claude", Path.home() / ".ssh", Path("/")):
            with self.assertRaises(ValueError):                    # the real secrets, always in the profile
                sandbox.profile_text([self.work], readable=[real])
        link = self.home / "innocent-name"
        link.symlink_to(hidden, target_is_directory=True)          # a link does not launder a secret
        self.assertTrue(sandbox.read_exception_problem(link, denied))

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
