import Foundation

/// One category sample from Apple Health: a time span and the raw category value.
public struct CategorySample: Equatable, Sendable {
    public let start: Date
    public let end: Date
    public let value: Int

    public init(start: Date, end: Date, value: Int) {
        (self.start, self.end, self.value) = (start, end, value)
    }
}

/// Daily numbers for category types other than sleep. A day is midnight to midnight.
/// Every function returns nil when the day has nothing, so an empty day is never sent as zero.
public enum CategoryAggregator {
    static func interval(of day: Day, calendar: Calendar) -> DateInterval {
        let start = day.start(in: calendar)
        return DateInterval(start: start, end: max(start, day.adding(days: 1, in: calendar).start(in: calendar)))
    }

    /// Minutes covered by the samples inside the day. Time recorded by two sources at once counts once.
    public static func minutes(_ samples: [CategorySample], day: Day, calendar: Calendar) -> Double? {
        let window = interval(of: day, calendar: calendar)
        let clipped = samples.compactMap { sample -> DateInterval? in
            let start = max(sample.start, window.start), end = min(sample.end, window.end)
            return end > start ? DateInterval(start: start, end: end) : nil
        }
        let total = SleepAggregator.unionMinutes(clipped)
        return total > 0 ? total : nil
    }

    /// Number of samples that start on the day. With `values`, only samples with one of those values.
    public static func count(_ samples: [CategorySample], values: [Int]?, day: Day, calendar: Calendar) -> Double? {
        let window = interval(of: day, calendar: calendar)
        let count = samples.filter { sample in
            sample.start >= window.start && sample.start < window.end && (values?.contains(sample.value) ?? true)
        }.count
        return count > 0 ? Double(count) : nil
    }

    /// Highest level among the samples that start on the day. Values without a level are ignored.
    public static func level(_ samples: [CategorySample], levels: [String: Double], day: Day, calendar: Calendar) -> Double? {
        let window = interval(of: day, calendar: calendar)
        return samples
            .filter { $0.start >= window.start && $0.start < window.end }
            .compactMap { levels[String($0.value)] }
            .max()
    }
}
