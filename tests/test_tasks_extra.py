"""Types doc, research and cleanup: deterministic checks (pass and fail) and one run each through
run_task with the fake harness. The network is never used: research.http_status is always mocked."""
import json
import os
import time
import unittest
from pathlib import Path
from unittest import mock

from idle_agent.tasks import inventory, research
from idle_agent.tasks.base import handler_for
from idle_agent.tasks.docs_task import analyse, count_new_md_lines
from idle_agent.tasks.cleanup import inside, looks_like_path
from idle_agent.execution.workcopy import prepare
from idle_agent.execution.run_task import run_task
from idle_agent.model import Task, State, TaskType
from tests.execution_helpers import FAKE_HARNESS, GOOD_CLEANUP, HAS_SANDBOX, Base, git

CALC = "def add(a, b):\n    return a + b\n\n\ndef double(a):\n    return 2 * a\n"
CALC_DOC = ('"""Small calc functions."""\n# a new comment\ndef add(a, b):\n    """Add two numbers."""\n'
               "    return a + b\n\n\ndef double(a):\n    return 2 * a  # the double\n")
README = "# Project\n\n## Usage\n\nImport `calc`.\n\n- add: addition\n- double: times two\n\nThe end.\n"


class TestDocs(Base):
    def setUp(self):
        super().setUp()
        self.handler = handler_for(TaskType.DOCS)
        self.r = self.repo()
        self.c = Task("Docstrings for calc", TaskType.DOCS, "Add the docstrings to calc.py", folder=str(self.r))
        self.workcopy = prepare(self.c, self.cfg, True)
        self.w = self.workcopy.work

    def check(self, **file):
        for name, text in file.items():
            (self.w / name.replace("__", "/").replace("_py", ".py").replace("_md", ".md")).write_text(text)
        return self.handler.check(self.c, self.w, self.workcopy)

    def test_registry(self):
        self.assertEqual((self.handler.final_state_ok, self.handler.on_code), (State.NEEDS_REVIEW, True))
        self.assertEqual(self.handler.problems(self.c), "")
        self.assertIn("does not exist", self.handler.problems(Task("x", TaskType.DOCS, "do it", folder="/nonexistent/x")))
        self.assertIn("which module", self.handler.problems(Task("x", TaskType.DOCS, " ", folder=str(self.r))))
        self.assertIn("calc.py", self.handler.prompt(self.c, self.w))

    def test_docstrings_and_comments_only_passes(self):
        ok, outcome = self.check(calc_py=CALC_DOC)
        self.assertTrue(ok, outcome)
        self.assertIn("2 new docstrings", outcome)
        self.assertIn(self.workcopy.branch, outcome)

    def test_code_changed_does_not_pass(self):
        ok, outcome = self.check(calc_py=CALC_DOC.replace("a + b", "a - b"))
        self.assertFalse(ok)
        self.assertIn("the code of calc.py changed", outcome)

    def test_code_added_or_renamed_does_not_pass(self):
        for text in (CALC_DOC + "\nX = 1\n", CALC_DOC.replace("def double(a)", "def double(a, b=1)"),
                      CALC_DOC.replace("    return a + b", "    'second string'\n    return a + b")):
            ok, outcome = self.check(calc_py=text)
            self.assertFalse(ok, text)
            self.assertIn("changed", outcome)

    def test_nothing_done_and_comments_only(self):
        self.assertEqual(self.check(), (False, "no file created or modified"))
        ok, outcome = self.check(calc_py="# only a comment\n" + CALC)
        self.assertFalse(ok)
        self.assertIn("no new docstring", outcome)

    def test_readme(self):
        ok, outcome = self.check(README_md=README)
        self.assertTrue(ok, outcome)
        self.assertIn("0 new docstrings and 6 new Markdown lines", outcome)
        ok, outcome = self.check(README_md="# Project\n\nLittle.\n")
        self.assertFalse(ok)
        self.assertIn("only 2 new Markdown lines", outcome)

    def test_other_files_and_deletions(self):
        ok, outcome = self.check(calc_py=CALC_DOC, note_txt="x")
        self.assertFalse(ok)
        self.assertIn("not .py or .md: note_txt", outcome)
        (self.w / "note_txt").unlink()
        (self.w / "tests" / "test_add.py").unlink()
        self.assertIn("it deleted files", self.check()[1])

    def test_invalid_python(self):
        ok, outcome = self.check(calc_py='"""Doc.\n' + CALC)
        self.assertFalse(ok)
        self.assertIn("is no longer valid Python", outcome)

    def test_docstring_removed(self):
        (self.r / "calc.py").write_text(CALC_DOC)
        git(self.r, "commit", "-qam", "doc")
        c = Task("More docstrings", TaskType.DOCS, "calc.py", folder=str(self.r))
        workcopy = prepare(c, self.cfg, True)
        (workcopy.work / "calc.py").write_text(CALC_DOC.replace('    """Add two numbers."""\n', "")
                                               .replace("def double(a):\n", 'def double(a):\n    """Il double."""\n'))
        ok, outcome = self.handler.check(c, workcopy.work, workcopy)
        self.assertFalse(ok)
        self.assertIn("it removed 1 existing docstrings", outcome)

    def test_new_python_file_documentation_only(self):
        ok, outcome = self.check(package_py='"""Documentation only."""\n')
        self.assertTrue(ok, outcome)
        ok, outcome = self.check(package_py='"""Doc."""\nimport os\n')
        self.assertFalse(ok)
        self.assertIn("contains code", outcome)

    def test_permissions_shebang_and_symlink(self):
        (self.w / "calc.py").write_text(CALC_DOC)
        (self.w / "calc.py").chmod(0o755)
        self.assertIn("executable permission", self.check()[1])
        (self.w / "calc.py").unlink()
        (self.w / "calc.py").symlink_to("/etc/hosts")
        self.assertFalse(self.check()[0])

    def test_analyse_and_md_lines(self):
        a, doc_a = analyse(CALC.encode())
        b, doc_b = analyse(CALC_DOC.encode())
        self.assertEqual(a, b)
        self.assertEqual(doc_a, [None, None, None])
        self.assertEqual(doc_b, ["Small calc functions.", "Add two numbers.", None])
        self.assertEqual(count_new_md_lines("a\nb\n", "a\n\nb\nc\nc\n"), 2)

    @unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
    def test_run_needs_review_with_commit(self):
        self.fake("ok", {"calc.py": CALC_DOC})
        c = run_task(self.c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual((c.state, c.attempts), (State.NEEDS_REVIEW, 1), c.outcome)
        branch = c.result.split()[1]
        self.assertEqual(git(self.r, "show", "--name-only", "--format=", branch), "calc.py")
        self.assertEqual((self.r / "calc.py").read_text(), CALC)        # the original is untouched


GOOD_RESEARCH = ("# What the JSONL format is\n\n" + "The JSONL format puts one JSON object on each line. " * 20
                 + "\n\n## Sources\n\n- https://jsonlines.org/\n- [Wikipedia](https://en.wikipedia.org/wiki/JSON_(format)).\n")


class TestResearch(Base):
    def setUp(self):
        super().setUp()
        self.handler = handler_for(TaskType.RESEARCH)
        self.c = Task("JSONL", TaskType.RESEARCH, "What is the JSONL format and when is it worth using?")
        self.workcopy = prepare(self.c, self.cfg, False)
        self.http = self.network(lambda u: 200)

    def network(self, answer):
        p = mock.patch.object(research, "http_status", side_effect=answer)
        m = p.start()
        self.addCleanup(p.stop)
        return m

    def check(self, text):
        if text is not None:
            (self.workcopy.work / "RESEARCH.md").write_text(text)
        return self.handler.check(self.c, self.workcopy.work, self.workcopy)

    def test_registry(self):
        self.assertEqual((self.handler.final_state_ok, self.handler.on_code), (State.DONE, False))
        self.assertEqual(self.handler.problems(self.c), "")
        self.assertIn("question", self.handler.problems(Task("x", TaskType.RESEARCH, "")))
        p = self.handler.prompt(self.c, self.workcopy.work)
        self.assertIn("## Sources", p)
        self.assertIn("Write the result in English.", p)
        self.assertIn("Write the result in Italian.", self.handler.prompt(self.c, self.workcopy.work, output_language="Italian"))
        self.assertIn("when is it worth using", p)

    def test_passes(self):
        ok, outcome = self.check(GOOD_RESEARCH)
        self.assertTrue(ok, outcome)
        self.assertIn("2 sources; 2 of 2", outcome)
        self.assertEqual([c.args[0] for c in self.http.call_args_list],
                         ["https://jsonlines.org/", "https://en.wikipedia.org/wiki/JSON_(format)"])

    def test_without_sources(self):
        ok, outcome = self.check(GOOD_RESEARCH.split("## Sources")[0])
        self.assertEqual((ok, outcome), (False, "the '## Sources' section is missing"))
        ok, outcome = self.check(GOOD_RESEARCH.replace("https://jsonlines.org/", "jsonlines.org"))
        self.assertFalse(ok)
        self.assertIn("1 distinct http(s) URLs", outcome)
        # the same URL twice is one source; URLs outside the section do not count
        ok, outcome = self.check("# T\n\nSee https://a.example.org/x and more. " + "word " * 150
                                   + "\n## Sources\n- https://jsonlines.org/\n- https://JSONLINES.org\n")
        self.assertIn("1 distinct http(s) URLs", outcome)
        self.http.assert_not_called()

    def test_file_title_length(self):
        self.assertEqual(self.check(None), (False, "the file RESEARCH.md was not created"))
        self.assertIn("title", self.check(GOOD_RESEARCH[2:])[1])
        sources = "\n## Sources\n- https://a.example.org/1\n- https://b.example.org/2\n"
        self.assertIn("answer too short", self.check("# T\n\n" + "word " * 148 + sources)[1])   # the title counts as a word
        self.assertTrue(self.check("# T\n\n" + "word " * 149 + sources)[0])
        self.assertIn("answer too long", self.check("# T\n\n" + "word " * 2500 + sources)[1])
        self.assertTrue(self.check("# T\n\n" + "word " * 2499 + sources)[0])

    def test_invalid_urls(self):
        for bad in ("http://localhost:8099/v1", "http://127.0.0.1/x", "https://nodot/x",
                        "https://user:secret@example.org/", "https://example.org:99999/"):
            ok, outcome = self.check(GOOD_RESEARCH.replace("https://jsonlines.org/", bad))
            self.assertFalse(ok, bad)
            self.assertIn("invalid URLs", outcome, bad)
        self.http.assert_not_called()          # nothing is fetched unless every URL is acceptable

    def test_404_does_not_pass(self):
        self.http.side_effect = lambda u: 404 if "wikipedia" in u else 200
        ok, outcome = self.check(GOOD_RESEARCH)
        self.assertFalse(ok)
        self.assertIn("https://en.wikipedia.org/wiki/JSON_(format) (HTTP 404)", outcome)

    def test_no_network_or_access_denied_passes(self):
        self.http.side_effect = lambda u: None
        ok, outcome = self.check(GOOD_RESEARCH)
        self.assertTrue(ok, outcome)
        self.assertIn("0 of 2", outcome)
        self.http.side_effect = lambda u: 403 if "wikipedia" in u else 503
        self.assertTrue(self.check(GOOD_RESEARCH)[0])

    def test_at_most_five_urls_probed(self):
        many = GOOD_RESEARCH + "".join(f"- https://site{i}.example.org/p\n" for i in range(8))
        ok, outcome = self.check(many)
        self.assertTrue(ok, outcome)
        self.assertEqual(self.http.call_count, 5)
        self.assertIn("10 sources; 5 of 5", outcome)

    def test_headings_that_start_with_sources(self):
        english = ("# Renewable sources in Italy\n\n## Sources of energy\n\n" + "Sun and wind keep growing. " * 30
                   + "\n\n## Sources:\n- https://a.example.org/1\n- https://b.example.org/2\n")
        italian = ("# Fonti rinnovabili in Italia\n\n## Fonti di energia\n\n" + "Il sole e il vento crescono. " * 30
                   + "\n\n## Fonti:\n- https://a.example.org/1\n- https://b.example.org/2\n")
        for text in (english, italian):                 # the Italian heading is accepted too
            with self.subTest(text=text.splitlines()[0]):
                ok, outcome = self.check(text)
                self.assertTrue(ok, outcome)
                self.assertIn("2 sources", outcome)

    def test_sources_section_ends_at_next_heading(self):
        answer, sources = research.split_sources("# T\ntext\n## Sources\n- https://a.example.org\n### Note\nx\n## Other\ntail\n")
        self.assertEqual(answer, "# T\ntext\n## Other\ntail\n")
        self.assertEqual(research.url_in(sources), ["https://a.example.org"])

    @unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
    def test_run_done(self):
        self.fake("ok", {"RESEARCH.md": GOOD_RESEARCH})
        c = run_task(self.c, self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertTrue(c.result.endswith("RESEARCH.md"))


class TestHttpProbe(unittest.TestCase):
    """http_status itself, with urllib mocked (no network)."""

    def test_head_refused_then_get(self):
        with mock.patch.object(research, "_ask", side_effect=lambda u, m: 405 if m == "HEAD" else 200) as ch:
            self.assertEqual(research.http_status("https://a.example.org/"), 200)
        self.assertEqual([c.args[1] for c in ch.call_args_list], ["HEAD", "GET"])

    def test_no_answer_and_404(self):
        with mock.patch.object(research, "_ask", return_value=None):
            self.assertIsNone(research.http_status("https://a.example.org/"))
        with mock.patch.object(research, "_ask", return_value=404) as ch:
            self.assertEqual(research.http_status("https://a.example.org/"), 404)
        self.assertEqual(ch.call_count, 2)           # HEAD 404 is confirmed with a GET
        with mock.patch.object(research, "_ask", side_effect=lambda u, m: 404 if m == "HEAD" else None):
            self.assertEqual(research.http_status("https://a.example.org/"), 404)

    def test_overall_time_limit(self):
        with mock.patch.object(research, "_ask", side_effect=lambda u, m: time.sleep(2)):
            t0 = time.monotonic()
            self.assertIsNone(research.http_status("https://a.example.org/", limit_s=0.1))
            self.assertLess(time.monotonic() - t0, 1)

    def test_network_error_does_not_raise(self):
        with mock.patch("urllib.request.OpenerDirector.open", side_effect=OSError("no network")):
            self.assertIsNone(research._ask("https://a.example.org/", "HEAD"))


DAY = 86400


class TestCleanup(Base):
    def setUp(self):
        super().setUp()
        self.handler = handler_for(TaskType.CLEANUP)
        d = self.d = self.tmp / "stuff"
        for subdirs in ("old", "data", "empty", "node_modules/pack", ".git"):
            (d / subdirs).mkdir(parents=True)
        (d / "old" / "copy.bak").write_text("old")
        (d / "data" / "big.bin").write_bytes(b"\0" * 5000)
        (d / "note.md").write_text("# Notes\nTODO: fix the title\nplain line\n")
        (d / "code.py").write_text("x = 1  # FIXME magic number\n")
        (d / ".DS_Store").write_text("x")
        (d / ".env").write_text("KEY=secretvalue  # TODO must not show up\n")
        (d / "node_modules" / "pack" / "huge.js").write_text("// TODO ignored\n" * 1000)
        (d / ".git" / "config").write_text("TODO ignored")
        old = time.time() - 400 * DAY
        os.utime(d / "old" / "copy.bak", (old, old))
        self.c = Task("Cleanup of stuff", TaskType.CLEANUP, "", folder=str(d), proactive=True)
        self.workcopy = prepare(self.c, self.cfg, False)
        self.w = self.workcopy.work
        self.prompt = self.handler.prompt(self.c, self.w)          # writes the inventory, takes the snapshot

    def check(self, text=GOOD_CLEANUP):
        if text is not None:
            (self.w / "CLEANUP.md").write_text(text)
        return self.handler.check(self.c, self.w, self.workcopy)

    def test_registry_and_prompt(self):
        self.assertEqual((self.handler.final_state_ok, self.handler.on_code), (State.DONE, False))
        self.assertIn("does not exist", self.handler.problems(Task("x", TaskType.CLEANUP, "clean up")))
        self.assertIn("does not exist", self.handler.problems(Task("x", TaskType.CLEANUP, "", folder="/nonexistent/x")))
        self.assertEqual(self.handler.problems(self.c), "")
        self.assertIn("INVENTORY.txt", self.prompt)
        self.assertIn(str(self.d), self.prompt)

    def test_inventory_content(self):
        inv = (self.w / "INVENTORY.txt").read_text()
        sections = {s.splitlines()[0]: s.splitlines()[1:] for s in inv.split("\n## ")[1:]}
        largest = sections["Largest files (first 30) (6)"]
        self.assertEqual(largest[0], "4.9 KB\tdata/big.bin")
        self.assertEqual(len(largest), 6)
        self.assertEqual(sections["Files not modified for more than 180 days (1)"][0], "400 days\told/copy.bak")
        self.assertEqual(sections["TODO/FIXME lines (path:line: text) (2)"][:2],
                         ["code.py:1: x = 1 # FIXME magic number", "note.md:2: TODO: fix the title"])
        self.assertEqual(sections["Empty folders (1)"][0], "empty")
        self.assertEqual(sections["Temporary or leftover files (*.bak, *.tmp, .DS_Store) (2)"][:2],
                         [".DS_Store", "old/copy.bak"])
        self.assertNotIn("secretvalue", inv)             # .env is listed by name, never opened
        self.assertNotIn("node_modules/", inv)
        self.assertNotIn(".git/", inv)

    def test_inventory_deterministic_and_limits(self):
        now = time.time()
        s1, t1 = inventory.inventory(self.d, now=now)
        s2, t2 = inventory.inventory(self.d, now=now)
        self.assertEqual(t1, t2)
        self.assertEqual(s1.truncated, "")
        self.assertIn("limit of 2 files", inventory.scan(self.d, file_max=2).truncated)
        self.assertIn("seconds", inventory.scan(self.d, limit_s=-1).truncated)
        with mock.patch.object(inventory, "LARGEST_FILES_N", 2):
            self.assertIn("(first 2) (2)", inventory.inventory_text(s1, now))

    def test_git_branches(self):
        r = self.repo()
        git(r, "branch", "already/merged")
        git(r, "checkout", "-q", "-b", "stale")
        (r / "x.txt").write_text("x")
        git(r, "add", ".")
        subprocess_env = {"GIT_COMMITTER_DATE": "2020-01-01T00:00:00", "GIT_AUTHOR_DATE": "2020-01-01T00:00:00"}
        with mock.patch.dict(os.environ, subprocess_env):
            git(r, "commit", "-q", "-m", "old")
        git(r, "checkout", "-q", "main")
        before = {p: p.stat().st_mtime_ns for p in (r / ".git").rglob("*") if p.is_file()}
        s, text = inventory.inventory(r)
        self.assertEqual(s.merged_branches, ["already/merged"])
        self.assertEqual([n for n, _ in s.stale_branches], ["stale"])
        self.assertIn("## Git branches already merged into the current branch (1)\nalready/merged", text)
        self.assertEqual(before, {p: p.stat().st_mtime_ns for p in (r / ".git").rglob("*") if p.is_file()})
        # a branch name in backticks is not an invented path
        c = Task("Repo cleanup", TaskType.CLEANUP, "", folder=str(r))
        workcopy = prepare(c, self.cfg, False)
        self.handler.prompt(c, workcopy.work)
        (workcopy.work / "CLEANUP.md").write_text(
            "# P\n- The branch `already/merged` is already merged into main and can be deleted.\n"
            "- The branch `stale` has been idle for years, worth a look.\n- `calc.py` has no documentation, it should be written.\n")
        ok, outcome = self.handler.check(c, workcopy.work, workcopy)
        self.assertTrue(ok, outcome)
        (workcopy.work / "CLEANUP.md").write_text("# P\n- The branch `never/existed` can be deleted right away.\n")
        self.assertIn("never/existed", self.handler.check(c, workcopy.work, workcopy)[1])

    def test_passes(self):
        ok, outcome = self.check()
        self.assertTrue(ok, outcome)
        self.assertIn("4 suggestions", outcome)
        self.assertIn("inspected folder intact", outcome)

    def test_invented_path(self):
        ok, outcome = self.check(GOOD_CLEANUP + "- `old/other.bak` — this one is an old copy too.\n")
        self.assertFalse(ok)
        self.assertIn("do not exist in the inspected folder: old/other.bak", outcome)
        for invented in ("ghost.tmp", "/etc/hosts", "../project", "~/Documents"):
            ok, outcome = self.check(GOOD_CLEANUP + f"- `{invented}` should be deleted right away.\n")
            self.assertFalse(ok, invented)
            self.assertIn(invented, outcome)

    def test_shortened_mentions_of_real_paths(self):
        """A real night: four good reports failed because the model named real files by their bare name,
        a remote branch, a wildcard or an extension."""
        for short in ("copy.bak", "old/copy.bak", "*.bak", ".bak", "old/"):
            ok, outcome = self.check(GOOD_CLEANUP + f"- `{short}` is an old copy and can go.\n")
            self.assertTrue(ok, f"{short}: {outcome}")
        for invented in ("other.bak", "*.zip", ".zip", "new/copy.bak"):
            ok, outcome = self.check(GOOD_CLEANUP + f"- `{invented}` is an old copy and can go.\n")
            self.assertFalse(ok, invented)

    def test_backticked_text_that_is_not_a_path(self):
        ok, outcome = self.check(GOOD_CLEANUP + "\nThe `TODO` items and version `v1.2` are not paths.\n")
        self.assertTrue(ok, outcome)
        self.assertTrue(looks_like_path("a/b") and looks_like_path("x.bak") and looks_like_path(".DS_Store"))
        self.assertFalse(looks_like_path("TODO") or looks_like_path("v1.2") or looks_like_path("rm -rf x"))
        self.assertEqual(inside("note.md:2", self.d), self.d / "note.md")
        self.assertEqual(inside(str(self.d / "empty") + "/", self.d), self.d / "empty")
        self.assertIsNone(inside("../project", self.d))

    def test_too_few_suggestions_or_no_reason(self):
        self.assertEqual(self.check(None), (False, "the file CLEANUP.md was not created"))
        ok, outcome = self.check("# P\n- `empty` is an empty folder.\n- `note.md` has an open TODO.\n")
        self.assertFalse(ok)
        self.assertIn("only 2 valid suggestions", outcome)
        ok, outcome = self.check("# P\n- `empty`\n- `note.md`\n- `code.py`\n- `data/big.bin` big\n")
        self.assertIn("only 0 valid suggestions", outcome)

    def test_folder_modified_deleted_or_with_new_files(self):
        # changes can only come from other programs (sandbox): reported, not a failure (decided 2026-12-09)
        (self.d / "note.md").write_text("changed")
        ok, outcome = self.check()
        self.assertTrue(ok)
        self.assertIn("1 modified (note.md)", outcome)

    def test_file_deleted(self):
        (self.d / ".git" / "config").unlink()        # the snapshot also covers what the inventory skips
        self.assertIn("1 deleted (.git/config)", self.check()[1])

    def test_file_created(self):
        (self.d / "empty" / "new.txt").write_text("x")
        self.assertIn("1 created (empty/new.txt)", self.check()[1])

    def test_snapshot_from_file_and_missing(self):
        """Another process (a restart between the harness and the check) finds the snapshot on disk."""
        f = self.w.parent / "work.snapshot.json"
        self.assertEqual(json.loads(f.read_text())["folder"], str(self.d))
        self.handler._state.clear()
        self.assertTrue(self.check()[0])
        self.handler._state.clear()
        f.unlink()
        self.assertIn("the snapshot of the folder taken before starting is missing", self.check()[1])

    def test_folder_containing_the_working_copy(self):
        """Inspecting a parent of our own working directory must not fail because of our own files."""
        c = Task("Cleanup of everything", TaskType.CLEANUP, "", folder=str(self.tmp))
        workcopy = prepare(c, self.cfg, False)
        self.handler.prompt(c, workcopy.work)
        self.assertNotIn("working/", (workcopy.work / "INVENTORY.txt").read_text())
        (workcopy.work / "CLEANUP.md").write_text(GOOD_CLEANUP.replace("`", "`stuff/", 1).replace(" `", " `stuff/")
                                               .replace("`stuff/stuff/", "`stuff/"))
        ok, outcome = self.handler.check(c, workcopy.work, workcopy)
        self.assertTrue(ok, outcome)

    @unittest.skipUnless(HAS_SANDBOX, "sandbox-exec not available")
    def test_run_done_and_invented_path(self):
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP})
        c = run_task(Task("Cleanup", TaskType.CLEANUP, "", folder=str(self.d)), self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual((c.state, c.attempts), (State.DONE, 1), c.outcome)
        self.assertTrue(Path(c.result).is_file())
        self.assertTrue((Path(c.result).parent / "INVENTORY.txt").is_file())
        self.fake("ok", {"CLEANUP.md": GOOD_CLEANUP.replace("old/copy.bak", "old/invented.bak")})
        c = run_task(Task("Cleanup", TaskType.CLEANUP, "", folder=str(self.d)), self.cfg, harness_cmd=FAKE_HARNESS)
        self.assertEqual(c.state, State.QUEUED)
        self.assertIn("old/invented.bak", c.outcome)


if __name__ == "__main__":
    unittest.main()
