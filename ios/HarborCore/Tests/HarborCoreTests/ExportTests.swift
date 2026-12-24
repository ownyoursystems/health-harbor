import Foundation
import Testing
@testable import HarborCore

@Suite struct ExportTests {
    private func calendar() -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        return calendar
    }

    private let first = Day(year: 2026, month: 3, day: 1)
    private let second = Day(year: 2026, month: 3, day: 2)
    private let third = Day(year: 2026, month: 3, day: 3)

    /// Three demo days with the middle one removed. Active energy is selected and has no sample values.
    private func table() async throws -> ExportTable {
        let ids: Set<String> = ["steps", "resting_hr_bpm", "heart_rate", "active_energy_kcal"]
        let days = [first, second, third]
        let summaries = try await DemoSource { ids }.summaries(for: days).filter { $0.day != second }
        return ExportTable(days: days, typeIDs: ids, summaries: summaries, source: "demo")
    }

    @Test func csvHasOneRowPerDayAndMetric() async throws {
        let expected = [
            "date,metric,value,unit",
            "2026-03-01,steps,3988,count",
            "2026-03-01,resting_hr_bpm,61.0,count/min",
            "2026-03-01,heart_rate_avg_bpm,68.2,count/min",
            "2026-03-01,heart_rate_min_bpm,55,count/min",
            "2026-03-01,heart_rate_max_bpm,112,count/min",
            "2026-03-03,steps,10432,count",
            "2026-03-03,resting_hr_bpm,57.8,count/min",
            "2026-03-03,heart_rate_avg_bpm,75.1,count/min",
            "2026-03-03,heart_rate_min_bpm,51,count/min",
            "2026-03-03,heart_rate_max_bpm,156,count/min",
        ].map { $0 + "\r\n" }.joined()
        #expect(CSVWriter.write(try await table()) == expected)
    }

    @Test func csvQuotesOnlyWhenNeeded() {
        #expect(CSVWriter.field("steps") == "steps")
        #expect(CSVWriter.field("a,b") == "\"a,b\"")
        #expect(CSVWriter.field("say \"hi\"") == "\"say \"\"hi\"\"\"")
        #expect(CSVWriter.field("two\nlines") == "\"two\nlines\"")
    }

    @Test func markdownHasFrontMatterAndOneRowPerDay() async throws {
        let expected = """
            ---
            title: Health Harbor export
            period_start: 2026-03-01
            period_end: 2026-03-03
            days: 3
            source: demo
            ---

            | date | steps (count) | resting_hr_bpm (count/min) | heart_rate_avg_bpm (count/min) | heart_rate_min_bpm (count/min) | heart_rate_max_bpm (count/min) |
            | --- | ---: | ---: | ---: | ---: | ---: |
            | 2026-03-01 | 3988 | 61.0 | 68.2 | 55 | 112 |
            | 2026-03-02 |  |  |  |  |  |
            | 2026-03-03 | 10432 | 57.8 | 75.1 | 51 | 156 |

            No data in this period: active_energy_kcal.

            """
        #expect(MarkdownWriter.write(try await table()) == expected)
    }

    @Test func tableWithoutValuesSaysSo() {
        let table = ExportTable(days: [first], typeIDs: ["steps"], summaries: [])
        #expect(!table.hasValues)
        #expect(CSVWriter.write(table) == "date,metric,value,unit\r\n")
        #expect(MarkdownWriter.write(table).contains("\nNo data in this period.\n"))
    }

    @Test func tableIgnoresDaysOutsideThePeriodAndTypesNotSelected() {
        let summaries = [DaySummary(day: first, metrics: [.steps: 10, .hrvSDNN: 40]), DaySummary(day: third, metrics: [.steps: 30])]
        let table = ExportTable(days: [first], typeIDs: ["steps"], summaries: summaries)
        #expect(CSVWriter.write(table) == "date,metric,value,unit\r\n2026-03-01,steps,10,count\r\n")
    }

    @Test func columnsCarryLabelUnitAndGroup() async throws {
        let table = ExportTable(days: [first], typeIDs: ["sleep", "heart_rate", "steps"],
                                summaries: try await DemoSource { ["sleep", "heart_rate", "steps"] }.summaries(for: [first]))
        let labels = Dictionary(uniqueKeysWithValues: table.columns.map { ($0.metric, $0) })
        #expect(labels[.steps]?.label == "Steps")
        #expect(labels["heart_rate_min_bpm"]?.label == "Heart rate, lowest")
        #expect(labels[.sleepREM]?.label == "Sleep, REM")
        #expect(labels[.sleepDeep]?.unit == "min")
        #expect(table.fileStem == "health-harbor-2026-03-01_2026-03-01")
    }

    @Test func everyCatalogMetricHasAUnitAndALabel() {
        let catalog = Catalog.shared
        let day = first
        let all = Dictionary(uniqueKeysWithValues: catalog.types.flatMap(\.metrics).map { ($0, 1.0) })
        let table = ExportTable(days: [day], typeIDs: catalog.allIDs, summaries: [DaySummary(day: day, metrics: all)])
        #expect(table.columns.count == all.count)
        #expect(table.columns.allSatisfy { !$0.unit.isEmpty && !$0.label.isEmpty })
        #expect(Set(table.columns.map(\.label)).count == table.columns.count)
    }

    @Test func presetPeriodsEndToday() {
        let today = Day(year: 2026, month: 3, day: 9)
        #expect(ExportPeriod.lastDays(7).days(today: today, calendar: calendar()) == today.lastDays(7, in: calendar()))
        #expect(ExportPeriod.lastDays(90).days(today: today, calendar: calendar()).count == 90)
        let year = ExportPeriod.thisYear.days(today: today, calendar: calendar())
        #expect(year.first == Day(year: 2026, month: 1, day: 1))
        #expect(year.last == today)
        #expect(year.count == 68)
    }

    @Test func customPeriodIsCappedAtOneYearAndAtToday() {
        let today = Day(year: 2026, month: 3, day: 9)
        let long = ExportPeriod.custom(start: Day(year: 2020, month: 1, day: 1), end: Day(year: 2027, month: 1, day: 1))
            .days(today: today, calendar: calendar())
        #expect(long.count == ExportPeriod.maxDays)
        #expect(long.last == today)
        #expect(long.first == Day(year: 2025, month: 3, day: 9))

        let short = ExportPeriod.custom(start: second, end: third).days(today: today, calendar: calendar())
        #expect(short == [second, third])
        let reversed = ExportPeriod.custom(start: third, end: second).days(today: today, calendar: calendar())
        #expect(reversed == [second])
        #expect(ExportPeriod.lastDays(5000).days(today: today, calendar: calendar()).count == ExportPeriod.maxDays)
    }
}

@Suite struct ExportSafetyTests {
    private struct Fake: ReportingHealthSource {
        var failing: Set<String> = []
        let calls = Calls()

        final class Calls: @unchecked Sendable {
            private let lock = NSLock()
            private var sizes: [Int] = []
            var value: [Int] { lock.withLock { sizes } }
            func add(_ size: Int) { lock.withLock { sizes.append(size) } }
        }

        func summaries(for days: [Day]) async throws -> [DaySummary] { try await read(days).summaries }

        func read(_ days: [Day]) async throws -> SourceRead {
            calls.add(days.count)
            return SourceRead(summaries: days.map { DaySummary(day: $0, metrics: [.steps: 100]) }, failedTypeIDs: failing)
        }
    }

    private struct Plain: HealthSource {
        func summaries(for days: [Day]) async throws -> [DaySummary] { days.map { DaySummary(day: $0, metrics: [.steps: 1]) } }
    }

    private func days(_ count: Int) -> [Day] {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = TimeZone(identifier: "UTC")!
        return Day(year: 2026, month: 3, day: 9).lastDays(count, in: calendar)
    }

    @Test func periodIsReadInPartsWithProgress() async throws {
        let source = Fake()
        let seen = Fake.Calls()
        let result = try await ExportReader.read(days(70), from: source) { seen.add(Int(($0 * 100).rounded())) }
        #expect(result.count == 70)
        #expect(source.calls.value == [31, 31, 8])
        #expect(seen.value == [44, 89, 100])
    }

    @Test func typeThatCouldNotBeReadFailsTheExportByName() async throws {
        let source = Fake(failing: ["sleep", "steps"])
        await #expect(throws: ExportError.unreadable(["Steps", "Sleep"])) {
            _ = try await ExportReader.read(days(70), from: source)
        }
        #expect(source.calls.value == [31])
        #expect(ExportError.unreadable(["Steps", "Sleep"]).errorDescription?.hasPrefix("Could not be read: Steps, Sleep.") == true)
    }

    @Test func sourceWithoutFailureReportIsReadAsBefore() async throws {
        #expect(try await ExportReader.read(days(40), from: Plain()).count == 40)
    }

    @Test func cancelledReadStops() async throws {
        let source = Fake()
        let days = days(70)
        let task = Task {
            try await ExportReader.read(days, from: source) { _ in withUnsafeCurrentTask { $0?.cancel() } }
        }
        await #expect(throws: CancellationError.self) { _ = try await task.value }
        #expect(source.calls.value == [31])
    }

    @Test func demoSourceReportsNoFailures() async throws {
        let read = try await DemoSource { ["steps"] }.read(days(3))
        #expect(read.failedTypeIDs.isEmpty)
        #expect(read.summaries.count == 3)
    }

    @Test func csvNeutralisesFormulaStarts() {
        #expect(CSVWriter.field("=SUM(A1)") == "'=SUM(A1)")
        #expect(CSVWriter.field("+cmd") == "'+cmd")
        #expect(CSVWriter.field("-cmd") == "'-cmd")
        #expect(CSVWriter.field("@cmd") == "'@cmd")
        #expect(CSVWriter.field("\u{FF20}cmd") == "'\u{FF20}cmd")
        #expect(CSVWriter.field("\tcmd") == "'\tcmd")
        #expect(CSVWriter.field("\rcmd") == "\"'\rcmd\"")
        #expect(CSVWriter.field("\r\ncmd") == "\"'\r\ncmd\"")
        #expect(CSVWriter.field("=1,2") == "\"'=1,2\"")
    }

    @Test func csvLeavesNumbersAndPlainTextAlone() {
        #expect(CSVWriter.field("-1.5") == "-1.5")
        #expect(CSVWriter.field("+2") == "+2")
        #expect(CSVWriter.field("count/min") == "count/min")
        #expect(CSVWriter.field("a=b") == "a=b")
        #expect(CSVWriter.field("") == "")
    }

    @Test func markdownCellsStayOnOneLineAndInOneCell() {
        #expect(MarkdownWriter.cell("a|b") == "a\\|b")
        #expect(MarkdownWriter.cell("two\nlines") == "two<br>lines")
        #expect(MarkdownWriter.cell("two\r\nlines\rmore") == "two<br>lines<br>more")
        #expect(MarkdownWriter.cell("=SUM(A1)") == "'=SUM(A1)")
        #expect(MarkdownWriter.cell("-cmd") == "'-cmd")
        #expect(MarkdownWriter.cell("\rcmd") == "'<br>cmd")
        #expect(MarkdownWriter.cell("-1.5") == "-1.5")
        #expect(MarkdownWriter.row(["2026-03-01", "=x", "5"]) == "| 2026-03-01 | '=x | 5 |")
    }
}
