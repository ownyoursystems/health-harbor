import Foundation
import HarborCore

/// Receiver address, receiver id and selected types in UserDefaults. None of it is health data or a secret:
/// the only secret, the device key, stays in the Secure Enclave.
struct SettingsStore: Sendable {
    private static let urlKey = "receiverURL"
    private static let receiverIDKey = "receiverID"
    private static let lastSuccessKey = "lastSuccess"
    private static let selectionKey = "selectedTypes"
    private static let consentKey = "privacyAccepted"

    var receiverURL: String {
        get { UserDefaults.standard.string(forKey: Self.urlKey) ?? "" }
        nonmutating set { UserDefaults.standard.set(newValue.trimmingCharacters(in: .whitespacesAndNewlines), forKey: Self.urlKey) }
    }

    /// Given by the receiver at pairing and included in every signature, so a signature made for
    /// one receiver is useless at another. Nil until this phone is paired.
    var receiverID: String? {
        get { UserDefaults.standard.string(forKey: Self.receiverIDKey) }
        nonmutating set { UserDefaults.standard.set(newValue, forKey: Self.receiverIDKey) }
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

    /// The base address: https with a host, or http only for hosts that HostPolicy allows.
    var baseURL: URL? { Self.url(from: receiverURL) }

    static func url(from text: String) -> URL? {
        guard let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)), let scheme = url.scheme?.lowercased(),
              let host = url.host() else { return nil }
        switch scheme {
        case "https": return url
        case "http": return HostPolicy.allowsPlainHTTP(host: host) ? url : nil
        default: return nil
        }
    }

    /// True for an http address whose host must use https instead.
    static func isRefusedHTTP(_ text: String) -> Bool {
        guard let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)),
              url.scheme?.lowercased() == "http", let host = url.host() else { return false }
        return !HostPolicy.allowsPlainHTTP(host: host)
    }

    var isPaired: Bool { receiverID != nil }
    var isConfigured: Bool { baseURL != nil && isPaired }
}
