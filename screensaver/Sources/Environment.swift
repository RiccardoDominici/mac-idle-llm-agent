import CoreGraphics
import Foundation

/// Settings read from command-line arguments and environment variables.
struct Configuration {
    var demo = false
    var previewPath: String?        // --snapshot PATH
    var previewFarewell = false     // --farewell: the preview shows the stop message
    var selfTestNeverFreeze: String?    // --selftest-never-freeze DIR
    var selfTestApi: String?            // --selftest-api SCRIPT
    var selfTestWizard = false          // --selftest-wizard: walks the New Task wizard on canned answers
    var previewWizard: String?          // --preview-wizard DIR: every page of the wizard as PNG files
    // Flags used to check the windows by hand or in screenshots.
    var appearance: String?             // --appearance dark|light: this app only, not the system
    var demoApi = false                 // --demo-api: canned answers instead of the agent's command; implies --demo
    var openSection: String?            // --open SECTION: opens the main window on that section at launch
    var uiState: [String] = []          // --ui-state a,b=c: states of the main window reached without clicking
    var cliPath: String                 // IDLE_AGENT_CLI: the agent's command
    /// Launch states that save something (`validation`, `apply`) run only on canned answers, or when
    /// IDLE_AGENT_UI_WRITES=1 says the command points at a scratch configuration.
    var scriptedWrites = false
    var dataDirectory: URL
    var inactivityThresholdS: Double = 60
    var statusExpiryS: Double = 180 // the agent refreshes status.json at least every 30 s (heartbeat)

    var statusFile: URL { dataDirectory.appendingPathComponent("status.json") }

    init(arguments: [String], environment: [String: String]) {
        let fallback = ("~/.local/share/mac-idle-llm-agent" as NSString).expandingTildeInPath
        let chosen = environment["IDLE_AGENT_DATA_DIR"].flatMap { $0.isEmpty ? nil : $0 } ?? fallback
        dataDirectory = URL(fileURLWithPath: (chosen as NSString).expandingTildeInPath)
        let cli = environment["IDLE_AGENT_CLI"].flatMap { $0.isEmpty ? nil : $0 } ?? "~/.local/bin/idle-agent"
        cliPath = (cli as NSString).expandingTildeInPath
        scriptedWrites = environment["IDLE_AGENT_UI_WRITES"] == "1"
        if let s = environment["IDLE_AGENT_INACTIVITY_S"], let v = Double(s), v >= 1 { inactivityThresholdS = v }
        if let s = environment["IDLE_AGENT_EXPIRY_S"], let v = Double(s), v >= 0 { statusExpiryS = v }

        var i = 1
        while i < arguments.count {
            switch arguments[i] {
            case "--demo": demo = true
            case "--farewell": previewFarewell = true
            case "--snapshot":
                i += 1
                if i < arguments.count { previewPath = arguments[i] }
            case "--selftest-never-freeze":
                i += 1
                selfTestNeverFreeze = i < arguments.count ? arguments[i] : ""
            case "--demo-api":
                demoApi = true
                demo = true     // nothing of the real data directory is read or written either
                scriptedWrites = true
            case "--open":
                i += 1
                if i < arguments.count { openSection = arguments[i] }
            case "--ui-state":
                i += 1
                if i < arguments.count { uiState += arguments[i].split(separator: ",").map(String.init) }
            case "--selftest-api":
                i += 1
                selfTestApi = i < arguments.count ? arguments[i] : ""
            case "--selftest-wizard": selfTestWizard = true
            case "--preview-wizard":
                i += 1
                previewWizard = i < arguments.count ? arguments[i] : ""
            case "--appearance":
                i += 1
                if i < arguments.count { appearance = arguments[i] }
            default: break
            }
            i += 1
        }
    }
}

/// Seconds since the last user input (mouse or keyboard). Needs no permissions.
enum Idleness {
    static func seconds() -> Double {
        // kCGAnyInputEventType = ~0
        guard let anyEvent = CGEventType(rawValue: ~0) else { return 0 }
        return CGEventSource.secondsSinceLastEventType(.combinedSessionState, eventType: anyEvent)
    }
}

/// Diagnostic lines on stderr (visible when the binary is launched from a terminal).
enum Log {
    static func write(_ text: String) {
        FileHandle.standardError.write("[idle-agent] \(text)\n".data(using: .utf8)!)
    }
}
