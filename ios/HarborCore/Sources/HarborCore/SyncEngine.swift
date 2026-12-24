import Foundation

/// Reads daily aggregates. The app implements this with HealthKit, the tests with fixed values.
public protocol HealthSource: Sendable {
    func summaries(for days: [Day]) async throws -> [DaySummary]
}

/// Delivers one encoded payload to the receiver. Returns only when the receiver confirmed, with its
/// signatures, that it stored the payload. Throws `TransportError.rejected` when the receiver refused
/// the content in a signed answer, and anything else when the payload did not arrive.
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
    /// Days the receiver refused as not valid, in a signed answer. They left the queue.
    public var rejected = 0
    public var rejectionError: String?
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
                try await deliver(batch)
                report.sent = batch.count
            } catch TransportError.rejected where batch.count > 1 {
                // One day the receiver does not accept must not hold back the others: send them one by one.
                await deliverOneByOne(batch, into: &report)
            } catch let error as TransportError {
                if case .rejected = error {
                    drop(batch, error, into: &report)
                } else {
                    report.sendError = error.localizedDescription
                }
            } catch {
                report.sendError = error.localizedDescription
            }
        }
        report.waiting = queue.entries.count
        return report
    }

    private func deliver(_ days: [DayEntry]) async throws {
        try await transport.send(DaysPayload(source: sourceName, days: days).encoded())
        queue.remove(days)
        try? queue.save()
    }

    private func deliverOneByOne(_ batch: [DayEntry], into report: inout SyncReport) async {
        for day in batch {
            do {
                try await deliver([day])
                report.sent += 1
            } catch let error as TransportError {
                guard case .rejected = error else {
                    report.sendError = error.localizedDescription
                    return
                }
                drop([day], error, into: &report)
            } catch {
                report.sendError = error.localizedDescription
                return
            }
        }
    }

    /// The receiver said, signed, that it will never take these days as they are.
    private func drop(_ days: [DayEntry], _ error: TransportError, into report: inout SyncReport) {
        queue.remove(days)
        try? queue.save()
        report.rejected += days.count
        report.rejectionError = error.localizedDescription
    }
}
