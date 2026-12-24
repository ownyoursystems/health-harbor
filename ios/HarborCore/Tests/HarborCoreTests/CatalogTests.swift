import Foundation
import Testing
@testable import HarborCore

// All values in these tests are synthetic.

@Suite struct CatalogTests {
    let catalog = Catalog.shared

    @Test func loadsAndCoversEveryGroup() {
        #expect(catalog.types.count >= 80)
        #expect(catalog.groups.map(\.id) == ["activity", "heart", "respiratory", "body", "sleep", "mindfulness", "hearing", "cycle", "nutrition"])
        for group in catalog.groups {
            #expect(!catalog.types(in: group).isEmpty, "group \(group.id) is empty")
        }
    }

    @Test func defaultSelectionIsTheOriginalFour() {
        #expect(catalog.defaultSelection == ["sleep", "resting_hr_bpm", "hrv_sdnn_ms", "steps"])
    }

    /// Rows stored before the catalog existed must keep their names.
    @Test func originalMetricNamesAreKept() {
        let names = Set(catalog.types.flatMap(\.outputs).map(\.metric))
        for name in ["steps", "resting_hr_bpm", "hrv_sdnn_ms", "sleep_total_min", "sleep_core_min", "sleep_deep_min", "sleep_rem_min", "sleep_awake_min"] {
            #expect(names.contains(name))
        }
    }

    @Test func cycleTrackingIsSensitiveAndOffByDefault() {
        let cycle = catalog.types.filter { $0.group == "cycle" }
        #expect(!cycle.isEmpty)
        #expect(cycle.allSatisfy { $0.isSensitive })
        #expect(cycle.allSatisfy { !catalog.defaultSelection.contains($0.id) })
    }

    @Test func selectionKeepsCatalogOrderAndIgnoresUnknownIDs() {
        let selected = catalog.types(selected: ["steps", "sleep", "no_such_type"]).map(\.id)
        #expect(selected == ["steps", "sleep"])
    }

    @Test func decimalsComeFromTheCatalog() {
        #expect(Metric.steps.rounded(8123.6) == 8124)
        #expect(Metric("hrv_sdnn_ms").rounded(41.94) == 41.9)
        #expect(Metric("body_mass_kg").rounded(60.126) == 60.13)
    }

    /// The receiver validates against its own copy of the file. The two copies must be identical.
    @Test func receiverCopyIsIdentical() throws {
        let root = URL(fileURLWithPath: #filePath).deletingLastPathComponent()
            .appendingPathComponent("../../../..").standardizedFileURL
        let ours = try Data(contentsOf: root.appendingPathComponent("ios/HarborCore/Sources/HarborCore/Resources/metrics.json"))
        let theirs = try Data(contentsOf: root.appendingPathComponent("receiver/health_harbor_receiver/metrics.json"))
        #expect(ours == theirs, "copy ios/HarborCore/Sources/HarborCore/Resources/metrics.json to receiver/health_harbor_receiver/")
    }

    @Test func rejectsBrokenDefinitions() {
        func catalog(_ type: String) throws -> Catalog {
            try Catalog(data: Data(#"{"schema":1,"groups":[{"id":"g","title":"G"}],"types":[\#(type)]}"#.utf8))
        }
        let good = #"{"id":"a","hk":"X","kind":"quantity","group":"g","title":"A","unit":"count","outputs":[{"metric":"a","stat":"sum","min":0,"max":1,"decimals":0}]}"#
        #expect(throws: Never.self) { try catalog(good) }
        #expect(throws: CatalogError.self) { try catalog(good + "," + good) }
        #expect(throws: CatalogError.self) { try catalog(good.replacingOccurrences(of: #""group":"g""#, with: #""group":"other""#)) }
        #expect(throws: CatalogError.self) { try catalog(good.replacingOccurrences(of: #""unit":"count","#, with: "")) }
        #expect(throws: CatalogError.self) { try catalog(good.replacingOccurrences(of: #""stat":"sum","#, with: "")) }
        #expect(throws: CatalogError.self) { try catalog(good.replacingOccurrences(of: #""metric":"a""#, with: #""metric":"Bad Name""#)) }
        #expect(throws: CatalogError.self) { try catalog(good.replacingOccurrences(of: #""max":1"#, with: #""max":-1"#)) }
        #expect(throws: (any Error).self) { try catalog(good.replacingOccurrences(of: "quantity", with: "waveform")) }
    }
}

@Suite struct CategoryAggregatorTests {
    func sample(_ from: Double, _ to: Double, _ value: Int = 0, day: Day = tenth) -> CategorySample {
        CategorySample(start: time(day, from), end: time(day, to), value: value)
    }

    @Test func minutesCountOverlapsOnce() {
        // Two apps recorded the same session, and there was a second session later.
        let samples = [sample(7, 7.5), sample(7.25, 7.5), sample(20, 20.25)]
        #expect(CategoryAggregator.minutes(samples, day: tenth, calendar: utc) == 45)
    }

    @Test func minutesAreClippedAtMidnight() {
        let lateSession = [sample(23.5, 24.5)]
        #expect(CategoryAggregator.minutes(lateSession, day: tenth, calendar: utc) == 30)
        #expect(CategoryAggregator.minutes(lateSession, day: tenth.adding(days: 1, in: utc), calendar: utc) == 30)
        #expect(CategoryAggregator.minutes(lateSession, day: tenth.adding(days: -1, in: utc), calendar: utc) == nil)
    }

    @Test func countUsesTheStartDayAndTheValueFilter() {
        let samples = [sample(8, 9, 0), sample(9, 10, 1), sample(10, 11, 0), sample(-1, 0.5, 0)]
        #expect(CategoryAggregator.count(samples, values: nil, day: tenth, calendar: utc) == 3)
        #expect(CategoryAggregator.count(samples, values: [0], day: tenth, calendar: utc) == 2)
        #expect(CategoryAggregator.count(samples, values: [7], day: tenth, calendar: utc) == nil)
        #expect(CategoryAggregator.count([], values: nil, day: tenth, calendar: utc) == nil)
    }

    @Test func levelIsTheHighestOfTheDay() {
        let levels = ["1": 1.0, "2": 1, "3": 2, "4": 3, "5": 0]
        #expect(CategoryAggregator.level([sample(8, 8, 2), sample(20, 20, 4)], levels: levels, day: tenth, calendar: utc) == 3)
        #expect(CategoryAggregator.level([sample(8, 8, 5)], levels: levels, day: tenth, calendar: utc) == 0)
        #expect(CategoryAggregator.level([sample(8, 8, 99)], levels: levels, day: tenth, calendar: utc) == nil)
        #expect(CategoryAggregator.level([sample(30, 30, 3)], levels: levels, day: tenth, calendar: utc) == nil)
    }
}

@Suite struct CatalogSearchTests {
    let catalog = Catalog.shared

    @Test func anEmptySearchShowsEverything() {
        #expect(catalog.types(matching: "") == catalog.types)
        #expect(catalog.types(matching: "  \n") == catalog.types)
    }

    @Test func titlesAreSearchedWithoutRegardToCase() {
        #expect(catalog.types(matching: "STEPS").map(\.id).contains("steps"))
        #expect(Set(catalog.types(matching: "wheelchair").map(\.id)) == ["distance_wheelchair_km", "wheelchair_pushes"])
        #expect(catalog.types(matching: "distance wheel").map(\.id) == ["distance_wheelchair_km"])
    }

    @Test func aGroupTitleFindsItsTypes() {
        let found = catalog.types(matching: "nutrition")
        #expect(!found.isEmpty)
        #expect(Set(found.map(\.id)).isSuperset(of: catalog.types.filter { $0.group == "nutrition" }.map(\.id)))
    }

    @Test func nothingIsFoundForTextThatIsNowhere() {
        #expect(catalog.types(matching: "zzzz").isEmpty)
        #expect(catalog.types(matching: "steps zzzz").isEmpty)
    }
}
