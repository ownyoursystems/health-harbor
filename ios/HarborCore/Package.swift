// swift-tools-version: 6.2
import PackageDescription

let package = Package(
    name: "HarborCore",
    platforms: [.iOS(.v26), .macOS(.v26)],
    products: [
        .library(name: "HarborCore", targets: ["HarborCore"]),
        .library(name: "HarborHealthKit", targets: ["HarborHealthKit"]),
    ],
    targets: [
        // Catalog, aggregation, payload and queue logic. No HealthKit, so it stays plain and testable.
        .target(name: "HarborCore", resources: [.copy("Resources/metrics.json")]),
        // The HealthKit queries. On macOS only the type and unit mapping can be tested: there is no Health store.
        .target(name: "HarborHealthKit", dependencies: ["HarborCore"], swiftSettings: [.swiftLanguageMode(.v5)]),
        .testTarget(name: "HarborCoreTests", dependencies: ["HarborCore"], resources: [.copy("Vectors")]),
        .testTarget(name: "HarborHealthKitTests", dependencies: ["HarborHealthKit"]),
    ]
)
