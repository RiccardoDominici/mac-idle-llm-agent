"""Shared fixtures for tests/test_execution_*.py: temp config, fake harness, temp git repo."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idle_agent.config import Config, ModelConfig, NotionConfig
from idle_agent.model import Task, TaskType

FAKE_HARNESS = [sys.executable, str(Path(__file__).with_name("fake_harness.py"))]
HAS_SANDBOX = os.path.exists("/usr/bin/sandbox-exec")

# A valid result of a cleanup task on the folder built by Base.make_cleanup_task. Cleanup is the
# tests' generic non-code type: it needs no network and its check only reads the result file.
GOOD_CLEANUP = """# Cleaning up the folder

- `old/copy.bak` — old backup copy, the original still exists.
- `data/big.bin` — it is the largest file and no script reads it.
- `note.md:2` contains a TODO left open for a long time.
- The folder `empty` contains nothing and can be removed.
"""


def git(repo, *args):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=str(repo),
                          check=True, capture_output=True, text=True).stdout.strip()


class Base(unittest.TestCase):
    """Temp dir under /private/var/folders (realpath), a Config pointing into it, and HARNESS_FAKE env."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="idle-agent-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # KV checkpoints off unless a test asks for them (use_kv): no test may ever POST a slot
        # save/restore to a real model server that happens to listen on the default port
        self.cfg = Config(data_dir=self.tmp / "data_dir", work_dir=self.tmp / "working",
                          model=ModelConfig(kv_resume=False),
                          notion=NotionConfig(token_file=self.tmp / "config-agent" / "notion_token"))

    def fake(self, mode="ok", write=None, **extra):
        env = {"HARNESS_FAKE": mode, "HARNESS_FAKE_WRITE": json.dumps(write or {}), **extra}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)

    def use_kv(self, interval=0.3, **llama):
        """Turn KV checkpoints on against a fake llama-server that saves into <data_dir>/kv."""
        from idle_agent.execution import kv
        from tests.fake_llama import FakeLlama
        self.cfg.model.kv_resume, self.cfg.model.kv_save_interval_s = True, interval
        self.cfg.model.kv_min_new_tokens = 0          # the fake harness's conversations are a few hundred tokens
        self.llama = FakeLlama(kv.directory(self.cfg), **llama)
        self.addCleanup(self.llama.close)
        self.cfg.model.server_url = self.llama.url
        return self.llama

    def events(self, name=None):
        """Today's journal events, optionally only those called `name`."""
        lines = [json.loads(l) for p in sorted((self.cfg.data_dir / "journal").glob("*.jsonl"))
                 for l in p.read_text().splitlines()]
        return [r for r in lines if name is None or r["event"] == name]

    def repo(self):
        """A tiny project with one module and one passing unittest, committed."""
        r = self.tmp / "project"
        (r / "tests").mkdir(parents=True)
        (r / "calc.py").write_text("def add(a, b):\n    return a + b\n\n\ndef double(a):\n    return 2 * a\n")
        (r / "tests" / "__init__.py").write_text("")
        (r / "tests" / "test_add.py").write_text(
            "import unittest\nfrom calc import add\n\n\nclass T(unittest.TestCase):\n"
            "    def test_add(self):\n        self.assertEqual(add(1, 2), 3)\n")
        git(r, "init", "-q", "-b", "main")
        git(r, "add", ".")
        git(r, "commit", "-q", "-m", "started")
        return r

    def make_cleanup_task(self, **kw):
        """A cleanup task on a small folder that GOOD_CLEANUP describes correctly."""
        d = self.tmp / "stuff"
        for sub in ("old", "data", "empty"):
            (d / sub).mkdir(parents=True, exist_ok=True)
        (d / "old" / "copy.bak").write_text("old")
        (d / "data" / "big.bin").write_bytes(b"\0" * 5000)
        (d / "note.md").write_text("# Notes\nTODO: fix the title\nplain line\n")
        return Task("Cleanup of stuff", TaskType.CLEANUP, "", folder=str(d), **kw)

    def make_tests_task(self, repo, **kw):
        return Task("Tests for double", TaskType.TESTS, "Write the tests for the function double of calc.py",
                       folder=str(repo), **kw)


NEW_TEST = ("import unittest\nfrom calc import double\n\n\nclass T(unittest.TestCase):\n"
              "    def test_double(self):\n        self.assertEqual(double(4), 8)\n")
