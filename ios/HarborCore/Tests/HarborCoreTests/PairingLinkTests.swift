import CoreImage
import CryptoKit
import Foundation
import Network
import Testing
@testable import HarborCore

/// Links and QR codes made by the receiver (receiver/tests/vectors/pairing-qr-v1.json, same file).
struct QRVectors: Decodable {
    struct Link: Decodable { let address, transport, link: String }
    struct Code: Decodable { let text: String; let rows: [String] }

    let code: String
    let links: [String: Link]
    let codes: [Code]

    static let file = Bundle.module.url(forResource: "pairing-qr-v1", withExtension: "json", subdirectory: "Vectors")!
    static let shared = try! JSONDecoder().decode(QRVectors.self, from: Data(contentsOf: file))
}

@Suite struct PairingLinkTests {
    let vectors = QRVectors.shared
    var pinned: String { vectors.links["pinned"]!.link }

    @Test func linksOfTheReceiverAreRead() throws {
        #expect(vectors.links.count == 4)
        for (name, expected) in vectors.links {
            let link = try PairingLink(expected.link)
            #expect(link.address.absoluteString == expected.address, "\(name)")
            #expect(link.code == Pairing.normalize(vectors.code))
            #expect(link.transport.rawValue == expected.transport)
            #expect(link.tlsKeyHash == (link.transport == .pinned ? Vectors.shared.receiver.tls_key_hash : ""))
        }
    }

    @Test func otherCodesAreNotPairingCodes() {
        for text in ["", "https://example.org", "WIFI:S:home;;", "health-harbor://export?v=1", "HEALTH-HARBOR://pair?v=1",
                     " " + pinned, "health-harbor:pair?v=1"] {
            #expect(throws: PairingLink.Failure.notAPairingCode) { _ = try PairingLink(text) }
        }
    }

    @Test func aNewerFormatIsNamedAsSuch() {
        #expect(throws: PairingLink.Failure.unsupportedVersion) { _ = try PairingLink(pinned.replacing("v=1&", with: "v=2&")) }
    }

    @Test func tamperedAndMalformedLinksAreRefused() throws {
        let link = try PairingLink(pinned)
        let hash = link.tlsKeyHash
        let address = link.address.absoluteString
        let changed: [String] = [
            pinned.replacing("?v=1&", with: "?"),
            pinned + "&x=1",
            pinned + "&t=ca",
            pinned + "&",
            pinned + "#top",
            pinned + " ",
            pinned + "\n",
            pinned.replacing("&t=pinned", with: ""),
            pinned.replacing("&t=pinned", with: "&t=plain"),
            pinned.replacing("&t=pinned", with: "&t=ca"),
            pinned.replacing("&t=pinned", with: "&t"),
            pinned.replacing(hash, with: ""),
            pinned.replacing(hash, with: String(hash.dropLast())),
            pinned.replacing(hash, with: hash + "0"),
            pinned.replacing(hash, with: hash.uppercased()),
            pinned.replacing(hash, with: "g" + hash.dropFirst()),
            pinned.replacing(link.code, with: String(link.code.dropLast())),
            pinned.replacing(link.code, with: link.code + "A"),
            pinned.replacing(link.code, with: link.code.lowercased()),
            pinned.replacing(link.code, with: "U" + link.code.dropFirst()),
            pinned.replacing(link.code, with: "O" + link.code.dropFirst()),
            pinned.replacing(address, with: address.replacing("https", with: "http")),
            pinned.replacing(address, with: "https://"),
            pinned.replacing(address, with: "https://owner:secret" + "@" + "receiver.local"),
            pinned.replacing(address, with: "https://receiver.local/a?b"),
            pinned.replacing(address, with: "https://receiver.local/%2e%2e"),
            pinned.replacing(address, with: "https://receiver_1.local"),
            pinned.replacing(address, with: "https://receiver.local:0"),
            pinned.replacing(address, with: "https://receiver.local:70000"),
            pinned.replacing(address, with: "https://xn--e1afmkfd.\u{440}\u{444}"),
            pinned.replacing(address, with: "https://" + String(repeating: "a", count: 400) + ".local"),
            vectors.links["public"]!.link + hash,
        ]
        for text in changed {
            #expect(throws: PairingLink.Failure.malformed, "\(text)") { _ = try PairingLink(text) }
        }
    }

    @Test func aLinkLongerThanTheLimitIsRefused() {
        #expect(throws: PairingLink.Failure.malformed) {
            _ = try PairingLink(PairingLink.prefix + String(repeating: "a=1&", count: 200))
        }
    }

    @Test func addressesFollowTheSameRuleAsTypedOnes() {
        for text in ["https://192.168.1.20:8787", "https://my-mac.local", "https://[fd7a::1]:8787", "https://harbor.example.org/receiver"] {
            #expect(ReceiverAddress.url(from: text) != nil, "\(text)")
        }
        for text in ["http://192.168.1.20:8787", "https://[fe80::1%25en0]:8787", "https://receiver.local/a b", "receiver.local", ""] {
            #expect(ReceiverAddress.url(from: text) == nil, "\(text)")
        }
    }
}

/// The QR codes the receiver draws, read back by the QR reader of the system.
@Suite struct QRCodeTests {
    static func image(of rows: [String], scale: Int = 6, quiet: Int = 4) -> CGImage {
        let side = (rows.count + 2 * quiet) * scale
        var pixels = [UInt8](repeating: 255, count: side * side)
        for (y, row) in rows.enumerated() {
            for (x, module) in row.enumerated() where module == "1" {
                for dy in 0..<scale {
                    for dx in 0..<scale { pixels[((y + quiet) * scale + dy) * side + (x + quiet) * scale + dx] = 0 }
                }
            }
        }
        return CGImage(width: side, height: side, bitsPerComponent: 8, bitsPerPixel: 8, bytesPerRow: side,
                       space: CGColorSpaceCreateDeviceGray(), bitmapInfo: CGBitmapInfo(rawValue: 0),
                       provider: CGDataProvider(data: Data(pixels) as CFData)!, decode: nil, shouldInterpolate: false,
                       intent: .defaultIntent)!
    }

    static func read(_ image: CGImage) -> [String] {
        let detector = CIDetector(ofType: CIDetectorTypeQRCode, context: nil, options: [CIDetectorAccuracy: CIDetectorAccuracyHigh])!
        return detector.features(in: CIImage(cgImage: image)).compactMap { ($0 as? CIQRCodeFeature)?.messageString }
    }

    @Test func everyCodeOfTheReceiverReadsBackAsItsText() {
        let codes = QRVectors.shared.codes
        #expect(Set(codes.map(\.rows.count)).count >= 12)
        for code in codes {
            #expect(code.rows.allSatisfy { $0.count == code.rows.count })
            #expect(Self.read(Self.image(of: code.rows)) == [code.text], "\(code.text.count) bytes, \(code.rows.count) modules")
        }
    }

    @Test func aScannedCodeGivesTheLinkTheReceiverMade() throws {
        let expected = try #require(QRVectors.shared.links["pinned"])
        let code = try #require(QRVectors.shared.codes.first { $0.text == expected.link })
        let text = try #require(Self.read(Self.image(of: code.rows)).first)
        let link = try PairingLink(text)
        #expect(link.address.absoluteString == expected.address)
        #expect(link.tlsKeyHash == Vectors.shared.receiver.tls_key_hash)
    }
}

/// Pairing from a scanned code over a real TLS connection: the key in the code decides.
extension TLSTransportTests {
    func pairingServer(code: String) async throws -> (LoopbackServer, URL) {
        var receiver = TestReceiver()
        receiver.tlsKeyHash = identity.keyHash
        let server = try LoopbackServer(parameters: identity.listenerParameters()) { [receiver] path, body in
            guard path == "/v2/pair" else {
                return .json(200, try! receiver.answer(#"{"ok": true, "paired": true}"#, status: 200, to: body))
            }
            guard let request = try? JSONDecoder().decode(Pairing.Request.Wire.self, from: body) else { return .json(400, Data()) }
            let keys = receiver.keys(.pinned)
            let keyID = HarborSignature.keyID(of: testSigner)
            let answer = [
                "receiver_id": keys.receiverID, "key_id": keyID, "tls_key_hash": keys.tlsKeyHash,
                "hpke_public_key": keys.hpkePublicKey.base64URLEncodedString(), "hpke_key_id": keys.hpkeKeyID,
                "sign_public_key": keys.signPublicKey.base64URLEncodedString(),
                "sign_mldsa_public_key": keys.signMLDSAPublicKey.base64URLEncodedString(),
                "confirm": Pairing.confirmation(code: code, proof: request.proof, keyID: keyID, keys: keys),
            ]
            return .json(200, try! JSONEncoder().encode(answer))
        }
        let port = try #require(try await server.start().port)
        return (server, try #require(URL(string: "https://127.0.0.1:\(port)")))
    }

    func link(to base: URL, key: String) throws -> PairingLink {
        try PairingLink("health-harbor://pair?v=1&u=\(base.absoluteString)&c=\(Pairing.normalize(QRVectors.shared.code))&t=pinned&k=\(key)")
    }

    @Test func aScannedCodeWithTheRightKeyPairs() async throws {
        let (server, base) = try await pairingServer(code: QRVectors.shared.code)
        defer { server.stop() }
        let link = try link(to: base, key: identity.keyHash)
        let keys = try await ReceiverSession().pair(code: link.code, with: link.address, signer: testSigner, name: "iPhone",
                                                    transport: link.transport, expectedTLSKeyHash: link.tlsKeyHash)
        #expect(keys.tlsKeyHash == identity.keyHash)
        #expect(keys.transport == .pinned)
        #expect(server.requestedPaths == ["/v2/pair", "/v2/pair/finish"])
    }

    @Test func aScannedCodeWithAnotherKeyIsRefusedBeforeAnythingIsSent() async throws {
        let (server, base) = try await pairingServer(code: QRVectors.shared.code)
        defer { server.stop() }
        let link = try link(to: base, key: String(identity.keyHash.reversed()))
        try #require(link.tlsKeyHash != identity.keyHash)
        await #expect(throws: TransportError.wrongTLSKey) {
            _ = try await ReceiverSession().pair(code: link.code, with: link.address, signer: testSigner, name: "iPhone",
                                                 transport: link.transport, expectedTLSKeyHash: link.tlsKeyHash)
        }
        try await Task.sleep(for: .milliseconds(300))
        #expect(server.bytesReceived == 0)
        #expect(server.requestedPaths.isEmpty)
    }
}
