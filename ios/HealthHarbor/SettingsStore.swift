import Foundation
import HarborCore

/// Receiver address and selected types in UserDefaults; the receiver's public keys, the pinned TLS key and
/// the connection mode in the Keychain. None of it is health data or a secret, but what decides whom the
/// phone trusts must not be changeable through a restored backup, so it is kept on this device only.
struct SettingsStore: Sendable {
    private static let urlKey = "receiverURL"
    /// Receiver id of a pairing made before version 2. Such a pairing cannot be used any more.
    private static let oldReceiverIDKey = "receiverID"
    private static let receiverKeysService = "health-harbor.receiver-keys-v2"
    private static let transportService = "health-harbor.receiver-transport-v2"
    /// Where a development build kept the two values above. Removed when they are next written.
    private static let oldDefaultsKeys = ["receiverKeysV2", "receiverTransport"]
    private static let lastSuccessKey = "lastSuccess"
    private static let selectionKey = "selectedTypes"
    private static let consentKey = "privacyAccepted"

    var receiverURL: String {
        get { UserDefaults.standard.string(forKey: Self.urlKey) ?? "" }
        nonmutating set { UserDefaults.standard.set(newValue.trimmingCharacters(in: .whitespacesAndNewlines), forKey: Self.urlKey) }
    }

    /// What pairing gave this phone: the receiver's id, the TLS key to pin, the key uploads are sealed for and
    /// the keys that sign its answers. All public. Nil until this phone is paired.
    var receiverKeys: ReceiverKeys? {
        get { Keychain.read(Self.receiverKeysService).flatMap { try? JSONDecoder().decode(ReceiverKeys.self, from: $0) } }
        nonmutating set {
            if let data = newValue.flatMap({ try? JSONEncoder().encode($0) }) {
                Keychain.write(data, service: Self.receiverKeysService)
            } else {
                Keychain.delete(Self.receiverKeysService)
            }
            (Self.oldDefaultsKeys + [Self.oldReceiverIDKey]).forEach(UserDefaults.standard.removeObject(forKey:))
        }
    }

    /// How the next pairing reaches the receiver. A paired phone keeps the way it was paired with.
    var transport: ReceiverKeys.Transport {
        get {
            Keychain.read(Self.transportService).map { String(decoding: $0, as: UTF8.self) }.flatMap(ReceiverKeys.Transport.init) ?? .pinned
        }
        nonmutating set { Keychain.write(Data(newValue.rawValue.utf8), service: Self.transportService) }
    }

    /// True when this phone was paired by a version before 2 and has not paired again since.
    var needsNewPairing: Bool {
        receiverKeys == nil && UserDefaults.standard.string(forKey: Self.oldReceiverIDKey) != nil
    }

    var lastSuccess: Date? {
        get { UserDefaults.standard.object(forKey: Self.lastSuccessKey) as? Date }
        nonmutating set { UserDefaults.standard.set(newValue, forKey: Self.lastSuccessKey) }
    }

    /// Ids of the catalog types to read. Until the user chooses, the default four.
    var selectedTypeIDs: Set<String> {
        get { (UserDefaults.standard.stringArray(forKey: Self.selectionKey)).map(Set.init) ?? Catalog.shared.defaultSelection }
        nonmutating set { UserDefaults.standard.set(newValue.sorted(), forKey: Self.selectionKey) }
    }

    /// Set by the "I agree" button on the first-run screen. Until then no Health request and no transfer happens.
    var hasAgreed: Bool {
        get { UserDefaults.standard.bool(forKey: Self.consentKey) }
        nonmutating set { UserDefaults.standard.set(newValue, forKey: Self.consentKey) }
    }

    /// Privacy policy address from the build. Nil when it is empty or was not filled in.
    static var privacyPolicyURL: URL? {
        guard let text = (Bundle.main.object(forInfoDictionaryKey: "HarborPrivacyPolicyURL") as? String)?
            .trimmingCharacters(in: .whitespacesAndNewlines), !text.isEmpty, !text.hasPrefix("$(") else { return nil }
        return url(from: text)
    }

    /// The base address: https with a host. Nothing else is ever used.
    var baseURL: URL? { Self.url(from: receiverURL) }

    static func url(from text: String) -> URL? {
        guard let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
              url.scheme?.lowercased() == "https", let host = url.host(percentEncoded: false),
              ReceiverClient.isAllowedHost(host), url.user == nil else { return nil }
        return url
    }

    /// True for an address that asks for plain http, which the app does not speak.
    static func isPlainHTTP(_ text: String) -> Bool {
        text.trimmingCharacters(in: .whitespacesAndNewlines).lowercased().hasPrefix("http://")
    }

    var isPaired: Bool { receiverKeys != nil }
    var isConfigured: Bool { baseURL != nil && isPaired }
}
