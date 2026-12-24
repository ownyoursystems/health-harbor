import CryptoKit
import Foundation
import Network
import Security
import Testing
@testable import HarborCore

/// A throwaway TLS identity for a listener inside the test process. The key is made by the system's
/// openssl in a temporary folder, read into memory only and never put into a keychain.
struct TestIdentity {
    let identity: sec_identity_t
    /// SHA-256 of the public key point, the value the app pins.
    let keyHash: String

    init() throws {
        let folder = FileManager.default.temporaryDirectory.appending(path: "harbor-tls-\(UUID().uuidString)")
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: folder) }
        func openssl(_ arguments: String...) throws {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/openssl")
            process.arguments = arguments
            process.currentDirectoryURL = folder
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            try process.run()
            process.waitUntilExit()
            guard process.terminationStatus == 0 else { throw CocoaError(.fileWriteUnknown) }
        }
        try openssl("ecparam", "-name", "prime256v1", "-genkey", "-noout", "-out", "key.pem")
        try openssl("req", "-x509", "-new", "-key", "key.pem", "-subj", "/CN=receiver.invalid", "-days", "2", "-out", "cert.pem")
        try openssl("pkcs12", "-export", "-inkey", "key.pem", "-in", "cert.pem", "-out", "identity.p12", "-passout", "pass:test")
        let options: [String: Any] = [kSecImportExportPassphrase as String: "test", kSecImportToMemoryOnly as String: true]
        var items: CFArray?
        guard SecPKCS12Import(try Data(contentsOf: folder.appending(path: "identity.p12")) as CFData, options as CFDictionary, &items) == errSecSuccess,
              let first = (items as? [[String: Any]])?.first, let value = first[kSecImportItemIdentity as String] else {
            throw CocoaError(.fileReadCorruptFile)
        }
        let made = value as! SecIdentity
        var certificate: SecCertificate?
        guard SecIdentityCopyCertificate(made, &certificate) == errSecSuccess, let certificate,
              let key = SecCertificateCopyKey(certificate),
              let point = SecKeyCopyExternalRepresentation(key, nil) as Data?,
              let identity = sec_identity_create(made) else { throw CocoaError(.fileReadCorruptFile) }
        self.identity = identity
        keyHash = HarborSignature.hex(SHA256.hash(data: point))
    }

    func listenerParameters(maximum: tls_protocol_version_t? = nil) -> NWParameters {
        let tls = NWProtocolTLS.Options()
        sec_protocol_options_set_local_identity(tls.securityProtocolOptions, identity)
        if let maximum { sec_protocol_options_set_max_tls_protocol_version(tls.securityProtocolOptions, maximum) }
        return NWParameters(tls: tls)
    }
}

/// The real connection code of the app against a TLS listener on the loopback interface.
@Suite(.serialized) struct TLSTransportTests {
    let identity: TestIdentity
    let seen = Recorder()

    init() throws { identity = try TestIdentity() }

    final class Recorder: @unchecked Sendable {
        private let lock = NSLock()
        private var values: [String] = []
        var hashes: [String] { lock.withLock { values } }
        func note(_ hash: String) { lock.withLock { values.append(hash) } }
    }

    func server(maximum: tls_protocol_version_t? = nil) async throws -> (LoopbackServer, URL) {
        let server = try LoopbackServer(parameters: identity.listenerParameters(maximum: maximum)) { _, _ in .json(200, Data("{}".utf8)) }
        let port = try #require(try await server.start().port)
        return (server, try #require(URL(string: "https://127.0.0.1:\(port)")))
    }

    func post(_ base: URL, trust: ReceiverClient.Trust) async throws -> HTTPReply {
        try await ReceiverClient().post(base, path: "/v2/days", trust: trust) { [seen] hash in
            seen.note(hash)
            return Data("{}".utf8)
        }
    }

    @Test func theRightPinIsAccepted() async throws {
        let (server, base) = try await server()
        defer { server.stop() }
        #expect(try await post(base, trust: .pinned(identity.keyHash)).status == 200)
        #expect(server.requestedPaths == ["/v2/days"])
        #expect(seen.hashes == [identity.keyHash])
    }

    @Test func aWrongPinIsRefusedBeforeAnyByteOfTheRequestIsSent() async throws {
        let (server, base) = try await server()
        defer { server.stop() }
        let other = String(identity.keyHash.reversed())
        try #require(other != identity.keyHash)
        await #expect(throws: TransportError.wrongTLSKey) { _ = try await post(base, trust: .pinned(other)) }
        try await Task.sleep(for: .milliseconds(300))
        #expect(server.bytesReceived == 0)
        #expect(server.requestedPaths.isEmpty)
        #expect(seen.hashes.isEmpty)
    }

    @Test func firstContactReportsTheKeyTheServerShowed() async throws {
        let (server, base) = try await server()
        defer { server.stop() }
        #expect(try await post(base, trust: .firstContact).status == 200)
        #expect(seen.hashes == [identity.keyHash])
    }

    @Test func theKeyIsCheckedAgainOnEveryConnection() async throws {
        let (server, base) = try await server()
        defer { server.stop() }
        // A connection made at first contact must not carry over into a pinned one.
        #expect(try await post(base, trust: .firstContact).status == 200)
        await #expect(throws: TransportError.wrongTLSKey) { _ = try await post(base, trust: .pinned(String(repeating: "0", count: 64))) }
        #expect(try await post(base, trust: .pinned(identity.keyHash)).status == 200)
        #expect(seen.hashes == [identity.keyHash, identity.keyHash])
        #expect(server.requestedPaths.count == 2)
    }

    @Test func aServerThatOnlySpeaksTLS12IsRefused() async throws {
        let (server, base) = try await server(maximum: .TLSv12)
        defer { server.stop() }
        await #expect(throws: TransportError.noSecureConnection) { _ = try await post(base, trust: .pinned(identity.keyHash)) }
        await #expect(throws: TransportError.noSecureConnection) { _ = try await post(base, trust: .firstContact) }
        #expect(server.bytesReceived == 0)
    }

    @Test func systemTrustDoesNotAcceptTheSelfSignedKey() async throws {
        let (server, base) = try await server()
        defer { server.stop() }
        await #expect(throws: TransportError.noSecureConnection) { _ = try await post(base, trust: .system) }
        #expect(server.bytesReceived == 0)
    }
}

@Suite struct HostRuleTests {
    @Test func namesAndAddressesAreAllowed() {
        for host in ["192.168.1.20", "my-mac.local", "receiver", "a.b-c.example", "::1", "fd7a:115c:a1e0::1", "100.64.0.1"] {
            #expect(ReceiverClient.isAllowedHost(host), "\(host)")
        }
    }

    @Test func anythingElseIsRefused() {
        for host in ["", "a b", "a\r\nX-Injected: 1", "a\tb", "a/b", "a@b", "a_b", "fe80::1%en0", "ex\u{00e4}mple", "a\u{0}b", String(repeating: "a", count: 254)] {
            #expect(!ReceiverClient.isAllowedHost(host), "\(host.debugDescription)")
        }
    }

    @Test func aRefusedHostNeverReachesTheNetwork() async throws {
        // Foundation refuses some of these itself; whatever it lets through, the client refuses.
        let texts = ["https://a_b:1", "https://a%20b:1", "https://a%0d%0aX-Injected:%201:1", "https://user@a_b:1"]
        let parsed = texts.compactMap(URL.init(string:))
        try #require(!parsed.isEmpty)
        for base in parsed {
            await #expect(throws: TransportError.insecureAddress, "\(base)") {
                _ = try await plainClient().post(base, path: "/v2/days", trust: .firstContact) { _ in Data() }
            }
        }
    }
}
