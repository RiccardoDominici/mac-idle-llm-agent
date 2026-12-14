import AppKit

/// The app's language: the Mac's (the default) or one picked in the app. A pick is the app's own
/// `AppleLanguages` preference, the same one System Settings › Language & Region › Applications
/// writes, so the two always agree. AppKit reads it at launch: a change applies after a relaunch.
@MainActor
enum LanguageSetting {
    private static let key = "AppleLanguages"
    /// The launchd job that keeps the app running (launchd/io.github.mac-idle-llm-agent.app.plist.tmpl).
    private static let jobLabel = "io.github.mac-idle-llm-agent.app"

    /// The languages the app is translated into, English first, then by their own name.
    static var available: [String] {
        let codes = Bundle.main.localizations.filter { $0 != "Base" }
        return codes.sorted { a, b in
            a == "en" ? true : b == "en" ? false : name(of: a).localizedCompare(name(of: b)) == .orderedAscending
        }
    }

    /// The language picked in the app, nil when it follows the Mac.
    static var chosen: String? {
        guard let list = UserDefaults.standard.persistentDomain(forName: Bundle.main.bundleIdentifier ?? "")?[key]
                as? [String], let first = list.first else { return nil }
        return available.first { first == $0 || first.hasPrefix($0 + "-") }
    }

    /// The language the app shows when it follows the Mac: the first of the Mac's languages it has.
    static var system: String {
        let mac = UserDefaults.standard.persistentDomain(forName: UserDefaults.globalDomain)?[key] as? [String] ?? []
        return Bundle.preferredLocalizations(from: available, forPreferences: mac).first ?? "en"
    }

    /// The language the app shows now.
    static var current: String { Bundle.main.preferredLocalizations.first ?? "en" }

    /// A language's name in that language: "Italiano", "Deutsch".
    static func name(of code: String) -> String {
        let name = Locale(identifier: code).localizedString(forLanguageCode: code) ?? code
        return name.prefix(1).uppercased() + name.dropFirst()
    }

    static func choose(_ code: String?) {
        if let code { UserDefaults.standard.set([code], forKey: key) } else { UserDefaults.standard.removeObject(forKey: key) }
        UserDefaults.standard.synchronize()
    }

    /// Quits and starts again: through launchd when it keeps the app running, otherwise with `open`.
    static func relaunch() {
        let underLaunchd = ProcessInfo.processInfo.environment["XPC_SERVICE_NAME"] == jobLabel
        let command = underLaunchd
            ? "/bin/launchctl kickstart -k gui/\(getuid())/\(jobLabel)"
            : "sleep 1; /usr/bin/open -n \"\(Bundle.main.bundlePath)\""
        let process = Process()
        process.executableURL = URL(fileURLWithPath: "/bin/sh")
        process.arguments = ["-c", command]
        try? process.run()
        if !underLaunchd { NSApp.terminate(nil) }
    }
}

/// "Language: [System (Italiano) ▾]" with a note and Relaunch once the pick differs from what is shown.
@MainActor
final class LanguagePicker: NSObject {
    let view: NSStackView
    private let popup = NSPopUpButton(frame: .zero, pullsDown: false)
    private let note = UI.text(secondary: true, small: true)
    private lazy var relaunchButton = UI.button(L("Relaunch Idle Agent"), self, #selector(relaunch))
    private let shownAtLaunch = LanguageSetting.current

    override init() {
        view = UI.column([])
        super.init()
        popup.addItem(withTitle: L("Same as the Mac (%1$@)", LanguageSetting.name(of: LanguageSetting.system)))
        popup.lastItem?.representedObject = nil
        popup.menu?.addItem(.separator())
        for code in LanguageSetting.available {
            popup.addItem(withTitle: LanguageSetting.name(of: code))
            popup.lastItem?.representedObject = code
        }
        if let chosen = LanguageSetting.chosen, let index = popup.itemArray.firstIndex(where: { $0.representedObject as? String == chosen }) {
            popup.selectItem(at: index)
        } else {
            popup.selectItem(at: 0)
        }
        popup.target = self
        popup.action = #selector(changed)
        view.addArrangedSubview(UI.row([UI.label(L("Language")), popup]))
        view.addArrangedSubview(UI.row([note, relaunchButton]))
        update()
    }

    @objc private func changed() {
        LanguageSetting.choose(popup.selectedItem?.representedObject as? String)
        update()
    }

    private func update() {
        let picked = (popup.selectedItem?.representedObject as? String) ?? LanguageSetting.system
        let pending = picked != shownAtLaunch
        note.stringValue = pending ? L("The new language applies after a relaunch.") : ""
        note.isHidden = !pending
        relaunchButton.isHidden = !pending
    }

    @objc private func relaunch() { LanguageSetting.relaunch() }
}
