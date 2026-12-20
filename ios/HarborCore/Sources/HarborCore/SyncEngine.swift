import Foundation

/// Reads daily aggregates. The app implements this with HealthKit, the tests with fixed values.
public protocol HealthSource: Sendable {
    func summaries(for days: [Day]) async throws -> [DaySummary]
}

/// Delivers one encoded payload to the receiver. Throws when it did not arrive.
public protocol Transport: Sendable {
    func send(_ body: Data) async throws
}

public struct SyncReport: Equatable, Sendable {
    /// What was read from Apple Health in this run. Empty when reading failed.
    public var collected: [DaySummary] = []
    /// Days delivered in this run.
    public var sent = 0
    /// Days still waiting on the phone after this run.
    public var waiting = 0
    public var readError: String?
    public var sendError: String?
    /// Another run was in progress, so this one did nothing.
    public var skipped = false

    public var delivered: Bool { sendError == nil && !skipped && waiting == 0 && sent > 0 }
}

/// One run: read the last days, put them in the queue, send the whole queue, forget what arrived.
public actor SyncEngine {
    private let source: HealthSource
    private let transport: Transport
    private let sourceName: String
    private var queue: PendingQueue
    private var running = false

    public init(source: HealthSource, transport: Transport, queueFile: URL?,
                sourceName: String = DaysPayload.defaultSource) {
        self.source = source
        self.transport = transport
        self.sourceName = sourceName
        queue = PendingQueue(file: queueFile)
    }

    public var waitingDays: Int { queue.entries.count }

    /// After the selection changed: values of deselected metrics leave the queue file too.
    public func keepOnly(metrics: Set<String>) {
        queue.keep(only: metrics)
        try? queue.save()
    }

    /// Deletes everything that waits on the phone, including the queue file.
    public func discardQueue() {
        queue.removeAll()
        try? queue.save()
    }

    public func run(today: Day, calendar: Calendar, days: Int = 7) async -> SyncReport {
        var report = SyncReport()
        guard !running else {
            report.skipped = true
            report.waiting = queue.entries.count
            return report
        }
        running = true
        defer { running = false }

        // A failed read (for example a locked phone) must not stop older days from going out.
        do {
            report.collected = try await source.summaries(for: today.lastDays(days, in: calendar))
            queue.put(report.collected.map(DayEntry.init))
            try queue.save()
        } catch {
            report.readError = error.localizedDescription
        }

        let batch = queue.sorted
        if !batch.isEmpty {
            do {
                try await transport.send(DaysPayload(source: sourceName, days: batch).encoded())
                queue.remove(batch)
                try? queue.save()
                report.sent = batch.count
            } catch {
                report.sendError = error.localizedDescription
            }
        }
        report.waiting = queue.entries.count
        return report
    }
}
