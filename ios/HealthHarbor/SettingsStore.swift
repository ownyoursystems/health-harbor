import Foundation
import HarborCore

/// Receiver address, receiver id and selected types in UserDefaults. None of it is health data or a secret:
/// the only secret, the device key, stays in the Secure Enclave.
struct SettingsStore: Sendable {
    private static let urlKey = "receiverURL"
    private static let receiverIDKey = "receiverID"
    private static let lastSuccessKey = "lastSuccess"
    private static let selectionKey = "selectedTypes"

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

    /// The base address, accepted only as http or https with a host.
    var baseURL: URL? { Self.url(from: receiverURL) }

    static func url(from text: String) -> URL? {
        guard let url = URL(string: text.trimmingCharacters(in: .whitespacesAndNewlines)), let scheme = url.scheme?.lowercased(),
              ["http", "https"].contains(scheme), url.host() != nil else { return nil }
        return url
    }

    var isPaired: Bool { receiverID != nil }
    var isConfigured: Bool { baseURL != nil && isPaired }
}
