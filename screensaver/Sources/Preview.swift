import AppKit

/// Views rendered to PNG files without being shown: `--snapshot PATH` (the screen saver) and
/// `--preview-wizard DIR` (the New Task wizard).
@MainActor
enum Preview {
    static func write(status: Status, farewell: Bool, path: String) -> Bool {
        let view = ScreenSaverView(frame: NSRect(x: 0, y: 0, width: 1440, height: 900))
        view.content = farewell ? .farewell : .work(status)
        view.time = 1   // dot at mid-pulse, text almost centred
        guard let bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds) else { return false }
        view.cacheDisplay(in: view.bounds, to: bitmap)
        return save(bitmap, to: path)
    }

    /// Renders a view that is laid out with constraints, in the given appearance, without showing it:
    /// it sits in a window that is never put on screen. Used for the pages of the New Task wizard.
    /// `backdrop`: for a view that leaves the background to its window, which a rendering does not include.
    static func write(view: NSView, size: NSSize, dark: Bool, path: String, backdrop: Bool = false) -> Bool {
        if backdrop {
            let holder = BackdropView(frame: NSRect(origin: .zero, size: size))
            UI.fill(holder, with: view)
            return write(view: holder, size: size, dark: dark, path: path)
        }
        guard let appearance = NSAppearance(named: dark ? .darkAqua : .aqua) else { return false }
        let window = NSWindow(contentRect: NSRect(origin: .zero, size: size), styleMask: [.titled],
                              backing: .buffered, defer: true)
        window.isReleasedWhenClosed = false
        window.appearance = appearance
        window.contentView = view
        window.setContentSize(size)
        view.layoutSubtreeIfNeeded()
        view.layoutSubtreeIfNeeded()    // wrapping labels settle their height on the second pass
        var bitmap: NSBitmapImageRep?
        appearance.performAsCurrentDrawingAppearance {
            bitmap = view.bitmapImageRepForCachingDisplay(in: view.bounds)
            if let bitmap { view.cacheDisplay(in: view.bounds, to: bitmap) }
        }
        window.contentView = nil
        guard let bitmap else { return false }
        return save(bitmap, to: path)
    }

    private static func save(_ bitmap: NSBitmapImageRep, to path: String) -> Bool {
        guard let png = bitmap.representation(using: .png, properties: [:]) else { return false }
        let url = URL(fileURLWithPath: (path as NSString).expandingTildeInPath)
        do {
            try FileManager.default.createDirectory(at: url.deletingLastPathComponent(),
                                                    withIntermediateDirectories: true)
            try png.write(to: url)
            return true
        } catch {
            Log.write("preview not written: \(error.localizedDescription)")
            return false
        }
    }
}

/// The window's background colour, under a view rendered without its window.
private final class BackdropView: NSView {
    override func draw(_ dirtyRect: NSRect) {
        NSColor.windowBackgroundColor.setFill()
        bounds.fill()
    }
}
