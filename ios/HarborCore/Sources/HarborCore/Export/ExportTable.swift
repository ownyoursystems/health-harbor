import Foundation

/// One column of an export: a metric with the name, unit and rounding the catalog gives it.
public struct ExportColumn: Hashable, Sendable {
    public let metric: Metric
    /// Readable name, for example "Heart rate, average".
    public let label: String
    public let unit: String
    public let decimals: Int
    public let group: String
}

/// The values of a period, ready to be written as CSV, Markdown or PDF.
/// Columns follow the catalog order. A value that Apple Health did not give stays absent, never zero.
public struct ExportTable: Sendable {
    /// Every day of the period, oldest first, with or without data.
    public let days: [Day]
    /// Metrics that have at least one value in the period.
    public let columns: [ExportColumn]
    /// Selected metrics without any value in the period.
    public let emptyColumns: [ExportColumn]
    public let source: String
    private let values: [Day: [Metric: Double]]

    public init(days: [Day], typeIDs: Set<String>, summaries: [DaySummary],
                source: String = DaysPayload.defaultSource, catalog: Catalog = .shared) {
        let days = Array(Set(days)).sorted()
        let wanted = Set(days)
        var values: [Day: [Metric: Double]] = [:]
        for summary in summaries where wanted.contains(summary.day) {
            values[summary.day, default: [:]].merge(summary.metrics) { _, new in new }
        }
        let seen = Set(values.values.flatMap(\.keys))
        let all = catalog.types(selected: typeIDs).flatMap { type in
            type.outputs.map { output in
                ExportColumn(metric: Metric(output.metric), label: Self.label(type, output),
                             unit: Self.unit(type), decimals: output.decimals, group: type.group)
            }
        }
        self.days = days
        self.values = values
        self.source = source
        columns = all.filter { seen.contains($0.metric) }
        emptyColumns = all.filter { !seen.contains($0.metric) }
    }

    public var hasValues: Bool { !columns.isEmpty }

    /// The value as text with the catalog's decimal places and a dot as decimal mark. Nil when there is none.
    public func text(_ day: Day, _ column: ExportColumn) -> String? {
        values[day]?[column.metric].map { String(format: "%.\(column.decimals)f", locale: Locale(identifier: "en_US_POSIX"), $0) }
    }

    public func columns(in group: CatalogGroup) -> [ExportColumn] { columns.filter { $0.group == group.id } }

    /// For example health-harbor-2026-03-01_2026-03-07.
    public var fileStem: String {
        guard let first = days.first, let last = days.last else { return "health-harbor" }
        return "health-harbor-\(first)_\(last)"
    }

    static func unit(_ type: CatalogType) -> String {
        switch type.kind {
        case .quantity:
            let unit = type.unit ?? ""
            return ["degC": "°C", "dBASPL": "dB", "ml/kg*min": "mL/kg/min", "km/hr": "km/h"][unit] ?? unit
        case .sleep, .categoryMinutes: return "min"
        case .categoryCount: return "count"
        case .categoryLevel: return "level"
        }
    }

    static func label(_ type: CatalogType, _ output: CatalogOutput) -> String {
        guard type.outputs.count > 1 else { return type.title }
        let part: String
        switch output.stat {
        case .average: part = "average"
        case .min: part = "lowest"
        case .max: part = "highest"
        case .sum: part = "total"
        case .latest: part = "latest"
        case nil:
            // Sleep stages: sleep_deep_min gives "deep".
            let words = output.metric.split(separator: "_").dropFirst().dropLast()
            part = words.joined(separator: " ") == "rem" ? "REM" : words.joined(separator: " ")
        }
        return "\(type.title), \(part)"
    }
}
