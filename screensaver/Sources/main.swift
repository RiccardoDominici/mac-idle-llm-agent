import AppKit

@MainActor
func start() -> Never {
    let environment = ProcessInfo.processInfo.environment
    let configuration = Configuration(arguments: CommandLine.arguments, environment: environment)

    // The selftests compare texts with English: they do not depend on the language of the Mac.
    if configuration.selfTestNeverFreeze != nil || configuration.selfTestApi != nil || configuration.selfTestWizard {
        Localization.forceEnglish = true
    }

    if let directory = configuration.selfTestNeverFreeze {
        guard !directory.isEmpty else {
            Log.write("usage: IdleAgent --selftest-never-freeze DIR")
            exit(2)
        }
        let url = URL(fileURLWithPath: (directory as NSString).expandingTildeInPath)
        exit(NeverFreezeSelfTest.run(directory: url) ? 0 : 1)
    }

    if let script = configuration.selfTestApi {
        guard !script.isEmpty else {
            Log.write("usage: IdleAgent --selftest-api SCRIPT")
            exit(2)
        }
        exit(ApiSelfTest.run(script: (script as NSString).expandingTildeInPath) ? 0 : 1)
    }

    if configuration.selfTestWizard {
        exit(NewTaskWizardSelfTest.run() ? 0 : 1)
    }

    if let directory = configuration.previewWizard {
        guard !directory.isEmpty else {
            Log.write("usage: IdleAgent --preview-wizard DIR")
            exit(2)
        }
        exit(NewTaskWizardPreview.run(directory: (directory as NSString).expandingTildeInPath) ? 0 : 1)
    }

    if let path = configuration.previewPath {
        // Without an explicit IDLE_AGENT_DATA_DIR the preview uses the demo status.
        let fromFile = !configuration.demo && environment["IDLE_AGENT_DATA_DIR"] != nil
        let status = fromFile ? FileStatusSource(path: configuration.statusFile).read() : DemoStatusSource().read()
        let ok = Preview.write(status: status, farewell: configuration.previewFarewell, path: path)
        if ok { print(path) }
        exit(ok ? 0 : 1)
    }

    let app = NSApplication.shared
    let delegate = AppDelegate(configuration: configuration)
    app.delegate = delegate
    app.setActivationPolicy(.accessory)   // menu bar only, no Dock icon
    app.mainMenu = MainMenu.make()        // never shown: gives the windows ⌘W, ⌘V, ⌘A…
    switch configuration.appearance {
    case "dark": app.appearance = NSAppearance(named: .darkAqua)
    case "light": app.appearance = NSAppearance(named: .aqua)
    default: break
    }
    app.run()
    exit(0)
}

MainActor.assumeIsolated { start() }
