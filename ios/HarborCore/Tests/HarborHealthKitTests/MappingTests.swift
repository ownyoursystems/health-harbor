#if canImport(HealthKit)
import HarborCore
import HarborHealthKit
import HealthKit
import Testing

/// Checks every catalog entry against the HealthKit of the system that runs the tests.
/// A wrong identifier, unit or aggregation would otherwise only show up on a phone.
@Suite struct MappingTests {
    @Test(arguments: Catalog.shared.types)
    func typeResolves(_ type: CatalogType) throws {
        let sampleType = try #require(HealthKitMapping.sampleType(for: type), "unknown identifier \(type.hk)")
        #expect(sampleType.identifier == type.hk)

        guard type.kind == .quantity else {
            #expect(sampleType is HKCategoryType)
            return
        }
        let quantityType = try #require(sampleType as? HKQuantityType)
        let unit = try #require(HealthKitMapping.unit(for: type))
        #expect(quantityType.is(compatibleWith: unit), "\(type.id): unit \(unit) does not fit")

        // A sum is only valid for cumulative types, the other statistics only for discrete ones.
        let cumulative = quantityType.aggregationStyle == .cumulative
        for output in type.outputs {
            #expect((output.stat == .sum) == cumulative, "\(output.metric): \(String(describing: output.stat)) on a \(cumulative ? "cumulative" : "discrete") type")
        }
    }

    @Test func optionsFollowTheOutputs() throws {
        let heartRate = try #require(Catalog.shared.types.first { $0.id == "heart_rate" })
        #expect(HealthKitMapping.options(for: heartRate) == [.discreteAverage, .discreteMin, .discreteMax])
        let steps = try #require(Catalog.shared.types.first { $0.id == "steps" })
        #expect(HealthKitMapping.options(for: steps) == .cumulativeSum)
        let weight = try #require(Catalog.shared.types.first { $0.id == "body_mass_kg" })
        #expect(HealthKitMapping.options(for: weight) == .mostRecent)
    }

    @Test func menstrualFlowLevelsCoverTheHealthKitValues() throws {
        let flow = try #require(Catalog.shared.types.first { $0.id == "menstrual_flow_level" })
        let levels = try #require(flow.levels)
        #expect(levels[String(HKCategoryValueVaginalBleeding.none.rawValue)] == 0)
        #expect(levels[String(HKCategoryValueVaginalBleeding.unspecified.rawValue)] == 1)
        #expect(levels[String(HKCategoryValueVaginalBleeding.light.rawValue)] == 1)
        #expect(levels[String(HKCategoryValueVaginalBleeding.medium.rawValue)] == 2)
        #expect(levels[String(HKCategoryValueVaginalBleeding.heavy.rawValue)] == 3)
    }

    @Test func standHoursCountOnlyStoodHours() throws {
        let stand = try #require(Catalog.shared.types.first { $0.id == "stand_hours" })
        #expect(stand.values == [HKCategoryValueAppleStandHour.stood.rawValue])
    }
}
#endif
