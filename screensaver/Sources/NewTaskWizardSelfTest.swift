import AppKit

/// Wraps a backend and remembers what was asked of it; can refuse the next `add` as the agent would.
final class RecordingApiBackend: ApiBackend, @unchecked Sendable {
    private let inner: ApiBackend
    private let lock = NSLock()
    private var recorded: [(command: String, input: JSONObject)] = []
    private var refusal: (message: String, field: String)?

    var summary: String { "recording " + inner.summary }

    init(_ inner: ApiBackend) { self.inner = inner }

    func inputs(of command: String) -> [JSONObject] {
        lock.lock(); defer { lock.unlock() }
        return recorded.filter { $0.command == command }.map(\.input)
    }

    func refuseNextAdd(_ message: String, field: String) {
        lock.lock(); defer { lock.unlock() }
        refusal = (message, field)
    }

    func run(arguments: [String], stdin: Data?, timeout: TimeInterval) -> ApiRawResult {
        lock.lock()
        let command = arguments.first ?? ""
        recorded.append((command, stdin.flatMap(JSONValue.object(from:)) ?? [:]))
        let refused = command == "add" ? refusal : nil
        if refused != nil { refusal = nil }
        lock.unlock()
        if let refused {
            var result = ApiRawResult()
            result.stdout = JSONValue.data(["error": refused.message, "field": refused.field]) ?? Data()
            result.exitCode = 1
            return result
        }
        return inner.run(arguments: arguments, stdin: stdin, timeout: timeout)
    }
}

/// `--selftest-wizard`: walks the New Task wizard on the demo answers, through the same methods the
/// buttons call, and checks that every page stops an incomplete task and that Add Task sends all five
/// fields. Folders are real ones, in a temporary directory. No window is shown. Exits 0 or 1.
@MainActor
enum NewTaskWizardSelfTest {
    static func run() -> Bool {
        _ = NSApplication.shared
        var failures = 0
        func check(_ name: String, _ ok: Bool) {
            print((ok ? "ok    " : "FAIL  ") + name)
            if !ok { failures += 1 }
        }
        /// Lets the answers of the API arrive: they are delivered on the main run loop.
        func wait(_ what: String, until done: () -> Bool) {
            let deadline = Date().addingTimeInterval(5)
            while !done(), Date() < deadline { RunLoop.main.run(until: Date().addingTimeInterval(0.02)) }
            if !done() { check("in time: \(what)", false) }
        }

        let files = FileManager.default
        let root = files.temporaryDirectory.appendingPathComponent("idle-agent-wizard-\(ProcessInfo.processInfo.processIdentifier)")
        defer { try? files.removeItem(at: root) }
        let plain = root.appendingPathComponent("plain"), repo = root.appendingPathComponent("repo")
        let note = root.appendingPathComponent("note.md"), text = root.appendingPathComponent("note.txt")
        do {
            for folder in [plain, repo.appendingPathComponent(".git"), repo.appendingPathComponent("src")] {
                try files.createDirectory(at: folder, withIntermediateDirectories: true)
            }
            try Data("# A note\n".utf8).write(to: note)
            try Data("a note\n".utf8).write(to: text)
        } catch {
            check("temporary folders created", false)
            return false
        }

        let backend = RecordingApiBackend(DemoApiBackend())
        func open(_ type: String? = nil) -> NewTaskWizard {
            let wizard = NewTaskWizard(api: ApiClient(backend: backend), initialType: type)
            wizard.loadTypes()
            wait("types loaded") { wizard.context.typesLoaded }
            return wizard
        }

        // 1. generic, from an empty folder, all the way to the queue
        var wizard = open()
        var finished: [String?] = []
        wizard.onFinish = { finished.append($0) }
        let names = wizard.context.types.map(\.name)
        check("the kinds the user may add are offered, not the agent's own",
              names.sorted() == ["cleanup", "docs", "generic", "memory", "research", "tests"])
        check("every kind has a label, guidance and an example",
              wizard.context.types.allSatisfy { !$0.label.isEmpty && !$0.instructionsHelp.isEmpty && !$0.instructionsExample.isEmpty })
        check("nothing picked: Next is off and the hint says why",
              wizard.step == .type && !wizard.canAdvance && wizard.problem == NewTaskText.pickType && !wizard.advance() && wizard.step == .type)
        check("five steps before a kind is picked", wizard.steps.count == 5)
        wizard.edit { $0.type = wizard.context.types.first { $0.name == "generic" } }
        check("generic picked: on to the folder", wizard.advance() && wizard.step == .folder && wizard.steps.count == 5)
        check("generic: empty or copy must be chosen outright", !wizard.canAdvance && wizard.problem == NewTaskText.pickStart)
        wizard.edit { $0.start = .copy }
        check("copy without a folder is stopped", !wizard.canAdvance && wizard.problem == NewTaskText.folderMissing)
        wizard.edit { $0.folder = root.appendingPathComponent("nowhere").path }
        check("copy of a folder that does not exist is stopped", !wizard.advance() && wizard.problem == NewTaskText.pathNotFound)
        wizard.edit { $0.folder = text.path }
        check("copy of a file is stopped", !wizard.canAdvance && wizard.problem == NewTaskText.fileNotFolder)
        wizard.edit { $0.folder = plain.path }
        check("copy of an existing folder (no git needed) may go on", wizard.canAdvance)
        wizard.edit { $0.start = .empty }
        check("empty folder may go on, with the typed path kept aside", wizard.canAdvance && wizard.draft.folder == plain.path)
        check("on to the instructions", wizard.advance() && wizard.step == .instructions)
        check("empty instructions are stopped", !wizard.advance() && wizard.problem == NewTaskText.instructionsMissing(wizard.draft.type!))
        wizard.edit { $0.instructions = "  A tool " }
        check("two words are stopped as too short", !wizard.canAdvance && wizard.problem == NewTaskText.instructionsTooShort(words: 3))
        let instructions = "Build a tool that lists the broken links of a folder of Markdown files.\nHow to test: pytest on a sample folder."
        wizard.edit { $0.instructions = instructions }
        check("real instructions may go on", wizard.canAdvance && wizard.advance() && wizard.step == .details)
        check("the title is suggested from the instructions",
              wizard.draft.title == "Build a tool that lists the broken links of a folder of…" && wizard.canAdvance)
        wizard.back()
        wizard.edit { $0.instructions = "Make a link checker for Markdown.\nHow to test: pytest." }
        wizard.advance()
        check("the suggestion follows the instructions while the title is untouched", wizard.draft.title == "Make a link checker for Markdown")
        wizard.edit { $0.title = "   " }
        check("an empty title is stopped", !wizard.advance() && wizard.problem == NewTaskText.titleMissing && wizard.step == .details)
        wizard.edit { $0.title = "Link checker"; $0.titleEdited = true; $0.priority = .high }
        wizard.back()
        wizard.edit { $0.instructions = instructions }
        wizard.advance()
        check("a title the user wrote is not replaced", wizard.draft.title == "Link checker")
        check("on to the summary", wizard.advance() && wizard.step == .review && wizard.canAdvance)
        backend.refuseNextAdd("This task could not start: the queue is closed.", field: "instructions")
        wizard.advance()
        wait("refusal shown") { wizard.context.submitError != nil }
        check("a refusal stays on the summary, with the agent's words",
              wizard.step == .review && !wizard.isFinished && finished.isEmpty && wizard.canAdvance
                  && wizard.context.submitError?.message == "This task could not start: the queue is closed.")
        wizard.advance()
        wait("task added") { wizard.isFinished }
        let sent = backend.inputs(of: "add").last ?? [:]
        check("Add Task sends title, type, instructions, folder and priority",
              sent.count == 5 && sent.string("title") == "Link checker" && sent.string("type") == "generic"
                  && sent.string("instructions") == instructions && sent["folder"] as? String == "" && sent.string("priority") == "high")
        check("the wizard ends once, with the new task's id", finished.count == 1 && finished.first??.isEmpty == false)
        if case .success(let answer) = ApiClient.interpret(backend.run(arguments: ["tasks"], stdin: nil, timeout: 5), command: "tasks", timeout: 5) {
            let added = answer.objects("tasks").first { $0.string("id") == wizard.createdID }
            check("the task is in the queue as entered", added?.string("title") == "Link checker" && added?.string("state") == "Queued")
        } else {
            check("the task is in the queue as entered", false)
        }

        // 2. generic from a copy sends the folder
        wizard = open("generic")
        wizard.advance()
        wizard.edit { $0.start = .copy; $0.folder = " \(plain.path) " }
        wizard.advance()
        wizard.edit { $0.instructions = instructions }
        wizard.advance(); wizard.advance(); wizard.advance()
        wait("copy added") { wizard.isFinished }
        check("generic from a copy sends the folder, trimmed", backend.inputs(of: "add").last?.string("folder") == plain.path)

        // 3. tests: a git repository, and instructions besides the test command
        wizard = open("tests")
        check("the launch flag's kind is preselected", wizard.draft.type?.name == "tests" && wizard.canAdvance)
        wizard.advance()
        check("a required folder cannot be skipped", wizard.step == .folder && !wizard.canAdvance && wizard.problem == NewTaskText.folderMissing)
        wizard.edit { $0.folder = plain.path }
        check("a folder outside git is stopped for a kind that works on a branch", !wizard.advance() && wizard.problem == NewTaskText.notGit)
        wizard.edit { $0.folder = repo.appendingPathComponent("src").path }
        check("a folder inside a git repository may go on", wizard.advance() && wizard.step == .instructions)
        wizard.edit { $0.instructions = "test_command: python3 -m pytest -q" }
        check("a test command alone is not instructions", !wizard.canAdvance)
        wizard.edit { $0.instructions = "Cover queue/local.py\ntest_command: python3 -m pytest -q" }
        check("a module and a test command may go on", wizard.advance() && wizard.step == .details)
        check("the title is suggested from the kind and the folder", wizard.draft.title == "Write missing tests: src")
        wizard.advance(); wizard.advance()
        wait("tests added") { wizard.isFinished }
        let tests = backend.inputs(of: "add").last ?? [:]
        check("tests sends the folder and the whole instructions",
              tests.string("folder") == repo.appendingPathComponent("src").path && tests.string("instructions").contains("test_command:")
                  && tests.string("priority") == "normal")

        // 4. research has no folder page; memory takes one Markdown file; cleanup needs no instructions
        wizard = open("research")
        check("research: four steps, no folder", wizard.steps == [.type, .instructions, .details, .review] && wizard.advance() && wizard.step == .instructions)
        wizard.edit { $0.folder = plain.path; $0.instructions = "Which static site generators build incrementally?" }
        wizard.advance(); wizard.advance(); wizard.advance()
        wait("research added") { wizard.isFinished }
        check("research never sends a folder", backend.inputs(of: "add").last?["folder"] as? String == "")
        wizard = open("memory")
        wizard.advance()
        wizard.edit { $0.folder = text.path }
        check("memory: a file that is not Markdown is stopped", wizard.problem == NewTaskText.fileNotMarkdown)
        wizard.edit { $0.folder = note.path }
        check("memory: one Markdown file may go on", wizard.advance() && wizard.step == .instructions)
        check("memory: the instructions may stay empty", wizard.canAdvance)
        wizard.go(to: .review)
        check("no jumping to the summary over a page that is not complete", wizard.step == .instructions)
        wizard.advance()
        check("optional instructions: on to the title, suggested from the file", wizard.step == .details && wizard.draft.title == "Check and tidy notes: note.md")
        wizard.cancel()
        check("Cancel ends the wizard without a task", wizard.isFinished && wizard.createdID == nil)
        check("a cancelled wizard added nothing", backend.inputs(of: "add").count == 5)

        // 5. keys the instructions' text view would keep for itself
        wizard = open("research")
        wizard.advance()
        let page = NewTaskInstructionsStep(context: wizard.context)
        let editor = NSTextView()
        check("Return in the instructions stays a new line", !page.textView(editor, doCommandBy: #selector(NSResponder.insertNewline(_:))) && !wizard.isFinished)
        check("Esc in the instructions cancels the wizard",
              page.textView(editor, doCommandBy: #selector(NSResponder.cancelOperation(_:))) && wizard.isFinished && wizard.createdID == nil)

        print(failures == 0 ? "wizard self-test: all checks passed" : "wizard self-test: \(failures) check(s) FAILED")
        return failures == 0
    }
}
