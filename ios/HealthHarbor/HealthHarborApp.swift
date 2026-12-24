import SwiftUI

@main
struct HealthHarborApp: App {
    @State private var model = AppModel()
    @Environment(\.scenePhase) private var phase

    init() {
        ExportFile.removeAll()
    }

    var body: some Scene {
        WindowGroup {
            ContentView(model: model)
        }
        .onChange(of: phase) { _, new in
            switch new {
            case .active: Task { await model.foreground() }
            case .background: model.scheduleRefresh()
            default: break
            }
        }
        // The system decides if and when this runs. It cannot read Apple Health while the phone is locked.
        .backgroundTask(.appRefresh(AppModel.refreshTaskID)) {
            await model.backgroundRefresh()
        }
    }
}
