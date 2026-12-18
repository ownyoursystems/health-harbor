import Foundation
import HarborCore
import Security

/// Receiver address and selected types in UserDefaults, token in the Keychain. None of it is health data.
struct SettingsStore: Sendable {
    private static let urlKey = "receiverURL"
    private static let lastSuccessKey = "lastSuccess"
    private static let selectionKey = "selectedTypes"
    private static let service = "health-harbor.receiver-token"

    var receiverURL: String {
        get { UserDefaults.standard.string(forKey: Self.urlKey) ?? "" }
        nonmutating set { UserDefaults.standard.set(newValue.trimmingCharacters(in: .whitespacesAndNewlines), forKey: Self.urlKey) }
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
    var baseURL: URL? {
        guard let url = URL(string: receiverURL), let scheme = url.scheme?.lowercased(),
              ["http", "https"].contains(scheme), url.host() != nil else { return nil }
        return url
    }

    var usesPlainHTTP: Bool { baseURL?.scheme?.lowercased() == "http" }
    var hasToken: Bool { !(token ?? "").isEmpty }
    var isConfigured: Bool { baseURL != nil && hasToken }

    private var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: Self.service]
    }

    var token: String? {
        var item: CFTypeRef?
        let read = query.merging([kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne]) { $1 }
        guard SecItemCopyMatching(read as CFDictionary, &item) == errSecSuccess, let data = item as? Data else { return nil }
        return String(data: data, encoding: .utf8)
    }

    /// Stored on this device only: not synced to iCloud Keychain and not restored to another device.
    /// Readable after the first unlock, so a background run can use it.
    @discardableResult
    func setToken(_ value: String) -> Bool {
        SecItemDelete(query as CFDictionary)
        let value = value.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !value.isEmpty else { return true }
        let add = query.merging([
            kSecValueData as String: Data(value.utf8),
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
            kSecAttrSynchronizable as String: false,
        ]) { $1 }
        return SecItemAdd(add as CFDictionary, nil) == errSecSuccess
    }
}
