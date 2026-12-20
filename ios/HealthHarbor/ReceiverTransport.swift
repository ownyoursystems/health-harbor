import Foundation
import HarborCore

enum TransportError: LocalizedError {
    case notConfigured
    case redirected
    case refused(status: Int, code: String?, message: String?)

    var errorDescription: String? {
        switch self {
        case .notConfigured:
            "Set the receiver address and pair with the receiver in Settings."
        case .redirected:
            "The receiver address answered with a redirect. Redirects are refused. Enter the final address."
        case .refused(_, "unpaired", _), .refused(_, "unknown_key", _):
            "The receiver does not know this phone. Pair again in Settings."
        case .refused(_, "stale", _):
            "The receiver refused the request time. Check the clock on the phone and on the receiver."
        case .refused(_, "bad_signature", _):
            "The receiver refused the signature. Pair again in Settings."
        case .refused(let status, _, let message):
            message ?? "The receiver answered with status \(status)."
        }
    }
}

/// Answers every redirect with "no", so a request never leaves the address the user entered.
private final class NoRedirects: NSObject, URLSessionTaskDelegate {
    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
                    newRequest request: URLRequest, completionHandler: @escaping (URLRequest?) -> Void) {
        completionHandler(nil)
    }
}

/// The only network code in the app: signed POST /v1/days, and POST /v1/pair once.
struct ReceiverTransport: Transport {
    let settings: SettingsStore

    /// No cookies, no cache, no waiting for a better network: an unreachable receiver fails fast.
    private static let session: URLSession = {
        let configuration = URLSessionConfiguration.ephemeral
        configuration.timeoutIntervalForRequest = 20
        configuration.timeoutIntervalForResource = 40
        configuration.waitsForConnectivity = false
        configuration.httpCookieStorage = nil
        configuration.urlCache = nil
        return URLSession(configuration: configuration, delegate: NoRedirects(), delegateQueue: nil)
    }()

    func send(_ body: Data) async throws {
        guard let base = settings.baseURL, let receiverID = settings.receiverID else {
            throw TransportError.notConfigured
        }
        let path = "/v1/days"
        // Signed right before sending: the receiver accepts a signature for a few minutes only.
        let headers = try HarborSignature.headers(signer: try DeviceKey.load(), receiverID: receiverID,
                                                  method: "POST", path: path, body: body)
        _ = try await post(base, path: path, body: body, headers: headers)
    }

    /// One-time pairing with the code shown on the receiver computer. Stores the receiver id on success.
    func pair(code: String) async throws {
        guard let base = settings.baseURL else { throw TransportError.notConfigured }
        let signer = try DeviceKey.loadOrCreate()
        let body = try Pairing.request(code: code, signer: signer, name: "iPhone")
        let answer = try await post(base, path: "/v1/pair", body: body, headers: [:])
        settings.receiverID = try Pairing.receiverID(from: answer, code: code, signer: signer)
    }

    private func post(_ base: URL, path: String, body: Data, headers: [String: String]) async throws -> Data {
        var request = URLRequest(url: base.appending(path: String(path.dropFirst())))
        request.httpMethod = "POST"
        request.httpBody = body
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        for (name, value) in headers { request.setValue(value, forHTTPHeaderField: name) }

        let (data, response) = try await Self.session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        if (300..<400).contains(http.statusCode) { throw TransportError.redirected }
        guard (200..<300).contains(http.statusCode) else {
            let reply = try? JSONDecoder().decode([String: String].self, from: data)
            throw TransportError.refused(status: http.statusCode, code: reply?["code"], message: reply?["error"])
        }
        return data
    }
}
