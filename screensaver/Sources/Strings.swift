import Foundation

/// User-visible texts shared by the screen saver and the menu bar.
enum Strings {
    static var title: String { L("Idle agent at work") }
    static var farewell: String { L("Stopping the agent and freeing memory…") }

    static func minutesElapsed(_ task: AgentTask, now: Date = Date()) -> Int? {
        guard let started = task.started else { return nil }
        return max(0, Int(now.timeIntervalSince(started) / 60))
    }

    static func duration(_ minutes: Int) -> String {
        minutes == 1 ? L("for 1 minute") : L("for %1$ld minutes", minutes)
    }

    /// "Title (type) · for N minutes"
    static func taskRow(_ status: Status, now: Date = Date()) -> String {
        guard let task = status.task else { return L("No task in progress") }
        var row = task.title.isEmpty ? L("Untitled task") : task.title
        if !task.type.isEmpty { row += " (\(task.type))" }
        if let m = minutesElapsed(task, now: now) { row += " · " + duration(m) }
        return row
    }

    static func sessionRow(_ status: Status) -> String {
        L("Session: %1$ld done, %2$ld failed", status.sessionDone, status.sessionFailed)
    }

    static func memoryRow(_ status: Status) -> String {
        switch (status.freeMemoryPct, status.swapMb) {
        case let (free?, swap?): return L("Free memory: %1$ld%% · swap %2$ld MB", free, swap)
        case let (free?, nil): return L("Free memory: %1$ld%% · swap —", free)
        case let (nil, swap?): return L("Free memory: — · swap %1$ld MB", swap)
        case (nil, nil): return L("Free memory: — · swap —")
        }
    }

    static func speedRow(_ status: Status) -> String {
        guard let v = status.tokensPerS else { return L("Speed: —") }
        return L("Speed: %1$.1f tokens/s", v)
    }

    static var openMainWindow: String { L("Settings…") }

    // MARK: - Apps that are never frozen

    static var neverFreezeMenuItem: String { L("Apps that are never frozen…") }
    static var neverFreezeExplanation: String {
        L("While the agent works, other apps are paused to free memory and resumed exactly as they were. Apps in this list are never paused.")
    }
    static var freezeOffNote: String { L("App freezing is off in the configuration (freeze_apps).") }
    static var yourApps: String { L("Your apps") }
    static var yourAppsEmpty: String { L("No apps yet. Click + to add one.") }
    static var addAppTooltip: String { L("Add an app…") }
    static var removeAppTooltip: String { L("Remove the selected apps") }
    static var saved: String { L("Saved") }
    static var notSaved: String { L("Could not save the list") }
    static var alwaysProtected: String { L("Always protected (built in / configuration)") }
    static var builtIn: String { L("built in") }
    static var fromConfiguration: String { L("configuration") }

    static var pickerTitle: String { L("Add apps that are never paused") }
    static var pickerSubtitle: String { L("Apps open right now. Select one or more.") }
    static var pickerSearch: String { L("Search") }
    static var pickerEmpty: String { L("No other apps are open.") }
    static var pickerNoMatch: String { L("No open app matches the search.") }
    static var chooseFromApplications: String { L("Choose from Applications…") }
    static var chooseApplicationsPrompt: String { L("Add") }
    static var chooseApplicationsMessage: String { L("Choose the apps that must never be paused.") }
    static var add: String { L("Add") }
    static var cancel: String { L("Cancel") }

    /// Info line in the menu while some apps are paused; nil when none is.
    static func frozenLine(_ status: Status) -> String? {
        guard let count = status.freeze?.frozen.count, count > 0 else { return nil }
        return count == 1 ? L("1 app frozen while the agent works") : L("%1$ld apps frozen while the agent works", count)
    }

}
