import AppKit

/// "Restart agent": asks the agent to restart; when it refuses because it is busy, asks the user
/// whether to interrupt the running task and only then forces it.
@MainActor
enum AgentRestart {
    /// `completion(ok, message)` runs once, after the restart, the refusal or the failure.
    static func run(api: ApiClient, window: NSWindow?, completion: @escaping @MainActor (Bool, String) -> Void) {
        attempt(api: api, force: false) { ok, message, refusedBusy in
            guard !ok, refusedBusy else { return completion(ok, message) }
            let alert = NSAlert()
            alert.messageText = L("The agent is busy")
            alert.informativeText = message + "\n\n" + L("Restarting now interrupts what it is doing; the task goes back to the queue.")
            alert.addButton(withTitle: L("Restart Anyway")).hasDestructiveAction = true
            alert.addButton(withTitle: Strings.cancel)
            let decide: (NSApplication.ModalResponse) -> Void = { response in
                guard response == .alertFirstButtonReturn else { return completion(false, L("Not restarted: %1$@", message)) }
                attempt(api: api, force: true) { ok, message, _ in completion(ok, message) }
            }
            if let window { alert.beginSheetModal(for: window, completionHandler: decide) } else { decide(alert.runModal()) }
        }
    }

    private static func attempt(api: ApiClient, force: Bool,
                                completion: @escaping @MainActor (_ ok: Bool, _ message: String, _ refused: Bool) -> Void) {
        api.call("restart", input: ["force": force], timeout: 30) { result in
            switch result {
            case .success(let answer):
                // the contract allows a refusal as a normal answer with ok: false
                let ok = answer["ok"] as? Bool ?? true
                let message = answer.string("message")
                completion(ok, message.isEmpty ? (ok ? L("Agent restarted.") : L("The agent did not restart.")) : message, !ok && !force)
            case .failure(let failure):
                completion(false, failure.message, failure.kind == .rejected && !force)
            }
        }
    }
}
