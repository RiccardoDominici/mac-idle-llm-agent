import AppKit

/// `--preview-wizard DIR`: every page of the New Task wizard as a PNG, in light and in dark, with the
/// states worth looking at (nothing chosen, a wrong folder, the agent's refusal). The pages are driven
/// through the wizard's own methods on the demo answers; no window is shown and nothing is clicked.
@MainActor
enum NewTaskWizardPreview {
    private typealias Scene = (name: String, type: String?, arrange: (NewTaskWizard) -> Void)

    /// The folders the scenes pretend to find: the previews must not depend on what is on this disk.
    private static let probe = FolderProbe(
        kind: { ["~/code/sample-project": .folder, "~/notes": .folder][$0] ?? .missing },
        insideGit: { $0 == "~/code/sample-project" })

    private static let genericInstructions = """
        Build a command-line tool that checks the links of every Markdown file in a folder.

        Done when:
        - `linkcheck DIR` lists each broken link with file and line;
        - it exits 1 when a link is broken, 0 otherwise.

        How to test: unit tests with pytest on a sample folder; run them and report the result.
        """

    private static let scenes: [Scene] = [
        ("1-type-nothing-picked", nil, { _ in }),
        ("1-type-picked", "generic", { _ in }),
        ("2-folder-required-empty", "tests", { $0.advance() }),
        ("2-folder-required-not-git", "tests", { $0.advance(); $0.edit { $0.folder = "~/notes" } }),
        ("2-folder-required-ok", "tests", { $0.advance(); $0.edit { $0.folder = "~/code/sample-project" } }),
        ("2-folder-optional-undecided", "generic", { $0.advance() }),
        ("2-folder-optional-empty", "generic", { $0.advance(); $0.edit { $0.start = .empty } }),
        ("2-folder-optional-copy-missing", "generic", { $0.advance(); $0.edit { $0.start = .copy; $0.folder = "~/code/nowhere" } }),
        ("3-instructions-empty", "generic", { $0.edit { $0.start = .empty }; $0.go(to: .instructions) }),
        ("3-instructions-too-short", "research", { $0.advance(); $0.edit { $0.instructions = "Rust?" } }),
        ("3-instructions-no-test-tip", "generic", {
            $0.edit { $0.start = .empty; $0.instructions = "Build a command-line tool that lists broken links in Markdown files." }
            $0.go(to: .instructions)
        }),
        ("3-instructions-filled", "generic", { $0.edit { $0.start = .empty; $0.instructions = genericInstructions }; $0.go(to: .instructions) }),
        ("3-instructions-optional", "cleanup", { $0.edit { $0.folder = "~/notes" }; $0.go(to: .instructions) }),
        ("4-title-priority", "generic", { $0.edit { $0.start = .empty; $0.instructions = genericInstructions }; $0.go(to: .details) }),
        ("4-title-missing", "generic", {
            $0.edit { $0.start = .empty; $0.instructions = genericInstructions }
            $0.go(to: .details)
            $0.edit { $0.title = ""; $0.priority = .high }
        }),
        ("5-review", "tests", {
            $0.edit {
                $0.folder = "~/code/sample-project"
                $0.instructions = "Cover add, cancel and review in queue/local.py, including the error cases.\ntest_command: python3 -m pytest -q tests"
                $0.priority = .high
            }
            $0.go(to: .details)
            $0.go(to: .review)
        }),
        ("5-review-generic", "generic", {
            $0.edit { $0.start = .empty; $0.instructions = genericInstructions }
            $0.go(to: .details)
            $0.go(to: .review)
        }),
        ("5-review-refused", "memory", {
            $0.edit { $0.folder = "~/notes" }
            $0.go(to: .details)
            $0.go(to: .review)
            $0.show(submitFailure: ApiFailure(kind: .rejected,
                message: "This task could not start: there are no Markdown notes in ~/notes: nothing to consolidate.", field: "folder"))
        }),
    ]

    /// The Queue as it opens, to look at the New Task… button: the way into the wizard.
    private static func entryPoint(directory: String) -> Bool {
        var ok = true
        for dark in [false, true] {
            let configuration = Configuration(arguments: ["", "--demo-api"], environment: [:])
            let context = AppContext(
                api: ApiClient(backend: DemoApiBackend()), configuration: configuration,
                controls: ControlFiles(directory: configuration.dataDirectory, simulated: true),
                neverFreeze: NeverFreezeStore(directory: configuration.dataDirectory, simulated: true))
            let queue = QueueSection(context: context)
            _ = queue.view
            queue.sectionDidAppear()
            RunLoop.main.run(until: Date().addingTimeInterval(0.4))     // the demo's answer arrives on the main run loop
            queue.sectionDidDisappear()
            let path = "\(directory)/0-queue-entry-point-\(dark ? "dark" : "light").png"
            let written = Preview.write(view: queue.view, size: NSSize(width: 760, height: 560), dark: dark, path: path, backdrop: true)
            print((written ? "" : "FAILED ") + path)
            ok = ok && written
        }
        return ok
    }

    static func run(directory: String) -> Bool {
        _ = NSApplication.shared
        guard case .success(let answer) = ApiClient.interpret(DemoApiBackend().run(arguments: ["types"], stdin: nil, timeout: 5),
                                                              command: "types", timeout: 5) else { return false }
        let types = answer.objects("types").map(TaskTypeInfo.init(json:))
        var ok = entryPoint(directory: directory)
        for scene in scenes {
            for dark in [false, true] {
                let wizard = NewTaskWizard(api: ApiClient(backend: DemoApiBackend()), initialType: scene.type)
                wizard.context.probe = probe
                wizard.load(types: types)
                scene.arrange(wizard)
                wizard.content.drawsBackground = true
                let path = "\(directory)/\(scene.name)-\(dark ? "dark" : "light").png"
                let written = Preview.write(view: wizard.content, size: NewTaskWizardChrome.size, dark: dark, path: path)
                print((written ? "" : "FAILED ") + path)
                ok = ok && written
            }
        }
        return ok
    }
}
