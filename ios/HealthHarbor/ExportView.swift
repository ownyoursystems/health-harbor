import HarborCore
import SwiftUI
import UIKit

/// Export to a file: what, which period, which format. The file goes to the system share sheet and nowhere else.
struct ExportView: View {
    /// Asked once, when the screen appears. A parent that draws itself again builds this view again,
    /// and that must not make a new model or a new Health store.
    let source: () -> ExportSource
    @State private var model: ExportModel?

    var body: some View {
        Group {
            if let model {
                ExportForm(model: model)
            } else {
                Color.clear
            }
        }
        .navigationTitle("Export")
        .navigationBarTitleDisplayMode(.inline)
        .onAppear {
            if model == nil { model = ExportModel(source: source()) }
        }
    }
}

private struct ExportForm: View {
    @Bindable var model: ExportModel

    var body: some View {
        List {
            if model.source.isDemo {
                Section {
                    Label("Demo mode: the file holds sample data, not yours.", systemImage: "testtube.2")
                        .foregroundStyle(.orange)
                }
            }

            Section("What") {
                NavigationLink {
                    ExportTypesView(model: model)
                } label: {
                    LabeledContent("Data types", value: "\(model.selection.count) of \(model.source.types.count)")
                }
            }

            Section {
                Picker("Period", selection: $model.period) {
                    ForEach(PeriodChoice.allCases) { Text($0.rawValue).tag($0) }
                }
                if model.period == .custom {
                    DatePicker("From", selection: $model.customStart, in: model.customStartRange, displayedComponents: .date)
                    DatePicker("To", selection: $model.customEnd, in: ...Date(), displayedComponents: .date)
                }
            } header: {
                Text("Period")
            } footer: {
                Text("\(model.days().count) day(s). The longest period is one year.")
            }

            Section("Format") {
                Picker("Format", selection: $model.format) {
                    ForEach(ExportFormat.allCases) { Text($0.rawValue).tag($0) }
                }
                .pickerStyle(.segmented)
            }

            Section {
                if let progress = model.progress {
                    ProgressView(value: progress) { Text("Reading \(Int(progress * 100))%") }
                    Button("Cancel", role: .cancel) { model.cancel() }
                } else {
                    Button("Export") { model.start() }
                        .disabled(model.selection.isEmpty)
                }
                if let message = model.message {
                    Text(message).font(.footnote).foregroundStyle(.secondary)
                }
            } footer: {
                Text("Once the file leaves this app, the app no longer protects it. Keep the phone unlocked while the file is built.")
            }
        }
        .onChange(of: model.customEnd) { _, end in
            model.customStart = min(max(model.customStart, model.customStartRange.lowerBound), end)
        }
        .sheet(isPresented: Binding(get: { model.file != nil }, set: { if !$0 { model.shareFinished() } })) {
            if let file = model.file {
                ShareSheet(file: file) { model.shareFinished() }
            }
        }
        .onDisappear { model.cancel() }
    }
}

private struct ExportTypesView: View {
    @Bindable var model: ExportModel

    var body: some View {
        List {
            Section {
                LabeledContent("Selected", value: "\(model.selection.count) of \(model.source.types.count)")
                Button("Select none") { model.selection = [] }
                Button("Reset selection") { model.selection = model.source.initialSelection }
            } footer: {
                Text(model.source.isDemo
                    ? "Only the selected types go into the file. Sensitive types are off until you switch each one on."
                    : "Only the selected types go into the file. Sensitive types are off until you switch each one on. Export asks Apple Health for access to the types you select here for the first time. That access stays until you withdraw it in the Health app.")
            }
            TypeSections(catalog: model.catalog, types: model.source.types, selection: $model.selection, allSkipsSensitive: true)
        }
        .navigationTitle("Data types")
        .navigationBarTitleDisplayMode(.inline)
    }
}

/// The system share sheet. The user decides where the file goes.
private struct ShareSheet: UIViewControllerRepresentable {
    let file: URL
    let onFinish: () -> Void

    func makeUIViewController(context: Context) -> UIActivityViewController {
        let controller = UIActivityViewController(activityItems: [file], applicationActivities: nil)
        controller.completionWithItemsHandler = { _, _, _, _ in onFinish() }
        return controller
    }

    func updateUIViewController(_ controller: UIActivityViewController, context: Context) {}
}
