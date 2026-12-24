import HarborCore
import SwiftUI

/// Choose which Apple Health types the app reads, group by group, with a search over titles and groups.
struct TypeSelectionView: View {
    let model: AppModel
    @State private var search = ""

    var body: some View {
        let found = model.catalog.types(matching: search)
        List {
            if found.count == model.catalog.types.count { shortcuts }
            TypeSections(
                catalog: model.catalog, types: found,
                selection: Binding(get: { model.selection }, set: { model.setSelection($0) }),
                cycleNote: "Cycle data is especially sensitive. It is off unless you switch it on here, and it is stored on your receiver like any other value.")
        }
        .overlay {
            if found.isEmpty { ContentUnavailableView.search(text: search) }
        }
        .searchable(text: $search, placement: .navigationBarDrawer(displayMode: .always), prompt: "Search data types")
        .autocorrectionDisabled()
        .navigationTitle("Data types")
        .navigationBarTitleDisplayMode(.inline)
        .onDisappear {
            Task { await model.selectionChanged() }
        }
    }

    private var shortcuts: some View {
        Section {
            LabeledContent("Selected", value: "\(model.selection.count) of \(model.catalog.types.count)")
            Button("Select all") { model.setSelection(model.catalog.allIDs) }
            Button("Select none") { model.setSelection([]) }
            Button("Back to the default four") { model.setSelection(model.catalog.defaultSelection) }
        } footer: {
            Text("Only the selected types are requested from Apple Health and sent to your receiver. Each one adds to what leaves this phone, so select what you will use.")
        }
    }
}
