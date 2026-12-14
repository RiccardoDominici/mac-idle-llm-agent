"""Which apps would be frozen: parsers, the never-freeze list and the selection, on fake process tables."""
import json
import tempfile
import unittest
from pathlib import Path

from idle_agent.config import Config
from idle_agent.freeze import never, select, snapshot
from tests.freeze_helpers import HOME, app, proc, snap

PS = """\
    1     0     0 Ss     12345 Fri Dec  4 11:27:40 2026 /sbin/launchd
 2484     1   501 S      16640 Fri Dec  4 11:28:30 2026 /Applications/Typist.app/Contents/MacOS/Typist
99788     1   501 S     115088 Fri Dec 11 09:48:19 2026 /Applications/Surf.app/Contents/MacOS/Surf
59032 99788   501 S     117488 Sat Dec 12 10:01:02 2026 /Applications/Surf.app/Contents/Frameworks/Helpers/Browser Helper (Renderer).app/Contents/MacOS/Browser Helper (Renderer)
 2825  2457   501 S      97728 Fri Dec  4 11:29:00 2026 routerd (v1.2.3)
 2828  2723   501 Z          0 Fri Dec  4 11:29:00 2026 <defunct>
 7000     1   501 T       2000 Fri Dec  4 11:29:00 2026 /usr/bin/less
"""

LSAPPINFO = """\
 1) "loginwindow" ASN:0x0-0x2002: 
    bundleID="com.apple.loginwindow"
    pid = 724 token=[sess=100015 pid=724 uid:0,0,4294967295 g:0,0 pV:1574] type="UIElement" flavor=3 Version="3109.2.5"
    checkin time = 2026/12/04 11:27:51
 2) "Surf" ASN:0x0-0x8008: 
    bundleID="com.example.surf"
    pid = 99788 token=[sess=100015 pid=99788 uid:501,501,501 g:20,20 pV:2445] type="Foreground" flavor=3
 3) "universalaccessd" ASN:0x0-0x9009: 
    bundleID=[ NULL ] 
    pid = 1050 token=[sess=100015 pid=1050 uid:501,501,501 g:20,20 pV:2445] !signalled type="BackgroundOnly" flavor=3
"""

ASSERTIONS = """\
Assertion status system-wide:
   PreventUserIdleSystemSleep     1
Listed by owning process:
   pid 99788(Surf): [0x0007673f0001a389] 00:00:04 NoIdleSleepAssertion named: "Playing audio"  
   pid 856(coreaudiod): [0x0007671f000196ef] 00:00:36 PreventUserIdleSystemSleep named: "com.apple.audio.x"  
	Created for PID: 99878. 
	Resources: audio-out BuiltInSpeakerDevice 
No kernel assertions.
"""


class TestParsers(unittest.TestCase):
    def test_ps_keeps_paths_with_spaces_and_drops_zombies(self):
        rows = snapshot.parse_ps(PS)
        self.assertEqual([p.pid for p in rows], [1, 2484, 99788, 59032, 2825, 7000])
        helper = rows[3]
        self.assertEqual((helper.ppid, helper.uid, helper.rss_kb), (99788, 501, 117488))
        self.assertEqual(helper.name, "Browser Helper (Renderer)")
        self.assertEqual(rows[0].start, "Fri Dec 4 11:27:40 2026")        # padding normalised
        self.assertEqual(rows[4].exe, "routerd (v1.2.3)")
        self.assertTrue(rows[5].stopped)
        self.assertIsNone(snapshot.parse_ps(None))

    def test_lsappinfo_types_by_pid(self):
        self.assertEqual(snapshot.parse_lsappinfo(LSAPPINFO),
                         {724: "UIElement", 99788: "Foreground", 1050: "BackgroundOnly"})
        self.assertIsNone(snapshot.parse_lsappinfo(None))

    def test_assertions_owner_and_created_for(self):
        self.assertEqual(snapshot.parse_assertions(ASSERTIONS), {99788, 856, 99878})
        self.assertIsNone(snapshot.parse_assertions(None))
        self.assertIsNone(snapshot.parse_assertions("pmset: command failed"))

    def test_bundle_of(self):
        roots = select.roots(HOME)
        self.assertEqual(select.bundle_of("/Applications/Docker.app/Contents/MacOS/Docker Desktop.app/Contents/MacOS/x", roots),
                         "/Applications/Docker.app")
        self.assertEqual(select.bundle_of(f"{HOME}/Applications/Mine.app/Contents/MacOS/Mine", roots),
                         f"{HOME}/Applications/Mine.app")
        self.assertEqual(select.bundle_of("/Applications/Utilities/Tool.app/Contents/MacOS/Tool", roots),
                         "/Applications/Utilities/Tool.app")
        for outside in ("/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder", "/usr/bin/python3",
                        "/Applications/loose-binary", f"{HOME}/Developer/x.app/Contents/MacOS/x", "claude"):
            self.assertIsNone(select.bundle_of(outside, roots), outside)


def plan(procs, rules=None, also=(), **kw):
    return select.plan(snap(procs, **kw), never.builtin_rules() if rules is None else rules, also)


def reasons(p):
    return {a.name: a.reason for a in p.excluded}


class TestSelection(unittest.TestCase):
    def test_a_foreground_app_is_frozen_whole_parents_first(self):
        procs = app("Notes2", 100, helpers=2) + [proc(150, "/Applications/Notes2.app/Contents/XPCServices/x.xpc/Contents/MacOS/x")]
        p = plan(procs, foreground=[100])
        self.assertEqual([a.name for a in p.freeze], ["Notes2"])
        self.assertEqual([x.pid for x in p.freeze[0].procs], [100, 150, 101, 102])     # launchd children, then helpers
        self.assertEqual(p.freeze[0].rss_kb, 4000)
        self.assertEqual(p.excluded, [])

    def test_only_app_bundles_of_the_user_are_candidates(self):
        procs = [proc(10, "/usr/sbin/cfprefsd"), proc(11, "/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder"),
                 proc(12, f"{HOME}/Developer/myproject/.venv/bin/python"), proc(13, "routerd (v1.2.3)"),
                 *app("RootTool", 20, uid=0)]
        p = plan(procs, foreground=[11, 20])
        self.assertEqual(p.freeze, [])
        self.assertEqual(reasons(p), {"RootTool": "not owned by the user"})

    def test_builtin_never_list(self):
        cases = {"Docker": "Docker, containers", "iTerm": "Terminal", "Ghostty": "Terminal", "Warp": "Terminal",
                 "WezTerm": "Terminal", "kitty": "Terminal", "Alacritty": "Terminal", "Terminal": "Terminal",
                 "Claude": "Claude", "Visual Studio Code": "Code editors", "Cursor": "Code editors",
                 "Zed": "Code editors", "1Password": "Password", "Bitwarden": "Password", "OrbStack": "Docker",
                 "IdleAgent": "mac-idle-llm-agent", "OpenCode": "OpenCode", "Macs Fan Control": "Fan control"}
        procs, pid = [], 1000
        for name in cases:
            procs += app(name, pid, helpers=1)
            pid += 10
        p = plan(procs, foreground=range(1000, pid, 10))
        self.assertEqual(p.freeze, [])
        got = reasons(p)
        for name, label in cases.items():
            self.assertIn(f"never-freeze list (builtin: {label}", got[name], name)

    def test_bundle_id_and_helper_names_match_too(self):
        procs = app("Whale", 100) + [proc(101, "/Applications/Whale.app/Contents/MacOS/qemu-system-aarch64", ppid=100)]
        self.assertIn("matched qemu-system-aarch64", reasons(plan(procs, foreground=[100]))["Whale"])
        p = plan(app("Renamed", 200), foreground=[200], bundle_ids={"/Applications/Renamed.app": "com.docker.docker"})
        self.assertIn("matched com.docker.docker", reasons(p)["Renamed"])

    def test_menu_bar_apps_stay_unless_named_in_freeze_also(self):
        procs = app("Tray", 100) + app("Typist", 200)
        p = plan(procs, background=[100, 200], also=["typist"])
        self.assertEqual([a.name for a in p.freeze], ["Typist"])
        self.assertIn("menu bar or background app", reasons(p)["Tray"])
        self.assertIn("not registered", reasons(plan(app("Ghost", 300)))["Ghost"])
        # freeze_also never beats the never list
        p = plan(app("Docker", 400), background=[400], also=["Docker"])
        self.assertIn("never-freeze list", reasons(p)["Docker"])

    def test_an_app_hosting_other_programs_is_left_alone(self):
        procs = app("Editor9", 100, helpers=1) + [proc(110, "/opt/homebrew/bin/node", ppid=101)]
        self.assertEqual(reasons(plan(procs, foreground=[100]))["Editor9"], "runs other programs: node")
        procs = app("Browser9", 200) + [proc(210, "/bin/zsh", ppid=200), proc(211, "/usr/bin/python3", ppid=210)]
        self.assertEqual(reasons(plan(procs, foreground=[200]))["Browser9"], "runs other programs: python3, zsh")

    def test_helpers_of_the_system_are_frozen_with_the_app_and_a_protected_programs_helper_keeps_running(self):
        helper = proc(210, "/System/Cryptexes/App/System/Library/CoreServices/Helper.app/Contents/MacOS/Helper", ppid=200)
        p = plan(app("Browser9", 200) + [helper], foreground=[200])
        self.assertEqual([x.pid for x in p.freeze[0].procs], [200, 210])
        native = proc(211, "/Applications/Claude.app/Contents/Helpers/chrome-native-host", ppid=200)
        grandchild = proc(212, "/Applications/Claude.app/Contents/Helpers/worker", ppid=211)
        p = plan(app("Browser9", 200, helpers=1) + [native, grandchild, helper], foreground=[200])
        # the browser is frozen; the helper of the protected program and what it started are not
        self.assertEqual([a.name for a in p.freeze], ["Browser9"])
        self.assertEqual([x.pid for x in p.freeze[0].procs], [200, 201, 210])
        self.assertEqual([x.pid for x in p.freeze[0].spared], [211, 212])
        self.assertNotIn(211, [x.pid for _, x in p.procs])
        # ...while a protected name inside the app's own bundle, or the app itself, still spares the whole app
        own = proc(213, "/Applications/Browser9.app/Contents/Helpers/claude", ppid=200)
        self.assertIn("builtin: Claude and Claude Code", reasons(plan(app("Browser9", 200) + [own], foreground=[200]))["Browser9"])
        # and the user can still protect the browser by name
        p = plan(app("Browser9", 200) + [native], rules=never.builtin_rules() + never.config_rules(["Browser9"]), foreground=[200])
        self.assertEqual(reasons(p)["Browser9"], "never-freeze list (config: Browser9)")

    def test_started_from_a_terminal_is_left_alone(self):
        procs = [proc(50, "/Applications/iTerm.app/Contents/MacOS/iTerm2"), proc(51, "-zsh", ppid=50),
                 *app("Viewer", 100, ppid=51)]
        got = reasons(plan(procs, foreground=[50, 100]))
        self.assertIn("never-freeze list", got["iTerm"])            # the shell inside it goes with it
        self.assertEqual(got["Viewer"], "not started by launchd (parent pid 51)")

    def test_event_taps_power_assertions_and_already_stopped(self):
        procs = app("Keys", 100, helpers=1) + app("Player", 200, helpers=1) + app("Paused", 300, stat="T") + app("Plain", 400)
        p = plan(procs, foreground=[100, 200, 300, 400], taps=[101], busy=[201])
        self.assertEqual([a.name for a in p.freeze], ["Plain"])
        got = reasons(p)
        self.assertIn("event tap", got["Keys"])
        self.assertIn("power assertion", got["Player"])
        self.assertEqual(got["Paused"], "already stopped by something else")

    def test_app_extensions_are_not_part_of_the_app(self):
        procs = app("Chat", 100) + [proc(120, "/Applications/Chat.app/Contents/PlugIns/Intents.appex/Contents/MacOS/Intents")]
        p = plan(procs, foreground=[100])
        self.assertEqual([x.pid for x in p.freeze[0].procs], [100])
        only_extension = plan(procs[1:], foreground=[])
        self.assertEqual((only_extension.freeze, only_extension.excluded), ([], []))

    def test_unknown_probes_block_everything(self):
        for field, word in (("app_types", "lsappinfo"), ("tap_pids", "event taps"), ("busy_pids", "pmset")):
            s = snap(app("Plain", 100), foreground=[100])
            setattr(s, field, None)
            p = select.plan(s, never.builtin_rules())
            self.assertIn(word, p.blocked)
            self.assertEqual(p.freeze, [])
            self.assertIn(word, reasons(p)["Plain"])

    def test_a_helper_from_another_apps_bundle_goes_with_the_app_that_runs_it(self):
        shared = proc(150, "/Applications/Beta.app/Contents/Helpers/host", ppid=100)
        p = plan(app("Alpha", 100) + app("Beta", 200) + [shared], foreground=[100, 200])
        self.assertEqual(sorted(x.pid for _, x in p.procs), [100, 150])
        self.assertEqual(reasons(p)["Beta"], "not started by launchd (parent pid 100)")

    def test_a_process_in_two_frozen_groups_is_listed_once(self):
        a, b = select.App("A", "/Applications/A.app", "", app("A", 100)), select.App("B", "/Applications/B.app", "", app("A", 100) + app("B", 200))
        self.assertEqual([x.pid for _, x in select.Plan(freeze=[a, b]).procs], [100, 200])


class TestNeverList(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())

    def write(self, text):
        (self.dir / never.APP_LIST_FILE).write_text(text)

    def test_config_patterns_names_bundle_ids_wildcards_and_paths(self):
        rules = never.config_rules(["spotify", "com.example.*", "*/myproject*/*", "  "])
        self.assertEqual([r.label for r in rules], ["spotify", "com.example.*", "*/myproject*/*"])
        self.assertTrue(rules[0].matches({"Spotify"}, set()))
        self.assertFalse(rules[0].matches({"Spotify Helper"}, set()))
        self.assertTrue(rules[1].matches({"com.example.app"}, set()))
        self.assertTrue(rules[2].matches(set(), {"/Users/x/Developer/myproject-next/.venv/bin/python"}))
        self.assertFalse(rules[2].matches({"myproject"}, set()))        # a path pattern is not compared with names
        p = plan(app("Spotify", 100) + app("Other", 200), rules=never.builtin_rules() + rules, foreground=[100, 200])
        self.assertEqual([a.name for a in p.freeze], ["Other"])
        self.assertEqual(reasons(p)["Spotify"], "never-freeze list (config: spotify)")

    def test_app_list_missing_file_is_empty(self):
        self.assertEqual(never.read_app_list(self.dir), [])

    def test_app_list_is_read_and_cleaned(self):
        self.write(json.dumps({"apps": [
            {"name": "Spotify", "bundle_id": "com.spotify.client", "path": "/Applications/Spotify.app"},
            {"name": " Notes ", "bundle_id": "", "path": ""}, {"name": "", "bundle_id": "", "path": ""},
            "not an object", {"name": 5, "path": "/Applications/Odd.app"}]}))
        with self.assertLogs("idle_agent.freeze.never", "WARNING"):
            entries = never.read_app_list(self.dir)
        self.assertEqual(entries, [
            {"name": "Spotify", "bundle_id": "com.spotify.client", "path": "/Applications/Spotify.app"},
            {"name": "Notes", "bundle_id": "", "path": ""},
            {"name": "", "bundle_id": "", "path": "/Applications/Odd.app"}])
        self.assertEqual([r.label for r in never.app_list_rules(entries)], ["Spotify", "Notes", "/Applications/Odd.app"])

    def test_invalid_app_list_is_an_empty_list_with_a_warning(self):
        for text in ("{not json", "[]", '{"apps": "Spotify"}', '{"other": []}'):
            self.write(text)
            with self.assertLogs("idle_agent.freeze.never", "WARNING"):
                self.assertEqual(never.read_app_list(self.dir), [], text)

    def test_app_list_entry_matches_when_any_field_matches(self):
        entry, = never.app_list_rules([{"name": "Terminal", "bundle_id": "com.apple.Terminal",
                                        "path": "/System/Applications/Utilities/Terminal.app"}])
        ours = dict(names={"Terminal"}, paths=set(), bundle_id="com.apple.Terminal",
                    bundle="/System/Applications/Utilities/Terminal.app")
        self.assertEqual(entry.match(**ours), "com.apple.Terminal")
        # the bundle id is unknown in the snapshot (Info.plist unreadable): the path still protects it
        self.assertTrue(entry.matches(**{**ours, "bundle_id": ""}))
        # moved and renamed on disk, same bundle id
        self.assertTrue(entry.matches(names={"Term"}, paths=set(), bundle_id="COM.APPLE.TERMINAL", bundle="/Applications/Term.app"))
        # only the name is left
        self.assertTrue(entry.matches(names={"terminal"}, paths=set(), bundle_id="", bundle="/Applications/Other/Terminal.app"))
        # a process running from inside the listed bundle
        self.assertTrue(entry.matches(names={"x"}, bundle_id="", bundle="/Applications/Host.app",
                                      paths={"/System/Applications/Utilities/Terminal.app/Contents/MacOS/helper"}))
        self.assertFalse(entry.matches(names={"Terminal2"}, paths={"/Applications/Terminal2.app/Contents/MacOS/Terminal2"},
                                       bundle_id="com.other", bundle="/Applications/Terminal2.app"))
        empty, = never.app_list_rules([{"name": "", "bundle_id": "com.x", "path": ""}])
        self.assertFalse(empty.matches(names={"", "X"}, paths=set(), bundle_id="", bundle=""))

    def test_a_listed_app_whose_bundle_id_is_unknown_in_the_snapshot_is_not_frozen(self):
        rules = never.app_list_rules([{"name": "Chat", "bundle_id": "net.chat", "path": "/Applications/Chat.app"}])
        p = select.plan(snap(app("Chat", 100, helpers=1) + app("Plain", 300), foreground=[100, 300], bundle_ids={}), rules)
        self.assertEqual([a.name for a in p.freeze], ["Plain"])
        self.assertIn("never-freeze list (app list: Chat)", reasons(p)["Chat"])

    def test_merge_order_and_sources_and_exclusion_of_the_whole_app(self):
        self.write(json.dumps({"apps": [{"name": "Chat", "bundle_id": "net.chat", "path": ""}]}))
        cfg = Config(data_dir=self.dir, freeze_never=["Mail*"])
        rules = never.all_rules(cfg)
        self.assertEqual([r.source for r in rules], ["builtin"] * len(never.BUILTIN) + ["config", "app list"])
        procs = app("Chat", 100, helpers=2) + app("Mailer", 200) + app("Plain", 300)
        p = select.plan(snap(procs, foreground=[100, 200, 300], bundle_ids={"/Applications/Chat.app": "net.chat"}), rules)
        self.assertEqual([a.name for a in p.freeze], ["Plain"])
        got = reasons(p)
        self.assertEqual(got["Chat"], "never-freeze list (app list: Chat), matched net.chat")
        self.assertEqual(len(p.excluded[0].procs), 3)               # with its helpers
        self.assertEqual(got["Mailer"], "never-freeze list (config: Mail*)")


if __name__ == "__main__":
    unittest.main()
