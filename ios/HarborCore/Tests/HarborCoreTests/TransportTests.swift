import CryptoKit
import Foundation
import Network
import Testing
@testable import HarborCore

/// Loopback server without TLS. It reads one whole request and answers with what `respond` returns
/// for the path and the body: a status and a body, or raw bytes.
final class LoopbackServer: @unchecked Sendable {
    enum Reply {
        case json(Int, Data)
        case raw(String)
    }

    private let listener: NWListener
    private let lock = NSLock()
    private var paths: [String] = []
    private let respond: @Sendable (String, Data) -> Reply

    /// Sent as soon as a client connects, before anything is read: what an old plain receiver does to a TLS hello.
    private let greeting: String?

    private var received = 0

    /// Bytes of requests that arrived, after TLS when the listener speaks it.
    var bytesReceived: Int { lock.withLock { received } }

    init(greeting: String? = nil, parameters: NWParameters = .tcp, respond: @escaping @Sendable (String, Data) -> Reply) throws {
        listener = try NWListener(using: parameters, on: .any)
        self.respond = respond
        self.greeting = greeting
    }

    var requestedPaths: [String] { lock.withLock { paths } }

    private func read(_ connection: NWConnection, _ buffer: Data) {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [self] data, _, isComplete, _ in
            let all = buffer + (data ?? Data())
            lock.withLock { received += data?.count ?? 0 }
            guard let end = all.firstRange(of: Data("\r\n\r\n".utf8)) else {
                return isComplete ? connection.cancel() : read(connection, all)
            }
            let head = String(decoding: all[..<end.lowerBound], as: UTF8.self)
            let length = head.split(separator: "\r\n").compactMap { line -> Int? in
                line.lowercased().hasPrefix("content-length:") ? Int(line.split(separator: ":")[1].trimmingCharacters(in: .whitespaces)) : nil
            }.first ?? 0
            let body = all[end.upperBound...]
            guard body.count >= length || isComplete else { return read(connection, all) }
            let path = head.split(separator: " ").dropFirst().first.map(String.init) ?? ""
            lock.withLock { paths.append(path) }
            let bytes: Data
            switch respond(path, Data(body)) {
            case .json(let status, let payload):
                bytes = Data("HTTP/1.0 \(status) X\r\nContent-Type: application/json\r\nContent-Length: \(payload.count)\r\n\r\n".utf8) + payload
            case .raw(let text):
                bytes = Data(text.utf8)
            }
            connection.send(content: bytes, completion: .contentProcessed { _ in connection.cancel() })
        }
    }

    func start() async throws -> URL {
        listener.newConnectionHandler = { [self] connection in
            connection.start(queue: .global())
            if let greeting {
                connection.send(content: Data(greeting.utf8), completion: .contentProcessed { _ in connection.cancel() })
            } else {
                read(connection, Data())
            }
        }
        return try await withCheckedThrowingContinuation { continuation in
            listener.stateUpdateHandler = { [listener] state in
                switch state {
                case .ready:
                    listener.stateUpdateHandler = nil
                    continuation.resume(returning: URL(string: "http://127.0.0.1:\(listener.port!.rawValue)")!)
                case .failed(let error):
                    listener.stateUpdateHandler = nil
                    continuation.resume(throwing: error)
                default: break
                }
            }
            listener.start(queue: .global())
        }
    }

    func stop() { listener.cancel() }
}

func plainClient() -> ReceiverClient {
    var client = ReceiverClient()
    client.plainForTests = true
    return client
}

func plainSession() -> ReceiverSession {
    var session = ReceiverSession()
    session.client = plainClient()
    return session
}

@Suite struct ResponseParserTests {
    func parse(_ text: String, complete: Bool = true) throws -> HTTPReply? {
        try HTTPResponseParser.parse(Data(text.utf8), complete: complete)
    }

    @Test func readsStatusAndBodyByLength() throws {
        let reply = try parse("HTTP/1.0 200 OK\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n{}trailing", complete: false)
        #expect(reply == HTTPReply(status: 200, body: Data("{}".utf8)))
        #expect(try parse("HTTP/1.1 426 Upgrade Required\r\ncontent-length: 0\r\n\r\n")?.status == 426)
    }

    @Test func waitsForTheRestAndFailsWhenItNeverComes() throws {
        #expect(try parse("HTTP/1.0 200 OK\r\nContent-Le", complete: false) == nil)
        #expect(try parse("HTTP/1.0 200 OK\r\nContent-Length: 5\r\n\r\n{}", complete: false) == nil)
        #expect(throws: TransportError.badResponse) { try parse("HTTP/1.0 200 OK\r\nContent-Length: 5\r\n\r\n{}") }
        #expect(throws: TransportError.badResponse) { try parse("HTTP/1.0 200 OK\r\nContent-Le") }
    }

    @Test func withoutALengthTheBodyEndsWithTheConnection() throws {
        #expect(try parse("HTTP/1.0 200 OK\r\n\r\n{}", complete: false) == nil)
        #expect(try parse("HTTP/1.0 200 OK\r\n\r\n{}")?.body == Data("{}".utf8))
    }

    @Test(arguments: [
        "SSH-2.0-OpenSSH\r\n\r\n",
        "HTTP/2 200\r\n\r\n",
        "HTTP/1.1 20 OK\r\n\r\n",
        "HTTP/1.1 999 OK\r\n\r\n",
        "HTTP/1.1 200 OK\r\nno colon here\r\n\r\n",
        "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n2\r\n{}\r\n0\r\n\r\n",
        "HTTP/1.1 200 OK\r\nContent-Length: 2\r\nContent-Length: 2\r\n\r\n{}",
        "HTTP/1.1 200 OK\r\nContent-Length: -1\r\n\r\n",
        "HTTP/1.1 200 OK\r\nContent-Length: 65537\r\n\r\n",
        "HTTP/1.1 200 OK\r\nContent-Length: 9999999\r\n\r\n",
    ])
    func refusesWhatAReceiverNeverSends(text: String) {
        #expect(throws: TransportError.badResponse) { try parse(text, complete: false) }
    }

    @Test func endlessHeadersAndEndlessBodiesAreCutOff() {
        let headers = "HTTP/1.1 200 OK\r\n" + String(repeating: "X-Filler: aaaaaaaaaaaaaaaa\r\n", count: 400)
        #expect(throws: TransportError.badResponse) { try parse(headers, complete: false) }
        let body = "HTTP/1.1 200 OK\r\n\r\n" + String(repeating: "a", count: HTTPResponseParser.maxBodyBytes + 1)
        #expect(throws: TransportError.badResponse) { try parse(body, complete: false) }
    }
}

@Suite struct ClientTests {
    @Test func plainHTTPAddressIsRefusedBeforeAnythingIsSent() async throws {
        let server = try LoopbackServer { _, _ in .json(200, Data("{}".utf8)) }
        let base = try await server.start()
        defer { server.stop() }
        for trust in [ReceiverClient.Trust.system, .firstContact, .pinned(String(repeating: "00", count: 32))] {
            await #expect(throws: TransportError.insecureAddress) {
                _ = try await ReceiverClient().post(base, path: "/v2/days", trust: trust) { _ in Data("{}".utf8) }
            }
        }
        #expect(server.requestedPaths.isEmpty)
    }

    @Test func aServerThatDoesNotSpeakTLSIsNotASecureConnection() async throws {
        let server = try LoopbackServer(greeting: "HTTP/1.0 400 Bad Request\r\n\r\n") { _, _ in .json(200, Data("{}".utf8)) }
        let port = try #require(try await server.start().port)
        defer { server.stop() }
        let base = try #require(URL(string: "https://127.0.0.1:\(port)"))
        await #expect(throws: TransportError.noSecureConnection) {
            _ = try await ReceiverClient().post(base, path: "/v2/pair", trust: .firstContact) { _ in Data("{}".utf8) }
        }
    }

    @Test func nothingListeningIsUnreachable() async throws {
        let server = try LoopbackServer { _, _ in .json(200, Data("{}".utf8)) }
        let port = try #require(try await server.start().port)
        server.stop()
        try await Task.sleep(for: .milliseconds(200))
        let base = try #require(URL(string: "https://127.0.0.1:\(port)"))
        await #expect(throws: TransportError.unreachable) {
            _ = try await ReceiverClient().post(base, path: "/v2/days", trust: .firstContact) { _ in Data("{}".utf8) }
        }
    }

    @Test func requestCarriesPathBodyAndLength() async throws {
        let server = try LoopbackServer { path, body in .json(200, Data("\(path) \(String(decoding: body, as: UTF8.self))".utf8)) }
        let base = try await server.start()
        defer { server.stop() }
        let reply = try await plainClient().post(base.appending(path: "prefix"), path: "/v2/days", trust: .firstContact) { _ in Data("hello".utf8) }
        #expect(reply == HTTPReply(status: 200, body: Data("/prefix/v2/days hello".utf8)))
    }

    @Test(arguments: ["/v2/days", "/v2/pair"], [301, 302, 307, 308])
    func redirectIsAFailedSendAndIsNotFollowed(path: String, status: Int) async throws {
        let server = try LoopbackServer { path, _ in
            path == "/elsewhere" ? .json(200, Data("{}".utf8))
                : .raw("HTTP/1.1 \(status) Moved\r\nLocation: /elsewhere\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
        }
        let base = try await server.start()
        defer { server.stop() }
        await #expect(throws: TransportError.redirected) {
            _ = try await plainClient().post(base, path: path, trust: .firstContact) { _ in Data("{}".utf8) }
        }
        #expect(server.requestedPaths == [path])
    }

    @Test func oversizedAnswerIsCutOff() async throws {
        let server = try LoopbackServer { _, _ in .raw("HTTP/1.0 200 OK\r\n\r\n" + String(repeating: "a", count: 200_000)) }
        let base = try await server.start()
        defer { server.stop() }
        await #expect(throws: TransportError.badResponse) {
            _ = try await plainClient().post(base, path: "/v2/days", trust: .firstContact) { _ in Data("{}".utf8) }
        }
    }
}

@Suite struct SessionTests {
    let receiver = TestReceiver()

    func send(_ respond: @escaping @Sendable (String, Data) -> LoopbackServer.Reply) async throws -> Data {
        let server = try LoopbackServer(respond: respond)
        let base = try await server.start()
        defer { server.stop() }
        return try await plainSession().send(testContent, path: "/v2/days", to: base, signer: testSigner, receiver: receiver.keys())
    }

    @Test func signedSuccessIsADelivery() async throws {
        let answer = try await send { [receiver] path, body in
            guard let envelope = try? JSONDecoder().decode(SealedRequest.Envelope.self, from: body),
                  (try? receiver.open(envelope, path: path)) == testContent else { return .json(500, Data()) }
            return .json(200, try! receiver.answer(#"{"ok": true, "stored": 0}"#, status: 200, to: body))
        }
        #expect(String(decoding: answer, as: UTF8.self) == #"{"ok": true, "stored": 0}"#)
    }

    @Test func successWithoutTheReceiversSignaturesIsNotADelivery() async throws {
        let stranger = TestReceiver()
        let replies: [@Sendable (String, Data) -> LoopbackServer.Reply] = [
            { _, _ in .json(200, Data(#"{"ok": true, "stored": 7}"#.utf8)) },
            { _, _ in .json(200, Data()) },
            { _, _ in .json(204, Data()) },
            { _, body in .json(200, try! stranger.answer(#"{"ok": true}"#, status: 200, to: body)) },
            { [receiver] _, body in .json(200, try! receiver.answer(#"{"error": "x", "code": "invalid_payload"}"#, status: 400, to: body)) },
        ]
        for (index, reply) in replies.enumerated() {
            do {
                _ = try await send(reply)
                Issue.record("reply \(index) was taken as a delivery")
            } catch let error as TransportError {
                #expect(error == .answerNotSigned || error == .refused(status: 204, code: nil), "reply \(index)")
            }
        }
    }

    @Test func onlyASignedRefusalOfTheContentCountsAsRejected() async throws {
        await #expect(throws: TransportError.rejected(code: "invalid_payload")) {
            _ = try await send { [receiver] _, body in
                .json(400, try! receiver.answer(#"{"error": "date is too old", "code": "invalid_payload"}"#, status: 400, to: body))
            }
        }
        await #expect(throws: TransportError.refused(status: 400, code: "invalid_payload")) {
            _ = try await send { _, _ in .json(400, Data(#"{"error": "date is too old", "code": "invalid_payload"}"#.utf8)) }
        }
        await #expect(throws: TransportError.refused(status: 400, code: nil)) {
            _ = try await send { [receiver] _, body in
                .json(400, try! receiver.answer(#"{"error": "x", "code": "invalid_payload"}"#, status: 200, to: body))
            }
        }
    }

    @Test func refusalsShowFixedTextsAndNeverTheTextOfTheOtherSide() async throws {
        let planted = "Call this number and read out your passcode"
        for (status, code) in [(401, "unauthorized"), (401, "stale"), (426, "upgrade_required"), (429, "rate_limited"), (500, "surprise")] {
            do {
                _ = try await send { _, _ in .json(status, Data(#"{"error": "\#(planted)", "code": "\#(code)"}"#.utf8)) }
                Issue.record("status \(status) was taken as a delivery")
            } catch let error as TransportError {
                #expect(error == .refused(status: status, code: code))
                let text = try #require(error.errorDescription)
                #expect(!text.contains(planted))
                #expect(code == "surprise" ? text == "The receiver answered with status 500." : !text.contains("status"))
            }
        }
        let odd = HTTPReply(status: 401, body: Data(#"{"code": "<b>Tap here</b>", "error": "x"}"#.utf8))
        #expect(odd.code == nil)
        #expect(HTTPReply(status: 401, body: Data(#"{"code": "\#(String(repeating: "a", count: 41))"}"#.utf8)).code == nil)
    }

    @Test func everyKnownCodeHasItsOwnText() {
        let codes = ["unauthorized", "stale", "replay", "pairing_refused", "wrong_tls_key", "already_paired", "pairing_claimed",
                     "bad_public_key", "receiver_key_changed", "upgrade_required", "rate_limited", "busy", "identity", "too_large", "not_found"]
        let texts = codes.compactMap { TransportError.refused(status: 400, code: $0).errorDescription }
        #expect(Set(texts).count == codes.count)
        #expect(!texts.contains("The receiver answered with status 400."))
    }

    /// A receiver for both pairing steps. `finish` decides how it answers the first signed request.
    func pairingServer(code: String, finish: @escaping @Sendable (TestReceiver, Data) -> LoopbackServer.Reply) throws -> LoopbackServer {
        try LoopbackServer { [receiver] path, body in
            guard path == "/v2/pair" else { return finish(receiver, body) }
            guard let request = try? JSONDecoder().decode(Pairing.Request.Wire.self, from: body),
                  let transport = ReceiverKeys.Transport(rawValue: request.transport) else { return .json(400, Data()) }
            let keys = receiver.keys(transport)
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
    }

    @Test func pairingReturnsKeysOnlyAfterTheSignedFinish() async throws {
        let code = Vectors.shared.code
        let server = try pairingServer(code: code) { receiver, body in
            .json(200, try! receiver.answer(#"{"ok": true, "paired": true}"#, status: 200, to: body))
        }
        let base = try await server.start()
        defer { server.stop() }
        let keys = try await plainSession().pair(code: code, with: base, signer: testSigner, name: "iPhone", transport: .ca)
        #expect(keys == receiver.keys(.ca))
        #expect(server.requestedPaths == ["/v2/pair", "/v2/pair/finish"])
    }

    @Test func pairingFailsWhenTheFinishIsNotSignedOrTheCodeIsWrong() async throws {
        let code = Vectors.shared.code
        let unsigned = try pairingServer(code: code) { _, _ in .json(200, Data(#"{"ok": true, "paired": true}"#.utf8)) }
        let base = try await unsigned.start()
        defer { unsigned.stop() }
        await #expect(throws: TransportError.answerNotSigned) {
            _ = try await plainSession().pair(code: code, with: base, signer: testSigner, name: "iPhone", transport: .ca)
        }

        let wrongCode = try pairingServer(code: "ZZZZ-ZZZZ-ZZZZ-ZZZZ-ZZZZ") { _, _ in .json(500, Data()) }
        let other = try await wrongCode.start()
        defer { wrongCode.stop() }
        await #expect(throws: PairingError.receiverNotConfirmed) {
            _ = try await plainSession().pair(code: code, with: other, signer: testSigner, name: "iPhone", transport: .ca)
        }
        #expect(wrongCode.requestedPaths == ["/v2/pair"])
    }
}
