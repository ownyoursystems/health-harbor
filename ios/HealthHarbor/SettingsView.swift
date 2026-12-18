import SwiftUI

struct SettingsView: View {
    @Environment(\.dismiss) private var dismiss
    private let settings = SettingsStore()
    @State private var url = ""
    @State private var token = ""
    @State private var hasToken = false
    @State private var saveFailed = false

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("https://my-mac.example:8787", text: $url)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                } header: {
                    Text("Receiver address")
                } footer: {
                    if url.lowercased().hasPrefix("http://") {
                        Text("Plain http is readable by others on the same network. Use it only inside an encrypted tunnel such as a VPN.")
                            .foregroundStyle(.orange)
                    }
                }

                Section {
                    SecureField(hasToken ? "Saved. Type to replace." : "Token", text: $token)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    if hasToken {
                        Button("Remove token", role: .destructive) {
                            settings.setToken("")
                            hasToken = false
                        }
                    }
                } header: {
                    Text("Token")
                } footer: {
                    Text("Kept in the Keychain of this device only. It is not synced and never shown again.")
                }

                if saveFailed {
                    Text("The token could not be saved to the Keychain.").foregroundStyle(.red)
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
                ToolbarItem(placement: .confirmationAction) { Button("Save", action: save) }
            }
            .onAppear {
                url = settings.receiverURL
                hasToken = settings.hasToken
            }
        }
    }

    private func save() {
        settings.receiverURL = url
        if !token.isEmpty, !settings.setToken(token) {
            saveFailed = true
            return
        }
        dismiss()
    }
}
