import Foundation

public enum SleepStage: Sendable, CaseIterable {
    case inBed, awake, asleepUnspecified, core, deep, rem

    var isAsleep: Bool {
        switch self {
        case .asleepUnspecified, .core, .deep, .rem: true
        case .inBed, .awake: false
        }
    }
}

/// One sleep sample from any source (phone, watch, another app).
public struct SleepSegment: Equatable, Sendable {
    public let start: Date
    public let end: Date
    public let stage: SleepStage

    public init(start: Date, end: Date, stage: SleepStage) {
        (self.start, self.end, self.stage) = (start, end, stage)
    }
}

/// Sleep has no statistics query in HealthKit, so overlapping sources are merged here:
/// time covered by two sources at once is counted once.
public enum SleepAggregator {
    /// Hour that separates one night from the next.
    public static let cutoffHour = 18

    /// A night belongs to the day you wake up on: 18:00 the evening before until 18:00 that day.
    public static func window(for day: Day, calendar: Calendar) -> DateInterval {
        let start = day.adding(days: -1, in: calendar).at(hour: cutoffHour, in: calendar)
        let end = day.at(hour: cutoffHour, in: calendar)
        return DateInterval(start: start, end: max(start, end))
    }

    /// Minutes for one day. Empty when nothing was asleep in the window.
    /// Stages are reported only when a source recorded them.
    public static func summarize(_ segments: [SleepSegment], day: Day, calendar: Calendar) -> [Metric: Double] {
        let window = window(for: day, calendar: calendar)
        func minutes(_ wanted: (SleepStage) -> Bool) -> Double {
            unionMinutes(segments.filter { wanted($0.stage) }.compactMap { clip($0, to: window) })
        }

        let total = minutes(\.isAsleep)
        guard total > 0 else { return [:] }
        var result: [Metric: Double] = [.sleepTotal: total]

        let hasStages = segments.contains { [.core, .deep, .rem].contains($0.stage) && clip($0, to: window) != nil }
        if hasStages {
            result[.sleepCore] = minutes { $0 == .core }
            result[.sleepDeep] = minutes { $0 == .deep }
            result[.sleepREM] = minutes { $0 == .rem }
            result[.sleepAwake] = minutes { $0 == .awake }
        }
        return result
    }

    static func clip(_ segment: SleepSegment, to window: DateInterval) -> DateInterval? {
        guard segment.end > segment.start else { return nil }
        let start = max(segment.start, window.start)
        let end = min(segment.end, window.end)
        return end > start ? DateInterval(start: start, end: end) : nil
    }

    /// Total length of the intervals with overlaps counted once.
    static func unionMinutes(_ intervals: [DateInterval]) -> Double {
        var seconds: TimeInterval = 0
        var current: DateInterval?
        for interval in intervals.sorted(by: { $0.start < $1.start }) {
            if let open = current, interval.start <= open.end {
                current = DateInterval(start: open.start, end: max(open.end, interval.end))
            } else {
                seconds += current?.duration ?? 0
                current = interval
            }
        }
        seconds += current?.duration ?? 0
        return seconds / 60
    }
}
