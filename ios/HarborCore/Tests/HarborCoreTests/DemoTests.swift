import Foundation
import Testing
@testable import HarborCore

@Suite struct DemoTests {
    private func calendar() -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        return calendar
    }

    private let today = Day(year: 2026, month: 3, day: 9)

    @Test func sampleSourceGivesOnlySelectedTypes() async throws {
        let source = DemoSource { ["steps"] }
        let result = try await source.summaries(for: today.lastDays(7, in: calendar()))
        #expect(result.count == 7)
        #expect(result.allSatisfy { Set($0.metrics.keys) == [.steps] })
    }

    @Test func emptySelectionGivesNoDays() async throws {
        let result = try await DemoSource { [] }.summaries(for: today.lastDays(7, in: calendar()))
        #expect(result.isEmpty)
    }

    @Test func typeWithoutSampleGivesNoData() async throws {
        let result = try await DemoSource { ["active_energy"] }.summaries(for: [today])
        #expect(result.isEmpty)
    }

    @Test func everySampleValueIsInsideTheCatalogRange() async throws {
        let ids = Set(DemoSource.sampleTypeIDs)
        let result = try await DemoSource { ids }.summaries(for: today.lastDays(14, in: calendar()))
        let transport = LoopbackTransport()
        try await transport.send(DaysPayload(days: result.map(DayEntry.init)).encoded())
        #expect(await transport.days.count == 14)
    }

    @Test func demoRunGoesThroughTheSyncEngineIntoMemoryOnly() async throws {
        let transport = LoopbackTransport()
        let engine = SyncEngine(source: DemoSource { ["steps", "sleep"] }, transport: transport, queueFile: nil)
        let report = await engine.run(today: today, calendar: calendar())
        #expect(report.sent == 7)
        #expect(report.waiting == 0)
        #expect(report.sendError == nil)
        let days = await transport.days
        #expect(days.map(\.date).first == "2026-03-03")
        #expect(days.last?.metrics["sleep_total_min"] != nil)
    }

    @Test func loopbackRefusesBadPayloads() async throws {
        let transport = LoopbackTransport()
        await #expect(throws: LoopbackError.malformed) { try await transport.send(Data("{}".utf8)) }
        let outOfRange = DayEntry(DaySummary(day: today, metrics: [.steps: 9_999_999]))
        await #expect(throws: LoopbackError.invalid("steps is out of range")) {
            try await transport.send(DaysPayload(days: [outOfRange]).encoded())
        }
        let unknown = DayEntry(DaySummary(day: today, metrics: ["not_a_metric": 1]))
        await #expect(throws: LoopbackError.invalid("unknown metric not_a_metric")) {
            try await transport.send(DaysPayload(days: [unknown]).encoded())
        }
        await #expect(throws: LoopbackError.invalid("no days")) {
            try await transport.send(DaysPayload(days: []).encoded())
        }
        #expect(await transport.days.isEmpty)
    }

    @Test func sameDaySentAgainReplacesIt() async throws {
        let transport = LoopbackTransport()
        let first = DayEntry(DaySummary(day: today, metrics: [.steps: 100]))
        let second = DayEntry(DaySummary(day: today, metrics: [.steps: 200]))
        try await transport.send(DaysPayload(days: [first]).encoded())
        try await transport.send(DaysPayload(days: [second]).encoded())
        #expect(await transport.days == [second])
    }

    @Test func prettyJSONIsReadableAndSorted() {
        let entry = DayEntry(DaySummary(day: today, metrics: [.steps: 8120, .hrvSDNN: 41.9]))
        let text = entry.prettyJSON()
        #expect(text.contains("\n"))
        #expect(text.contains("\"date\" : \"2026-03-09\""))
        #expect(text.range(of: "hrv_sdnn_ms")!.lowerBound < text.range(of: "steps")!.lowerBound)
    }
}
