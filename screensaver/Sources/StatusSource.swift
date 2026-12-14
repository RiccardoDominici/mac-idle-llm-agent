import Foundation

/// Where the status comes from: the file written by the agent, or a simulation (--demo).
protocol StatusSource {
    func read() -> Status
}

struct FileStatusSource: StatusSource {
    let path: URL
    /// If > 0, a status not updated for more than this many seconds counts as idle
    /// (agent died without cleaning up). 0 = check disabled.
    var expiryS: Double = 0

    func read() -> Status {
        guard let json = JSONValue.object(at: path) else { return .empty }
        return Status(json: json).expiring(after: expiryS)
    }
}

/// Fake status, always in phase "working", with numbers that move a little. Does not touch the disk.
struct DemoStatusSource: StatusSource {
    let startedAt = Date()

    func read() -> Status {
        let elapsed = Date().timeIntervalSince(startedAt)
        var s = Status()
        s.phase = .working
        s.task = AgentTask(title: "Write tests for the queue module",
                           type: "tests",
                           started: startedAt.addingTimeInterval(-23 * 60))
        s.sessionDone = 3
        s.sessionFailed = 1
        s.freeMemoryPct = 34 + Int(elapsed) % 5
        s.swapMb = 120
        s.tokensPerS = 17.5 + Double(Int(elapsed) % 7) / 10
        s.message = L("Demo mode: no agent is really working.")
        s.updated = Date()
        var freeze = FreezeStatus()
        freeze.enabled = true
        freeze.builtinNever = ["Docker", "Terminal", "iTerm2", "Finder", "Idle Agent"]
        freeze.configNever = ["Music"]
        freeze.frozen = ["Safari", "Mail", "Slack"]
        s.freeze = freeze
        return s
    }
}
