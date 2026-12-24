import Foundation

/// One whole day as it goes over the wire and as it waits in the queue.
public struct DayEntry: Codable, Equatable, Sendable {
    public let date: String
    public let metrics: [String: Double]

    init(date: String, metrics: [String: Double]) {
        (self.date, self.metrics) = (date, metrics)
    }

    public init(_ summary: DaySummary) {
        date = summary.day.description
        metrics = Dictionary(uniqueKeysWithValues: summary.metrics.map { ($0.key.rawValue, $0.value) })
    }
}

/// Content of POST /v2/days, before it is sealed. The same days sent twice give the same rows on the receiver.
public struct DaysPayload: Codable, Equatable, Sendable {
    public static let schemaVersion = 1
    public static let defaultSource = "apple_health"

    public let schema: Int
    public let source: String
    public let days: [DayEntry]

    public init(source: String = DaysPayload.defaultSource, days: [DayEntry]) {
        schema = Self.schemaVersion
        self.source = source
        self.days = days.sorted { $0.date < $1.date }
    }

    /// Sorted keys, so the same input always gives the same bytes.
    public func encoded() throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return try encoder.encode(self)
    }
}
