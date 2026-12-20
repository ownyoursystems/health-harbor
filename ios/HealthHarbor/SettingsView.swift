import HarborCore
import SwiftUI

/// Receiver address and pairing. Changing either asks for Face ID (or the passcode) first.
struct SettingsView: View {
    @Environment(\.dismiss) private var dismiss
    let onForget: () async -> Void
    private let settings = SettingsStore()
    @State private var url = ""
    @State private var savedURL = ""
    @State private var code = ""
    @State private var isPaired = false
    @State private var keyID: String?
    @State private var isWorking = false
    @State private var message: String?
    @State private var confirmForget = false

    private var addressChanged: Bool { url.trimmingCharacters(in: .whitespacesAndNewlines) != savedURL }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("https://my-mac.example", text: $url)
                        .keyboardType(.URL)
                        .textInputAutocapitalization(.never)
                        .autocorrectionDisabled()
                    if addressChanged {
                        Button("Save address") { Task { await saveAddress() } }
                            .disabled(SettingsStore.url(from: url) == nil)
                    }
                } header: {
                    Text("Receiver address")
                } footer: {
                    if SettingsStore.isRefusedHTTP(url) {
                        Text("This address cannot use http. Plain http is accepted only for local addresses: private networks, VPN addresses, .local names and single-word host names. Use https.")
                            .foregroundStyle(.red)
                    } else if url.trimmingCharacters(in: .whitespacesAndNewlines).lowercased().hasPrefix("http://") {
                        Text("Warning: http is not encrypted. Anyone on the same network can read what is sent. Use it only inside a VPN or another encrypted tunnel.")
                            .foregroundStyle(.orange)
                    } else {
                        Text("Saving a new address asks for Face ID or your passcode.")
                    }
                }

                Section {
                    LabeledContent("Status", value: isPaired ? "Paired" : "Not paired")
                    if let keyID {
                        LabeledContent("Key id") {
                            Text(keyID.prefix(12)).font(.footnote.monospaced())
                        }
                    }
                    TextField("XXXX-XXXX-XXXX-XXXX-XXXX", text: $code)
                        .textInputAutocapitalization(.characters)
                        .autocorrectionDisabled()
                        .font(.body.monospaced())
                    Button(isPaired ? "Pair again" : "Pair with receiver") { Task { await pair() } }
                        .disabled(isWorking || !Pairing.isComplete(code) || settings.baseURL == nil || addressChanged)
                    if isPaired || keyID != nil {
                        Button("Forget pairing and delete key", role: .destructive) { confirmForget = true }
                    }
                } header: {
                    Text("Pairing")
                } footer: {
                    Text("On the receiver computer run the pair command and type the code it shows. The code works once and expires in 5 minutes. It is never sent: the phone only proves that it knows it.")
                }

                Section {
                    NavigationLink("Privacy") { PrivacyView() }
                    if let url = SettingsStore.privacyPolicyURL {
                        Link("Privacy policy", destination: url)
                    }
                }

                if let message {
                    Section { Text(message).foregroundStyle(.secondary) }
                }

                Section {
                    Text("Uploads are signed by a key created inside the Secure Enclave of this phone. The key cannot be exported and the receiver only holds its public half. Signing does not ask for Face ID, so background sync keeps working. Face ID guards this screen.")
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                }
            }
            .navigationTitle("Settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .confirmationAction) { Button("Done") { dismiss() } }
            }
            .confirmationDialog("Delete the device key and the days waiting on this phone? Uploads stop until you pair again.", isPresented: $confirmForget, titleVisibility: .visible) {
                Button("Delete key", role: .destructive) { Task { await forget() } }
            }
            .onAppear(perform: refresh)
        }
    }

    private func refresh() {
        savedURL = settings.receiverURL
        if url.isEmpty { url = savedURL }
        isPaired = settings.isPaired
        keyID = DeviceKey.keyID
    }

    private func saveAddress() async {
        guard await OwnerCheck.confirm("Change the receiver address") else {
            message = "The address was not changed."
            return
        }
        settings.receiverURL = url
        message = settings.isPaired ? "Address saved. Uploads still need a receiver that knows this phone." : "Address saved."
        refresh()
    }

    private func pair() async {
        guard await OwnerCheck.confirm("Pair this phone with the receiver") else {
            message = "Pairing was cancelled."
            return
        }
        isWorking = true
        defer { isWorking = false }
        do {
            try await ReceiverTransport(settings: settings).pair(code: code)
            code = ""
            message = "Paired. Compare the key id with the devices command on the receiver computer."
        } catch PairingError.receiverNotConfirmed {
            message = "The answer did not come from a receiver that knows the code. Nothing was saved. Check the address."
        } catch {
            message = "Pairing failed: \(error.localizedDescription)"
        }
        refresh()
    }

    private func forget() async {
        guard await OwnerCheck.confirm("Delete the device key") else { return }
        DeviceKey.delete()
        settings.receiverID = nil
        await onForget()
        message = "The key and the waiting days were deleted. Revoke the key on the receiver computer too."
        refresh()
    }
}
