import AppKit
import UniformTypeIdentifiers

/// Building never-freeze entries from real apps, and finding their icons.
extension NeverFreezeEntry {
    /// A running app. The name is the bundle's file name ("Terminal", not a localized "Terminale"),
    /// which is what process lists show; bundle id and path are stored whenever they exist.
    init(runningApp app: NSRunningApplication) {
        let path = app.bundleURL?.path ?? ""
        let fileName = Self.name(fromPath: path)
        self.init(name: fileName.isEmpty ? (app.localizedName ?? app.bundleIdentifier ?? "") : fileName,
                  bundleID: app.bundleIdentifier ?? "",
                  path: path)
    }

    /// An .app bundle on disk; the bundle id comes from its Info.plist.
    init(bundleURL url: URL) {
        self.init(name: Self.name(fromPath: url.path),
                  bundleID: Bundle(url: url)?.bundleIdentifier ?? "",
                  path: url.path)
    }

    /// Icon from the path, else from the bundle id, else the generic application icon.
    @MainActor
    var icon: NSImage {
        let workspace = NSWorkspace.shared
        if !path.isEmpty, FileManager.default.fileExists(atPath: path) {
            // Resolved first: a symlinked app (Safari) would get an alias badge on its icon.
            return workspace.icon(forFile: URL(fileURLWithPath: path).resolvingSymlinksInPath().path)
        }
        if !bundleID.isEmpty, let url = workspace.urlForApplication(withBundleIdentifier: bundleID) {
            return workspace.icon(forFile: url.path)
        }
        return workspace.icon(for: .applicationBundle)
    }
}

/// "Choose from Applications…": an open panel on /Applications that accepts only .app bundles.
@MainActor
enum ApplicationChooser {
    static func begin(on window: NSWindow, completion: @escaping ([NeverFreezeEntry]) -> Void) {
        let panel = NSOpenPanel()
        panel.directoryURL = URL(fileURLWithPath: "/Applications")
        panel.allowedContentTypes = [.applicationBundle]
        panel.canChooseFiles = true
        panel.canChooseDirectories = false
        panel.treatsFilePackagesAsDirectories = false
        panel.allowsMultipleSelection = true
        panel.message = Strings.chooseApplicationsMessage
        panel.prompt = Strings.chooseApplicationsPrompt
        panel.beginSheetModal(for: window) { response in
            completion(response == .OK ? panel.urls.map(NeverFreezeEntry.init(bundleURL:)) : [])
        }
    }
}
