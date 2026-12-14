import Foundation

/// `--selftest-never-freeze DIR`: exercises NeverFreezeStore in DIR (add, dedup, remove, reload, JSON shape).
/// Prints one line per check; the process exits 0 if all pass, 1 otherwise.
enum NeverFreezeSelfTest {
    static func run(directory: URL) -> Bool {
        var failures = 0
        func check(_ name: String, _ ok: Bool) {
            print((ok ? "ok    " : "FAIL  ") + name)
            if !ok { failures += 1 }
        }
        let fm = FileManager.default
        let file = directory.appendingPathComponent(NeverFreezeStore.fileName)
        try? fm.removeItem(at: file)

        func onDisk() -> [[String: String]]? {
            guard let json = JSONValue.object(at: file), json.count == 1 else { return nil }
            return json["apps"] as? [[String: String]]
        }

        let store = NeverFreezeStore(directory: directory)
        check("starts empty when the file is missing", store.apps.isEmpty)
        check("opening the store does not create the file", !fm.fileExists(atPath: file.path))

        let spotify = NeverFreezeEntry(name: "Spotify", bundleID: "com.spotify.client", path: "/Applications/Spotify.app")
        let notes = NeverFreezeEntry(name: "Notes", bundleID: "com.apple.Notes", path: "/System/Applications/Notes.app")
        check("add returns true", store.add([spotify, notes]))
        check("two apps listed, sorted by name", store.apps.map(\.name) == ["Notes", "Spotify"])
        check("file has the contract shape",
              onDisk() == [["name": "Notes", "bundle_id": "com.apple.Notes", "path": "/System/Applications/Notes.app"],
                           ["name": "Spotify", "bundle_id": "com.spotify.client", "path": "/Applications/Spotify.app"]])

        store.add([NeverFreezeEntry(name: "Spotify 2", bundleID: "COM.spotify.client", path: "/elsewhere/Spotify.app")])
        check("duplicate by bundle id is ignored", store.apps.count == 2)
        store.add([NeverFreezeEntry(name: "Other name", path: "/Applications/Spotify.app")])
        check("duplicate by path (no bundle id) is ignored", store.apps.count == 2)
        store.add([NeverFreezeEntry(name: "spotify")])
        check("duplicate by name (no bundle id, no path) is ignored", store.apps.count == 2)

        store.add([NeverFreezeEntry(name: "My Tool"), NeverFreezeEntry(name: "my tool"),
                   NeverFreezeEntry(name: "Script", path: "/Users/me/Apps/Script.app")])
        check("name-only and path-only entries are added once", store.apps.map(\.name) == ["My Tool", "Notes", "Script", "Spotify"])
        check("empty fields are written as empty strings",
              onDisk()?.first == ["name": "My Tool", "bundle_id": "", "path": ""])

        let reloaded = NeverFreezeStore(directory: directory)
        check("a new store reads the same list from disk", reloaded.apps == store.apps)

        check("remove returns true", store.remove([NeverFreezeEntry(name: "x", bundleID: "com.spotify.client")]))
        check("removed by bundle id", store.apps.map(\.name) == ["My Tool", "Notes", "Script"])
        store.remove([NeverFreezeEntry(name: "MY TOOL"), NeverFreezeEntry(name: "not listed")])
        check("removed by name, unknown entries ignored", store.apps.map(\.name) == ["Notes", "Script"])
        check("file follows removals", onDisk()?.map { $0["name"] ?? "" } == ["Notes", "Script"])
        store.remove(store.apps)
        check("removing everything leaves an empty list on disk", onDisk()?.isEmpty == true)

        let leftovers = (try? fm.contentsOfDirectory(atPath: directory.path))?.filter { $0.hasSuffix(".tmp") } ?? ["?"]
        check("no temp file left behind", leftovers.isEmpty)

        try? Data(#"{"apps": ["Mail", {"path": "/Applications/Xcode.app"}, {"bundle_id": "a.b"}, 7, {"name": " "}, "mail"]}"#.utf8)
            .write(to: file)
        store.reload()
        check("tolerant reading of hand-edited files", store.apps.map(\.name) == ["a.b", "Mail", "Xcode"])
        try? Data("not json".utf8).write(to: file)
        store.reload()
        check("corrupt file reads as empty", store.apps.isEmpty)
        check("adding after a corrupt file rewrites it", store.add([spotify]) && onDisk()?.count == 1)

        let demo = NeverFreezeStore(directory: directory.appendingPathComponent("demo"), simulated: true)
        demo.add([spotify])
        check("demo mode keeps the list in memory and writes nothing",
              demo.apps == [spotify] && !fm.fileExists(atPath: demo.file.path))

        let readOnly = NeverFreezeStore(directory: URL(fileURLWithPath: "/dev/null/nowhere"))
        check("a failed save returns false and leaves the list unchanged",
              !readOnly.add([spotify]) && readOnly.apps.isEmpty)

        let notesApp = NeverFreezeEntry(bundleURL: URL(fileURLWithPath: "/System/Applications/Notes.app"))
        check("an .app bundle gives name, bundle id (from Info.plist) and path", notesApp == notes)

        try? fm.removeItem(at: file)
        print(failures == 0 ? "never-freeze self-test: all checks passed" : "never-freeze self-test: \(failures) check(s) FAILED")
        return failures == 0
    }
}
