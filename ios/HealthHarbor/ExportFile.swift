import Foundation

/// The exported file on its way to the share sheet. It holds health values, so it lives in a temporary folder
/// that is kept out of backups, is readable only while the phone is unlocked, and is removed after sharing.
enum ExportFile {
    private static var root: URL {
        FileManager.default.temporaryDirectory.appending(path: "Export", directoryHint: .isDirectory)
    }

    /// Each file gets its own new folder, so the name the user sees stays clean. Written in place:
    /// an atomic write would put a copy outside this folder first.
    static func write(_ data: Data, name: String) throws -> URL {
        var folder = root.appending(path: UUID().uuidString, directoryHint: .isDirectory)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                                attributes: [.protectionKey: FileProtectionType.complete])
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try folder.setResourceValues(values)
        var file = folder.appending(path: name)
        do {
            try data.write(to: file, options: [.completeFileProtection])
            try file.setResourceValues(values)
        } catch {
            try? FileManager.default.removeItem(at: folder)
            throw error
        }
        return file
    }

    static func remove(_ file: URL) {
        try? FileManager.default.removeItem(at: file.deletingLastPathComponent())
    }

    /// Removes files that an earlier run left behind, for example when the app was closed with the share sheet open.
    /// Called once at app start, never while a share sheet can be open.
    static func removeAll() {
        try? FileManager.default.removeItem(at: root)
    }
}
