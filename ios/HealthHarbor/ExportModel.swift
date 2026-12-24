import Foundation
import HarborCore
import HarborHealthKit
import Observation

enum ExportFormat: String, CaseIterable, Identifiable {
    case csv = "CSV"
    case markdown = "Markdown"
    case pdf = "PDF"

    var id: String { rawValue }
    var fileExtension: String {
        switch self {
        case .csv: "csv"
        case .markdown: "md"
        case .pdf: "pdf"
        }
    }
}

enum PeriodChoice: String, CaseIterable, Identifiable {
    case week = "Last 7 days"
    case month = "Last 30 days"
    case quarter = "Last 90 days"
    case year = "This year"
    case custom = "Custom"

    var id: String { rawValue }
}

/// Where export reads from: Apple Health, or the built-in sample values in demo mode.
struct ExportSource {
    let isDemo: Bool
    /// Written into the file as its source.
    let name: String
    let types: [CatalogType]
    let initialSelection: Set<String>
    let reader: (@escaping @Sendable () -> Set<String>) -> any HealthSource
    let requestAccess: ([CatalogType]) async throws -> Void

    static var demo: ExportSource {
        let types = Catalog.shared.types.filter { DemoSource.sampleTypeIDs.contains($0.id) }
        return ExportSource(isDemo: true, name: "demo sample data", types: types,
                            initialSelection: Set(types.filter { !$0.isSensitive }.map(\.id)),
                            reader: { DemoSource(selection: $0) }, requestAccess: { _ in })
    }

    /// Starts from the types selected for sync, without the sensitive ones.
    static func health(syncSelection: Set<String>) -> ExportSource {
        let catalog = Catalog.shared
        let initial = Set(catalog.types(selected: syncSelection).filter { !$0.isSensitive }.map(\.id))
        return ExportSource(isDemo: false, name: DaysPayload.defaultSource, types: catalog.types, initialSelection: initial,
                            reader: { HealthKitSource(selection: $0) },
                            requestAccess: { try await HealthKitSource { [] }.requestAccess(for: $0) })
    }
}

/// State of the export screen. Reads the period in parts so that progress can be shown and the run cancelled.
@MainActor
@Observable
final class ExportModel {
    let source: ExportSource
    let catalog = Catalog.shared
    var selection: Set<String> { didSet { chosen.value = selection } }
    var period = PeriodChoice.week
    var customStart: Date
    var customEnd: Date
    var format = ExportFormat.csv
    private(set) var progress: Double?
    private(set) var message: String?
    /// The finished file while the share sheet is open.
    var file: URL?

    private let chosen = Chosen()
    private let reader: any HealthSource
    private var task: Task<Void, Never>?

    private final class Chosen: @unchecked Sendable {
        private let lock = NSLock()
        private var ids: Set<String> = []
        var value: Set<String> {
            get { lock.withLock { ids } }
            set { lock.withLock { ids = newValue } }
        }
    }

    init(source: ExportSource) {
        self.source = source
        let chosen = chosen
        reader = source.reader { chosen.value }
        selection = source.initialSelection
        chosen.value = source.initialSelection
        let now = Date()
        customEnd = now
        customStart = Calendar.current.date(byAdding: .day, value: -29, to: now) ?? now
    }

    var isRunning: Bool { progress != nil }
    var selectedTypes: [CatalogType] { catalog.types(selected: selection) }

    /// A custom period starts at most one year before its end.
    var customStartRange: ClosedRange<Date> {
        let earliest = Calendar.current.date(byAdding: .day, value: -(ExportPeriod.maxDays - 1), to: customEnd) ?? customEnd
        return earliest...customEnd
    }

    func days(today: Date = Date(), calendar: Calendar = .harbor()) -> [Day] {
        let chosen: ExportPeriod = switch period {
        case .week: .lastDays(7)
        case .month: .lastDays(30)
        case .quarter: .lastDays(90)
        case .year: .thisYear
        case .custom: .custom(start: Day(date: customStart, calendar: calendar), end: Day(date: customEnd, calendar: calendar))
        }
        return chosen.days(today: Day(date: today, calendar: calendar), calendar: calendar)
    }

    func start() {
        guard !isRunning, !selection.isEmpty else { return }
        progress = 0
        message = nil
        task = Task {
            await run()
            progress = nil
            task = nil
        }
    }

    func cancel() {
        task?.cancel()
    }

    /// Called when the share sheet closes, however it closed.
    func shareFinished() {
        if let file { ExportFile.remove(file) }
        file = nil
    }

    private func run() async {
        let days = days()
        let ids = selection
        do {
            try await source.requestAccess(selectedTypes)
            let summaries = try await ExportReader.read(days, from: reader, catalog: catalog) { @MainActor [weak self] done in
                self?.progress = done
            }
            let table = ExportTable(days: days, typeIDs: ids, summaries: summaries, source: source.name, catalog: catalog)
            guard table.hasValues else {
                message = source.isDemo ? "No data for these types." : "Apple Health returned no data for these types in this period."
                return
            }
            let format = format
            let catalog = catalog
            // A detached task does not inherit cancellation, so Cancel is passed on by hand.
            let encoding = Task.detached { try Self.encode(table, format, catalog) }
            let data = try await withTaskCancellationHandler { try await encoding.value } onCancel: { encoding.cancel() }
            try Task.checkCancellation()
            file = try ExportFile.write(data, name: "\(table.fileStem).\(format.fileExtension)")
        } catch is CancellationError {
            message = "Export cancelled."
        } catch {
            message = "Export failed: \(error.localizedDescription)"
        }
    }

    private nonisolated static func encode(_ table: ExportTable, _ format: ExportFormat, _ catalog: Catalog) throws -> Data {
        let data: Data
        switch format {
        case .csv: data = Data(CSVWriter.write(table).utf8)
        case .markdown: data = Data(MarkdownWriter.write(table).utf8)
        case .pdf: data = PDFWriter.write(table, catalog: catalog) { Task.isCancelled }
        }
        try Task.checkCancellation()
        return data
    }
}
