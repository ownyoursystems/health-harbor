import Foundation

/// The days an export covers. No period is longer than `maxDays`.
public enum ExportPeriod: Hashable, Sendable {
    case lastDays(Int)
    case thisYear
    case custom(start: Day, end: Day)

    /// One year, counting a leap day.
    public static let maxDays = 366

    /// Oldest first, never after `today`. A custom range that is too long keeps its latest days.
    public func days(today: Day, calendar: Calendar) -> [Day] {
        let first: Day, last: Day
        switch self {
        case .lastDays(let count):
            return today.lastDays(min(max(count, 1), Self.maxDays), in: calendar)
        case .thisYear:
            (first, last) = (Day(year: today.year, month: 1, day: 1), today)
        case .custom(let start, let end):
            last = min(end, today)
            first = min(start, last)
        }
        var days: [Day] = []
        var day = last
        while day >= first, days.count < Self.maxDays {
            days.append(day)
            day = day.adding(days: -1, in: calendar)
        }
        return days.reversed()
    }
}
