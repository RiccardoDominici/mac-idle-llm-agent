"""Sources of the proactive tasks: glob patterns, pruning, depth, folders of notes and single files."""
import os
import shutil
import tempfile
import unittest
from pathlib import Path

from idle_agent import sources


class TestSources(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="idle-agent-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def make(self, *paths):
        for rel in paths:
            p = self.tmp / rel
            if rel.endswith("/"):
                p.mkdir(parents=True, exist_ok=True)
            else:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text("x")

    def expand(self, pattern):
        return [str(p.relative_to(self.tmp)) for p in sources.expand(f"{self.tmp}/{pattern}")]

    def test_plain_paths(self):
        self.make("notes/a.md")
        self.assertEqual(self.expand("notes"), ["notes"])
        self.assertEqual(self.expand("notes/a.md"), ["notes/a.md"])
        self.assertEqual(self.expand("missing"), [])
        self.assertEqual(sources.expand(""), [])
        self.assertEqual(sources.expand("relative/*/pattern"), [])

    def test_tilde(self):
        self.assertEqual(sources.expand("~"), [Path.home()])

    def test_star_matches_one_segment_files_and_folders(self):
        self.make("p1/memory/", "p2/memory/", "p3/other/", "file.txt", ".hidden/memory/")
        self.assertEqual(self.expand("*/memory"), ["p1/memory", "p2/memory"])
        self.assertEqual(self.expand("*"), ["file.txt", "p1", "p2", "p3"])
        self.assertEqual(self.expand("p[12]"), ["p1", "p2"])
        self.assertEqual(self.expand("p?/mem*"), ["p1/memory", "p2/memory"])

    def test_double_star_depth_and_pruning(self):
        self.make("AGENTS.md", "a/AGENTS.md", "a/b/AGENTS.md", "a/b/c/AGENTS.md", "a/b/c/d/AGENTS.md",
                  "a/node_modules/x/AGENTS.md", "a/.git/AGENTS.md", "a/venv/AGENTS.md", "a/.venv/AGENTS.md",
                  "a/build/AGENTS.md", "a/dist/AGENTS.md", "a/target/AGENTS.md", "a/.claude/CLAUDE.md",
                  "a/b/.claude/CLAUDE.md", "a/CLAUDE.md")
        self.assertEqual(self.expand("**/AGENTS.md"),
                         ["AGENTS.md", "a/AGENTS.md", "a/b/AGENTS.md", "a/b/c/AGENTS.md"])      # at most 3 folders down
        self.assertEqual(self.expand("**/CLAUDE.md"), ["a/CLAUDE.md"])                           # hidden folders not entered
        self.assertEqual(self.expand("**/.claude/CLAUDE.md"), ["a/.claude/CLAUDE.md", "a/b/.claude/CLAUDE.md"])

    def test_links_to_folders_are_not_followed_by_wildcards(self):
        self.make("real/AGENTS.md")
        os.symlink(self.tmp / "real", self.tmp / "link")
        self.assertEqual(self.expand("**/AGENTS.md"), ["real/AGENTS.md"])

    def test_note_count_leaves_the_index_out(self):
        self.make("m/MEMORY.md", "m/a.md", "m/sub/b.md", "m/.hidden.md", "m/data.json", "m/sub/MEMORY.md")
        self.assertEqual(sources.note_count(self.tmp / "m"), 3)            # a.md, sub/b.md, sub/MEMORY.md
        self.assertEqual(sources.note_count(self.tmp / "missing"), 0)

    def test_memory_sources(self):
        self.make("p1/memory/MEMORY.md", "p1/memory/a.md", "p1/memory/b.md",       # two notes: a source
                  "p2/memory/MEMORY.md", "p2/memory/a.md",                           # one note besides the index: not
                  "p3/memory/",                                                      # empty: not
                  "p1/AGENTS.md", "p1/notes.txt", "p2/AGENTS.md")
        os.symlink(self.tmp / "p1" / "AGENTS.md", self.tmp / "p1" / "CLAUDE.md")     # same file under another name
        got = sources.memory_sources([f"{self.tmp}/*/memory", f"{self.tmp}/**/AGENTS.md", f"{self.tmp}/**/CLAUDE.md",
                                      f"{self.tmp}/p1/notes.txt", f"{self.tmp}/p1/memory"])
        self.assertEqual([str(p.relative_to(self.tmp)) for p in got], ["p1/memory", "p1/AGENTS.md", "p2/AGENTS.md"])
        self.assertEqual(sources.memory_sources(None), [])
        self.assertEqual(len(sources.memory_sources([f"{self.tmp}/p2/memory"], notes_min=1)), 1)

    def test_folder_sources(self):
        self.make("code/one/", "code/two/", "code/readme.md", "code/.cache/", "code/node_modules/")
        got = sources.folder_sources([f"{self.tmp}/code/*", f"{self.tmp}/code/one", f"{self.tmp}/code/readme.md"])
        self.assertEqual([p.name for p in got], ["one", "two"])

    def test_label(self):
        self.assertEqual(sources.label(Path("/x/project/memory")), "project/memory")
        self.assertEqual(sources.label(Path("/x/project/AGENTS.md")), "project/AGENTS.md")
        self.assertEqual(sources.label(Path("/x/project/.claude/CLAUDE.md")), "project/.claude/CLAUDE.md")


if __name__ == "__main__":
    unittest.main()
