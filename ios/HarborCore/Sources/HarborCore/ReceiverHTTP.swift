import CryptoKit
import Foundation
import Network
import Security

public enum TransportError: LocalizedError, Equatable {
    case notConfigured
    /// The address is not https. Nothing is ever sent without TLS.
    case insecureAddress
    case redirected
    case unreachable
    /// iOS keeps the app off the local network: the permission was refused or has not been answered yet.
    case localNetworkDenied
    /// The connection did not get through a TLS 1.3 handshake.
    case noSecureConnection
    /// The receiver showed another TLS key than the one that was pinned at pairing.
    case wrongTLSKey
    case badResponse
    /// A success that does not carry the receiver's two signatures for this request.
    case answerNotSigned
    /// The receiver said no, without proof that the answer is its own.
    case refused(status: Int, code: String?)
    /// The receiver said no to the content of this request, in a signed answer.
    case rejected(code: String?)

    /// Fixed texts. What the other side wrote is never shown: only its code picks one of these.
    public var errorDescription: String? {
        switch self {
        case .notConfigured:
            "Set the receiver address and pair with the receiver in Settings."
        case .insecureAddress:
            "The receiver address must start with https://."
        case .redirected:
            "The receiver address answered with a redirect. Redirects are refused. Enter the final address."
        case .unreachable:
            "The receiver could not be reached. Check the address and that the receiver is running."
        case .localNetworkDenied:
            "iOS did not let the app onto the local network. If it has just asked for permission, allow it and try again. Otherwise switch on Local Network for Health Harbor in the Settings app, under Privacy & Security."
        case .noSecureConnection:
            "No secure connection to this address. The receiver may be older than version 2 (update it), or something else answers there."
        case .wrongTLSKey:
            "This address did not show the key of the paired receiver. Nothing was sent. If the receiver was set up again, pair again in Settings."
        case .badResponse:
            "The answer from this address is not one a receiver gives."
        case .answerNotSigned:
            "The answer was not signed by the paired receiver. The days stay on the phone."
        case .rejected("metric_not_allowed"):
            "The receiver is set up to refuse some of the selected data types."
        case .rejected:
            "The receiver refused these days as not valid."
        case .refused(_, let code?) where Self.texts[code] != nil:
            Self.texts[code]
        case .refused(let status, _):
            "The receiver answered with status \(status)."
        }
    }

    private static let texts = [
        "unauthorized": "The receiver refused the request. Check that this phone is paired with it and that the clocks of the phone and the receiver are right.",
        "stale": "The receiver refused the request time. Check the clock on the phone and on the receiver.",
        "replay": "The receiver had this request already.",
        "pairing_refused": "Pairing was refused. On the receiver computer run the pair command again and type the new code.",
        "wrong_tls_key": "Pairing was refused: the receiver was not reached directly. Something between the phone and the receiver answered in its place.",
        "already_paired": "Another phone is paired with this receiver. Run the pair command with --replace.",
        "pairing_claimed": "Another phone is using this pairing code. Run the pair command again.",
        "bad_public_key": "The receiver did not accept the keys of this phone.",
        "receiver_key_changed": "The receiver has new keys. Pair again in Settings.",
        "upgrade_required": "The receiver needs a newer version of this app.",
        "rate_limited": "Too many requests. The receiver asks to wait before the next try.",
        "busy": "The receiver is busy. Try again shortly.",
        "identity": "The request did not arrive as an allowed Tailscale user.",
        "too_large": "The receiver refused the request as too large.",
        "not_found": "This address has no Health Harbor receiver of version 2. Update the receiver.",
    ]
}

public struct HTTPReply: Equatable, Sendable {
    public let status: Int
    public let body: Data

    /// The `code` field of a refusal, if it is a short plain word.
    var code: String? {
        guard let reply = try? JSONDecoder().decode([String: String].self, from: body), let code = reply["code"],
              code.count <= 40, code.allSatisfy({ $0.isASCII && ($0.isLetter || $0 == "_") }) else { return nil }
        return code
    }
}

/// Reads one HTTP/1.x response from bytes. Strict on purpose: the receiver always sends a length.
enum HTTPResponseParser {
    static let maxHeaderBytes = 8192
    /// No answer of the receiver comes near this size. More is cut off, not buffered.
    static let maxBodyBytes = 65536

    /// Nil while more bytes are needed. `complete` says the connection has closed.
    static func parse(_ data: Data, complete: Bool) throws -> HTTPReply? {
        guard let end = data.firstRange(of: Data("\r\n\r\n".utf8)) else {
            if complete || data.count > maxHeaderBytes { throw TransportError.badResponse }
            return nil
        }
        guard end.lowerBound <= maxHeaderBytes,
              let head = String(data: data[..<end.lowerBound], encoding: .ascii) else { throw TransportError.badResponse }
        var lines = head.components(separatedBy: "\r\n")
        let statusLine = lines.removeFirst()
        guard let match = statusLine.wholeMatch(of: /HTTP\/1\.[01] ([1-5][0-9]{2})( .*)?/), let status = Int(match.1) else {
            throw TransportError.badResponse
        }
        var length: Int?
        for line in lines {
            guard let colon = line.firstIndex(of: ":") else { throw TransportError.badResponse }
            let name = line[..<colon].lowercased()
            let value = line[line.index(after: colon)...].trimmingCharacters(in: .whitespaces)
            if name == "transfer-encoding" { throw TransportError.badResponse }
            if name == "content-length" {
                guard length == nil, value.wholeMatch(of: /[0-9]{1,6}/) != nil, let number = Int(value),
                      number <= maxBodyBytes else { throw TransportError.badResponse }
                length = number
            }
        }
        let body = data[end.upperBound...]
        if let length {
            if body.count >= length { return HTTPReply(status: status, body: Data(body.prefix(length))) }
            if complete { throw TransportError.badResponse }
            return nil
        }
        guard body.count <= maxBodyBytes else { throw TransportError.badResponse }
        return complete ? HTTPReply(status: status, body: Data(body)) : nil
    }
}

/// Answers every redirect with "no", so a request never leaves the address the user entered.
final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

/// The one HTTP call the app makes: a JSON POST to the receiver address over TLS.
public struct ReceiverClient: Sendable {
    public enum Trust: Equatable, Sendable {
        /// Only the TLS key with this SHA-256 (hex) is accepted. No authority and no name is consulted.
        case pinned(String)
        /// First contact while pairing: any key is let through and reported, and nothing is trusted
        /// until the receiver proves, with the pairing code, that this key is its own.
        case firstContact
        /// The system's trust in public certificate authorities, for a receiver behind such a proxy.
        case system
    }

    static let timeout: TimeInterval = 20
    /// Tests reach a loopback server without TLS through this. The app has no way to set it.
    var plainForTests = false

    /// No cookies, no cache, no waiting for a better network: an unreachable receiver fails fast.
    private static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = timeout
        configuration.timeoutIntervalForResource = 2 * timeout
        configuration.waitsForConnectivity = false
        configuration.tlsMinimumSupportedProtocolVersion = .TLSv13
        configuration.httpCookieStorage = nil
        configuration.urlCache = nil
        return URLSession(configuration: configuration, delegate: NoRedirects(), delegateQueue: nil)
    }()

    public init() {}

    /// True for a host that may be connected to and written into a request: letters, digits, dots and
    /// hyphens, or an IP address. Anything else, such as a space or a line break, is refused.
    public static func isAllowedHost(_ host: String) -> Bool {
        guard !host.isEmpty, host.utf8.count <= 253 else { return false }
        if IPv4Address(host) != nil { return true }
        // An interface name after "%" is free text, so an address with one is refused.
        if host.contains(":") { return !host.contains("%") && IPv6Address(host) != nil }
        return host.utf8.allSatisfy { byte in
            (0x30...0x39).contains(byte) || (0x41...0x5A).contains(byte) || (0x61...0x7A).contains(byte)
                || byte == 0x2E || byte == 0x2D
        }
    }

    /// SHA-256 of the public key of the certificate the other side showed, as hex.
    static func keyHash(_ trust: SecTrust) -> String? {
        guard let chain = SecTrustCopyCertificateChain(trust) as? [SecCertificate], let leaf = chain.first,
              let key = SecCertificateCopyKey(leaf),
              let point = SecKeyCopyExternalRepresentation(key, nil) as Data? else { return nil }
        return HarborSignature.hex(SHA256.hash(data: point))
    }

    /// Sends one POST. `body` is built after the TLS handshake and gets the key hash the connection
    /// showed (empty with system trust), so a pairing request can name the key it travels under.
    public func post(_ base: URL, path: String, trust: Trust,
                     body: @escaping @Sendable (String) throws -> Data) async throws -> HTTPReply {
        guard plainForTests || base.scheme?.lowercased() == "https", let host = base.host(percentEncoded: false),
              Self.isAllowedHost(host) else { throw TransportError.insecureAddress }
        let reply: HTTPReply
        if trust == .system && !plainForTests {
            reply = try await postWithSystemTrust(base.appending(path: String(path.dropFirst())), body: try body(""))
        } else {
            let prefix = base.path(percentEncoded: true)
            let target = (prefix.hasSuffix("/") ? String(prefix.dropLast()) : prefix) + path
            let port = UInt16(exactly: base.port ?? 443).flatMap(NWEndpoint.Port.init(rawValue:)) ?? .https
            reply = try await Exchange(host: host, port: port, target: target, trust: trust,
                                       plain: plainForTests, body: body).run()
        }
        if (300..<400).contains(reply.status) { throw TransportError.redirected }
        return reply
    }

    private func postWithSystemTrust(_ url: URL, body: Data) async throws -> HTTPReply {
        var request = URLRequest(url: url)
        request.httpMethod = "POST"
        request.httpBody = body
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        do {
            let (bytes, response) = try await Self.session.bytes(for: request)
            guard let http = response as? HTTPURLResponse else { throw TransportError.badResponse }
            var data = Data()
            for try await byte in bytes {
                guard data.count < HTTPResponseParser.maxBodyBytes else { throw TransportError.badResponse }
                data.append(byte)
            }
            return HTTPReply(status: http.statusCode, body: data)
        } catch let error as TransportError {
            throw error
        } catch let error as URLError where [.secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate,
                                              .serverCertificateHasUnknownRoot, .serverCertificateNotYetValid,
                                              .appTransportSecurityRequiresSecureConnection].contains(error.code) {
            throw TransportError.noSecureConnection
        } catch {
            throw TransportError.unreachable
        }
    }
}

/// One request and one response on one connection of the Network framework, with the TLS key checked by us.
private final class Exchange: @unchecked Sendable {
    private let connection: NWConnection
    private let queue = DispatchQueue(label: "health-harbor.exchange")
    private let request: (String) throws -> Data
    private let head: String
    private let seen = Seen()
    private let trust: ReceiverClient.Trust
    private let plain: Bool
    // Touched on `queue` only.
    private var buffer = Data()
    private var continuation: CheckedContinuation<HTTPReply, Error>?

    init(host: String, port: NWEndpoint.Port, target: String, trust: ReceiverClient.Trust, plain: Bool,
         body: @escaping @Sendable (String) throws -> Data) {
        request = body
        self.trust = trust
        self.plain = plain
        let authority = port == .https ? host : "\(host.contains(":") ? "[\(host)]" : host):\(port.rawValue)"
        head = "POST \(target) HTTP/1.1\r\nHost: \(authority)\r\nContent-Type: application/json\r\nConnection: close\r\n"
        let parameters: NWParameters
        if plain {
            parameters = .tcp
        } else {
            let tls = NWProtocolTLS.Options()
            sec_protocol_options_set_min_tls_protocol_version(tls.securityProtocolOptions, .TLSv13)
            // Every connection does a full handshake, so the key is shown and checked every time.
            sec_protocol_options_set_tls_resumption_enabled(tls.securityProtocolOptions, false)
            // Set before the connection is made: it takes a copy of the options.
            sec_protocol_options_set_verify_block(tls.securityProtocolOptions, { [seen] _, shown, complete in
                let hash = ReceiverClient.keyHash(sec_trust_copy_ref(shown).takeRetainedValue()) ?? ""
                seen.keyHash = hash
                if case .pinned(let pin) = trust {
                    seen.refused = !Pairing.constantTimeEqual(hash, pin)
                } else {
                    seen.refused = hash.isEmpty
                }
                complete(!seen.refused)
            }, queue)
            parameters = NWParameters(tls: tls)
        }
        connection = NWConnection(host: NWEndpoint.Host(host), port: port, using: parameters)
    }

    /// What the TLS handshake showed. Touched on `queue` only.
    private final class Seen: @unchecked Sendable {
        var keyHash = ""
        var refused = false
    }

    func run() async throws -> HTTPReply {
        try await withTaskCancellationHandler {
            try await withCheckedThrowingContinuation { continuation in
                queue.async { [self] in
                    self.continuation = continuation
                    // This class checks a key itself. Trust in a public authority is not its job.
                    if !plain && trust == .system { return finish(.failure(TransportError.noSecureConnection)) }
                    connection.stateUpdateHandler = { [self] state in
                        switch state {
                        case .ready: send()
                        case .failed(let error), .waiting(let error):
                            let denied = connection.currentPath?.unsatisfiedReason == .localNetworkDenied
                            finish(.failure(denied ? TransportError.localNetworkDenied : translate(error)))
                        default: break
                        }
                    }
                    connection.start(queue: queue)
                    queue.asyncAfter(deadline: .now() + ReceiverClient.timeout) { [self] in
                        finish(.failure(TransportError.unreachable))
                    }
                }
            }
        } onCancel: {
            queue.async { [self] in finish(.failure(CancellationError())) }
        }
    }

    private func translate(_ error: NWError) -> Error {
        if seen.refused { return TransportError.wrongTLSKey }
        if case .tls = error { return TransportError.noSecureConnection }
        return TransportError.unreachable
    }

    /// Asked again right before the first byte is written, so that nothing is sent on a connection
    /// whose key was not seen and compared, whatever the handshake did or skipped.
    private var keyIsAccepted: Bool {
        if plain { return true }
        switch trust {
        case .pinned(let pin): return !seen.keyHash.isEmpty && Pairing.constantTimeEqual(seen.keyHash, pin)
        case .firstContact: return !seen.keyHash.isEmpty
        case .system: return false
        }
    }

    private func send() {
        guard keyIsAccepted else { return finish(.failure(TransportError.wrongTLSKey)) }
        do {
            let body = try request(seen.keyHash)
            let message = Data("\(head)Content-Length: \(body.count)\r\n\r\n".utf8) + body
            connection.send(content: message, completion: .contentProcessed { [self] error in
                if let error { finish(.failure(translate(error))) } else { receive() }
            })
        } catch {
            finish(.failure(error))
        }
    }

    private func receive() {
        connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { [self] data, _, isComplete, error in
            buffer.append(data ?? Data())
            let closed = isComplete || error != nil
            do {
                if let reply = try HTTPResponseParser.parse(buffer, complete: closed) {
                    finish(.success(reply))
                } else if buffer.count > HTTPResponseParser.maxHeaderBytes + HTTPResponseParser.maxBodyBytes {
                    finish(.failure(TransportError.badResponse))
                } else {
                    receive()
                }
            } catch {
                finish(.failure(error))
            }
        }
    }

    private func finish(_ result: Result<HTTPReply, Error>) {
        guard let continuation else { return }
        self.continuation = nil
        connection.stateUpdateHandler = nil
        connection.cancel()
        continuation.resume(with: result)
    }
}

/// What the app does with a receiver: pair once, then send sealed requests and check the signed answers.
public struct ReceiverSession: Sendable {
    var client = ReceiverClient()

    public init() {}

    private func trust(_ receiver: ReceiverKeys) -> ReceiverClient.Trust {
        receiver.transport == .pinned ? .pinned(receiver.tlsKeyHash) : .system
    }

    /// Sends one sealed, signed request. Returns the receiver's answer only when it is a success that
    /// carries both of the receiver's signatures for exactly this request.
    @discardableResult
    public func send(_ content: Data, path: String, to base: URL, signer: RequestSigner,
                     receiver: ReceiverKeys) async throws -> Data {
        let request = try SealedRequest(signer: signer, receiver: receiver, path: path, content: content)
        let reply = try await client.post(base, path: path, trust: trust(receiver)) { _ in request.body }
        switch reply.status {
        case 200:
            guard let answer = try? SignedAnswer.verified(reply.body, status: 200, request: request, receiver: receiver)
            else { throw TransportError.answerNotSigned }
            return answer
        case 400:
            // Only a refusal the receiver signed may make the phone give up on these days.
            if let answer = try? SignedAnswer.verified(reply.body, status: 400, request: request, receiver: receiver) {
                throw TransportError.rejected(code: HTTPReply(status: 400, body: answer).code)
            }
            throw TransportError.refused(status: 400, code: reply.code)
        default:
            throw TransportError.refused(status: reply.status, code: reply.code)
        }
    }

    /// Both steps of pairing. The keys are returned, and may be stored, only after the receiver proved
    /// with the code that they are its own and answered the first signed request with them.
    ///
    /// `expectedTLSKeyHash` is the key hash from a scanned pairing code. With it, a connection that shows
    /// another key is closed before anything is sent, instead of being found out by the receiver's answer.
    public func pair(code: String, with base: URL, signer: RequestSigner, name: String,
                     transport: ReceiverKeys.Transport, expectedTLSKeyHash: String? = nil) async throws -> ReceiverKeys {
        let made = Box<Pairing.Request>()
        let trust: ReceiverClient.Trust = transport == .pinned ? expectedTLSKeyHash.map { .pinned($0) } ?? .firstContact : .system
        let reply = try await client.post(base, path: "/v2/pair", trust: trust) { seen in
            let request = try Pairing.Request(code: code, signer: signer, name: name, transport: transport,
                                              tlsKeyHash: transport == .pinned ? seen : "")
            made.value = request
            return request.body
        }
        guard let request = made.value else { throw TransportError.badResponse }
        guard reply.status == 200 else { throw TransportError.refused(status: reply.status, code: reply.code) }
        let keys = try Pairing.receiverKeys(from: reply.body, code: code, request: request, signer: signer)
        try await send(Data("{}".utf8), path: Pairing.finishPath, to: base, signer: signer, receiver: keys)
        return keys
    }
}

private final class Box<Value: Sendable>: @unchecked Sendable {
    private let lock = NSLock()
    private var stored: Value?
    var value: Value? {
        get { lock.withLock { stored } }
        set { lock.withLock { stored = newValue } }
    }
}
