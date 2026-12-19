import CryptoKit
import Foundation
import Testing
@testable import HarborCore

// The key in these tests is a throwaway made of the bytes 1 to 32. It protects nothing.

let testSigner = try! SoftwareSigner(rawRepresentation: Data(1...32))
let testBody = Data(#"{"days":[],"schema":1,"source":"apple_health"}"#.utf8)
let testNonce = "AAECAwQFBgcICQoLDA0ODw"
let testReceiver = String(repeating: "cd", count: 16)
let testCode = "ABCD-EFGH-JKMN-PQRS-TVWX"

// The same values are checked by the receiver tests (receiver/tests/test_auth.py).
let vectorPublicKey = "BFFcPW6545a5BNP-yn9U_c0MwemXvzddylFa0KbDtANfRTa-OlDzGPv5pUdZAqIhUCvvDVfgjFOyzApW8X2fk1Q"
let vectorKeyID = "4269889431e3131966fcaf6a45714194"
let vectorProof = "3c8389480bbb5fd03b5e85f5161cf70cf7747737400ab9fe84f9a2b5234e0932"
let vectorConfirm = "3d0883facdcffefe0e313c4ba389da9f74a55f40b3adefc7498e9225da95c2bd"

@Suite struct SignatureTests {
    @Test func canonicalStringIsExact() {
        let text = HarborSignature.canonicalString(
            method: "post", path: "/v1/days", body: Data("{}".utf8), timestamp: 1_800_000_000,
            nonce: "AAAAAAAAAAAAAAAAAAAAAA", keyID: String(repeating: "ab", count: 16), receiverID: testReceiver)
        #expect(text == """
        health-harbor-v1
        POST
        /v1/days
        44136fa355b3678a1146ad16f7e8649e94fb4fc21fe77e8310c060f61caaff8a
        1800000000
        AAAAAAAAAAAAAAAAAAAAAA
        abababababababababababababababab
        cdcdcdcdcdcdcdcdcdcdcdcdcdcdcdcd
        """)
    }

    @Test func publicKeyAndKeyIDMatchTheSharedVector() {
        #expect(testSigner.publicKey.count == 65)
        #expect(testSigner.publicKey.base64URLEncodedString() == vectorPublicKey)
        #expect(HarborSignature.keyID(publicKey: testSigner.publicKey) == vectorKeyID)
    }

    @Test func headersCarryAValidSignature() throws {
        let now = Date(timeIntervalSince1970: 1_800_000_000.9)
        let headers = try HarborSignature.headers(signer: testSigner, receiverID: testReceiver, method: "POST",
                                                  path: "/v1/days", body: testBody, now: now, nonce: testNonce)
        #expect(headers[HarborSignature.keyIDHeader] == vectorKeyID)
        #expect(headers[HarborSignature.timestampHeader] == "1800000000")
        #expect(headers[HarborSignature.nonceHeader] == testNonce)

        let signature = try #require(Data(base64URLEncoded: headers[HarborSignature.signatureHeader] ?? ""))
        #expect(signature.count == 64)
        let key = try P256.Signing.PublicKey(x963Representation: testSigner.publicKey)
        func text(body: Data, path: String = "/v1/days") -> Data {
            Data(HarborSignature.canonicalString(method: "POST", path: path, body: body, timestamp: 1_800_000_000,
                                                 nonce: testNonce, keyID: vectorKeyID, receiverID: testReceiver).utf8)
        }
        let parsed = try P256.Signing.ECDSASignature(rawRepresentation: signature)
        #expect(key.isValidSignature(parsed, for: text(body: testBody)))
        #expect(!key.isValidSignature(parsed, for: text(body: testBody + Data(" ".utf8))))
        #expect(!key.isValidSignature(parsed, for: text(body: testBody, path: "/v1/status")))
        #expect(!SoftwareSigner().publicKey.isEmpty)
        let other = try P256.Signing.PublicKey(x963Representation: SoftwareSigner().publicKey)
        #expect(!other.isValidSignature(parsed, for: text(body: testBody)))
    }

    @Test func everyRequestGetsAFreshNonce() throws {
        let nonces = Set((0..<200).map { _ in HarborSignature.nonce() })
        #expect(nonces.count == 200)
        #expect(nonces.allSatisfy { $0.wholeMatch(of: /[A-Za-z0-9_-]{22}/) != nil })
        let a = try HarborSignature.headers(signer: testSigner, receiverID: testReceiver, method: "POST", path: "/v1/days", body: testBody)
        let b = try HarborSignature.headers(signer: testSigner, receiverID: testReceiver, method: "POST", path: "/v1/days", body: testBody)
        #expect(a[HarborSignature.nonceHeader] != b[HarborSignature.nonceHeader])
        #expect(a[HarborSignature.signatureHeader] != b[HarborSignature.signatureHeader])
    }

    @Test func base64URLRoundTrip() {
        let data = Data([0xfb, 0xff, 0xfe, 0x00, 0x01])
        #expect(data.base64URLEncodedString() == "-__-AAE")
        #expect(Data(base64URLEncoded: "-__-AAE") == data)
        #expect(Data(base64URLEncoded: "not base64!") == nil)
    }
}

@Suite struct PairingTests {
    @Test func codeIsAcceptedAsTyped() {
        #expect(Pairing.normalize("abcd-efgh jkmn\npqrs-tvwx") == "ABCDEFGHJKMNPQRSTVWX")
        #expect(Pairing.normalize("o0il") == "0011")
        #expect(Pairing.isComplete(testCode))
        #expect(!Pairing.isComplete("ABCD-EFGH"))
        #expect(!Pairing.isComplete("UUUU-UUUU-UUUU-UUUU-UUUU"))
    }

    @Test func proofMatchesTheSharedVector() {
        #expect(Pairing.proof(code: testCode, publicKey: vectorPublicKey) == vectorProof)
        #expect(Pairing.proof(code: "abcdefghjkmnpqrstvwx", publicKey: vectorPublicKey) == vectorProof)
        #expect(Pairing.confirmation(code: testCode, receiverID: testReceiver, keyID: vectorKeyID) == vectorConfirm)
    }

    @Test func requestNeverContainsTheCode() throws {
        let body = try Pairing.request(code: testCode, signer: testSigner, name: "iPhone")
        let text = String(decoding: body, as: UTF8.self)
        #expect(text == #"{"name":"iPhone","proof":"\#(vectorProof)","public_key":"\#(vectorPublicKey)","schema":1}"#)
        #expect(!text.contains("ABCD"))
        #expect(throws: PairingError.badCode) { try Pairing.request(code: "ABCD", signer: testSigner, name: "iPhone") }
    }

    @Test func receiverAnswerIsChecked() throws {
        func answer(receiver: String = testReceiver, key: String = vectorKeyID, confirm: String = vectorConfirm) -> Data {
            Data(#"{"ok":true,"receiver_id":"\#(receiver)","key_id":"\#(key)","confirm":"\#(confirm)"}"#.utf8)
        }
        #expect(try Pairing.receiverID(from: answer(), code: testCode, signer: testSigner) == testReceiver)
        // A receiver that does not know the code cannot produce the confirmation.
        #expect(throws: PairingError.receiverNotConfirmed) {
            try Pairing.receiverID(from: answer(confirm: String(repeating: "0", count: 64)), code: testCode, signer: testSigner)
        }
        #expect(throws: PairingError.receiverNotConfirmed) {
            try Pairing.receiverID(from: answer(receiver: String(repeating: "ef", count: 16)), code: testCode, signer: testSigner)
        }
        #expect(throws: PairingError.receiverNotConfirmed) {
            try Pairing.receiverID(from: answer(), code: "ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZZZ", signer: testSigner)
        }
        #expect(throws: PairingError.badResponse) {
            try Pairing.receiverID(from: Data(#"{"error":"no"}"#.utf8), code: testCode, signer: testSigner)
        }
        #expect(throws: PairingError.badResponse) {
            try Pairing.receiverID(from: answer(receiver: "../x"), code: testCode, signer: testSigner)
        }
    }

    /// Prints a signature for the receiver test vector: HARBOR_PRINT_VECTOR=1 swift test
    @Test(.enabled(if: ProcessInfo.processInfo.environment["HARBOR_PRINT_VECTOR"] != nil))
    func printVector() throws {
        let keyID = HarborSignature.keyID(publicKey: testSigner.publicKey)
        let publicKey = testSigner.publicKey.base64URLEncodedString()
        let headers = try HarborSignature.headers(signer: testSigner, receiverID: testReceiver, method: "POST", path: "/v1/days",
                                                  body: testBody, now: Date(timeIntervalSince1970: 1_800_000_000), nonce: testNonce)
        print("VECTOR PUBLIC", publicKey)
        print("VECTOR KEYID", keyID)
        print("VECTOR SIGNATURE", headers[HarborSignature.signatureHeader] ?? "")
        print("VECTOR PROOF", Pairing.proof(code: testCode, publicKey: publicKey))
        print("VECTOR CONFIRM", Pairing.confirmation(code: testCode, receiverID: testReceiver, keyID: keyID))
    }
}
