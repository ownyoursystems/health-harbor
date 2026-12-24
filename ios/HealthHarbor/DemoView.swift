import HarborCore
import Observation
import SwiftUI

/// Demo mode: sample values, the normal sync run, an in-memory transport. It has its own engine and no queue file,
/// so it never touches the real queue, the receiver address, the device key or Apple Health.
@MainActor
@Observable
final class DemoModel {
    private let catalog = Catalog.shared
    private let transport = LoopbackTransport()
    private let engine: SyncEngine
    private let chosen = Chosen()
    private(set) var selection = Set(DemoSource.sampleTypeIDs)
    private(set) var days: [DayEntry] = []
    private(set) var message: String?
    private(set) var isRunning = false

    /// Read from the demo source on every run, like the real selection is read by the HealthKit source.
    private final class Chosen: @unchecked Sendable {
        private let lock = NSLock()
        private var ids = Set(DemoSource.sampleTypeIDs)
        var value: Set<String> {
            get { lock.withLock { ids } }
            set { lock.withLock { ids = newValue } }
        }
    }

    var sampleTypes: [CatalogType] { catalog.types.filter { DemoSource.sampleTypeIDs.contains($0.id) } }

    init() {
        let chosen = chosen
        engine = SyncEngine(source: DemoSource { chosen.value }, transport: transport, queueFile: nil)
    }

    func set(_ type: CatalogType, on: Bool) {
        if on { selection.insert(type.id) } else { selection.remove(type.id) }
        chosen.value = selection
    }

    func run() async {
        guard !isRunning else { return }
        isRunning = true
        defer { isRunning = false }
        await transport.reset()
        let calendar = Calendar.harbor()
        let report = await engine.run(today: Day(date: Date(), calendar: calendar), calendar: calendar)
        days = await transport.days
        if let error = report.sendError {
            message = "Demo send failed: \(error)"
        } else if report.sent == 0 {
            message = "Nothing to send: select at least one type."
        } else {
            message = "Demo only: \(report.sent) day(s) went to the in-app preview below. Nothing was sent anywhere."
        }
    }
}

struct DemoView: View {
    @Environment(\.dismiss) private var dismiss
    @State private var model = DemoModel()

    var body: some View {
        NavigationStack {
            List {
                Section {
                    Label("Demo mode: sample data. No Apple Health, no receiver, no network.", systemImage: "testtube.2")
                        .foregroundStyle(.orange)
                }

                Section("Sample types") {
                    ForEach(model.sampleTypes) { type in
                        Toggle(type.title, isOn: Binding(
                            get: { model.selection.contains(type.id) },
                            set: { model.set(type, on: $0) }))
                    }
                }

                Section {
                    Button {
                        Task { await model.run() }
                    } label: {
                        if model.isRunning { ProgressView() } else { Text("Run demo sync") }
                    }
                    .disabled(model.isRunning)
                    if let message = model.message {
                        Text(message).font(.footnote).foregroundStyle(.secondary)
                    }
                } footer: {
                    Text("The real request body is {\"days\": [the days below], \"schema\": 1, \"source\": \"apple_health\"}.")
                }

                Section {
                    NavigationLink("Export sample data to a file") {
                        ExportView { .demo }
                    }
                }

                ForEach(model.days, id: \.date) { entry in
                    Section("Payload for \(entry.date)") {
                        Text(entry.prettyJSON())
                            .font(.caption.monospaced())
                            .textSelection(.enabled)
                    }
                }
            }
            .navigationTitle("Demo")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .topBarLeading) {
                    Text("DEMO")
                        .font(.caption.bold())
                        .padding(.horizontal, 8)
                        .padding(.vertical, 3)
                        .background(.orange, in: Capsule())
                        .foregroundStyle(.white)
                }
                ToolbarItem(placement: .confirmationAction) { Button("Exit demo") { dismiss() } }
            }
        }
    }
}
