import HarborCore
import SwiftUI

/// Choose which Apple Health types the app reads, group by group.
struct TypeSelectionView: View {
    let model: AppModel

    var body: some View {
        List {
            Section {
                LabeledContent("Selected", value: "\(model.selection.count) of \(model.catalog.types.count)")
                Button("Select all") { model.setSelection(model.catalog.allIDs) }
                Button("Select none") { model.setSelection([]) }
                Button("Back to the default four") { model.setSelection(model.catalog.defaultSelection) }
            } footer: {
                Text("Only the selected types are requested from Apple Health and sent to your receiver. Each one adds to what leaves this phone, so select what you will use.")
            }

            ForEach(model.catalog.groups) { group in
                let types = model.catalog.types(in: group)
                Section {
                    ForEach(types) { type in
                        Toggle(isOn: binding(for: type)) {
                            VStack(alignment: .leading) {
                                Text(type.title)
                                if type.isSensitive {
                                    Text("Sensitive").font(.caption).foregroundStyle(.orange)
                                }
                            }
                        }
                    }
                } header: {
                    HStack {
                        Text(group.title)
                        Spacer()
                        Button("All") { model.setSelection(model.selection.union(types.map(\.id))) }
                        Text("/")
                        Button("None") { model.setSelection(model.selection.subtracting(types.map(\.id))) }
                    }
                } footer: {
                    if group.id == "cycle" {
                        Text("Cycle data is especially sensitive. It is off unless you switch it on here, and it is stored on your receiver like any other value.")
                    }
                }
            }
        }
        .navigationTitle("Data types")
        .navigationBarTitleDisplayMode(.inline)
        .onDisappear {
            Task { await model.selectionChanged() }
        }
    }

    private func binding(for type: CatalogType) -> Binding<Bool> {
        Binding(
            get: { model.selection.contains(type.id) },
            set: { isOn in
                var selection = model.selection
                if isOn { selection.insert(type.id) } else { selection.remove(type.id) }
                model.setSelection(selection)
            })
    }
}
