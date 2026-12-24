import Foundation

public enum LoopbackError: Error, Equatable, LocalizedError {
    case malformed
    case invalid(String)

    public var errorDescription: String? {
        switch self {
        case .malformed: "The payload is not valid JSON of the expected shape."
        case .invalid(let reason): "The payload was refused: \(reason)."
        }
    }
}

/// A transport for demo mode: validates the payload like the receiver does and keeps it in memory. No network.
public actor LoopbackTransport: Transport {
    private let ranges: [String: ClosedRange<Double>]
    private var stored: [String: DayEntry] = [:]
    public private(set) var bodies: [Data] = []

    public init(catalog: Catalog = .shared) {
        ranges = Dictionary(uniqueKeysWithValues: catalog.types.flatMap(\.outputs).map { ($0.metric, $0.min...$0.max) })
    }

    public func send(_ body: Data) async throws {
        guard let payload = try? JSONDecoder().decode(DaysPayload.self, from: body) else { throw LoopbackError.malformed }
        guard payload.schema == DaysPayload.schemaVersion else { throw LoopbackError.invalid("unknown schema") }
        guard !payload.days.isEmpty else { throw LoopbackError.invalid("no days") }
        for entry in payload.days {
            guard Day(entry.date) != nil else { throw LoopbackError.invalid("bad date \(entry.date)") }
            guard !entry.metrics.isEmpty else { throw LoopbackError.invalid("no metrics on \(entry.date)") }
            for (name, value) in entry.metrics {
                guard let range = ranges[name] else { throw LoopbackError.invalid("unknown metric \(name)") }
                guard value.isFinite, range.contains(value) else { throw LoopbackError.invalid("\(name) is out of range") }
            }
        }
        for entry in payload.days { stored[entry.date] = entry }
        bodies.append(body)
    }

    /// Days held in memory, oldest first. A day sent again replaces the earlier one, like on the receiver.
    public var days: [DayEntry] { stored.values.sorted { $0.date < $1.date } }

    public func reset() {
        stored = [:]
        bodies = []
    }
}

extension DayEntry {
    /// The entry as readable JSON with sorted keys, for showing exactly what would be sent.
    public func prettyJSON() -> String {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.prettyPrinted, .sortedKeys]
        return (try? encoder.encode(self)).map { String(decoding: $0, as: UTF8.self) } ?? ""
    }
}

/// Bundled sample values for demo mode. Needs no Apple Health. Types without a sample give no data.
public struct DemoSource: ReportingHealthSource {
    private let catalog: Catalog
    private let selection: @Sendable () -> Set<String>

    /// Type ids that have sample values.
    public static let sampleTypeIDs: [String] = ["steps", "resting_hr_bpm", "hrv_sdnn_ms", "sleep", "heart_rate"]

    private static let samples: [[String: Double]] = [
        ["steps": 8120, "resting_hr_bpm": 58.5, "hrv_sdnn_ms": 41.9, "sleep_total_min": 441, "sleep_core_min": 236, "sleep_deep_min": 78, "sleep_rem_min": 99, "sleep_awake_min": 28,
         "heart_rate_avg_bpm": 72.4, "heart_rate_min_bpm": 52, "heart_rate_max_bpm": 141],
        ["steps": 10432, "resting_hr_bpm": 57.8, "hrv_sdnn_ms": 45.3, "sleep_total_min": 468, "sleep_core_min": 247, "sleep_deep_min": 85, "sleep_rem_min": 106, "sleep_awake_min": 21,
         "heart_rate_avg_bpm": 75.1, "heart_rate_min_bpm": 51, "heart_rate_max_bpm": 156],
        ["steps": 5316, "resting_hr_bpm": 60.2, "hrv_sdnn_ms": 38.7, "sleep_total_min": 397, "sleep_core_min": 214, "sleep_deep_min": 61, "sleep_rem_min": 92, "sleep_awake_min": 35,
         "heart_rate_avg_bpm": 69.8, "heart_rate_min_bpm": 54, "heart_rate_max_bpm": 118],
        ["steps": 12874, "resting_hr_bpm": 57.1, "hrv_sdnn_ms": 47.0, "sleep_total_min": 455, "sleep_core_min": 240, "sleep_deep_min": 82, "sleep_rem_min": 101, "sleep_awake_min": 24,
         "heart_rate_avg_bpm": 78.6, "heart_rate_min_bpm": 50, "heart_rate_max_bpm": 163],
        ["steps": 6740, "resting_hr_bpm": 59.4, "hrv_sdnn_ms": 40.2, "sleep_total_min": 422, "sleep_core_min": 227, "sleep_deep_min": 70, "sleep_rem_min": 95, "sleep_awake_min": 30,
         "heart_rate_avg_bpm": 71.3, "heart_rate_min_bpm": 53, "heart_rate_max_bpm": 129],
        ["steps": 9055, "resting_hr_bpm": 58.0, "hrv_sdnn_ms": 43.6, "sleep_total_min": 480, "sleep_core_min": 255, "sleep_deep_min": 88, "sleep_rem_min": 108, "sleep_awake_min": 19,
         "heart_rate_avg_bpm": 73.9, "heart_rate_min_bpm": 52, "heart_rate_max_bpm": 147],
        ["steps": 3988, "resting_hr_bpm": 61.0, "hrv_sdnn_ms": 36.4, "sleep_total_min": 383, "sleep_core_min": 205, "sleep_deep_min": 58, "sleep_rem_min": 88, "sleep_awake_min": 32,
         "heart_rate_avg_bpm": 68.2, "heart_rate_min_bpm": 55, "heart_rate_max_bpm": 112],
    ]

    public init(catalog: Catalog = .shared, selection: @escaping @Sendable () -> Set<String>) {
        self.catalog = catalog
        self.selection = selection
    }

    /// Sample values never fail to read.
    public func read(_ days: [Day]) async throws -> SourceRead {
        SourceRead(summaries: try await summaries(for: days))
    }

    public func summaries(for days: [Day]) async throws -> [DaySummary] {
        let types = catalog.types(selected: selection()).filter { Self.sampleTypeIDs.contains($0.id) }
        let wanted = Set(types.flatMap { $0.outputs.map(\.metric) })
        let sources = days.map { day -> [Day: [Metric: Double]] in
            let index = (day.year * 372 + day.month * 31 + day.day) % Self.samples.count
            let values = Self.samples[index].filter { wanted.contains($0.key) }
            return [day: Dictionary(uniqueKeysWithValues: values.map { (Metric($0.key), $0.value) })]
        }
        return DaySummary.merge(days: days, sources)
    }
}
