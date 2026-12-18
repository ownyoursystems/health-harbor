import Foundation
import HarborCore
import HealthKit

enum HealthSourceError: LocalizedError {
    case unavailable

    var errorDescription: String? { "Apple Health is not available on this device." }
}

/// Reads daily aggregates from Apple Health. Read only: the app never asks to write.
struct HealthKitSource: HealthSource, @unchecked Sendable {
    private let store = HKHealthStore()

    var isAvailable: Bool { HKHealthStore.isHealthDataAvailable() }

    private static func objectType(_ type: TrackedType) -> HKObjectType {
        switch type {
        case .sleep: HKCategoryType(.sleepAnalysis)
        case .restingHeartRate: HKQuantityType(.restingHeartRate)
        case .hrv: HKQuantityType(.heartRateVariabilitySDNN)
        case .steps: HKQuantityType(.stepCount)
        }
    }

    /// True once the permission sheet for this type has been answered. Apple Health does not say how.
    func wasAsked(_ type: TrackedType) async -> Bool {
        let status = try? await store.statusForAuthorizationRequest(toShare: [], read: [Self.objectType(type)])
        return status == .unnecessary
    }

    func requestAccess() async throws {
        guard isAvailable else { throw HealthSourceError.unavailable }
        try await store.requestAuthorization(toShare: [], read: Set(TrackedType.allCases.map(Self.objectType)))
    }

    func summaries(for days: [Day]) async throws -> [DaySummary] {
        guard isAvailable else { throw HealthSourceError.unavailable }
        let days = days.sorted()
        guard let first = days.first, let last = days.last else { return [] }
        let calendar = Calendar.current

        let steps = try await daily(.stepCount, .steps, sum: true, unit: .count(), first: first, last: last, calendar: calendar)
        let resting = try await daily(.restingHeartRate, .restingHeartRate, sum: false,
                                      unit: .count().unitDivided(by: .minute()), first: first, last: last, calendar: calendar)
        let hrv = try await daily(.heartRateVariabilitySDNN, .hrvSDNN, sum: false,
                                  unit: .secondUnit(with: .milli), first: first, last: last, calendar: calendar)
        let sleep = try await sleep(days: days, calendar: calendar)
        return DaySummary.merge(days: days, [steps, resting, hrv, sleep])
    }

    /// One statistics bucket per day. HealthKit merges overlapping sources itself,
    /// so steps counted by both a phone and a watch are not added twice.
    private func daily(_ identifier: HKQuantityTypeIdentifier, _ metric: Metric, sum: Bool, unit: HKUnit,
                       first: Day, last: Day, calendar: Calendar) async throws -> [Day: [Metric: Double]] {
        let start = first.start(in: calendar)
        let end = last.adding(days: 1, in: calendar).start(in: calendar)
        let predicate = HKQuery.predicateForSamples(withStart: start, end: end, options: .strictStartDate)
        let query = HKStatisticsCollectionQueryDescriptor(
            predicate: .quantitySample(type: HKQuantityType(identifier), predicate: predicate),
            options: sum ? .cumulativeSum : .discreteAverage,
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
            guard statistics.startDate < end,
                  let quantity = sum ? statistics.sumQuantity() : statistics.averageQuantity() else { return }
            result[Day(date: statistics.startDate, calendar: calendar)] = [metric: quantity.doubleValue(for: unit)]
        }
        return result
    }

    private func sleep(days: [Day], calendar: Calendar) async throws -> [Day: [Metric: Double]] {
        guard let first = days.first, let last = days.last else { return [:] }
        let start = SleepAggregator.window(for: first, calendar: calendar).start
        let end = SleepAggregator.window(for: last, calendar: calendar).end
        let predicate = HKQuery.predicateForSamples(withStart: start, end: end)
        let query = HKSampleQueryDescriptor(
            predicates: [.categorySample(type: HKCategoryType(.sleepAnalysis), predicate: predicate)],
            sortDescriptors: [SortDescriptor(\.startDate)])

        let segments = try await query.result(for: store).compactMap { sample -> SleepSegment? in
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

        var result: [Day: [Metric: Double]] = [:]
        for day in days {
            result[day] = SleepAggregator.summarize(segments, day: day, calendar: calendar)
        }
        return result
    }
}
