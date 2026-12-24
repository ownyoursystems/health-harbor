import Foundation
import HarborCore

/// The only network code in the app: sealed, signed POST /v2/days, and the two pairing requests once.
struct ReceiverTransport: Transport {
    let settings: SettingsStore

    private static let session = ReceiverSession()

    /// Returns only after the receiver confirmed, with its two signatures, that it stored these days.
    func send(_ body: Data) async throws {
        guard let base = settings.baseURL, let receiver = settings.receiverKeys else {
            throw TransportError.notConfigured
        }
        try await Self.session.send(body, path: "/v2/days", to: base, signer: try DeviceKey.load(), receiver: receiver)
    }

    /// One-time pairing with the code shown on the receiver computer. Stores the receiver's keys on success.
    func pair(code: String) async throws {
        guard let base = settings.baseURL else { throw TransportError.notConfigured }
        let keys = try await Self.session.pair(
            code: code, with: base, signer: try DeviceKey.loadOrCreate(), name: "iPhone", transport: settings.transport)
        settings.receiverKeys = keys
        guard settings.receiverKeys == keys else { throw DeviceKeyError.cannotStore }
    }

    /// Pairing from a scanned code. The address and the connection mode of the code are saved only once the
    /// receiver at that address showed the key named in the code and proved that it knows the one-time code.
    func pair(link: PairingLink) async throws {
        let keys = try await Self.session.pair(
            code: link.code, with: link.address, signer: try DeviceKey.loadOrCreate(), name: "iPhone",
            transport: link.transport, expectedTLSKeyHash: link.transport == .pinned ? link.tlsKeyHash : nil)
        settings.receiverKeys = keys
        guard settings.receiverKeys == keys else { throw DeviceKeyError.cannotStore }
        settings.receiverURL = link.address.absoluteString
        settings.transport = link.transport
    }
}
