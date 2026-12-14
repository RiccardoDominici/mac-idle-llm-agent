import Foundation

/// Control files in the data directory (contract: docs/contract.md):
/// STOP_NOW (stop now and stay stopped), DONT_START (do not start tonight), START_NOW (work now).
/// The one place of the app that asks the agent to start or stop: the menu, the window and the
/// screen saver all come here. Plain files, written at once, so that stopping the agent when the
/// user comes back never waits for (or depends on) the agent's command.
/// The requests return false when the file could not be written.
/// In demo mode nothing is written; DONT_START is kept in memory only.
final class ControlFiles {
    let directory: URL
    let simulated: Bool
    private var dontStartSimulated = false

    init(directory: URL, simulated: Bool) {
        self.directory = directory
        self.simulated = simulated
    }

    private var stopFile: URL { directory.appendingPathComponent("STOP_NOW") }
    private var dontStartFile: URL { directory.appendingPathComponent("DONT_START") }
    private var startFile: URL { directory.appendingPathComponent("START_NOW") }

    /// "Stop now": creates STOP_NOW and removes START_NOW.
    @discardableResult
    func stopNow() -> Bool {
        guard !simulated else { Log.write("demo: STOP_NOW not created"); return true }
        try? FileManager.default.removeItem(at: startFile)
        return create(stopFile)
    }

    /// "Start now": creates START_NOW and removes STOP_NOW. Work continues even with the user at the Mac,
    /// until the queue is empty (the agent removes the file).
    @discardableResult
    func startNow() -> Bool {
        guard !simulated else { Log.write("demo: START_NOW not created"); return true }
        try? FileManager.default.removeItem(at: stopFile)
        return create(startFile)
    }

    var startRequested: Bool {
        !simulated && FileManager.default.fileExists(atPath: startFile.path)
    }

    var dontStart: Bool {
        simulated ? dontStartSimulated : FileManager.default.fileExists(atPath: dontStartFile.path)
    }

    @discardableResult
    func setDontStart(_ active: Bool) -> Bool {
        guard !simulated else { dontStartSimulated = active; return true }
        if active { return create(dontStartFile) }
        try? FileManager.default.removeItem(at: dontStartFile)
        return !FileManager.default.fileExists(atPath: dontStartFile.path)
    }

    /// An existing file is left as it is: its age counts (the expiry of START_NOW and DONT_START).
    private func create(_ file: URL) -> Bool {
        let fm = FileManager.default
        try? fm.createDirectory(at: directory, withIntermediateDirectories: true)
        if !fm.fileExists(atPath: file.path) {
            let text = ISODate.write(Date()) + "\n"
            if !fm.createFile(atPath: file.path, contents: text.data(using: .utf8)) {
                Log.write("could not create \(file.path)")
                return false
            }
        }
        Log.write("created \(file.lastPathComponent)")
        return true
    }
}
