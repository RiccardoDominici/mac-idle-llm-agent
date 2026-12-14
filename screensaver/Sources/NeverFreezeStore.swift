import Foundation

/// One app the agent must never pause. `bundleID` and `path` may be empty.
struct NeverFreezeEntry: Equatable {
    var name: String
    var bundleID: String
    var path: String

    init(name: String, bundleID: String = "", path: String = "") {
        self.name = name
        self.bundleID = bundleID
        self.path = path
    }

    /// Tolerant reading: an object with `name`, `bundle_id`, `path` (any may be missing), or a bare name.
    init?(json: Any) {
        if let text = json as? String {
            self.init(name: text)
        } else if let object = json as? JSONObject {
            self.init(name: object.string("name"), bundleID: object.string("bundle_id"), path: object.string("path"))
        } else {
            return nil
        }
        name = name.trimmingCharacters(in: .whitespacesAndNewlines)
        if name.isEmpty {
            name = path.isEmpty ? bundleID : Self.name(fromPath: path)
        }
        if name.isEmpty { return nil }
    }

    var json: [String: String] { ["name": name, "bundle_id": bundleID, "path": path] }

    /// "/Applications/Spotify.app" → "Spotify"
    static func name(fromPath path: String) -> String {
        ((path as NSString).lastPathComponent as NSString).deletingPathExtension
    }

    /// Same app: by bundle id when both have one, else by path when both have one, else by name.
    func isSameApp(as other: NeverFreezeEntry) -> Bool {
        if !bundleID.isEmpty, !other.bundleID.isEmpty {
            return bundleID.caseInsensitiveCompare(other.bundleID) == .orderedSame
        }
        if !path.isEmpty, !other.path.isEmpty {
            return Self.normalized(path) == Self.normalized(other.path)
        }
        return name.caseInsensitiveCompare(other.name) == .orderedSame
    }

    private static func normalized(_ path: String) -> String {
        (path as NSString).standardizingPath.lowercased()
    }
}

/// `<data_dir>/freeze-never.json` (contract: docs/contract.md): the user's list of apps that are never
/// paused. Written only by this app, atomically (temp file + rename); the agent only reads it.
/// The file is written only when the user changes the list, never on launch.
/// In demo mode nothing is read or written: the list lives in memory only.
final class NeverFreezeStore {
    static let fileName = "freeze-never.json"

    let file: URL
    let simulated: Bool
    private(set) var apps: [NeverFreezeEntry] = []

    init(directory: URL, simulated: Bool = false) {
        self.file = directory.appendingPathComponent(Self.fileName)
        self.simulated = simulated
        reload()
    }

    /// Reads the file again. Missing or unreadable file: empty list.
    func reload() {
        guard !simulated else { return }
        guard FileManager.default.fileExists(atPath: file.path) else { apps = []; return }
        guard let json = JSONValue.object(at: file) else {
            Log.write("\(file.lastPathComponent) is not valid JSON: starting from an empty list")
            apps = []
            return
        }
        var read: [NeverFreezeEntry] = []
        for item in json["apps"] as? [Any] ?? [] {
            guard let entry = NeverFreezeEntry(json: item) else { continue }
            if !read.contains(where: { $0.isSameApp(as: entry) }) { read.append(entry) }
        }
        apps = Self.sorted(read)
    }

    func contains(_ entry: NeverFreezeEntry) -> Bool {
        apps.contains { $0.isSameApp(as: entry) }
    }

    /// Adds the entries that are not listed yet and saves. Returns false only if saving failed.
    @discardableResult
    func add(_ entries: [NeverFreezeEntry]) -> Bool {
        var list = apps
        for entry in entries where !entry.name.isEmpty {
            if !list.contains(where: { $0.isSameApp(as: entry) }) { list.append(entry) }
        }
        return replace(with: Self.sorted(list))
    }

    /// Removes the entries (matched like duplicates) and saves. Returns false only if saving failed.
    @discardableResult
    func remove(_ entries: [NeverFreezeEntry]) -> Bool {
        replace(with: apps.filter { app in !entries.contains { $0.isSameApp(as: app) } })
    }

    private func replace(with list: [NeverFreezeEntry]) -> Bool {
        guard list != apps else { return true }
        guard simulated || write(list) else { return false }
        apps = list
        return true
    }

    private static func sorted(_ list: [NeverFreezeEntry]) -> [NeverFreezeEntry] {
        list.sorted { $0.name.localizedCaseInsensitiveCompare($1.name) == .orderedAscending }
    }

    /// Temp file in the same folder, then rename(2): the agent never sees a half-written file.
    private func write(_ list: [NeverFreezeEntry]) -> Bool {
        let directory = file.deletingLastPathComponent()
        let temp = directory.appendingPathComponent(".\(Self.fileName).\(ProcessInfo.processInfo.processIdentifier).tmp")
        do {
            try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
            guard var data = JSONValue.data(["apps": list.map(\.json)], pretty: true) else {
                throw NSError(domain: NSCocoaErrorDomain, code: NSFileWriteUnknownError)
            }
            data.append(0x0A)
            try data.write(to: temp)
            guard rename(temp.path, file.path) == 0 else {
                throw NSError(domain: NSPOSIXErrorDomain, code: Int(errno))
            }
            Log.write("saved \(file.lastPathComponent) (\(list.count) app(s))")
            return true
        } catch {
            try? FileManager.default.removeItem(at: temp)
            Log.write("could not save \(file.path): \(error.localizedDescription)")
            return false
        }
    }
}
