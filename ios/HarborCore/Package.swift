// swift-tools-version: 6.0
import PackageDescription

// Aggregation, payload and queue logic. No HealthKit here, so the tests run on macOS.
let package = Package(
    name: "HarborCore",
    platforms: [.iOS(.v18), .macOS(.v15)],
    products: [.library(name: "HarborCore", targets: ["HarborCore"])],
    targets: [
        .target(name: "HarborCore"),
        .testTarget(name: "HarborCoreTests", dependencies: ["HarborCore"]),
    ]
)
