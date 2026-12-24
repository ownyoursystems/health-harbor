import Foundation

/// How the samples of one Apple Health type become daily numbers.
public enum TypeKind: String, Codable, Sendable {
    /// A quantity type, aggregated by a HealthKit statistics query.
    case quantity
    /// Sleep analysis: asleep time and stages, overlapping sources counted once.
    case sleep
    /// A category type measured as time: minutes covered by its samples, overlaps counted once.
    case categoryMinutes = "category_minutes"
    /// A category type measured as events: number of samples that start on the day.
    case categoryCount = "category_count"
    /// A category type with graded values: the highest level of the day.
    case categoryLevel = "category_level"
}

public enum Stat: String, Codable, Sendable {
    case sum, average, min, max, latest
}

/// One number per day that the receiver stores, with the range it accepts.
public struct CatalogOutput: Codable, Hashable, Sendable {
    public let metric: String
    public let stat: Stat?
    public let min: Double
    public let max: Double
    public let decimals: Int
}

/// One Apple Health type the user can switch on. It asks for one permission and gives one or more metrics.
public struct CatalogType: Codable, Hashable, Sendable, Identifiable {
    public let id: String
    /// The HealthKit identifier, for example HKQuantityTypeIdentifierStepCount.
    public let hk: String
    public let kind: TypeKind
    public let group: String
    public let title: String
    /// HealthKit unit string for quantity types, for example "count/min".
    public let unit: String?
    /// Multiplier applied after reading. HealthKit gives percent as 0 to 1; the catalog stores 0 to 100.
    public let scale: Double?
    public let isDefault: Bool?
    public let sensitive: Bool?
    /// For category_count: only samples with one of these values are counted.
    public let values: [Int]?
    /// For category_level: HealthKit category value to level.
    public let levels: [String: Double]?
    public let outputs: [CatalogOutput]

    enum CodingKeys: String, CodingKey {
        case id, hk, kind, group, title, unit, scale, sensitive, values, levels, outputs
        case isDefault = "default"
    }

    public var metrics: [Metric] { outputs.map { Metric($0.metric) } }
    public var isSensitive: Bool { sensitive ?? false }
}

public struct CatalogGroup: Codable, Hashable, Sendable, Identifiable {
    public let id: String
    public let title: String
}

public enum CatalogError: Error, Equatable {
    case invalid(String)
}

/// Everything the app can read, loaded from metrics.json. The receiver reads a copy of the same file,
/// so a metric name and its range are defined once.
public struct Catalog: Sendable {
    public let groups: [CatalogGroup]
    public let types: [CatalogType]
    private let decimalsByMetric: [String: Int]

    private struct File: Codable {
        let schema: Int
        let groups: [CatalogGroup]
        let types: [CatalogType]
    }

    public static let shared: Catalog = {
        guard let url = Bundle.module.url(forResource: "metrics", withExtension: "json"),
              let data = try? Data(contentsOf: url), let catalog = try? Catalog(data: data) else {
            fatalError("metrics.json is missing or invalid")
        }
        return catalog
    }()

    public init(data: Data) throws {
        let file = try JSONDecoder().decode(File.self, from: data)
        guard file.schema == 1 else { throw CatalogError.invalid("schema") }
        var typeIDs = Set<String>(), metrics = Set<String>()
        let groupIDs = Set(file.groups.map(\.id))
        for type in file.types {
            guard typeIDs.insert(type.id).inserted else { throw CatalogError.invalid("duplicate type \(type.id)") }
            guard groupIDs.contains(type.group) else { throw CatalogError.invalid("unknown group in \(type.id)") }
            guard !type.outputs.isEmpty else { throw CatalogError.invalid("no outputs in \(type.id)") }
            if type.kind == .quantity {
                guard type.unit != nil, type.outputs.allSatisfy({ $0.stat != nil }) else {
                    throw CatalogError.invalid("quantity \(type.id) needs a unit and a stat per output")
                }
            }
            if type.kind == .categoryLevel, (type.levels ?? [:]).isEmpty {
                throw CatalogError.invalid("levels missing in \(type.id)")
            }
            for output in type.outputs {
                guard metrics.insert(output.metric).inserted else { throw CatalogError.invalid("duplicate metric \(output.metric)") }
                guard output.metric.wholeMatch(of: /[a-z][a-z0-9_]{0,47}/) != nil else {
                    throw CatalogError.invalid("bad metric name \(output.metric)")
                }
                guard output.min <= output.max, (0...3).contains(output.decimals) else {
                    throw CatalogError.invalid("bad range in \(output.metric)")
                }
            }
        }
        groups = file.groups
        types = file.types
        decimalsByMetric = Dictionary(uniqueKeysWithValues: file.types.flatMap(\.outputs).map { ($0.metric, $0.decimals) })
    }

    public func types(in group: CatalogGroup) -> [CatalogType] { types.filter { $0.group == group.id } }
    public func types(selected ids: Set<String>) -> [CatalogType] { types.filter { ids.contains($0.id) } }

    /// Types whose title, or whose group title, holds every word of the search text. All types for an empty text.
    public func types(matching text: String) -> [CatalogType] {
        let words = text.split(whereSeparator: \.isWhitespace)
        guard !words.isEmpty else { return types }
        let groupTitles = Dictionary(groups.map { ($0.id, $0.title) }) { first, _ in first }
        return types.filter { type in
            let place = "\(type.title) \(groupTitles[type.group] ?? "")"
            return words.allSatisfy { place.range(of: $0, options: [.caseInsensitive, .diacriticInsensitive]) != nil }
        }
    }
    public func metricNames(selected ids: Set<String>) -> Set<String> {
        Set(types(selected: ids).flatMap { $0.outputs.map(\.metric) })
    }
    public var allIDs: Set<String> { Set(types.map(\.id)) }
    public var defaultSelection: Set<String> { Set(types.filter { $0.isDefault ?? false }.map(\.id)) }
    public func decimals(for metric: Metric) -> Int { decimalsByMetric[metric.rawValue] ?? 2 }
}
