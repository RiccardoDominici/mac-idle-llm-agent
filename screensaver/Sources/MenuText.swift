import Foundation

/// Texts of the menu bar menu: a headline saying what the agent is doing, and one plain line per
/// reason it is waiting. The agent writes its reasons for the log ("user active: last input 3 min ago
/// (30 min needed); paused after memory pressure (until 18:05)"); here they become sentences.
enum MenuText {
    static let appName = "Idle Agent"
    static var startNow: String { L("Start working now") }
    static var startNowTip: String {
        L("Start the next task right away, even if you are using the Mac. The safety checks (power, memory, heat) still apply.")
    }
    static var stopNow: String { L("Stop working") }
    static var stopNowTip: String {
        L("Stop the current task and free the memory. The agent stays off until you have been back at the Mac and left again.")
    }
    static var skipTonight: String { L("Skip tonight") }
    static var skipTonightTip: String { L("Don't start tonight. It turns itself off after this night.") }
    static var newTask: String { NewTaskText.menuItem }
    static var newTaskTip: String { L("Set up a task for the agent, step by step.") }
    static var openQueue: String { L("Open task queue in Notion") }
    static var neverFrozen: String { L("Apps that are never frozen…") }
    static var quit: String { L("Quit Idle Agent") }

    /// "Idle Agent · Waiting", "Idle Agent · Working", …
    static func headline(_ status: Status) -> String {
        switch status.phase {
        case .idle: return "\(appName) · " + (reasons(status.message).isEmpty ? L("Ready") : L("Waiting"))
        case .starting: return "\(appName) · " + L("Starting…")
        case .working: return "\(appName) · " + L("Working")
        case .stopping: return "\(appName) · " + L("Stopping…")
        }
    }

    /// Lines under the headline: the task while working, the reasons while waiting.
    static func details(_ status: Status, now: Date = Date()) -> [String] {
        var lines: [String] = []
        switch status.phase {
        case .working, .starting:
            if status.task != nil { lines.append(Strings.taskRow(status, now: now)) }
            if status.manual { lines.append(L("Started by hand (Start working now)")) }
        case .idle:
            let rs = reasons(status.message)
            lines += rs.isEmpty ? [L("Will start when you leave the Mac and a task is queued")] : rs
        case .stopping:
            break
        }
        if let frozen = Strings.frozenLine(status) { lines.append(frozen) }
        return lines
    }

    /// The agent's message split at "; ", each part made readable. Unknown parts are kept as they are.
    static func reasons(_ message: String) -> [String] {
        message.split(separator: ";")
            .map { $0.trimmingCharacters(in: .whitespaces) }
            .filter { !$0.isEmpty }
            .map(readable)
    }

    static func readable(_ reason: String) -> String {
        if reason.hasPrefix("user active") {
            let n = numbers(reason)
            let night = reason.contains("night:")
            guard n.count >= 2 else { return L("You are using the Mac") }
            return night
                ? L("You are using the Mac: it starts after %1$ld min without input at night (last input %2$ld min ago)", n[1], n[0])
                : L("You are using the Mac: it starts after %1$ld min without input (last input %2$ld min ago)", n[1], n[0])
        }
        if reason.hasPrefix("paused after memory pressure") {
            let until = reason.range(of: #"\d{1,2}:\d{2}"#, options: .regularExpression).map { String(reason[$0]) }
            return until.map { L("Resting after memory ran short, until %1$@", $0) } ?? L("Resting after memory ran short")
        }
        if reason.hasPrefix("stopped for tonight") {
            // "stopped for tonight: memory ran short 3 times in a row"
            guard let times = numbers(reason).first else {
                return L("Stopped for tonight: memory ran short again and again. It tries again after you have used the Mac")
            }
            return L("Stopped for tonight: memory ran short %1$ld times in a row. It tries again after you have used the Mac", times)
        }
        if reason.hasPrefix("swap too high") {
            let n = numbers(reason)
            guard n.count >= 2 else { return L("Memory is busy (swap too high)") }
            return L("Memory is busy: swap %1$.1f GB, limit %2$.1f GB", gb(n[0]), gb(n[1]))
        }
        switch reason {
        case "on battery power": return L("On battery: plug in the charger")
        case "power source unknown": return L("Power source unknown")
        case "Low Power Mode is on": return L("Low Power Mode is on")
        case "thermal alarm active": return L("The Mac is too hot")
        case "thermal state unknown": return L("Temperature unknown")
        case "swap unknown": return L("Memory state unknown")
        case "user idle time unknown": return L("Can't tell whether you are using the Mac")
        case "another llama-server is already running": return L("Another model server is running")
        case "'don't start tonight' is active": return L("Skipped tonight (Skip tonight is on)")
        case "stopped by hand (Stop now)": return L("Stopped by you: waits until you come back and leave again")
        default: return reason.prefix(1).uppercased() + reason.dropFirst()
        }
    }

    private static func numbers(_ text: String) -> [Int] {
        text.split(whereSeparator: { !$0.isNumber }).compactMap { Int($0) }
    }

    private static func gb(_ mb: Int) -> Double { Double(mb) / 1024 }
}
