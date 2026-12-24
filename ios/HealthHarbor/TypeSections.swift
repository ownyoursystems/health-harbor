import HarborCore
import SwiftUI

/// The catalog as sections of switches, group by group. Used for the sync selection and for export.
struct TypeSections: View {
    let catalog: Catalog
    /// Only these types are shown. Groups without any of them are left out.
    let types: [CatalogType]
    @Binding var selection: Set<String>
    /// Export keeps sensitive types off until each one is switched on by hand.
    var allSkipsSensitive = false
    var cycleNote: String?

    var body: some View {
        ForEach(catalog.groups) { group in
            let shown = types.filter { $0.group == group.id }
            if !shown.isEmpty {
                Section {
                    ForEach(shown) { type in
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
                        Button("All") {
                            selection.formUnion(shown.filter { !allSkipsSensitive || !$0.isSensitive }.map(\.id))
                        }
                        Text("/")
                        Button("None") { selection.subtract(shown.map(\.id)) }
                    }
                } footer: {
                    if group.id == "cycle", let cycleNote {
                        Text(cycleNote)
                    }
                }
            }
        }
    }

    private func binding(for type: CatalogType) -> Binding<Bool> {
        Binding(
            get: { selection.contains(type.id) },
            set: { isOn in
                if isOn { selection.insert(type.id) } else { selection.remove(type.id) }
            })
    }
}
