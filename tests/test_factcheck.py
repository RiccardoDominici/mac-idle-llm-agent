"""Fact check of memory notes: what is extracted, what is NOT (false positives), how it is verified."""
import datetime as dt
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from idle_agent.tasks import factcheck as fc


TEMPORARY_DEFAULT = fc.TEMPORARY


def fc_temporary_default():
    return TEMPORARY_DEFAULT


def tool(name):
    """A fixed set of "installed" tools, so the tests do not depend on this machine."""
    return name in {"git", "python3", "gh", "llama-server", "open", "make"}


class Tmp(unittest.TestCase):
    def setUp(self):
        # a made-up home folder: `~/…` in the sample notes points into it, never into the real one.
        # It sits under the system's temporary folder, where the fact check would not call a missing
        # file a failure (fc.TEMPORARY): that exception is switched off, and tested on its own.
        self.home = Path(tempfile.mkdtemp(prefix="idle-agent-test-home-")).resolve()
        self.addCleanup(shutil.rmtree, self.home, True)
        for p in (mock.patch.dict(os.environ, {"HOME": str(self.home)}), mock.patch.object(fc, "TEMPORARY", ())):
            p.start()
            self.addCleanup(p.stop)
        self.tmp = self.home / "work"
        self.tmp.mkdir()
        self.tilde = "~/work"
        (self.tmp / "proj" / "src").mkdir(parents=True)
        (self.tmp / "proj" / "src" / "app.py").write_text("x")
        (self.tmp / "With Space").mkdir()
        (self.tmp / "With Space" / "file.txt").write_text("x")

    def claims(self, text, **kw):
        kw.setdefault("tool", tool)
        return [(c.kind, c.text, c.result) for c in fc.claims_of("n.md", text, kw.pop("names", set()), **kw)]


class TestPaths(Tmp):
    def test_backticked_and_plain_paths_exist_or_not(self):
        text = (f"Code in `{self.tmp}/proj` and in {self.tilde}/proj/src/app.py. "
                f"The old copy was `{self.tilde}/gone` (see {self.tmp}/also-gone.txt).")
        self.assertEqual(self.claims(text), [
            ("path", f"{self.tmp}/proj", fc.OK), ("path", f"{self.tilde}/gone", fc.FAILED),
            ("path", f"{self.tilde}/proj/src/app.py", fc.OK), ("path", f"{self.tmp}/also-gone.txt", fc.FAILED)])

    def test_punctuation_line_numbers_and_trailing_slash(self):
        text = f"See {self.tilde}/proj/src/app.py:12, then `{self.tilde}/proj/src/`. Also ({self.tilde}/proj)."
        self.assertEqual({c[1:] for c in self.claims(text)},
                         {(f"{self.tilde}/proj/src/app.py", fc.OK), (f"{self.tilde}/proj/src", fc.OK),
                          (f"{self.tilde}/proj", fc.OK)})

    def test_a_span_may_be_a_path_with_spaces_or_a_command_line(self):
        self.assertEqual(self.claims(f"`{self.tilde}/With Space/file.txt`"),
                         [("path", f"{self.tilde}/With Space/file.txt", fc.OK)])
        self.assertEqual(self.claims(f"`{self.tilde}/proj/src/app.py --verbose out.txt`"),
                         [("path", f"{self.tilde}/proj/src/app.py", fc.OK)])
        self.assertEqual(self.claims(f"`{self.tilde}/gone.sh --now`"), [("path", f"{self.tilde}/gone.sh", fc.FAILED)])

    def test_a_name_cut_at_a_space_is_not_a_missing_path(self):
        self.assertEqual(self.claims(f"It is in {self.tilde}/With Space/file.txt today."), [])
        self.assertEqual(self.claims(f"`{self.tilde}/With Space/nothing here`"), [])

    def test_not_paths(self):
        for text in ("POST /v1/chat/completions and GET /health", "type /ship or /code-review to start",
                     "https://example.org/Users/somebody/file", "either/or, 24/7, and/or, w/o",
                     "`/v1/pages`", "a ratio of 3/4", "~ 20 minutes", "use ~/ as the base",
                     "//network/share", "key=/Users/x"):
            with self.subTest(text=text):
                self.assertEqual(self.claims(text), [])

    def test_wildcards_and_placeholders_are_skipped(self):
        for text in (f"`{self.tilde}/proj/*.py`", f"`{self.tilde}/<project>/notes`", f"`{self.tilde}/$NAME/x`",
                     f"{self.tilde}/projects/*/memory", f"`{self.tilde}/logs/YYYY-MM-DD.log`",
                     f"`{self.tilde}/path/to/file`", f"`{self.tilde}/{{a,b}}/x`", f"`{self.tilde}/a/.../b`"):
            with self.subTest(text=text):
                self.assertEqual(self.claims(text), [])

    def test_fenced_code_is_not_read(self):
        text = f"Notes.\n```sh\ncat {self.tilde}/gone\nmissing-tool --flag\n```\nEnd `{self.tilde}/proj`.\n"
        self.assertEqual(self.claims(text), [("path", f"{self.tilde}/proj", fc.OK)])

    def test_front_matter_is_not_read_for_claims(self):
        text = f"---\nname: x\ndescription: lives in {self.tilde}/gone\n---\nBody.\n"
        self.assertEqual(self.claims(text), [])

    def test_unverifiable_unmounted_volume_and_temporary_folder(self):
        self.assertEqual(fc.path_result("/Volumes/no-such-disk-xyz/file"), fc.UNVERIFIABLE)
        self.assertEqual(fc.path_result("/tmp/idle-agent-no-such-file-xyz"), fc.FAILED)      # exception off (setUp)
        with mock.patch.object(fc, "TEMPORARY", ("/tmp/", "/private/tmp/")):
            self.assertEqual(fc.path_result("/tmp/idle-agent-no-such-file-xyz"), fc.UNVERIFIABLE)
            self.assertEqual(fc.path_result("/private/tmp/idle-agent-no-such/deeper/file"), fc.UNVERIFIABLE)
            self.assertEqual(fc.path_result("/tmp"), fc.OK)
        self.assertIn("/private/var/folders/", fc_temporary_default())

    def test_unverifiable_without_permission(self):
        with mock.patch.object(os, "lstat", side_effect=PermissionError):
            self.assertEqual(fc.path_result(f"{self.tmp}/proj"), fc.UNVERIFIABLE)

    def test_each_claim_once(self):
        text = f"`{self.tilde}/gone` and again {self.tilde}/gone and `{self.tilde}/gone`."
        self.assertEqual(len(self.claims(text)), 1)


class TestRelativePaths(Tmp):
    """Only for a single-file source, against the project the file lives in."""

    def rel(self, text):
        return self.claims(text, project=self.tmp / "proj")

    def test_checked_when_the_first_part_is_a_folder_of_the_project(self):
        self.assertEqual(self.rel("Entry `src/app.py`, tests in `src/tests/`, see `src/old.py:3`."),
                         [("path", "src/app.py", fc.OK), ("path", "src/tests", fc.FAILED), ("path", "src/old.py", fc.FAILED)])

    def test_not_checked_otherwise(self):
        for text in ("`and/or`", "`lib/thing.py`", "`origin/main`", "`src/*.py`", "`src/<name>.py`",
                     "`app.py`", "`text/plain`", "`src/app.py --flag`"):
            with self.subTest(text=text):
                self.assertNotIn(fc.FAILED, [c[2] for c in self.rel(text)])

    def test_never_without_a_project(self):
        self.assertEqual(self.claims("`src/nothing.py`"), [])


class TestLinks(Tmp):
    def test_wiki_links_resolve_by_file_name_or_front_matter_name(self):
        notes = {"mac_limits.md": "---\nname: Mac limits\n---\nx", "sub/atlas.md": "x", "plain.md": "---\nname: other-name\n---\n"}
        names = fc.link_names(notes)
        text = ("[[mac-limits]] [[Mac Limits]] [[mac_limits.md]] [[atlas]] [[sub/atlas]] [[other-name]] "
                "[[plain|shown text]] [[plain#section]] [[nowhere]]")
        results = dict((c[1], c[2]) for c in self.claims(text, names=names))
        self.assertEqual(results.pop("[[nowhere]]"), fc.FAILED)
        self.assertEqual(set(results.values()), {fc.OK})
        self.assertEqual(len(results), 7)

    def test_not_links(self):
        for text in ("if [[ -f x ]]; then", "`[[not-a-note]]` in backticks is code", "[[ $a == b ]]", "matrix [[1, 2], [3, 4]]"):
            with self.subTest(text=text):
                self.assertEqual([c for c in self.claims(text, names={"x"}) if c[2] == fc.FAILED], [])

    def test_wiki_links_can_be_switched_off(self):
        self.assertEqual(self.claims("[[nowhere]]", wiki_links=False), [])

    def test_relative_markdown_links(self):
        d = self.tmp / "proj"
        text = ("[app](src/app.py) [gone](src/gone.md) [site](https://example.org/x.md) [top](#heading) "
                "[mail](mailto:a@b.c) ![image](missing.png) [anchor](src/app.py#L3)")
        self.assertEqual(self.claims(text, note_dir=d), [("link", "src/app.py", fc.OK), ("link", "src/gone.md", fc.FAILED)])


class TestCommands(Tmp):
    def test_installed_tool_followed_by_something(self):
        self.assertEqual(self.claims("Run `gh pr create`, then `python3 -m pytest -q` and `$ git status`."),
                         [("command", "gh", fc.OK), ("command", "python3", fc.OK), ("command", "git", fc.OK)])

    def test_missing_tool_only_when_clearly_a_command_line(self):
        self.assertEqual(self.claims("Start it with `oldtool --serve` or `$ gone-cli run`."),
                         [("command", "oldtool", fc.FAILED), ("command", "gone-cli", fc.FAILED)])

    def test_not_commands(self):
        for text in ("`proactive_max_per_night`", "`write_approval`", "`Needs review`", "`main`", "`open`",
                     "`some-identifier`", "`name: value`", "`drama-3 model`", "`fish-audio voice`", "`true`",
                     "`cd ~/x && make`", "`export FOO=1`", "`until grep -q x log; do sleep 1; done`",
                     "`notes.md --all`", "`sudo oldtool --x`", "`FOO=1 oldtool --x`", "`./run.sh --fast`",
                     "`llama-server`", "`unknown subcommand here`", "`-m 4`", "`Config.load --x`"):
            with self.subTest(text=text):
                self.assertEqual(self.claims(text), [])

    def test_extra_directories_are_searched(self):
        d = self.tmp / "bin"
        d.mkdir()
        exe = d / "idle-agent-test-tool"
        exe.write_text("#!/bin/sh\n")
        exe.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": "/usr/bin:/bin"}):
            self.assertFalse(fc.find_tool("idle-agent-test-tool"))
            with mock.patch.object(fc, "EXTRA_PATH", (str(d),)):
                self.assertTrue(fc.find_tool("idle-agent-test-tool"))

    def test_python_is_python3(self):
        with mock.patch.object(fc.shutil, "which", side_effect=lambda n, path=None: "/usr/bin/python3" if n == "python3" else None):
            self.assertTrue(fc.find_tool("python"))
            self.assertFalse(fc.find_tool("ruby"))


class TestAge(unittest.TestCase):
    NOW = dt.datetime(2026, 12, 11, 12, 0)

    def age(self, text, days_old):
        mtime = (self.NOW - dt.timedelta(days=days_old)).timestamp()
        return [(c.text, c.result, c.detail) for c in fc.age_claims("n.md", text, mtime, self.NOW, 90)]

    def test_file_age(self):
        self.assertEqual(self.age("x", 100), [("last modified 2026-09-02", fc.OLD, "100 days ago")])
        self.assertEqual(self.age("x", 10)[0][1], fc.RECENT)

    def test_newest_written_date(self):
        got = self.age("Decided on 2026-01-10, confirmed 2026-03-01. Version 2026-13-45 and 2027-05-05 ignored.", 1)
        self.assertEqual(got[1], ("newest date written in it 2026-03-01", fc.OLD, "285 days ago"))
        self.assertEqual(self.age("topped up 2026-11-30", 1)[1][1], fc.RECENT)

    def test_age_is_not_counted_as_a_check(self):
        claims = fc.age_claims("n.md", "2020-01-01", 0.0, self.NOW, 90)
        self.assertEqual(fc.counts(claims), {"checked": 0, "failed": 0, "unverifiable": 0, "old_notes": 1})
        self.assertEqual(fc.failures(claims), [])


class TestSourceAndReport(Tmp):
    def setUp(self):
        super().setUp()
        self.notes = self.tmp / "memory"
        self.notes.mkdir()
        (self.notes / "MEMORY.md").write_text("- [a](a.md)\n- [lost](lost.md)\n")
        (self.notes / "a.md").write_text(f"---\nname: a\n---\nIn `{self.tilde}/proj`, was `{self.tilde}/gone`. "
                                         "[[b]] [[c]]. Run `oldtool --x`. Disk /Volumes/no-such-disk-xyz/data.\n")
        (self.notes / "b.md").write_text("Nothing to check here.\n")
        self.claims_ = fc.check_source(self.notes, ["MEMORY.md", "a.md", "b.md"], tool=tool)

    def test_counts(self):
        self.assertEqual(fc.counts(self.claims_), {"checked": 7, "failed": 4, "unverifiable": 1, "old_notes": 0})
        self.assertEqual([(c.note, c.kind, c.text) for c in fc.failures(self.claims_)],
                         [("MEMORY.md", "link", "lost.md"), ("a.md", "path", f"{self.tilde}/gone"),
                          ("a.md", "command", "oldtool"), ("a.md", "link", "[[c]]")])

    def test_report_has_numbers_and_lines_ready_to_copy(self):
        text = fc.report(self.claims_)
        for expected in ("- Checked: 7", "- Failed: 4", "- Could not be verified: 1",
                         "- `MEMORY.md`: link `lost.md` — the linked file does not exist",
                         f"- `a.md`: path `{self.tilde}/gone` — does not exist",
                         "- `a.md`: command `oldtool` — not installed on this Mac",
                         "- `a.md`: link [[c]] — matches no note", "### `a.md`", "unverifiable"):
            self.assertIn(expected, text)

    def test_json_round_trip(self):
        self.assertEqual(fc.from_json(fc.to_json(self.claims_)), self.claims_)

    def test_notes_are_only_read(self):
        before = {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.notes.iterdir()}
        fc.check_source(self.notes, ["MEMORY.md", "a.md", "b.md"], tool=tool)
        self.assertEqual(before, {p: (p.read_bytes(), p.stat().st_mtime_ns) for p in self.notes.iterdir()})

    def test_nothing_to_check(self):
        text = fc.report(fc.check_source(self.notes, ["b.md"], tool=tool))
        self.assertIn("- Checked: 0", text)
        self.assertIn("- none", text)


if __name__ == "__main__":
    unittest.main()
