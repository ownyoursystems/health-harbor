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
        case .cannotCreate: "The Secure Enclave could not create a key."
        case .cannotStore: "The key reference could not be saved to the Keychain."
        }
    }
}

#if !targetEnvironment(simulator)
/// Signs inside the Secure Enclave. The private key cannot be read or exported, by this app or anyone else.
struct EnclaveSigner: RequestSigner, @unchecked Sendable {
    let key: SecureEnclave.P256.Signing.PrivateKey

    var publicKey: Data { key.publicKey.x963Representation }

    func signature(for message: Data) throws -> Data {
        try key.signature(for: message).rawRepresentation
    }
}
#endif

/// The key that signs every upload. It replaces the shared token of earlier versions.
enum DeviceKey {
    private static let service = "health-harbor.device-key"
    /// Keychain item of the bearer token used before device keys. Removed on first launch.
    private static let oldTokenService = "health-harbor.receiver-token"

    static func removeOldToken() {
        Keychain.delete(oldTokenService)
    }

    static func load() throws -> RequestSigner {
        guard let stored = Keychain.read(service) else { throw DeviceKeyError.missing }
        #if targetEnvironment(simulator)
        // The simulator has no Secure Enclave. This software key exists only to exercise the flow there.
        return try SoftwareSigner(rawRepresentation: stored)
        #else
        // What is stored is not the key: it is a reference that only this phone's Secure Enclave can use.
        return EnclaveSigner(key: try SecureEnclave.P256.Signing.PrivateKey(dataRepresentation: stored))
        #endif
    }

    static func loadOrCreate() throws -> RequestSigner {
        if let existing = try? load() { return existing }
        #if targetEnvironment(simulator)
        let signer = SoftwareSigner()
        guard Keychain.write(signer.rawRepresentation, service: service) else { throw DeviceKeyError.cannotStore }
        return signer
        #else
        // No user presence flag on purpose: a background sync must be able to sign while nobody holds the phone.
        // The key is usable after the first unlock since boot and never leaves this device.
        guard SecureEnclave.isAvailable,
              let access = SecAccessControlCreateWithFlags(nil, kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly, .privateKeyUsage, nil)
        else { throw DeviceKeyError.cannotCreate }
        let key = try SecureEnclave.P256.Signing.PrivateKey(accessControl: access)
        guard Keychain.write(key.dataRepresentation, service: service) else { throw DeviceKeyError.cannotStore }
        return EnclaveSigner(key: key)
        #endif
    }

    /// Short fingerprint to compare with the `devices` command on the receiver computer.
    static var keyID: String? {
        (try? load()).map { HarborSignature.keyID(publicKey: $0.publicKey) }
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
