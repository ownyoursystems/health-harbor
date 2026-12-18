import Foundation
import Testing
@testable import HarborCore

// All values in these tests are synthetic.

let utc: Calendar = {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = TimeZone(identifier: "UTC")!
    return calendar
}()

/// A moment on a day, hours may be negative (evening before) or fractional.
func time(_ day: Day, _ hours: Double, _ calendar: Calendar = utc) -> Date {
    day.start(in: calendar).addingTimeInterval(hours * 3600)
}

func segment(_ day: Day, _ from: Double, _ to: Double, _ stage: SleepStage) -> SleepSegment {
    SleepSegment(start: time(day, from), end: time(day, to), stage: stage)
}

let tenth = Day(year: 2026, month: 3, day: 10)

@Suite struct DayTests {
    @Test func parsesAndPrints() {
        #expect(Day("2026-03-09") == Day(year: 2026, month: 3, day: 9))
        #expect(Day(year: 2026, month: 3, day: 9).description == "2026-03-09")
        for bad in ["2026-3-9", "2026-13-01", "20260309x", "", "2026-03-09-01"] {
            #expect(Day(bad) == nil)
        }
    }

    @Test func lastDaysCrossMonthAndAreOldestFirst() {
        let days = Day(year: 2026, month: 3, day: 2).lastDays(7, in: utc).map(\.description)
        #expect(days == ["2026-02-24", "2026-02-25", "2026-02-26", "2026-02-27", "2026-02-28", "2026-03-01", "2026-03-02"])
    }

    @Test func dayFollowsTheCalendarTimeZone() {
        var tokyo = Calendar(identifier: .gregorian)
        tokyo.timeZone = TimeZone(identifier: "Asia/Tokyo")!
        let lateEveningUTC = time(tenth, 20)
        #expect(Day(date: lateEveningUTC, calendar: utc) == tenth)
        #expect(Day(date: lateEveningUTC, calendar: tokyo) == Day(year: 2026, month: 3, day: 11))
    }

    @Test func addingDaysSurvivesDaylightSaving() {
        var berlin = Calendar(identifier: .gregorian)
        berlin.timeZone = TimeZone(identifier: "Europe/Berlin")!
        let beforeChange = Day(year: 2026, month: 3, day: 28)
        #expect(beforeChange.adding(days: 1, in: berlin) == Day(year: 2026, month: 3, day: 29))
        #expect(beforeChange.adding(days: 2, in: berlin) == Day(year: 2026, month: 3, day: 30))
    }
}

@Suite struct SleepAggregatorTests {
    @Test func overlappingSourcesAreCountedOnce() {
        // Watch: 23:00 to 07:00. Phone: 23:30 to 06:30 for the same night.
        let segments = [
            segment(tenth, -1, 7, .asleepUnspecified),
            segment(tenth, -0.5, 6.5, .asleepUnspecified),
        ]
        #expect(SleepAggregator.summarize(segments, day: tenth, calendar: utc) == [.sleepTotal: 480])
    }

    @Test func stagesAreReportedWhenPresent() {
        let segments = [
            segment(tenth, -1, 1, .core),
            segment(tenth, 1, 2, .deep),
            segment(tenth, 2, 2.25, .awake),
            segment(tenth, 2.25, 4, .rem),
            segment(tenth, 4, 6, .core),
            segment(tenth, -1.5, 6.5, .inBed),
        ]
        let result = SleepAggregator.summarize(segments, day: tenth, calendar: utc)
        #expect(result == [.sleepTotal: 405, .sleepCore: 240, .sleepDeep: 60, .sleepREM: 105, .sleepAwake: 15])
    }

    @Test func inBedOrAwakeAloneIsNotSleep() {
        let segments = [segment(tenth, -1, 7, .inBed), segment(tenth, 3, 3.5, .awake)]
        #expect(SleepAggregator.summarize(segments, day: tenth, calendar: utc).isEmpty)
        #expect(SleepAggregator.summarize([], day: tenth, calendar: utc).isEmpty)
    }

    @Test func nightBelongsToTheDayOfWaking() {
        let night = [segment(tenth, -2, 6, .asleepUnspecified)]
        #expect(SleepAggregator.summarize(night, day: tenth, calendar: utc) == [.sleepTotal: 480])
        #expect(SleepAggregator.summarize(night, day: tenth.adding(days: -1, in: utc), calendar: utc).isEmpty)
    }

    @Test func segmentsAreClippedAtTheCutoff() {
        // A nap from 17:00 to 19:00: one hour for this day, one for the next.
        let nap = [segment(tenth, 17, 19, .asleepUnspecified)]
        #expect(SleepAggregator.summarize(nap, day: tenth, calendar: utc) == [.sleepTotal: 60])
        #expect(SleepAggregator.summarize(nap, day: tenth.adding(days: 1, in: utc), calendar: utc) == [.sleepTotal: 60])
    }

    @Test func napAndNightAddUp() {
        let segments = [segment(tenth, 0, 6, .asleepUnspecified), segment(tenth, 13, 13.5, .asleepUnspecified)]
        #expect(SleepAggregator.summarize(segments, day: tenth, calendar: utc) == [.sleepTotal: 390])
    }

    @Test func reversedOrEmptySegmentsAreIgnored() {
        let segments = [segment(tenth, 5, 3, .core), segment(tenth, 2, 2, .deep), segment(tenth, 0, 1, .rem)]
        let result = SleepAggregator.summarize(segments, day: tenth, calendar: utc)
        #expect(result[.sleepTotal] == 60)
        #expect(result[.sleepCore] == 0)
    }

    @Test func unionMergesTouchingAndNestedIntervals() {
        func interval(_ from: Double, _ to: Double) -> DateInterval {
            DateInterval(start: time(tenth, from), end: time(tenth, to))
        }
        #expect(SleepAggregator.unionMinutes([interval(0, 1), interval(1, 2)]) == 120)
        #expect(SleepAggregator.unionMinutes([interval(0, 4), interval(1, 2)]) == 240)
        #expect(SleepAggregator.unionMinutes([interval(3, 4), interval(0, 1)]) == 120)
        #expect(SleepAggregator.unionMinutes([]) == 0)
    }
}

@Suite struct SummaryTests {
    let ninth = Day(year: 2026, month: 3, day: 9)

    @Test func mergeJoinsMetricsAndRounds() {
        let steps: [Day: [Metric: Double]] = [ninth: [.steps: 8123.6], tenth: [.steps: 400]]
        let heart: [Day: [Metric: Double]] = [ninth: [.restingHeartRate: 57.26, .hrvSDNN: 41.94]]
        let result = DaySummary.merge(days: [tenth, ninth], [steps, heart])
        #expect(result == [
            DaySummary(day: ninth, metrics: [.steps: 8124, .restingHeartRate: 57.3, .hrvSDNN: 41.9]),
            DaySummary(day: tenth, metrics: [.steps: 400]),
        ])
    }

    @Test func daysWithoutDataAreLeftOut() {
        let steps: [Day: [Metric: Double]] = [ninth: [.steps: 100], tenth: [.steps: .nan]]
        let other = Day(year: 2026, month: 1, day: 1)
        let result = DaySummary.merge(days: [ninth, tenth], [steps, [other: [.steps: 5]]])
        #expect(result == [DaySummary(day: ninth, metrics: [.steps: 100])])
    }

    @Test func accessStateIsExplicit() {
        #expect(TypeAccess.resolve(asked: false, daysWithData: 3) == .notAsked)
        #expect(TypeAccess.resolve(asked: true, daysWithData: nil) == .notChecked)
        #expect(TypeAccess.resolve(asked: true, daysWithData: 0) == .noAccessOrNoData)
        #expect(TypeAccess.resolve(asked: true, daysWithData: 4) == .hasData(days: 4))

        let summaries = [
            DaySummary(day: ninth, metrics: [.steps: 10, .sleepTotal: 400]),
            DaySummary(day: tenth, metrics: [.steps: 20]),
        ]
        #expect(TypeAccess.daysWithData(.steps, in: summaries) == 2)
        #expect(TypeAccess.daysWithData(.sleep, in: summaries) == 1)
        #expect(TypeAccess.daysWithData(.hrv, in: summaries) == 0)
    }

    @Test func metricNamesMatchTheReceiver() {
        #expect(Set(Metric.allCases.map(\.rawValue)) == [
            "steps", "resting_hr_bpm", "hrv_sdnn_ms", "sleep_total_min",
            "sleep_core_min", "sleep_deep_min", "sleep_rem_min", "sleep_awake_min",
        ])
    }
}
