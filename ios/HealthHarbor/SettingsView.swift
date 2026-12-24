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
    @State private var transport = ReceiverKeys.Transport.pinned
    @State private var pinnedKey: String?
    @State private var keyPlace: String?
    @State private var keyID: String?
    @State private var isWorking = false
    @State private var message: String?
    @State private var confirmForget = false
    @State private var isScanning = false
    @State private var scanned: PairingLink?

    private var addressChanged: Bool { url.trimmingCharacters(in: .whitespacesAndNewlines) != savedURL }

    var body: some View {
        NavigationStack {
            Form {
                Section {
                    TextField("https://192.168.1.20:8787", text: $url)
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
                    if SettingsStore.isPlainHTTP(url) {
                        Text("The address must start with https://. The receiver speaks TLS itself since version 2; plain http is not used at all.")
                            .foregroundStyle(.red)
                    } else {
                        Text("Saving a new address asks for Face ID or your passcode.")
                    }
                }

                Section {
                    Picker("Certificate", selection: $transport) {
                        Text("The receiver's own").tag(ReceiverKeys.Transport.pinned)
                        Text("Public authority").tag(ReceiverKeys.Transport.ca)
                    }
                    .onChange(of: transport) { settings.transport = transport }
                    .disabled(isPaired)
                } header: {
                    Text("Connection")
                } footer: {
                    Text(transport == .pinned
                        ? "For a receiver you reach directly, by address or name. At pairing the phone remembers the receiver's key and from then on accepts no other."
                        : "For a receiver behind a proxy of yours with a certificate from a public authority. The proxy is checked the usual way; uploads are sealed for the receiver itself and its answers are signed, so the proxy cannot read or forge them.")
                }

                Section {
                    LabeledContent("Status", value: isPaired ? "Paired" : "Not paired")
                    if let pinnedKey {
                        LabeledContent("Receiver key") {
                            Text(pinnedKey.prefix(16)).font(.footnote.monospaced())
                        }
                    }
                    if let keyID {
                        LabeledContent("Key id") {
                            Text(keyID.prefix(12)).font(.footnote.monospaced())
                        }
                    }
                    TextField("XXXX-XXXX-XXXX-XXXX-XXXX", text: $code)
                        .textInputAutocapitalization(.characters)
                        .autocorrectionDisabled()
                        .font(.body.monospaced())
                    Button("Scan QR code", systemImage: "qrcode.viewfinder") { isScanning = true }
                        .disabled(isWorking)
                    Button(isPaired ? "Pair again" : "Pair with receiver") { Task { await pair() } }
                        .disabled(isWorking || !Pairing.isComplete(code) || settings.baseURL == nil || addressChanged)
                    if isPaired || keyID != nil {
                        Button("Forget pairing and delete key", role: .destructive) { confirmForget = true }
                    }
                } header: {
                    Text("Pairing")
                } footer: {
                    Text("On the receiver computer run the pair command. Scan the QR code it shows, which fills in the address, the certificate and the code, or type the address above and the code here. The code works once and expires in 5 minutes. It is never sent: the phone only proves that it knows it. Scan only a code from your own receiver computer.")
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
                    Text("Uploads are sealed for the receiver and signed by two keys of this phone: a P-256 key inside the Secure Enclave and an ML-DSA-65 key\(keyPlace.map { " (\($0))" } ?? ""). Keys in the Secure Enclave cannot be exported, and the receiver only holds the public halves. Signing does not ask for Face ID, so background sync keeps working. Face ID guards this screen.")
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
            .sheet(isPresented: $isScanning) {
                ScanView { text in
                    isScanning = false
                    read(text)
                }
            }
            .confirmationDialog(
                "Pair with the receiver at \(scanned?.address.absoluteString ?? "")?",
                isPresented: Binding(get: { scanned != nil }, set: { if !$0 { scanned = nil } }),
                titleVisibility: .visible, presenting: scanned
            ) { link in
                Button("Pair") { Task { await pair(with: link) } }
            } message: { link in
                Text(link.transport == .pinned
                    ? "This must be the address of your own receiver computer. The phone connects only if the receiver there shows the key named in the code."
                    : "This must be the address of your own receiver. Its certificate is checked the usual way, and the receiver must prove that it knows the code.")
            }
            .onAppear(perform: refresh)
        }
    }

    private func refresh() {
        savedURL = settings.receiverURL
        if url.isEmpty { url = savedURL }
        isPaired = settings.isPaired
        keyID = DeviceKey.keyID
        keyPlace = DeviceKey.postQuantumKeyPlace
        let keys = settings.receiverKeys
        transport = keys?.transport ?? settings.transport
        pinnedKey = keys?.transport == .pinned ? keys?.tlsKeyHash : nil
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

    /// What the camera read. Nothing is saved or sent here: the address is shown first.
    private func read(_ text: String) {
        do {
            scanned = try PairingLink(text)
            message = nil
        } catch PairingLink.Failure.unsupportedVersion {
            message = "This pairing code is of a newer kind than this app knows. Update the app, or type the address and the code."
        } catch PairingLink.Failure.malformed {
            message = "This pairing code is damaged or was changed. Nothing was saved. Run the pair command again."
        } catch {
            message = "That is not a pairing code of a Health Harbor receiver."
        }
    }

    private func pair(with link: PairingLink) async {
        await pair {
            try await ReceiverTransport(settings: settings).pair(link: link)
            url = settings.receiverURL
        }
    }

    private func pair() async {
        await pair { try await ReceiverTransport(settings: settings).pair(code: code) }
    }

    private func pair(_ work: () async throws -> Void) async {
        guard await OwnerCheck.confirm("Pair this phone with the receiver") else {
            message = "Pairing was cancelled."
            return
        }
        isWorking = true
        defer { isWorking = false }
        do {
            try await work()
            code = ""
            message = "Paired. Compare the key id with the devices command on the receiver computer."
        } catch TransportError.wrongTLSKey {
            message = "The receiver at this address showed another key than the one in the code. Nothing was sent or saved. Check that the code is from your own receiver, and run the pair command again if the receiver was restarted."
        } catch PairingError.receiverNotConfirmed {
            message = "The answer did not come from a receiver that knows the code. Nothing was saved. Check the address."
        } catch PairingError.tlsKeyMismatch {
            message = "The receiver was not reached directly: something between the phone and the receiver answered in its place. Nothing was saved."
        } catch PairingError.badResponse {
            message = "The answer is not one a receiver of version 2 gives. Nothing was saved. Check the address and update the receiver."
        } catch {
            message = "Pairing failed: \(error.localizedDescription)"
        }
        refresh()
    }

    private func forget() async {
        guard await OwnerCheck.confirm("Delete the device key") else { return }
        DeviceKey.delete()
        settings.receiverKeys = nil
        await onForget()
        message = "The key and the waiting days were deleted. Revoke the key on the receiver computer too."
        refresh()
    }
}
