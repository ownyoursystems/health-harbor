import Foundation
import Testing
@testable import HarborCore

// All values in these tests are synthetic.

struct Offline: Error {}

struct FixedSource: HealthSource {
    var stepsPerDay: Double? = 1000
    func summaries(for days: [Day]) async throws -> [DaySummary] {
        guard let stepsPerDay else { throw Offline() }
        return days.map { DaySummary(day: $0, metrics: [.steps: stepsPerDay]) }
    }
}

/// Records what was sent and can be switched offline.
actor FakeReceiver: Transport {
    var online = true
    var bodies: [Data] = []

    func setOnline(_ value: Bool) { online = value }

    func send(_ body: Data) async throws {
        guard online else { throw Offline() }
        bodies.append(body)
    }

    func dates(_ index: Int) throws -> [String] {
        try JSONDecoder().decode(DaysPayload.self, from: bodies[index]).days.map(\.date)
    }
}

func temporaryFile() -> URL {
    FileManager.default.temporaryDirectory
        .appendingPathComponent("harbor-tests-\(UUID().uuidString)")
        .appendingPathComponent("queue.json")
}

@Suite struct PayloadTests {
    @Test func encodesTheWireFormat() throws {
        let summary = DaySummary(day: Day(year: 2026, month: 3, day: 9), metrics: [.steps: 8124, .hrvSDNN: 41.9])
        let json = String(decoding: try DaysPayload(days: [DayEntry(summary)]).encoded(), as: UTF8.self)
        #expect(json == #"{"days":[{"date":"2026-03-09","metrics":{"hrv_sdnn_ms":41.9,"steps":8124}}],"schema":1,"source":"apple_health"}"#)
    }

    @Test func sameInputGivesSameBytesAndDaysAreSorted() throws {
        let a = DayEntry(DaySummary(day: Day(year: 2026, month: 3, day: 9), metrics: [.steps: 1, .sleepTotal: 400]))
        let b = DayEntry(DaySummary(day: Day(year: 2026, month: 3, day: 8), metrics: [.steps: 2]))
        #expect(try DaysPayload(days: [a, b]).encoded() == DaysPayload(days: [b, a]).encoded())
        #expect(DaysPayload(days: [a, b]).days.map(\.date) == ["2026-03-08", "2026-03-09"])
    }
}

@Suite struct QueueTests {
    func entry(_ day: Int, steps: Double = 1) -> DayEntry {
        DayEntry(DaySummary(day: tenth.adding(days: day - 10, in: utc), metrics: [.steps: steps]))
    }

    @Test func newerEntryReplacesTheSameDay() {
        var queue = PendingQueue(file: nil)
        queue.put([entry(9, steps: 100)])
        queue.put([entry(9, steps: 250), entry(10)])
        #expect(queue.sorted == [entry(9, steps: 250), entry(10)])
    }

    @Test func removeKeepsADayThatChangedMeanwhile() {
        var queue = PendingQueue(file: nil)
        queue.put([entry(9, steps: 100), entry(10)])
        let sent = queue.sorted
        queue.put([entry(9, steps: 300)])
        queue.remove(sent)
        #expect(queue.sorted == [entry(9, steps: 300)])
    }

    @Test func survivesARestart() throws {
        let file = temporaryFile()
        defer { try? FileManager.default.removeItem(at: file.deletingLastPathComponent()) }
        var queue = PendingQueue(file: file)
        queue.put([entry(9), entry(10)])
        try queue.save()
        #expect(PendingQueue(file: file).sorted == [entry(9), entry(10)])

        queue.remove(queue.sorted)
        try queue.save()
        #expect(!FileManager.default.fileExists(atPath: file.path))
    }

    @Test func oldestDaysAreDroppedPastTheLimit() {
        var queue = PendingQueue(file: nil)
        queue.put((0..<70).map { entry(10 - $0) })
        #expect(queue.entries.count == PendingQueue.limit)
        #expect(queue.sorted.last == entry(10))
        #expect(queue.entries[entry(-59).date] == nil)
    }
}

@Suite struct SyncEngineTests {
    @Test func sendsTheLastSevenDays() async throws {
        let receiver = FakeReceiver()
        let engine = SyncEngine(source: FixedSource(), transport: receiver, queueFile: nil)
        let report = await engine.run(today: tenth, calendar: utc)

        #expect(report.sent == 7)
        #expect(report.waiting == 0)
        #expect(report.delivered)
        #expect(report.collected.count == 7)
        #expect(try await receiver.dates(0) == ["2026-03-04", "2026-03-05", "2026-03-06", "2026-03-07", "2026-03-08", "2026-03-09", "2026-03-10"])
    }

    @Test func unreachableReceiverKeepsDaysForLater() async throws {
        let file = temporaryFile()
        defer { try? FileManager.default.removeItem(at: file.deletingLastPathComponent()) }
        let receiver = FakeReceiver()
        await receiver.setOnline(false)

        let first = await SyncEngine(source: FixedSource(), transport: receiver, queueFile: file)
            .run(today: tenth.adding(days: -3, in: utc), calendar: utc)
        #expect(first.sent == 0)
        #expect(first.waiting == 7)
        #expect(first.sendError != nil)
        #expect(!first.delivered)

        // The app was restarted three days later and the receiver is back.
        await receiver.setOnline(true)
        let second = await SyncEngine(source: FixedSource(), transport: receiver, queueFile: file)
            .run(today: tenth, calendar: utc)
        #expect(second.sent == 10)
        #expect(second.waiting == 0)
        #expect(try await receiver.dates(0).first == "2026-03-01")
        #expect(try await receiver.dates(0).last == "2026-03-10")
    }

    @Test func failedReadStillFlushesTheQueue() async throws {
        let file = temporaryFile()
        defer { try? FileManager.default.removeItem(at: file.deletingLastPathComponent()) }
        let receiver = FakeReceiver()
        await receiver.setOnline(false)
        _ = await SyncEngine(source: FixedSource(), transport: receiver, queueFile: file).run(today: tenth, calendar: utc)

        // Next run: the health store cannot be read (locked phone), the receiver is reachable.
        await receiver.setOnline(true)
        let report = await SyncEngine(source: FixedSource(stepsPerDay: nil), transport: receiver, queueFile: file)
            .run(today: tenth, calendar: utc)
        #expect(report.readError != nil)
        #expect(report.collected.isEmpty)
        #expect(report.sent == 7)
        #expect(report.waiting == 0)
    }

    @Test func nothingToSendIsNotADelivery() async {
        let receiver = FakeReceiver()
        let report = await SyncEngine(source: FixedSource(stepsPerDay: nil), transport: receiver, queueFile: nil)
            .run(today: tenth, calendar: utc)
        #expect(report.sent == 0)
        #expect(!report.delivered)
        #expect(await receiver.bodies.isEmpty)
    }

    @Test func repeatedRunSendsTheSameBytes() async throws {
        let receiver = FakeReceiver()
        let engine = SyncEngine(source: FixedSource(), transport: receiver, queueFile: nil)
        _ = await engine.run(today: tenth, calendar: utc)
        _ = await engine.run(today: tenth, calendar: utc)
        let bodies = await receiver.bodies
        #expect(bodies.count == 2)
        #expect(bodies[0] == bodies[1])
    }
}
