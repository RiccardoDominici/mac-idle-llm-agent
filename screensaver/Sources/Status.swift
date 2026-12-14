import Foundation

/// Agent phases, exactly as written in status.json (docs/contract.md).
enum Phase: String {
    case idle, starting, working, stopping

    /// Phases in which the screen saver may appear.
    var coversScreen: Bool { self == .working || self == .starting }

    var title: String {
        switch self {
        case .idle: return L("Idle")
        case .starting: return L("Starting…")
        case .working: return L("Working")
        case .stopping: return L("Stopping…")
        }
    }
}

struct AgentTask {
    var title: String
    var type: String
    var started: Date?
}

/// Read-only copy of status.json. Every field may be missing or null: reading never fails,
/// at worst it returns the empty status (idle).
struct Status {
    var phase: Phase = .idle
    var task: AgentTask?
    var sessionDone = 0
    var sessionFailed = 0
    var freeMemoryPct: Int?
    var swapMb: Int?
    var tokensPerS: Double?
    var message = ""
    var manual = false           // started with "Start now": the screen saver must not stop it
    var queueURL = ""
    var updated: Date?
    var freeze: FreezeStatus?    // nil: the agent is older than the app-freeze feature

    static let empty = Status()

    init() {}

    init(json: JSONObject) {
        phase = Phase(rawValue: json.string("phase")) ?? .idle
        if let t = json["task"] as? JSONObject {
            task = AgentTask(title: t.string("title"), type: t.string("type"), started: ISODate.read(t["started"]))
        }
        let session = json.object("session")
        sessionDone = session.int("done") ?? 0
        sessionFailed = session.int("failed") ?? 0
        let memory = json.object("memory")
        freeMemoryPct = memory.int("free_pct")
        swapMb = memory.int("swap_mb")
        tokensPerS = JSONValue.double(json["tokens_per_s"])
        message = json.string("message")
        manual = json.bool("manual")
        queueURL = json.string("queue_url")
        updated = ISODate.read(json["updated"])
        freeze = (json["freeze"] as? JSONObject).map(FreezeStatus.init(json:))
    }

    /// Where "Open queue" goes; nil when the agent reports no usable URL.
    var queueLink: URL? { URL(string: queueURL).flatMap { $0.scheme == nil ? nil : $0 } }

    /// A status that says "working" but was not updated for more than `seconds` counts as idle: the
    /// agent died without cleaning up. 0 = no check.
    func expiring(after seconds: Double, now: Date = Date()) -> Status {
        guard seconds > 0, phase != .idle, let updated, now.timeIntervalSince(updated) > seconds else { return self }
        var status = self
        status.phase = .idle
        status.message = L("Status not updated: agent stopped?")
        return status
    }
}

/// The `freeze` key of status.json: while the agent works it pauses the user's apps to free memory.
struct FreezeStatus: Equatable {
    var enabled = false
    var builtinNever: [String] = []   // never paused: built into the agent
    var configNever: [String] = []    // never paused: from the agent's configuration
    var frozen: [String] = []         // paused right now

    init() {}

    init(json: JSONObject) {
        enabled = json.bool("enabled")
        builtinNever = Self.names(json["builtin_never"])
        configNever = Self.names(json["config_never"])
        frozen = Self.names(json["frozen"])
    }

    /// Entries may be plain names or objects like those of freeze-never.json.
    private static func names(_ value: Any?) -> [String] {
        (value as? [Any] ?? []).compactMap { NeverFreezeEntry(json: $0)?.name }
    }
}

/// ISO-8601 dates as Python writes them (`isoformat(timespec="seconds")`, e.g. 2026-12-09T03:10:00+00:00),
/// tolerant of fractional seconds.
enum ISODate {
    private static let plain: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime]
        return f
    }()
    private static let fractional: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()

    static func read(_ value: Any?) -> Date? {
        guard let s = value as? String else { return nil }
        return plain.date(from: s) ?? fractional.date(from: s)
    }

    static func write(_ date: Date) -> String { plain.string(from: date) }
}
