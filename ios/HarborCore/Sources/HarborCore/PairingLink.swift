import Foundation

/// The receiver address as the app accepts it from a scanned code: https, a plain host, an optional
/// plain path, and nothing else.
public enum ReceiverAddress {
    private static let pathCharacters = Set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._~-/".utf8)

    public static func url(from text: String) -> URL? {
        guard text.utf8.count <= 300, !text.contains("%"), let url = URL(string: text),
              url.scheme == "https", let host = url.host(percentEncoded: false), ReceiverClient.isAllowedHost(host),
              url.user == nil, url.password == nil, url.query == nil, url.fragment == nil,
              url.path(percentEncoded: true).utf8.allSatisfy(pathCharacters.contains),
              url.port.map({ (1...65535).contains($0) }) ?? true else { return nil }
        return url
    }
}

/// What the pairing QR code of the receiver holds: its address, the one-time code and, when the phone
/// reaches the receiver directly, the hash of its TLS key. Nothing in it is trusted for being in the
/// code: the address must show that key, and the receiver must prove it knows the one-time code.
public struct PairingLink: Equatable, Sendable {
    public enum Failure: Error, Equatable {
        /// Some other QR code.
        case notAPairingCode
        /// A pairing code of a format this app version does not know.
        case unsupportedVersion
        /// A pairing code with a missing, repeated, unknown or badly formed part.
        case malformed
    }

    static let prefix = "health-harbor://pair?"
    static let version = "1"
    static let maxLength = 512

    public let address: URL
    /// Upper case, without separators.
    public let code: String
    public let transport: ReceiverKeys.Transport
    /// Lower case hex of 32 bytes for the pinned transport, empty otherwise.
    public let tlsKeyHash: String

    public init(_ text: String) throws {
        guard text.hasPrefix(Self.prefix) else { throw Failure.notAPairingCode }
        guard text.utf8.count <= Self.maxLength, text.utf8.allSatisfy({ (0x21...0x7E).contains($0) }),
              !text.contains("%"), !text.contains("#") else { throw Failure.malformed }
        var fields: [String: String] = [:]
        for part in text.dropFirst(Self.prefix.count).split(separator: "&", omittingEmptySubsequences: false) {
            guard let equals = part.firstIndex(of: "=") else { throw Failure.malformed }
            let name = String(part[..<equals])
            guard fields.updateValue(String(part[part.index(after: equals)...]), forKey: name) == nil else { throw Failure.malformed }
        }
        guard let version = fields["v"] else { throw Failure.malformed }
        guard version == Self.version else { throw Failure.unsupportedVersion }
        guard Set(fields.keys) == ["v", "u", "c", "t", "k"],
              let address = fields["u"].flatMap(ReceiverAddress.url(from:)),
              let code = fields["c"], Pairing.isComplete(code), Pairing.normalize(code) == code,
              let transport = fields["t"].flatMap(ReceiverKeys.Transport.init(rawValue:)),
              let hash = fields["k"] else { throw Failure.malformed }
        let isHash = hash.utf8.count == 64 && hash.utf8.allSatisfy { (0x30...0x39).contains($0) || (0x61...0x66).contains($0) }
        guard transport == .pinned ? isHash : hash.isEmpty else { throw Failure.malformed }
        self.address = address
        self.code = code
        self.transport = transport
        tlsKeyHash = hash
    }
}
