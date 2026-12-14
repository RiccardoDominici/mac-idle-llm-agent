"""atomic.write: the one way the agent replaces a file another process may be reading."""
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idle_agent import atomic


class AtomicWriteTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)

    def test_creates_the_folder_and_replaces_the_file_with_the_mode_asked(self):
        f = self.dir / "new" / "file.json"
        atomic.write(f, "one")
        self.assertEqual((f.read_text(), stat.S_IMODE(f.stat().st_mode)), ("one", 0o600))
        atomic.write(f, "due — né".encode("utf-8"), mode=0o640, sync=True)
        self.assertEqual((f.read_text(encoding="utf-8"), stat.S_IMODE(f.stat().st_mode)), ("due — né", 0o640))
        self.assertEqual(os.listdir(f.parent), ["file.json"])              # no temp file left

    def test_a_failed_write_leaves_the_old_file_and_no_temp_file(self):
        f = self.dir / "file.json"
        atomic.write(f, "old")
        with mock.patch.object(os, "replace", side_effect=OSError("disk")), self.assertRaises(OSError):
            atomic.write(f, "new")
        self.assertEqual((f.read_text(), os.listdir(self.dir)), ("old", ["file.json"]))


if __name__ == "__main__":
    unittest.main()
