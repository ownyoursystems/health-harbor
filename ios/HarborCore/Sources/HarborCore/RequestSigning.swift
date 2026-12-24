import CryptoKit
import Foundation

/// Something that can sign with the two device keys. In the app the keys live in the Secure Enclave
/// where the phone supports it; tests and the simulator use keys in memory.
public protocol RequestSigner: Sendable {
    /// The P-256 public key as an uncompressed point (65 bytes).
    var publicKey: Data { get }
    /// The ML-DSA-65 public key (1952 bytes).
    var mldsaPublicKey: Data { get }
    /// ECDSA over SHA-256 of the message, as r and s (64 bytes).
    func signature(for message: Data) throws -> Data
    /// ML-DSA-65 over the message with a context string (3309 bytes).
    func mldsaSignature(for message: Data, context: Data) throws -> Data
}

/// Keys held in memory. Not for a real phone: the app uses the Secure Enclave there.
public struct SoftwareSigner: RequestSigner {
    private let key: P256.Signing.PrivateKey
    private let mldsaKey: MLDSA65.PrivateKey

    public init() throws {
        key = P256.Signing.PrivateKey()
        mldsaKey = try MLDSA65.PrivateKey()
    }

    /// `rawRepresentation` is the P-256 key (32 bytes) followed by the ML-DSA-65 seed (32 bytes).
    public init(rawRepresentation: Data) throws {
        guard rawRepresentation.count == 64 else { throw CryptoKitError.incorrectKeySize }
        key = try P256.Signing.PrivateKey(rawRepresentation: rawRepresentation.prefix(32))
        mldsaKey = try MLDSA65.PrivateKey(seedRepresentation: rawRepresentation.suffix(32), publicKey: nil)
    }

    public var rawRepresentation: Data { key.rawRepresentation + mldsaKey.seedRepresentation }
    public var publicKey: Data { key.publicKey.x963Representation }
    public var mldsaPublicKey: Data { mldsaKey.publicKey.rawRepresentation }

    public func signature(for message: Data) throws -> Data {
        try key.signature(for: message).rawRepresentation
    }

    public func mldsaSignature(for message: Data, context: Data) throws -> Data {
        try mldsaKey.signature(for: message, context: context)
    }
}

/// The receiver's public keys, learned once at pairing and checked there against the pairing code.
public struct ReceiverKeys: Codable, Equatable, Sendable {
    public enum Transport: String, Codable, Sendable {
        /// The receiver's own TLS key, pinned.
        case pinned
        /// A proxy with a certificate from a public authority, checked by the system.
        case ca
    }

    public let receiverID: String
    public let transport: Transport
    /// SHA-256 of the receiver's TLS key, as hex. Every later connection must show this key.
    public let tlsKeyHash: String
    /// X-Wing key (ML-KEM-768 and X25519) that uploads are sealed for.
    public let hpkePublicKey: Data
    public let hpkeKeyID: String
    public let signPublicKey: Data
    public let signMLDSAPublicKey: Data
}

/// Formats shared with the receiver. The receiver builds the same bytes and checks them.
public enum HarborSignature {
    public static let version = "health-harbor-v2"
    public static let answerVersion = "health-harbor-answer-v2"
    public static let envelopeVersion = 2

    static func hex(_ bytes: some Sequence<UInt8>) -> String {
        bytes.map { String(format: "%02x", $0) }.joined()
    }

    /// Short fingerprint of the two public keys: the first 128 bits of their SHA-256, as hex.
    public static func keyID(publicKey: Data, mldsaPublicKey: Data) -> String {
        hex(SHA256.hash(data: publicKey + mldsaPublicKey).prefix(16))
    }

    public static func keyID(of signer: RequestSigner) -> String {
        keyID(publicKey: signer.publicKey, mldsaPublicKey: signer.mldsaPublicKey)
    }

    /// SHA-256 over the fields, each behind its length, so no two lists hash alike.
    static func framedHash(_ fields: [Data]) -> Data {
        var hash = SHA256()
        for field in fields {
            hash.update(data: withUnsafeBytes(of: UInt32(field.count).bigEndian) { Data($0) })
            hash.update(data: field)
        }
        return Data(hash.finalize())
    }

    /// The exact text that is signed. It covers the method, the path, the sealed content, the time,
    /// a value used once, the keys and the receiver the request is meant for.
    public static func canonicalString(method: String, path: String, sealed: Data, timestamp: Int, nonce: String,
                                       keyID: String, receiverID: String, hpkeKeyID: String) -> String {
        [version, method.uppercased(), path, hex(SHA256.hash(data: sealed)), String(timestamp), nonce,
         keyID, receiverID, hpkeKeyID].joined(separator: "\n")
    }

    /// Binds a sealed upload to one receiver, one phone, one key and one path.
    static func hpkeInfo(receiverID: String, keyID: String, hpkeKeyID: String, path: String) -> Data {
        Data([version, receiverID, keyID, hpkeKeyID, path].joined(separator: "\n").utf8)
    }

    /// The exact text the receiver signs: its answer, tied to the one request it answers.
    static func answerString(status: Int, receiverID: String, keyID: String, nonce: String, requestHash: String,
                             answer: Data) -> String {
        [answerVersion, String(status), receiverID, keyID, nonce, requestHash, hex(SHA256.hash(data: answer))]
            .joined(separator: "\n")
    }

    /// 128 random bits. The receiver refuses a value it has already seen.
    public static func nonce() -> Data {
        var generator = SystemRandomNumberGenerator()
        return Data((0..<16).map { _ in UInt8.random(in: .min ... .max, using: &generator) })
    }
}

/// One request as it goes to the receiver: sealed for the receiver's key and signed with both device keys.
public struct SealedRequest: Sendable {
    public let body: Data
    public let nonce: String
    /// SHA-256 of the sealed content, as hex. The receiver's answer must name it.
    public let requestHash: String
    public let keyID: String

    struct Envelope: Codable {
        let v: Int
        let keyID: String
        let ts: Int
        let nonce: String
        let hpkeKeyID: String
        let enc: String
        let ct: String
        let sigP256: String
        let sigMLDSA: String

        enum CodingKeys: String, CodingKey {
            case v, ts, nonce, enc, ct
            case keyID = "key_id"
            case hpkeKeyID = "hpke_key_id"
            case sigP256 = "sig_p256"
            case sigMLDSA = "sig_mldsa"
        }
    }

    init(body: Data, nonce: String, requestHash: String, keyID: String) {
        (self.body, self.nonce, self.requestHash, self.keyID) = (body, nonce, requestHash, keyID)
    }

    public init(signer: RequestSigner, receiver: ReceiverKeys, method: String = "POST", path: String, content: Data,
                now: Date = Date(), nonce: Data = HarborSignature.nonce()) throws {
        let keyID = HarborSignature.keyID(of: signer)
        let nonceText = nonce.base64URLEncodedString()
        let recipient = try XWingMLKEM768X25519.PublicKey(rawRepresentation: receiver.hpkePublicKey)
        let info = HarborSignature.hpkeInfo(receiverID: receiver.receiverID, keyID: keyID,
                                            hpkeKeyID: receiver.hpkeKeyID, path: path)
        var sender = try HPKE.Sender(recipientKey: recipient, ciphersuite: .XWingMLKEM768X25519_SHA256_AES_GCM_256, info: info)
        let ciphertext = try sender.seal(content)
        let sealed = sender.encapsulatedKey + ciphertext
        let timestamp = Int(now.timeIntervalSince1970)
        let text = Data(HarborSignature.canonicalString(
            method: method, path: path, sealed: sealed, timestamp: timestamp, nonce: nonceText, keyID: keyID,
            receiverID: receiver.receiverID, hpkeKeyID: receiver.hpkeKeyID).utf8)
        let envelope = Envelope(
            v: HarborSignature.envelopeVersion, keyID: keyID, ts: timestamp, nonce: nonceText,
            hpkeKeyID: receiver.hpkeKeyID, enc: sender.encapsulatedKey.base64URLEncodedString(),
            ct: ciphertext.base64URLEncodedString(),
            sigP256: try signer.signature(for: text).base64URLEncodedString(),
            sigMLDSA: try signer.mldsaSignature(for: text, context: Data(HarborSignature.version.utf8)).base64URLEncodedString())
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys]
        body = try encoder.encode(envelope)
        self.nonce = nonceText
        self.keyID = keyID
        requestHash = HarborSignature.hex(SHA256.hash(data: sealed))
    }
}

public enum AnswerError: Error, Equatable {
    /// The answer does not carry two valid signatures of the paired receiver for this request.
    case notSigned
}

/// An answer of the receiver to a sealed request.
public enum SignedAnswer {
    struct Wire: Codable {
        let answer: String
        let sigP256: String
        let sigMLDSA: String

        enum CodingKeys: String, CodingKey {
            case answer
            case sigP256 = "sig_p256"
            case sigMLDSA = "sig_mldsa"
        }
    }

    /// Returns the answer text when both signatures are valid for exactly this status and this request.
    public static func verified(_ data: Data, status: Int, request: SealedRequest, receiver: ReceiverKeys) throws -> Data {
        guard let wire = try? JSONDecoder().decode(Wire.self, from: data),
              let classic = Data(base64URLEncoded: wire.sigP256), let postQuantum = Data(base64URLEncoded: wire.sigMLDSA),
              let key = try? P256.Signing.PublicKey(x963Representation: receiver.signPublicKey),
              let signature = try? P256.Signing.ECDSASignature(rawRepresentation: classic),
              let mldsaKey = try? MLDSA65.PublicKey(rawRepresentation: receiver.signMLDSAPublicKey)
        else { throw AnswerError.notSigned }
        let answer = Data(wire.answer.utf8)
        let text = Data(HarborSignature.answerString(
            status: status, receiverID: receiver.receiverID, keyID: request.keyID, nonce: request.nonce,
            requestHash: request.requestHash, answer: answer).utf8)
        // Both must hold: breaking one of the two schemes is not enough to forge an answer.
        guard key.isValidSignature(signature, for: text),
              mldsaKey.isValidSignature(postQuantum, for: text, context: Data(HarborSignature.answerVersion.utf8))
        else { throw AnswerError.notSigned }
        return answer
    }
}

public enum PairingError: Error, Equatable {
    case badCode
    case badResponse
    /// The answer was not made by someone who knows the code. Do not trust this receiver.
    case receiverNotConfirmed
    /// The receiver names another TLS key than the one this connection showed.
    case tlsKeyMismatch
}

/// One-time pairing. The code shown on the receiver computer is never sent: both sides only
/// prove that they know it, so someone in the middle cannot swap in another key.
public enum Pairing {
    public static let version = "health-harbor-pair-v2"
    public static let schema = 2
    public static let finishPath = "/v2/pair/finish"
    public static let codeLength = 20
    /// Crockford base32: the digits and the letters without I, L, O and U.
    private static let alphabet = Set("ABCDEFGHJKMNPQRSTVWXYZ").union((0...9).map { Character(String($0)) })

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

    /// One key per direction, so a proof can never be played back as a confirmation.
    static func key(code: String, role: String) -> SymmetricKey {
        HKDF<SHA256>.deriveKey(inputKeyMaterial: SymmetricKey(data: Data(normalize(code).utf8)),
                               info: Data("\(version) \(role)".utf8), outputByteCount: 32)
    }

    static func mac(code: String, role: String, fields: [Data]) -> String {
        let message = HarborSignature.framedHash([Data(version.utf8), Data(role.utf8)] + fields)
        return HarborSignature.hex(HMAC<SHA256>.authenticationCode(for: message, using: key(code: code, role: role)))
    }

    static func proof(code: String, publicKey: Data, mldsaPublicKey: Data, name: String, nonce: Data,
                      transport: ReceiverKeys.Transport, tlsKeyHash: String) -> String {
        mac(code: code, role: "device", fields: [publicKey, mldsaPublicKey, Data(name.utf8), nonce,
                                                 Data(transport.rawValue.utf8), Data(tlsKeyHash.utf8)])
    }

    static func confirmation(code: String, proof: String, keyID: String, keys: ReceiverKeys) -> String {
        mac(code: code, role: "receiver", fields: [
            Data(proof.utf8), Data(keys.receiverID.utf8), Data(keyID.utf8), Data(keys.tlsKeyHash.utf8),
            keys.hpkePublicKey, keys.signPublicKey, keys.signMLDSAPublicKey,
        ])
    }

    /// Body of POST /v2/pair, and what is needed to check the answer to it.
    public struct Request: Sendable {
        public let body: Data
        let proof: String
        let transport: ReceiverKeys.Transport
        let tlsKeyHash: String

        struct Wire: Codable {
            let schema: Int
            let publicKey: String
            let mldsaPublicKey: String
            let name: String
            let nonce: String
            let transport: String
            let tlsKeyHash: String
            let proof: String

            enum CodingKeys: String, CodingKey {
                case schema, name, nonce, transport, proof
                case publicKey = "public_key"
                case mldsaPublicKey = "mldsa_public_key"
                case tlsKeyHash = "tls_key_hash"
            }
        }

        /// `tlsKeyHash` is the key the connection showed, or empty when a public authority vouches for it.
        public init(code: String, signer: RequestSigner, name: String, transport: ReceiverKeys.Transport,
                    tlsKeyHash: String, nonce: Data = HarborSignature.nonce()) throws {
            guard Pairing.isComplete(code), (transport == .ca) == tlsKeyHash.isEmpty else { throw PairingError.badCode }
            proof = Pairing.proof(code: code, publicKey: signer.publicKey, mldsaPublicKey: signer.mldsaPublicKey,
                                  name: name, nonce: nonce, transport: transport, tlsKeyHash: tlsKeyHash)
            self.transport = transport
            self.tlsKeyHash = tlsKeyHash
            let encoder = JSONEncoder()
            encoder.outputFormatting = [.sortedKeys]
            body = try encoder.encode(Wire(
                schema: Pairing.schema, publicKey: signer.publicKey.base64URLEncodedString(),
                mldsaPublicKey: signer.mldsaPublicKey.base64URLEncodedString(), name: name,
                nonce: nonce.base64URLEncodedString(), transport: transport.rawValue, tlsKeyHash: tlsKeyHash, proof: proof))
        }
    }

    struct Response: Codable {
        let receiverID: String
        let keyID: String
        let tlsKeyHash: String
        let hpkePublicKey: String
        let hpkeKeyID: String
        let signPublicKey: String
        let signMLDSAPublicKey: String
        let confirm: String

        enum CodingKeys: String, CodingKey {
            case confirm
            case receiverID = "receiver_id"
            case keyID = "key_id"
            case tlsKeyHash = "tls_key_hash"
            case hpkePublicKey = "hpke_public_key"
            case hpkeKeyID = "hpke_key_id"
            case signPublicKey = "sign_public_key"
            case signMLDSAPublicKey = "sign_mldsa_public_key"
        }
    }

    /// Checks the receiver's answer and returns its keys. Nothing of the answer is trusted before
    /// the confirmation, which only a holder of the code can compute, covers it.
    public static func receiverKeys(from response: Data, code: String, request: Request,
                                    signer: RequestSigner) throws -> ReceiverKeys {
        guard let answer = try? JSONDecoder().decode(Response.self, from: response),
              answer.receiverID.wholeMatch(of: /[0-9a-f]{32}/) != nil,
              answer.hpkeKeyID.wholeMatch(of: /[0-9a-f]{32}/) != nil,
              answer.tlsKeyHash.wholeMatch(of: /[0-9a-f]{64}/) != nil,
              let hpkePublicKey = Data(base64URLEncoded: answer.hpkePublicKey), hpkePublicKey.count == 1216,
              let signPublicKey = Data(base64URLEncoded: answer.signPublicKey), signPublicKey.count == 65,
              let signMLDSAPublicKey = Data(base64URLEncoded: answer.signMLDSAPublicKey), signMLDSAPublicKey.count == 1952
        else { throw PairingError.badResponse }
        let keys = ReceiverKeys(receiverID: answer.receiverID, transport: request.transport, tlsKeyHash: answer.tlsKeyHash,
                                hpkePublicKey: hpkePublicKey, hpkeKeyID: answer.hpkeKeyID,
                                signPublicKey: signPublicKey, signMLDSAPublicKey: signMLDSAPublicKey)
        let keyID = HarborSignature.keyID(of: signer)
        let expected = confirmation(code: code, proof: request.proof, keyID: keyID, keys: keys)
        guard answer.keyID == keyID, constantTimeEqual(answer.confirm, expected),
              answer.hpkeKeyID == HarborSignature.hex(SHA256.hash(data: hpkePublicKey).prefix(16))
        else { throw PairingError.receiverNotConfirmed }
        // With a pinned key the receiver must be the one this connection reached.
        guard request.transport == .ca || answer.tlsKeyHash == request.tlsKeyHash else { throw PairingError.tlsKeyMismatch }
        return keys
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
