import CryptoKit
import Foundation
import HarborCore
import LocalAuthentication
import Security

/// Small wrapper over the Keychain for items that stay on this device and are never synced.
enum Keychain {
    private static func query(_ service: String) -> [String: Any] {
        [kSecClass as String: kSecClassGenericPassword, kSecAttrService as String: service]
    }

    static func read(_ service: String) -> Data? {
        var item: CFTypeRef?
        let read = query(service).merging([kSecReturnData as String: true, kSecMatchLimit as String: kSecMatchLimitOne]) { $1 }
        guard SecItemCopyMatching(read as CFDictionary, &item) == errSecSuccess else { return nil }
        return item as? Data
    }

    /// Readable after the first unlock, so a background run can use it. Not in iCloud Keychain, not in backups to another device.
    @discardableResult
    static func write(_ data: Data, service: String) -> Bool {
        SecItemDelete(query(service) as CFDictionary)
        let add = query(service).merging([
            kSecValueData as String: data,
            kSecAttrAccessible as String: kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly,
            kSecAttrSynchronizable as String: false,
        ]) { $1 }
        return SecItemAdd(add as CFDictionary, nil) == errSecSuccess
    }

    static func delete(_ service: String) {
        SecItemDelete(query(service) as CFDictionary)
    }
}

enum DeviceKeyError: LocalizedError {
    case missing
    case cannotCreate
    case cannotStore

    var errorDescription: String? {
        switch self {
        case .missing: "This phone has no device key yet. Pair with the receiver in Settings."
        case .cannotCreate: "The Secure Enclave could not create the device keys."
        case .cannotStore: "The key reference could not be saved to the Keychain."
        }
    }
}

/// What the Keychain holds about the device keys. For keys in the Secure Enclave these are references
/// that only this phone's enclave can use, not the keys themselves.
private struct StoredKeys: Codable {
    let p256: Data
    let mldsa: Data
    /// False when this phone's Secure Enclave could not make an ML-DSA key: then `mldsa` is the key seed.
    let mldsaInEnclave: Bool
}

#if !targetEnvironment(simulator)
/// Signs with the P-256 key inside the Secure Enclave, and with the ML-DSA-65 key there too when the phone
/// can keep one. Keys in the enclave cannot be read or exported, by this app or anyone else.
struct EnclaveSigner: RequestSigner, @unchecked Sendable {
    enum PostQuantumKey {
        case enclave(SecureEnclave.MLDSA65.PrivateKey)
        case keychain(MLDSA65.PrivateKey)
    }

    let key: SecureEnclave.P256.Signing.PrivateKey
    let mldsaKey: PostQuantumKey

    var publicKey: Data { key.publicKey.x963Representation }

    var mldsaPublicKey: Data {
        switch mldsaKey {
        case .enclave(let key): key.publicKey.rawRepresentation
        case .keychain(let key): key.publicKey.rawRepresentation
        }
    }

    func signature(for message: Data) throws -> Data {
        try key.signature(for: message).rawRepresentation
    }

    func mldsaSignature(for message: Data, context: Data) throws -> Data {
        switch mldsaKey {
        case .enclave(let key): try key.signature(for: message, context: context)
        case .keychain(let key): try key.signature(for: message, context: context)
        }
    }
}
#endif

/// The two keys that sign every upload: P-256 and ML-DSA-65. The receiver accepts a request only when both signed it.
enum DeviceKey {
    private static let service = "health-harbor.device-keys-v2"
    /// Keychain items of earlier versions: the single P-256 key, and before that a bearer token. Removed on first launch.
    private static let oldServices = ["health-harbor.device-key", "health-harbor.receiver-token"]

    static func removeOldItems() {
        oldServices.forEach(Keychain.delete)
    }

    private static func stored() throws -> StoredKeys {
        guard let data = Keychain.read(service), let keys = try? JSONDecoder().decode(StoredKeys.self, from: data) else {
            throw DeviceKeyError.missing
        }
        return keys
    }

    static func load() throws -> RequestSigner {
        let keys = try stored()
        #if targetEnvironment(simulator)
        // The simulator has no Secure Enclave. These software keys exist only to exercise the flow there.
        return try SoftwareSigner(rawRepresentation: keys.p256 + keys.mldsa)
        #else
        return EnclaveSigner(
            key: try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: keys.p256),
            mldsaKey: keys.mldsaInEnclave
                ? .enclave(try SecureEnclave.MLDSA65.PrivateKey(dataRepresentation: keys.mldsa))
                : .keychain(try MLDSA65.PrivateKey(seedRepresentation: keys.mldsa, publicKey: nil)))
        #endif
    }

    static func loadOrCreate() throws -> RequestSigner {
        if let existing = try? load() { return existing }
        #if targetEnvironment(simulator)
        let signer = try SoftwareSigner()
        let raw = signer.rawRepresentation
        try save(StoredKeys(p256: raw.prefix(32), mldsa: raw.suffix(32), mldsaInEnclave: false))
        return signer
        #else
        // No user presence flag on purpose: a background sync must be able to sign while nobody holds the phone.
        // The keys are usable after the first unlock since boot and never leave this device.
        guard SecureEnclave.isAvailable,
              let access = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly, .privateKeyUsage, nil)
        else { throw DeviceKeyError.cannotCreate }
        let key = try SecureEnclave.P256.Signing.PrivateKey(accessControl: access)
        let mldsaKey: EnclaveSigner.PostQuantumKey
        if let inEnclave = try? SecureEnclave.MLDSA65.PrivateKey(accessControl: access) {
            mldsaKey = .enclave(inEnclave)
            try save(StoredKeys(p256: key.dataRepresentation, mldsa: inEnclave.dataRepresentation, mldsaInEnclave: true))
        } else {
            // This phone's enclave has no ML-DSA. The key is kept in the Keychain of this device instead;
            // the P-256 key stays in the enclave, and the receiver needs both signatures.
            let inKeychain = try MLDSA65.PrivateKey()
            mldsaKey = .keychain(inKeychain)
            try save(StoredKeys(p256: key.dataRepresentation, mldsa: inKeychain.seedRepresentation, mldsaInEnclave: false))
        }
        return EnclaveSigner(key: key, mldsaKey: mldsaKey)
        #endif
    }

    private static func save(_ keys: StoredKeys) throws {
        guard let data = try? JSONEncoder().encode(keys), Keychain.write(data, service: service) else {
            throw DeviceKeyError.cannotStore
        }
    }

    /// Short fingerprint to compare with the `devices` command on the receiver computer.
    static var keyID: String? {
        (try? load()).map(HarborSignature.keyID(of:))
    }

    /// Where the ML-DSA key lives, for the settings screen. Nil when there is no key yet.
    static var postQuantumKeyPlace: String? {
        guard let keys = try? stored() else { return nil }
        #if targetEnvironment(simulator)
        return "memory of the simulator"
        #else
        return keys.mldsaInEnclave ? "Secure Enclave" : "Keychain of this phone"
        #endif
    }

    static func delete() {
        Keychain.delete(service)
    }
}

/// Asks the person holding the phone to prove it is theirs: Face ID or Touch ID, with the passcode as fallback.
/// It guards the settings screen. It is not part of the signature: uploads are signed without it.
enum OwnerCheck {
    static func confirm(_ reason: String) async -> Bool {
        #if targetEnvironment(simulator)
        return true
        #else
        let context = LAContext()
        guard context.canEvaluatePolicy(.deviceOwnerAuthentication, error: nil) else { return false }
        return (try? await context.evaluatePolicy(.deviceOwnerAuthentication, localizedReason: reason)) ?? false
        #endif
    }
}
