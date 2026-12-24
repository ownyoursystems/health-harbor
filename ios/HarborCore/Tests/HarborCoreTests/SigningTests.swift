import CryptoKit
import Foundation
import Testing
@testable import HarborCore

// The keys in these tests are throwaways made of the bytes 1 to 64. They protect nothing.

let testSigner = try! SoftwareSigner(rawRepresentation: Data(1...64))
let testContent = Data(#"{"days":[],"schema":1,"source":"apple_health"}"#.utf8)
let testNonce = Data(0..<16)
let testTime = Date(timeIntervalSince1970: 1_800_000_000)

/// Values that the receiver tests check too (receiver/tests/vectors/protocol-v2.json, same file).
struct Vectors: Decodable {
    struct Receiver: Decodable {
        let receiver_id, tls_key_hash, hpke_public_key, hpke_key_id, sign_public_key, sign_mldsa_public_key: String
    }
    struct Phone: Decodable { let public_key, mldsa_public_key, key_id: String }
    struct PairingValues: Decodable { let name, nonce, transport, proof, confirm: String }
    struct Request: Decodable { let path, content, envelope, signed_text: String }
    struct Answer: Decodable {
        let status: Int
        let answer, signed_text, sig_p256, sig_mldsa: String
    }

    let code: String
    let receiver: Receiver
    let phone: Phone
    let pairing: PairingValues
    let request: Request?
    let answer: Answer?

    static let file = Bundle.module.url(forResource: "protocol-v2", withExtension: "json", subdirectory: "Vectors")!
    static let shared = try! JSONDecoder().decode(Vectors.self, from: Data(contentsOf: file))

    var receiverKeys: ReceiverKeys {
        ReceiverKeys(receiverID: receiver.receiver_id, transport: .pinned, tlsKeyHash: receiver.tls_key_hash,
                     hpkePublicKey: Data(base64URLEncoded: receiver.hpke_public_key)!, hpkeKeyID: receiver.hpke_key_id,
                     signPublicKey: Data(base64URLEncoded: receiver.sign_public_key)!,
                     signMLDSAPublicKey: Data(base64URLEncoded: receiver.sign_mldsa_public_key)!)
    }

    /// The pairing answer of the vector receiver, as JSON, with optional changes.
    func pairingAnswer(_ changes: [String: String] = [:]) -> Data {
        let fields = [
            "receiver_id": receiver.receiver_id, "key_id": phone.key_id, "tls_key_hash": receiver.tls_key_hash,
            "hpke_public_key": receiver.hpke_public_key, "hpke_key_id": receiver.hpke_key_id,
            "sign_public_key": receiver.sign_public_key, "sign_mldsa_public_key": receiver.sign_mldsa_public_key,
            "confirm": pairing.confirm,
        ].merging(changes) { $1 }
        return try! JSONEncoder().encode(fields)
    }

    func pairingRequest() throws -> Pairing.Request {
        try Pairing.Request(code: code, signer: testSigner, name: pairing.name, transport: .pinned,
                            tlsKeyHash: receiver.tls_key_hash, nonce: Data(base64URLEncoded: pairing.nonce)!)
    }
}

/// A receiver made in the test: it can open what was sealed for it and sign answers.
struct TestReceiver: @unchecked Sendable {
    let hpke = try! XWingMLKEM768X25519.PrivateKey()
    let sign = P256.Signing.PrivateKey()
    let signMLDSA = try! MLDSA65.PrivateKey()
    let id = String(repeating: "ab", count: 16)
    var tlsKeyHash = String(repeating: "11", count: 32)

    func keys(_ transport: ReceiverKeys.Transport = .pinned) -> ReceiverKeys {
        let hpkePublicKey = hpke.publicKey.rawRepresentation
        return ReceiverKeys(receiverID: id, transport: transport, tlsKeyHash: tlsKeyHash, hpkePublicKey: hpkePublicKey,
                            hpkeKeyID: HarborSignature.hex(SHA256.hash(data: hpkePublicKey).prefix(16)),
                            signPublicKey: sign.publicKey.x963Representation,
                            signMLDSAPublicKey: signMLDSA.publicKey.rawRepresentation)
    }

    func open(_ envelope: SealedRequest.Envelope, path: String) throws -> Data {
        let info = HarborSignature.hpkeInfo(receiverID: id, keyID: envelope.keyID, hpkeKeyID: envelope.hpkeKeyID, path: path)
        var recipient = try HPKE.Recipient(privateKey: hpke, ciphersuite: .XWingMLKEM768X25519_SHA256_AES_GCM_256, info: info,
                                           encapsulatedKey: Data(base64URLEncoded: envelope.enc)!)
        return try recipient.open(Data(base64URLEncoded: envelope.ct)!)
    }

    /// The signed answer body for a request body, the way the receiver builds it.
    func answer(_ text: String, status: Int, to requestBody: Data) throws -> Data {
        let envelope = try JSONDecoder().decode(SealedRequest.Envelope.self, from: requestBody)
        let sealed = Data(base64URLEncoded: envelope.enc)! + Data(base64URLEncoded: envelope.ct)!
        let signed = Data(HarborSignature.answerString(
            status: status, receiverID: id, keyID: envelope.keyID, nonce: envelope.nonce,
            requestHash: HarborSignature.hex(SHA256.hash(data: sealed)), answer: Data(text.utf8)).utf8)
        return try JSONEncoder().encode(SignedAnswer.Wire(
            answer: text, sigP256: try sign.signature(for: signed).rawRepresentation.base64URLEncodedString(),
            sigMLDSA: try signMLDSA.signature(for: signed, context: Data(HarborSignature.answerVersion.utf8)).base64URLEncodedString()))
    }
}

@Suite struct SignatureTests {
    let vectors = Vectors.shared

    @Test func canonicalStringIsExact() {
        let text = HarborSignature.canonicalString(method: "post", path: "/v2/days", sealed: Data("sealed".utf8), timestamp: 1_800_000_000,
                                                   nonce: "n", keyID: "k", receiverID: "r", hpkeKeyID: "h")
        let hash = HarborSignature.hex(SHA256.hash(data: Data("sealed".utf8)))
        #expect(text == "health-harbor-v2\nPOST\n/v2/days\n\(hash)\n1800000000\nn\nk\nr\nh")
    }

    @Test func deviceKeysAndKeyIDMatchTheSharedVector() {
        #expect(testSigner.publicKey.base64URLEncodedString() == vectors.phone.public_key)
        #expect(testSigner.mldsaPublicKey.base64URLEncodedString() == vectors.phone.mldsa_public_key)
        #expect(HarborSignature.keyID(of: testSigner) == vectors.phone.key_id)
    }

    @Test func requestIsSealedForTheReceiverAndSignedWithBothKeys() throws {
        let receiver = TestReceiver()
        let request = try SealedRequest(signer: testSigner, receiver: receiver.keys(), path: "/v2/days", content: testContent,
                                        now: testTime, nonce: testNonce)
        let envelope = try JSONDecoder().decode(SealedRequest.Envelope.self, from: request.body)
        #expect(envelope.v == 2)
        #expect(envelope.ts == 1_800_000_000)
        #expect(envelope.nonce == testNonce.base64URLEncodedString())
        #expect(envelope.keyID == vectors.phone.key_id)
        #expect(String(decoding: request.body, as: UTF8.self).contains("apple_health") == false)
        #expect(try receiver.open(envelope, path: "/v2/days") == testContent)
        #expect(throws: (any Error).self) { try receiver.open(envelope, path: "/v2/status") }

        let sealed = Data(base64URLEncoded: envelope.enc)! + Data(base64URLEncoded: envelope.ct)!
        #expect(request.requestHash == HarborSignature.hex(SHA256.hash(data: sealed)))
        let text = Data(HarborSignature.canonicalString(
            method: "POST", path: "/v2/days", sealed: sealed, timestamp: envelope.ts, nonce: envelope.nonce,
            keyID: envelope.keyID, receiverID: receiver.id, hpkeKeyID: envelope.hpkeKeyID).utf8)
        let classic = try P256.Signing.ECDSASignature(rawRepresentation: Data(base64URLEncoded: envelope.sigP256)!)
        #expect(try P256.Signing.PublicKey(x963Representation: testSigner.publicKey).isValidSignature(classic, for: text))
        let postQuantum = Data(base64URLEncoded: envelope.sigMLDSA)!
        let mldsaKey = try MLDSA65.PublicKey(rawRepresentation: testSigner.mldsaPublicKey)
        #expect(mldsaKey.isValidSignature(postQuantum, for: text, context: Data("health-harbor-v2".utf8)))
        #expect(!mldsaKey.isValidSignature(postQuantum, for: text, context: Data("other".utf8)))
    }

    @Test func everyRequestGetsAFreshNonceAndAFreshSeal() throws {
        let keys = TestReceiver().keys()
        let first = try SealedRequest(signer: testSigner, receiver: keys, path: "/v2/days", content: testContent)
        let second = try SealedRequest(signer: testSigner, receiver: keys, path: "/v2/days", content: testContent)
        #expect(first.nonce != second.nonce)
        #expect(first.requestHash != second.requestHash)
        #expect(Data(base64URLEncoded: first.nonce)?.count == 16)
    }

    @Test func answerMadeByTheReceiverCodeVerifies() throws {
        let stored = try #require(vectors.request), answer = try #require(vectors.answer)
        let envelope = try JSONDecoder().decode(SealedRequest.Envelope.self, from: Data(stored.envelope.utf8))
        let sealed = Data(base64URLEncoded: envelope.enc)! + Data(base64URLEncoded: envelope.ct)!
        let request = SealedRequest(body: Data(stored.envelope.utf8), nonce: envelope.nonce,
                                    requestHash: HarborSignature.hex(SHA256.hash(data: sealed)), keyID: envelope.keyID)
        let wire = try JSONEncoder().encode(SignedAnswer.Wire(answer: answer.answer, sigP256: answer.sig_p256, sigMLDSA: answer.sig_mldsa))
        let verified = try SignedAnswer.verified(wire, status: answer.status, request: request, receiver: vectors.receiverKeys)
        #expect(String(decoding: verified, as: UTF8.self) == answer.answer)
        #expect(HarborSignature.answerString(status: 200, receiverID: vectors.receiver.receiver_id, keyID: envelope.keyID,
                                             nonce: envelope.nonce, requestHash: request.requestHash,
                                             answer: Data(answer.answer.utf8)) == answer.signed_text)
    }

    @Test func answerIsRefusedWhenAnythingAboutItChanged() throws {
        let receiver = TestReceiver()
        let keys = receiver.keys()
        let request = try SealedRequest(signer: testSigner, receiver: keys, path: "/v2/days", content: testContent)
        let other = try SealedRequest(signer: testSigner, receiver: keys, path: "/v2/days", content: testContent)
        let good = try receiver.answer(#"{"ok": true}"#, status: 200, to: request.body)
        #expect(try SignedAnswer.verified(good, status: 200, request: request, receiver: keys) == Data(#"{"ok": true}"#.utf8))

        let wire = try JSONDecoder().decode(SignedAnswer.Wire.self, from: good)
        let stranger = try TestReceiver().answer(#"{"ok": true}"#, status: 200, to: request.body)
        let strangerWire = try JSONDecoder().decode(SignedAnswer.Wire.self, from: stranger)
        let changed: [(String, Data, Int, SealedRequest)] = [
            ("another status", good, 400, request),
            ("another request", good, 200, other),
            ("another text", try JSONEncoder().encode(SignedAnswer.Wire(answer: #"{"ok": false}"#, sigP256: wire.sigP256, sigMLDSA: wire.sigMLDSA)), 200, request),
            ("only the classical signature is right", try JSONEncoder().encode(SignedAnswer.Wire(answer: wire.answer, sigP256: wire.sigP256, sigMLDSA: strangerWire.sigMLDSA)), 200, request),
            ("only the post-quantum signature is right", try JSONEncoder().encode(SignedAnswer.Wire(answer: wire.answer, sigP256: strangerWire.sigP256, sigMLDSA: wire.sigMLDSA)), 200, request),
            ("another receiver", stranger, 200, request),
            ("no signatures", Data(#"{"ok": true}"#.utf8), 200, request),
        ]
        for (what, data, status, asked) in changed {
            #expect(throws: AnswerError.notSigned, "\(what)") {
                try SignedAnswer.verified(data, status: status, request: asked, receiver: keys)
            }
        }
    }

    @Test func base64URLRoundTrip() {
        let data = Data([0xfb, 0xff, 0xfe, 0x00, 0x01])
        let text = data.base64URLEncodedString()
        #expect(!text.contains("+") && !text.contains("/") && !text.contains("="))
        #expect(Data(base64URLEncoded: text) == data)
    }
}

@Suite struct PairingTests {
    let vectors = Vectors.shared

    @Test func codeIsAcceptedAsTyped() {
        #expect(Pairing.normalize("abcd-efgh jkmn.pqrs/tvwx") == "ABCDEFGHJKMNPQRSTVWX")
        #expect(Pairing.normalize("O0-Il") == "0011")
        #expect(Pairing.isComplete(vectors.code))
        #expect(!Pairing.isComplete("ABCD-EFGH"))
        #expect(!Pairing.isComplete("UUUU-UUUU-UUUU-UUUU-UUUU"))
    }

    @Test func proofAndConfirmationMatchTheSharedVector() throws {
        let request = try vectors.pairingRequest()
        #expect(request.proof == vectors.pairing.proof)
        #expect(Pairing.confirmation(code: vectors.code, proof: request.proof, keyID: vectors.phone.key_id,
                                     keys: vectors.receiverKeys) == vectors.pairing.confirm)
    }

    @Test func requestNeverContainsTheCode() throws {
        let body = String(decoding: try vectors.pairingRequest().body, as: UTF8.self)
        #expect(!body.contains("ABCD"))
        #expect(!body.contains(Pairing.normalize(vectors.code)))
        #expect(body.contains(#""schema":2"#))
        #expect(body.contains(#""transport":"pinned""#))
        #expect(body.contains(vectors.receiver.tls_key_hash))
    }

    @Test func pinnedPairingNeedsTheKeyTheConnectionShowed() {
        #expect(throws: PairingError.badCode) {
            try Pairing.Request(code: vectors.code, signer: testSigner, name: "iPhone", transport: .pinned, tlsKeyHash: "")
        }
        #expect(throws: PairingError.badCode) {
            try Pairing.Request(code: vectors.code, signer: testSigner, name: "iPhone", transport: .ca, tlsKeyHash: vectors.receiver.tls_key_hash)
        }
        #expect(throws: PairingError.badCode) {
            try Pairing.Request(code: "ABCD", signer: testSigner, name: "iPhone", transport: .ca, tlsKeyHash: "")
        }
    }

    @Test func receiverAnswerIsChecked() throws {
        let request = try vectors.pairingRequest()
        let keys = try Pairing.receiverKeys(from: vectors.pairingAnswer(), code: vectors.code, request: request, signer: testSigner)
        #expect(keys == vectors.receiverKeys)

        // Every key in the answer is covered by the confirmation: none can be swapped.
        let other = TestReceiver().keys()
        let swapped: [[String: String]] = [
            ["confirm": String(repeating: "0", count: 64)],
            ["receiver_id": String(repeating: "ef", count: 16)],
            ["sign_public_key": other.signPublicKey.base64URLEncodedString()],
            ["sign_mldsa_public_key": other.signMLDSAPublicKey.base64URLEncodedString()],
            ["hpke_public_key": other.hpkePublicKey.base64URLEncodedString(), "hpke_key_id": other.hpkeKeyID],
            ["hpke_key_id": other.hpkeKeyID],
            ["tls_key_hash": String(repeating: "22", count: 32)],
            ["key_id": String(repeating: "00", count: 16)],
        ]
        for change in swapped {
            #expect(throws: PairingError.receiverNotConfirmed, "\(change.keys.sorted())") {
                try Pairing.receiverKeys(from: vectors.pairingAnswer(change), code: vectors.code, request: request, signer: testSigner)
            }
        }
        #expect(throws: PairingError.receiverNotConfirmed) {
            try Pairing.receiverKeys(from: vectors.pairingAnswer(), code: "ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZZZ", request: request, signer: testSigner)
        }
        for bad in [Data("{}".utf8), Data("no json".utf8), vectors.pairingAnswer(["receiver_id": "short"]),
                    vectors.pairingAnswer(["hpke_public_key": "AAAA"]), vectors.pairingAnswer(["tls_key_hash": "xyz"])] {
            #expect(throws: PairingError.badResponse) {
                try Pairing.receiverKeys(from: bad, code: vectors.code, request: request, signer: testSigner)
            }
        }
    }

    @Test func receiverThatConfirmsAnotherTLSKeyThanTheConnectionShowedIsRefused() throws {
        // A receiver that holds the code but sits behind someone else's TLS key: its own confirmation is valid.
        let seen = String(repeating: "33", count: 32)
        let request = try Pairing.Request(code: vectors.code, signer: testSigner, name: "iPhone", transport: .pinned, tlsKeyHash: seen)
        let confirm = Pairing.confirmation(code: vectors.code, proof: request.proof, keyID: vectors.phone.key_id, keys: vectors.receiverKeys)
        #expect(throws: PairingError.tlsKeyMismatch) {
            try Pairing.receiverKeys(from: vectors.pairingAnswer(["confirm": confirm]), code: vectors.code, request: request, signer: testSigner)
        }
    }

    /// Writes the request part of the shared vectors: HARBOR_WRITE_VECTORS=<path to the vector file> swift test
    @Test(.enabled(if: ProcessInfo.processInfo.environment["HARBOR_WRITE_VECTORS"] != nil))
    func writeRequestVector() throws {
        let path = try #require(ProcessInfo.processInfo.environment["HARBOR_WRITE_VECTORS"])
        var all = try #require(try JSONSerialization.jsonObject(with: Data(contentsOf: URL(filePath: path))) as? [String: Any])
        let content = #"{"days":[{"date":"2026-03-09","metrics":{"steps":8124}}],"schema":1,"source":"apple_health"}"#
        let request = try SealedRequest(signer: testSigner, receiver: vectors.receiverKeys, path: "/v2/days",
                                        content: Data(content.utf8), now: testTime, nonce: testNonce)
        let envelope = try JSONDecoder().decode(SealedRequest.Envelope.self, from: request.body)
        let sealed = Data(base64URLEncoded: envelope.enc)! + Data(base64URLEncoded: envelope.ct)!
        all["request"] = [
            "path": "/v2/days", "content": content, "envelope": String(decoding: request.body, as: UTF8.self),
            "signed_text": HarborSignature.canonicalString(
                method: "POST", path: "/v2/days", sealed: sealed, timestamp: envelope.ts, nonce: envelope.nonce,
                keyID: envelope.keyID, receiverID: vectors.receiver.receiver_id, hpkeKeyID: envelope.hpkeKeyID),
        ]
        all["answer"] = nil
        try JSONSerialization.data(withJSONObject: all, options: [.prettyPrinted, .sortedKeys]).write(to: URL(filePath: path))
    }
}
