import BackgroundTasks
import Foundation
import HarborCore
import HarborHealthKit
import Observation

/// State of the screens and the place where a sync run is started.
@MainActor
@Observable
final class AppModel {
    static let refreshTaskID = "\(Bundle.main.bundleIdentifier ?? "healthharbor").refresh"
    /// A foreground run is skipped when the last one was more recent than this.
    private static let foregroundInterval: TimeInterval = 15 * 60

    let catalog = Catalog.shared
    private(set) var selection: Set<String>
    private(set) var access: [String: TypeAccess] = [:]
    private(set) var needsPermissionRequest = false
    private(set) var healthAvailable = true
    private(set) var lastSuccess: Date?
    private(set) var lastMessage: String?
    private(set) var waitingDays = 0
    private(set) var isSending = false
    private(set) var isConfigured = false
    private(set) var hasAgreed: Bool

    private let health: HealthKitSource
    private let settings = SettingsStore()
    private let engine: SyncEngine
    private var asked: [String: Bool] = [:]
    private var lastAttempt = Date.distantPast

    var selectedTypes: [CatalogType] { catalog.types(selected: selection) }

    init() {
        let settings = settings
        DeviceKey.removeOldItems()
        health = HealthKitSource { settings.selectedTypeIDs }
        let queueFile = Self.queueFile()
        engine = SyncEngine(source: health, transport: ReceiverTransport(settings: settings), queueFile: queueFile)
        if queueFile == nil {
            lastMessage = "The folder for waiting days could not be kept out of device backups. Days that are not delivered are held in memory only and are lost when the app closes."
        } else if settings.needsNewPairing {
            lastMessage = "This version needs a new pairing. Update the receiver, then pair again in Settings."
        }
        selection = settings.selectedTypeIDs.intersection(Catalog.shared.allIDs)
        lastSuccess = settings.lastSuccess
        isConfigured = settings.isConfigured
        hasAgreed = settings.hasAgreed
    }

    func agree() async {
        settings.hasAgreed = true
        hasAgreed = true
        await foreground()
    }

    /// The queue holds health values, so its folder is kept out of device backups. When that cannot be
    /// arranged there is no queue file: nil keeps the waiting days in memory, where no backup finds them.
    private static func queueFile() -> URL? {
        var folder = URL.applicationSupportDirectory.appending(path: "HealthHarbor", directoryHint: .isDirectory)
        var values = URLResourceValues()
        values.isExcludedFromBackup = true
        do {
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            try folder.setResourceValues(values)
            guard try folder.resourceValues(forKeys: [.isExcludedFromBackupKey]).isExcludedFromBackup == true else { return nil }
        } catch {
            return nil
        }
        return folder.appending(path: "queue.json")
    }

    func foreground() async {
        guard hasAgreed else { return }
        await refreshPermissionState()
        waitingDays = await engine.waitingDays
        if Date().timeIntervalSince(lastAttempt) > Self.foregroundInterval {
            await send()
        }
    }

    /// Changes which types are read. Nothing is asked of Apple Health until the user taps the allow button.
    func setSelection(_ ids: Set<String>) {
        selection = ids.intersection(catalog.allIDs)
        settings.selectedTypeIDs = selection
        access = access.filter { selection.contains($0.key) }
    }

    func selectionChanged() async {
        await engine.keepOnly(metrics: catalog.metricNames(selected: selection))
        waitingDays = await engine.waitingDays
        await refreshPermissionState()
    }

    /// Shows the Apple Health sheet for the selected types that were not asked about yet.
    func requestAccess() async {
        guard hasAgreed else { return }
        do {
            try await health.requestAccess(for: selectedTypes)
        } catch {
            lastMessage = "Apple Health: \(error.localizedDescription)"
        }
        await refreshPermissionState()
        await send()
    }

    func send() async {
        guard hasAgreed else { return }
        isConfigured = settings.isConfigured
        guard !isSending else { return }
        isSending = true
        defer { isSending = false }
        lastAttempt = Date()
        await engine.keepOnly(metrics: catalog.metricNames(selected: selection))

        let calendar = Calendar.harbor()
        let report = await engine.run(today: Day(date: Date(), calendar: calendar), calendar: calendar)
        apply(report)
    }

    func backgroundRefresh() async {
        guard hasAgreed else { return }
        scheduleRefresh()
        await send()
    }

    func scheduleRefresh() {
        guard hasAgreed else { return }
        let request = BGAppRefreshTaskRequest(identifier: Self.refreshTaskID)
        request.earliestBeginDate = Date(timeIntervalSinceNow: 60 * 60)
        // Fails on the simulator and when background refresh is switched off. The foreground run still works.
        try? BGTaskScheduler.shared.submit(request)
    }

    func discardQueue() async {
        await engine.discardQueue()
        waitingDays = 0
    }

    func settingsChanged() {
        isConfigured = settings.isConfigured
    }

    private func apply(_ report: SyncReport) {
        guard !report.skipped else { return }
        waitingDays = report.waiting
        if report.readError == nil {
            for type in selectedTypes {
                access[type.id] = .resolve(asked: asked[type.id] ?? false, daysWithData: TypeAccess.daysWithData(type, in: report.collected))
            }
        }
        if report.sent > 0 {
            lastSuccess = Date()
            settings.lastSuccess = lastSuccess
        }

        if let error = report.sendError {
            lastMessage = "Not sent, \(report.waiting) day(s) waiting: \(error)"
        } else if let error = report.rejectionError {
            lastMessage = "Sent \(report.sent) day(s). \(report.rejected) day(s) were not accepted and left the queue: \(error)"
        } else if let error = report.readError {
            lastMessage = "Could not read Apple Health: \(error)"
        } else if report.sent > 0 {
            lastMessage = "Sent \(report.sent) day(s)."
        } else if selection.isEmpty {
            lastMessage = "No data types are selected."
        } else if needsPermissionRequest {
            lastMessage = "Allow reading in Apple Health first."
        } else {
            lastMessage = "Nothing to send: Apple Health returned no data for the last 7 days."
        }
    }

    private func refreshPermissionState() async {
        healthAvailable = health.isAvailable
        guard healthAvailable else { return }
        for type in selectedTypes {
            asked[type.id] = await health.wasAsked(type)
        }
        needsPermissionRequest = selectedTypes.contains { asked[$0.id] == false }
        for type in selectedTypes where asked[type.id] == false || access[type.id] == nil {
            access[type.id] = .resolve(asked: asked[type.id] ?? false, daysWithData: nil)
        }
    }
}
