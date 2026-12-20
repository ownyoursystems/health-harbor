import HarborCore
import SwiftUI

struct ContentView: View {
    let model: AppModel
    @State private var showSettings = false
    @State private var showDemo = false

    var body: some View {
        if model.hasAgreed {
            main
        } else {
            ConsentView { await model.agree() }
        }
    }

    private var main: some View {
        NavigationStack {
            List {
                Section("Receiver") {
                    LabeledContent("Last successful send") {
                        if let date = model.lastSuccess {
                            Text(date, format: .dateTime.day().month().hour().minute())
                        } else {
                            Text("Never")
                        }
                    }
                    if model.waitingDays > 0 {
                        LabeledContent("Waiting on this phone", value: "\(model.waitingDays) day(s)")
                    }
                    if !model.isConfigured {
                        Label("Set the receiver address and pair in Settings.", systemImage: "gearshape")
                            .foregroundStyle(.orange)
                    }
                    if let message = model.lastMessage {
                        Text(message).font(.footnote).foregroundStyle(.secondary)
                    }
                    Button {
                        Task { await model.send() }
                    } label: {
                        if model.isSending { ProgressView() } else { Text("Send now") }
                    }
                    .disabled(model.isSending)
                }

                Section("Apple Health") {
                    if !model.healthAvailable {
                        Label("Apple Health is not available on this device.", systemImage: "exclamationmark.triangle")
                    }
                    NavigationLink("Choose data types") {
                        TypeSelectionView(model: model)
                    }
                    if model.needsPermissionRequest && model.healthAvailable {
                        Button("Allow reading in Apple Health") {
                            Task { await model.requestAccess() }
                        }
                    }
                    ForEach(model.selectedTypes) { type in
                        AccessRow(type: type, access: model.access[type.id] ?? .notChecked)
                    }
                    if model.selectedTypes.isEmpty {
                        Text("No data types are selected.").foregroundStyle(.secondary)
                    }
                }

                Section {
                    Button("Try with sample data", systemImage: "testtube.2") { showDemo = true }
                } footer: {
                    Text("Demo mode shows how a sync works with built-in sample values. It needs no Apple Health access and no receiver.")
                }

                Section {
                    Text("Daily totals of the selected types for the last 7 days go only to the address in Settings. Apple Health cannot be read while the phone is locked, and background runs happen when iOS allows them.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Health Harbor")
            .toolbar {
                Button("Settings", systemImage: "gearshape") { showSettings = true }
            }
            .fullScreenCover(isPresented: $showDemo) {
                DemoView()
            }
            .sheet(isPresented: $showSettings, onDismiss: model.settingsChanged) {
                SettingsView(onForget: { await model.discardQueue() })
            }
        }
    }
}

private struct AccessRow: View {
    let type: CatalogType
    let access: TypeAccess

    var body: some View {
        HStack {
            Text(type.title)
            Spacer()
            status.fixedSize()
        }
    }

    @ViewBuilder private var status: some View {
        Group {
            switch access {
            case .notAsked:
                Text("Not asked yet").foregroundStyle(.secondary)
            case .notChecked:
                Text("Not checked yet").foregroundStyle(.secondary)
            case .noAccessOrNoData:
                // Apple Health hides a refusal: it looks the same as having no data.
                VStack(alignment: .trailing) {
                    Text("No access").foregroundStyle(.red)
                    Text("or no data in 7 days").font(.caption).foregroundStyle(.secondary)
                }
            case .hasData(let days):
                Text("\(days) of 7 days").foregroundStyle(.green)
            }
        }
    }
}
