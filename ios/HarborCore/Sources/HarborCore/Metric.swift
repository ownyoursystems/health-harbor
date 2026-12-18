import Foundation

/// A metric name as the receiver stores it. The full list lives in metrics.json.
public struct Metric: RawRepresentable, Hashable, Sendable, ExpressibleByStringLiteral, CustomStringConvertible {
    public let rawValue: String

    public init(rawValue: String) { self.rawValue = rawValue }
    public init(_ name: String) { rawValue = name }
    public init(stringLiteral value: String) { rawValue = value }

    public var description: String { rawValue }

    public static let steps: Metric = "steps"
    public static let restingHeartRate: Metric = "resting_hr_bpm"
    public static let hrvSDNN: Metric = "hrv_sdnn_ms"
    public static let sleepTotal: Metric = "sleep_total_min"
    public static let sleepCore: Metric = "sleep_core_min"
    public static let sleepDeep: Metric = "sleep_deep_min"
    public static let sleepREM: Metric = "sleep_rem_min"
    public static let sleepAwake: Metric = "sleep_awake_min"

    /// Rounded to the decimal places the catalog gives this metric.
    func rounded(_ value: Double, catalog: Catalog = .shared) -> Double {
        let factor = pow(10, Double(catalog.decimals(for: self)))
        return (value * factor).rounded() / factor
    }
}

/// The aggregated values of one day. A metric with no data is absent, never zero.
public struct DaySummary: Equatable, Sendable {
    public let day: Day
    public var metrics: [Metric: Double]

    public init(day: Day, metrics: [Metric: Double] = [:]) {
        (self.day, self.metrics) = (day, metrics)
    }

    /// Joins per-type daily values into one summary per day. Days without any value are left out,
    /// so a day that could not be read never overwrites what the receiver already has.
    public static func merge(days: [Day], _ sources: [[Day: [Metric: Double]]]) -> [DaySummary] {
        days.sorted().compactMap { day in
            var metrics: [Metric: Double] = [:]
            for source in sources {
                for (metric, value) in source[day] ?? [:] where value.isFinite && value >= 0 {
                    metrics[metric] = metric.rounded(value)
                }
            }
            return metrics.isEmpty ? nil : DaySummary(day: day, metrics: metrics)
        }
    }
}

/// What the screen shows for one type. Apple Health never tells an app whether reading was allowed:
/// a denied type simply returns nothing. So "asked and empty" is shown as no access, explicitly.
public enum TypeAccess: Equatable, Sendable {
    case notAsked
    case notChecked
    case noAccessOrNoData
    case hasData(days: Int)

    public static func resolve(asked: Bool, daysWithData: Int?) -> TypeAccess {
        guard asked else { return .notAsked }
        guard let daysWithData else { return .notChecked }
        return daysWithData > 0 ? .hasData(days: daysWithData) : .noAccessOrNoData
    }

    /// Days on which the type gave at least one of its metrics.
    public static func daysWithData(_ type: CatalogType, in summaries: [DaySummary]) -> Int {
        summaries.filter { summary in type.metrics.contains { summary.metrics[$0] != nil } }.count
    }
}
