import BackgroundTasks
import Foundation
import HarborCore
import Observation

/// State of the single screen and the place where a sync run is started.
@MainActor
@Observable
final class AppModel {
    static let refreshTaskID = "\(Bundle.main.bundleIdentifier ?? "healthharbor").refresh"
    /// A foreground run is skipped when the last one was more recent than this.
    private static let foregroundInterval: TimeInterval = 15 * 60

    private(set) var access: [TrackedType: TypeAccess] = [:]
    private(set) var needsPermissionRequest = false
    private(set) var healthAvailable = true
    private(set) var lastSuccess: Date?
    private(set) var lastMessage: String?
    private(set) var waitingDays = 0
    private(set) var isSending = false
    private(set) var isConfigured = false

    private let health = HealthKitSource()
    private let settings = SettingsStore()
    private let engine: SyncEngine
    private var asked: [TrackedType: Bool] = [:]
    private var lastAttempt = Date.distantPast

    init() {
        engine = SyncEngine(source: health, transport: ReceiverTransport(settings: settings), queueFile: Self.queueFile())
        lastSuccess = settings.lastSuccess
        isConfigured = settings.isConfigured
    }

    /// The queue holds health values, so its folder is kept out of device backups.
    private static func queueFile() -> URL {
        var folder = URL.applicationSupportDirectory.appending(path: "HealthHarbor", directoryHint: .isDirectory)
        try? FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        try? folder.setResourceValues(values)
        return folder.appending(path: "queue.json")
    }

    func foreground() async {
        await refreshPermissionState()
        waitingDays = await engine.waitingDays
        if Date().timeIntervalSince(lastAttempt) > Self.foregroundInterval {
            await send()
        }
    }

    /// Shows the Apple Health sheet once, for all four types together.
    func requestAccess() async {
        do {
            try await health.requestAccess()
        } catch {
            lastMessage = "Apple Health: \(error.localizedDescription)"
        }
        await refreshPermissionState()
        await send()
    }

    func send() async {
        isConfigured = settings.isConfigured
        guard !isSending else { return }
        isSending = true
        defer { isSending = false }
        lastAttempt = Date()

        let calendar = Calendar.current
        let report = await engine.run(today: Day(date: Date(), calendar: calendar), calendar: calendar)
        apply(report)
    }

    func backgroundRefresh() async {
        scheduleRefresh()
        await send()
    }

    func scheduleRefresh() {
        let request = BGAppRefreshTaskRequest(identifier: Self.refreshTaskID)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 60 * 60)
        // Fails on the simulator and when background refresh is switched off. The foreground run still works.
        try? BGTaskScheduler.shared.submit(request)
    }

    func settingsChanged() {
        isConfigured = settings.isConfigured
    }

    private func apply(_ report: SyncReport) {
        guard !report.skipped else { return }
        waitingDays = report.waiting
        if report.readError == nil {
            for type in TrackedType.allCases {
                access[type] = .resolve(asked: asked[type] ?? false, daysWithData: TypeAccess.daysWithData(type, in: report.collected))
            }
        }
        if report.sent > 0 {
            lastSuccess = Date()
            settings.lastSuccess = lastSuccess
        }

        if let error = report.sendError {
            lastMessage = "Not sent, \(report.waiting) day(s) waiting: \(error)"
        } else if let error = report.readError {
            lastMessage = needsPermissionRequest ? "Allow reading in Apple Health first." : "Could not read Apple Health: \(error)"
        } else if report.sent > 0 {
            lastMessage = "Sent \(report.sent) day(s)."
        } else {
            lastMessage = "Nothing to send: Apple Health returned no data for the last 7 days."
        }
    }

    private func refreshPermissionState() async {
        healthAvailable = health.isAvailable
        guard healthAvailable else { return }
        for type in TrackedType.allCases {
            asked[type] = await health.wasAsked(type)
        }
        needsPermissionRequest = asked.values.contains(false)
        for type in TrackedType.allCases where asked[type] == false || access[type] == nil {
            access[type] = .resolve(asked: asked[type] ?? false, daysWithData: nil)
        }
    }
}
