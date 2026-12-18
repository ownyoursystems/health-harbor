import Foundation

/// The names the receiver accepts. Keep in step with METRICS in receiver/validation.py.
public enum Metric: String, CaseIterable, Sendable {
    case steps
    case restingHeartRate = "resting_hr_bpm"
    case hrvSDNN = "hrv_sdnn_ms"
    case sleepTotal = "sleep_total_min"
    case sleepCore = "sleep_core_min"
    case sleepDeep = "sleep_deep_min"
    case sleepREM = "sleep_rem_min"
    case sleepAwake = "sleep_awake_min"

    /// Decimal places kept when the value is sent.
    var decimals: Int {
        switch self {
        case .restingHeartRate, .hrvSDNN: 1
        default: 0
        }
    }

    func rounded(_ value: Double) -> Double {
        let factor = pow(10, Double(decimals))
        return (value * factor).rounded() / factor
    }
}

/// What the app asks Apple Health for. One permission row per case.
public enum TrackedType: String, CaseIterable, Sendable, Identifiable {
    case sleep, restingHeartRate, hrv, steps

    public var id: String { rawValue }

    public var title: String {
        switch self {
        case .sleep: "Sleep"
        case .restingHeartRate: "Resting heart rate"
        case .hrv: "HRV (SDNN)"
        case .steps: "Steps"
        }
    }

    /// The metric that must be present for a day to count as "has data" for this type.
    public var mainMetric: Metric {
        switch self {
        case .sleep: .sleepTotal
        case .restingHeartRate: .restingHeartRate
        case .hrv: .hrvSDNN
        case .steps: .steps
        }
    }
}

/// The aggregated values of one day. A metric with no data is absent, never zero.
public struct DaySummary: Equatable, Sendable {
    public let day: Day
    public var metrics: [Metric: Double]

    public init(day: Day, metrics: [Metric: Double] = [:]) {
        (self.day, self.metrics) = (day, metrics)
    }

    /// Joins per-metric daily values into one summary per day. Days without any value are left out,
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

    public static func daysWithData(_ type: TrackedType, in summaries: [DaySummary]) -> Int {
        summaries.filter { $0.metrics[type.mainMetric] != nil }.count
    }
}
