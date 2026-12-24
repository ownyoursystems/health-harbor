#if canImport(HealthKit)
import Foundation
import HarborCore
import HealthKit

public enum HealthSourceError: LocalizedError {
    case unavailable

    public var errorDescription: String? { "Apple Health is not available on this device." }
}

/// Turns catalog entries into HealthKit types, units and statistics options.
public enum HealthKitMapping {
    /// Nil when this system does not know the identifier.
    public static func sampleType(for type: CatalogType) -> HKSampleType? {
        switch type.kind {
        case .quantity: HKObjectType.quantityType(forIdentifier: HKQuantityTypeIdentifier(rawValue: type.hk))
        case .sleep, .categoryMinutes, .categoryCount, .categoryLevel:
            HKObjectType.categoryType(forIdentifier: HKCategoryTypeIdentifier(rawValue: type.hk))
        }
    }

    public static func unit(for type: CatalogType) -> HKUnit? {
        type.unit.map { HKUnit(from: $0) }
    }

    public static func options(for type: CatalogType) -> HKStatisticsOptions {
        var options: HKStatisticsOptions = []
        for output in type.outputs {
            switch output.stat {
            case .sum: options.insert(.cumulativeSum)
            case .average: options.insert(.discreteAverage)
            case .min: options.insert(.discreteMin)
            case .max: options.insert(.discreteMax)
            case .latest: options.insert(.mostRecent)
            case nil: break
            }
        }
        return options
    }

    static func quantity(_ stat: Stat?, from statistics: HKStatistics) -> HKQuantity? {
        switch stat {
        case .sum: statistics.sumQuantity()
        case .average: statistics.averageQuantity()
        case .min: statistics.minimumQuantity()
        case .max: statistics.maximumQuantity()
        case .latest: statistics.mostRecentQuantity()
        case nil: nil
        }
    }
}

/// Reads daily aggregates from Apple Health for the selected catalog types. Read only: it never asks to write.
public struct HealthKitSource: ReportingHealthSource, @unchecked Sendable {
    private let store = HKHealthStore()
    private let catalog: Catalog
    private let selection: @Sendable () -> Set<String>

    /// `selection` is asked on every run, so a change in the settings applies to the next read.
    public init(catalog: Catalog = .shared, selection: @escaping @Sendable () -> Set<String>) {
        self.catalog = catalog
        self.selection = selection
    }

    public var isAvailable: Bool { HKHealthStore.isHealthDataAvailable() }

    /// True once the permission sheet for this type has been answered. Apple Health does not say how.
    public func wasAsked(_ type: CatalogType) async -> Bool {
        guard let sampleType = HealthKitMapping.sampleType(for: type) else { return false }
        let status = try? await store.statusForAuthorizationRequest(toShare: [], read: [sampleType])
        return status == .unnecessary
    }

    /// Asks for read access to exactly these types. Types answered earlier are not shown again.
    public func requestAccess(for types: [CatalogType]) async throws {
        guard isAvailable else { throw HealthSourceError.unavailable }
        let read = Set(types.compactMap { HealthKitMapping.sampleType(for: $0) as HKObjectType? })
        guard !read.isEmpty else { return }
        try await store.requestAuthorization(toShare: [], read: read)
    }

    /// A type whose read fails is skipped, so one broken type does not stop a sync.
    public func summaries(for days: [Day]) async throws -> [DaySummary] {
        try await read(days).summaries
    }

    /// The same read, with the ids of the types that failed.
    public func read(_ days: [Day]) async throws -> SourceRead {
        guard isAvailable else { throw HealthSourceError.unavailable }
        let days = days.sorted()
        guard !days.isEmpty else { return SourceRead(summaries: []) }
        let calendar = Calendar.harbor()

        var parts: [[Day: [Metric: Double]]] = []
        var failed = Set<String>()
        for type in catalog.types(selected: selection()) {
            do {
                parts.append(try await read(type, days: days, calendar: calendar))
            } catch let error as HKError where error.code == .errorDatabaseInaccessible {
                // The phone is locked: nothing can be read, so the whole run reports it.
                throw error
            } catch {
                // The type is skipped and reported. No data and an unknown type do not come here: they give nothing.
                failed.insert(type.id)
            }
        }
        return SourceRead(summaries: DaySummary.merge(days: days, parts), failedTypeIDs: failed)
    }

    private func read(_ type: CatalogType, days: [Day], calendar: Calendar) async throws -> [Day: [Metric: Double]] {
        guard let sampleType = HealthKitMapping.sampleType(for: type) else { return [:] }
        switch type.kind {
        case .quantity:
            guard let quantityType = sampleType as? HKQuantityType, let unit = HealthKitMapping.unit(for: type),
                  quantityType.is(compatibleWith: unit) else { return [:] }
            return try await statistics(type, quantityType, unit: unit, days: days, calendar: calendar)
        case .sleep:
            let segments = try await samples(sampleType, from: SleepAggregator.window(for: days[0], calendar: calendar).start,
                                             to: SleepAggregator.window(for: days[days.count - 1], calendar: calendar).end)
                .compactMap(Self.sleepSegment)
            return Dictionary(uniqueKeysWithValues: days.map { ($0, SleepAggregator.summarize(segments, day: $0, calendar: calendar)) })
        case .categoryMinutes, .categoryCount, .categoryLevel:
            guard let metric = type.metrics.first else { return [:] }
            let found = try await samples(sampleType, from: days[0].start(in: calendar),
                                          to: days[days.count - 1].adding(days: 1, in: calendar).start(in: calendar))
                .map { CategorySample(start: $0.startDate, end: $0.endDate, value: $0.value) }
            var result: [Day: [Metric: Double]] = [:]
            for day in days {
                let value: Double? = switch type.kind {
                case .categoryMinutes: CategoryAggregator.minutes(found, day: day, calendar: calendar)
                case .categoryCount: CategoryAggregator.count(found, values: type.values, day: day, calendar: calendar)
                default: CategoryAggregator.level(found, levels: type.levels ?? [:], day: day, calendar: calendar)
                }
                if let value { result[day] = [metric: value] }
            }
            return result
        }
    }

    /// One statistics bucket per day. HealthKit merges overlapping sources itself,
    /// so steps counted by both a phone and a watch are not added twice.
    private func statistics(_ type: CatalogType, _ quantityType: HKQuantityType, unit: HKUnit,
                            days: [Day], calendar: Calendar) async throws -> [Day: [Metric: Double]] {
        let start = days[0].start(in: calendar)
        let end = days[days.count - 1].adding(days: 1, in: calendar).start(in: calendar)
        let predicate = HKQuery.predicateForSamples(withStart: start, end: end, options: .strictStartDate)
        let query = HKStatisticsCollectionQueryDescriptor(
            predicate: .quantitySample(type: quantityType, predicate: predicate),
            options: HealthKitMapping.options(for: type),
            anchorDate: start,
            intervalComponents: DateComponents(day: 1))

        let collection: HKStatisticsCollection
        do {
            collection = try await query.result(for: store)
        } catch let error as HKError where error.code == .errorNoData {
            return [:]
        }

        var result: [Day: [Metric: Double]] = [:]
        collection.enumerateStatistics(from: start, to: end) { statistics, _ in
            guard statistics.startDate < end else { return }
            var values: [Metric: Double] = [:]
            for output in type.outputs {
                guard let quantity = HealthKitMapping.quantity(output.stat, from: statistics) else { continue }
                values[Metric(output.metric)] = quantity.doubleValue(for: unit) * (type.scale ?? 1)
            }
            if !values.isEmpty { result[Day(date: statistics.startDate, calendar: calendar)] = values }
        }
        return result
    }

    private func samples(_ type: HKSampleType, from start: Date, to end: Date) async throws -> [HKCategorySample] {
        guard let categoryType = type as? HKCategoryType else { return [] }
        let predicate = HKQuery.predicateForSamples(withStart: start, end: end)
        let query = HKSampleQueryDescriptor(
            predicates: [.categorySample(type: categoryType, predicate: predicate)],
            sortDescriptors: [SortDescriptor(\.startDate)])
        return try await query.result(for: store)
    }

    private static func sleepSegment(_ sample: HKCategorySample) -> SleepSegment? {
        guard let value = HKCategoryValueSleepAnalysis(rawValue: sample.value) else { return nil }
        let stage: SleepStage
        switch value {
        case .inBed: stage = .inBed
        case .awake: stage = .awake
        case .asleepCore: stage = .core
        case .asleepDeep: stage = .deep
        case .asleepREM: stage = .rem
        case .asleepUnspecified: stage = .asleepUnspecified
        @unknown default: return nil
        }
        return SleepSegment(start: sample.startDate, end: sample.endDate, stage: stage)
    }
}
#endif
