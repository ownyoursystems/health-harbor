import CryptoKit
import Foundation

/// Something that can sign with the device key. In the app the key lives in the Secure Enclave;
/// tests and the simulator use a key in memory.
public protocol RequestSigner: Sendable {
    /// The public key as an uncompressed P-256 point (65 bytes). This is all the receiver ever gets.
    var publicKey: Data { get }
    /// ECDSA over SHA-256 of the message, as r and s (64 bytes).
    func signature(for message: Data) throws -> Data
}

/// A key held in memory. Not for a real phone: the app uses the Secure Enclave there.
public struct SoftwareSigner: RequestSigner {
    private let key: P256.Signing.PrivateKey

    public init() { key = P256.Signing.PrivateKey() }

    public init(rawRepresentation: Data) throws {
        key = try P256.Signing.PrivateKey(rawRepresentation: rawRepresentation)
    }

    public var rawRepresentation: Data { key.rawRepresentation }
    public var publicKey: Data { key.publicKey.x963Representation }

    public func signature(for message: Data) throws -> Data {
        try key.signature(for: message).rawRepresentation
    }
}

/// The request signature format. The receiver builds the same string and checks the signature.
public enum HarborSignature {
    public static let version = "health-harbor-v1"
    public static let keyIDHeader = "X-Harbor-Key-Id"
    public static let timestampHeader = "X-Harbor-Timestamp"
    public static let nonceHeader = "X-Harbor-Nonce"
    public static let signatureHeader = "X-Harbor-Signature"

    /// Short fingerprint of a public key: the first 128 bits of its SHA-256, as hex.
    public static func keyID(publicKey: Data) -> String {
        SHA256.hash(data: publicKey).prefix(16).map { String(format: "%02x", $0) }.joined()
    }

    /// The exact text that is signed. It covers the method, the path, the body, the time,
    /// a value used once, the key and the receiver the request is meant for.
    public static func canonicalString(method: String, path: String, body: Data, timestamp: Int,
                                       nonce: String, keyID: String, receiverID: String) -> String {
        let bodyHash = SHA256.hash(data: body).map { String(format: "%02x", $0) }.joined()
        return [version, method.uppercased(), path, bodyHash, String(timestamp), nonce, keyID, receiverID]
            .joined(separator: "\n")
    }

    /// 128 random bits. The receiver refuses a value it has already seen.
    public static func nonce() -> String {
        var generator = SystemRandomNumberGenerator()
        return Data((0..<16).map { _ in UInt8.random(in: .min ... .max, using: &generator) }).base64URLEncodedString()
    }

    /// The four headers that authenticate one request.
    public static func headers(signer: RequestSigner, receiverID: String, method: String, path: String,
                               body: Data, now: Date = Date(), nonce: String = nonce()) throws -> [String: String] {
        let keyID = keyID(publicKey: signer.publicKey)
        let timestamp = Int(now.timeIntervalSince1970)
        let text = canonicalString(method: method, path: path, body: body, timestamp: timestamp,
                                   nonce: nonce, keyID: keyID, receiverID: receiverID)
        return [
            keyIDHeader: keyID,
            timestampHeader: String(timestamp),
            nonceHeader: nonce,
            signatureHeader: try signer.signature(for: Data(text.utf8)).base64URLEncodedString(),
        ]
    }
}

public enum PairingError: Error, Equatable {
    case badCode
    case badResponse
    /// The answer was not made by someone who knows the code. Do not trust this receiver.
    case receiverNotConfirmed
}

/// One-time pairing. The code shown on the receiver computer is never sent: both sides only
/// prove that they know it, so someone in the middle cannot swap in another key.
public enum Pairing {
    public static let version = "health-harbor-pair-v1"
    public static let codeLength = 20
    private static let alphabet = Set("0123456789ABCDEFGHJKMNPQRSTVWXYZ")

    /// Upper case, no separators, and the look-alike letters mapped to their digits.
    public static func normalize(_ code: String) -> String {
        String(code.uppercased().filter { $0.isASCII && ($0.isLetter || $0.isNumber) }.map { character -> Character in
            switch character {
            case "O": "0"
            case "I", "L": "1"
            default: character
            }
        })
    }

    public static func isComplete(_ code: String) -> Bool {
        let normalized = normalize(code)
        return normalized.count == codeLength && normalized.allSatisfy(alphabet.contains)
    }

    static func mac(code: String, message: String) -> String {
        let key = SymmetricKey(data: Data(normalize(code).utf8))
        return HMAC<SHA256>.authenticationCode(for: Data(message.utf8), using: key)
            .map { String(format: "%02x", $0) }.joined()
    }

    public static func proof(code: String, publicKey: String) -> String {
        mac(code: code, message: "\(version)\ndevice\n\(publicKey)")
    }

    public static func confirmation(code: String, receiverID: String, keyID: String) -> String {
        mac(code: code, message: "\(version)\nreceiver\n\(receiverID)\n\(keyID)")
    }

    struct Request: Codable {
        let schema: Int
        let publicKey: String
        let name: String
        let proof: String

        enum CodingKeys: String, CodingKey {
            case schema, name, proof
            case publicKey = "public_key"
        }
    }

    struct Response: Codable {
        let receiverID: String
        let keyID: String
        let confirm: String

        enum CodingKeys: String, CodingKey {
            case confirm
            case receiverID = "receiver_id"
            case keyID = "key_id"
        }
    }

    /// Body of POST /v1/pair.
    public static func request(code: String, signer: RequestSigner, name: String) throws -> Data {
        guard isComplete(code) else { throw PairingError.badCode }
        let publicKey = signer.publicKey.base64URLEncodedString()
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        return try encoder.encode(Request(schema: 1, publicKey: publicKey, name: name,
                                          proof: proof(code: code, publicKey: publicKey)))
    }

    /// Checks the receiver's answer and returns the receiver id to use in every later signature.
    public static func receiverID(from response: Data, code: String, signer: RequestSigner) throws -> String {
        guard let answer = try? JSONDecoder().decode(Response.self, from: response),
              answer.receiverID.wholeMatch(of: /[0-9a-f]{32}/) != nil else { throw PairingError.badResponse }
        let keyID = HarborSignature.keyID(publicKey: signer.publicKey)
        let expected = confirmation(code: code, receiverID: answer.receiverID, keyID: keyID)
        guard answer.keyID == keyID, constantTimeEqual(answer.confirm, expected) else {
            throw PairingError.receiverNotConfirmed
        }
        return answer.receiverID
    }

    static func constantTimeEqual(_ a: String, _ b: String) -> Bool {
        let (x, y) = (Array(a.utf8), Array(b.utf8))
        guard x.count == y.count else { return false }
        return zip(x, y).reduce(UInt8(0)) { $0 | ($1.0 ^ $1.1) } == 0
    }
}

public extension Data {
    func base64URLEncodedString() -> String {
        base64EncodedString()
            .replacingOccurrences(of: "+", with: "-")
            .replacingOccurrences(of: "/", with: "_")
            .replacingOccurrences(of: "=", with: "")
    }

    init?(base64URLEncoded text: String) {
        var standard = text.replacingOccurrences(of: "-", with: "+").replacingOccurrences(of: "_", with: "/")
        standard += String(repeating: "=", count: (4 - standard.count % 4) % 4)
        self.init(base64Encoded: standard)
    }
}
