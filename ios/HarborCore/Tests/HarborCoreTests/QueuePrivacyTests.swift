import Foundation
import Testing
@testable import HarborCore

@Suite struct QueuePrivacyTests {
    private let day1 = Day(year: 2026, month: 3, day: 8)
    private let day2 = Day(year: 2026, month: 3, day: 9)

    @Test func deselectedMetricsLeaveTheQueueAndEmptyDaysAreDropped() async throws {
        let file = temporaryFile()
        let offline = FakeReceiver()
        await offline.setOnline(false)
        let waiting = SyncEngine(source: MixedSource(), transport: offline, queueFile: file)
        _ = await waiting.run(today: day2, calendar: Calendar(identifier: .gregorian), days: 2)
        #expect(await waiting.waitingDays == 2)

        await waiting.keepOnly(metrics: ["steps"])
        let saved = try JSONDecoder().decode([DayEntry].self, from: Data(contentsOf: file))
        #expect(saved.allSatisfy { Set($0.metrics.keys) == ["steps"] })

        await waiting.keepOnly(metrics: ["hrv_sdnn_ms"])
        #expect(await waiting.waitingDays == 0)
        #expect(!FileManager.default.fileExists(atPath: file.path))
    }

    @Test func discardQueueDeletesTheFile() async throws {
        let file = temporaryFile()
        let offline = FakeReceiver()
        await offline.setOnline(false)
        let engine = SyncEngine(source: MixedSource(), transport: offline, queueFile: file)
        _ = await engine.run(today: day2, calendar: Calendar(identifier: .gregorian), days: 2)
        #expect(FileManager.default.fileExists(atPath: file.path))
        await engine.discardQueue()
        #expect(await engine.waitingDays == 0)
        #expect(!FileManager.default.fileExists(atPath: file.path))
    }

    @Test func metricNamesFollowTheSelection() {
        #expect(Catalog.shared.metricNames(selected: ["steps"]) == ["steps"])
        #expect(Catalog.shared.metricNames(selected: []).isEmpty)
    }
}

struct MixedSource: HealthSource {
    func summaries(for days: [Day]) async throws -> [DaySummary] {
        days.map { DaySummary(day: $0, metrics: [.steps: 1000, .hrvSDNN: 40]) }
    }
}
