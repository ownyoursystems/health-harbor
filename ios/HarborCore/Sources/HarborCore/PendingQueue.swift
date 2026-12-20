import Foundation

/// Days that still have to reach the receiver, one entry per date. A newer entry replaces the older one.
/// Kept in a file so a day survives until the receiver is reachable again.
struct PendingQueue {
    /// Oldest days are dropped past this size, so the file cannot grow without limit.
    static let limit = 60

    private(set) var entries: [String: DayEntry] = [:]
    private let file: URL?

    /// `file: nil` keeps the queue in memory only.
    init(file: URL?) {
        self.file = file
        guard let file, let data = try? Data(contentsOf: file),
              let saved = try? JSONDecoder().decode([DayEntry].self, from: data) else { return }
        for entry in saved { entries[entry.date] = entry }
    }

    var sorted: [DayEntry] { entries.values.sorted { $0.date < $1.date } }

    mutating func put(_ new: [DayEntry]) {
        for entry in new { entries[entry.date] = entry }
        for date in entries.keys.sorted().dropLast(Self.limit) { entries[date] = nil }
    }

    /// Drops every metric that is not in `allowed`, and any day left without metrics.
    mutating func keep(only allowed: Set<String>) {
        for (date, entry) in entries {
            let kept = entry.metrics.filter { allowed.contains($0.key) }
            if kept.isEmpty {
                entries[date] = nil
            } else if kept.count != entry.metrics.count {
                entries[date] = DayEntry(date: date, metrics: kept)
            }
        }
    }

    mutating func removeAll() { entries = [:] }

    /// Removes what was delivered, unless the day changed while it was on its way.
    mutating func remove(_ sent: [DayEntry]) {
        for entry in sent where entries[entry.date] == entry { entries[entry.date] = nil }
    }

    func save() throws {
        guard let file else { return }
        if entries.isEmpty {
            try? FileManager.default.removeItem(at: file)
            return
        }
        try FileManager.default.createDirectory(at: file.deletingLastPathComponent(), withIntermediateDirectories: true)
        // Readable after the first unlock, so a background run can flush it.
        try JSONEncoder().encode(sorted).write(to: file, options: [.atomic, .completeFileProtectionUntilFirstUserAuthentication])
    }
}
