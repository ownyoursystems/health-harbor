import Foundation

public extension Calendar {
    /// The Gregorian calendar in the phone's time zone. Dates on the wire are Gregorian whatever
    /// calendar the phone is set to, so a Buddhist or Japanese calendar setting must not shift the year.
    static func harbor(timeZone: TimeZone = .current) -> Calendar {
        var calendar = Calendar(identifier: .gregorian)
        calendar.timeZone = timeZone
        return calendar
    }
}

/// A calendar day without a time, written as YYYY-MM-DD.
public struct Day: Hashable, Comparable, Sendable, CustomStringConvertible {
    public let year: Int
    public let month: Int
    public let day: Int

    public init(year: Int, month: Int, day: Int) {
        (self.year, self.month, self.day) = (year, month, day)
    }

    /// The day that contains `date` in the calendar's time zone.
    public init(date: Date, calendar: Calendar) {
        let parts = calendar.dateComponents([.year, .month, .day], from: date)
        self.init(year: parts.year ?? 0, month: parts.month ?? 0, day: parts.day ?? 0)
    }

    public init?(_ text: String) {
        let parts = text.split(separator: "-", omittingEmptySubsequences: false)
        guard parts.count == 3, parts[0].count == 4, parts[1].count == 2, parts[2].count == 2,
              let year = Int(parts[0]), let month = Int(parts[1]), let day = Int(parts[2]),
              (1...12).contains(month), (1...31).contains(day) else { return nil }
        self.init(year: year, month: month, day: day)
    }

    public var description: String {
        String(format: "%04d-%02d-%02d", year, month, day)
    }

    /// Midnight at the start of this day.
    public func start(in calendar: Calendar) -> Date {
        calendar.date(from: DateComponents(year: year, month: month, day: day)) ?? .distantPast
    }

    /// A clock time on this day, for example 18:00.
    public func at(hour: Int, in calendar: Calendar) -> Date {
        calendar.date(from: DateComponents(year: year, month: month, day: day, hour: hour)) ?? .distantPast
    }

    public func adding(days: Int, in calendar: Calendar) -> Day {
        let moved = calendar.date(byAdding: .day, value: days, to: at(hour: 12, in: calendar)) ?? .distantPast
        return Day(date: moved, calendar: calendar)
    }

    /// The `count` days that end with this one, oldest first.
    public func lastDays(_ count: Int, in calendar: Calendar) -> [Day] {
        (0..<max(count, 0)).reversed().map { adding(days: -$0, in: calendar) }
    }

    public static func < (a: Day, b: Day) -> Bool {
        (a.year, a.month, a.day) < (b.year, b.month, b.day)
    }
}
