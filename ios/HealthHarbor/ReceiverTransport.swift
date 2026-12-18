import Foundation
import HarborCore

enum TransportError: LocalizedError {
    case notConfigured
    case status(Int)

    var errorDescription: String? {
        switch self {
        case .notConfigured: "Receiver address or token is missing."
        case .status(401): "The receiver refused the token."
        case .status(let code): "The receiver answered with status \(code)."
        }
    }
}

/// POST /v1/days to the address from the settings. This is the only network call in the app.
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
        return URLSession(configuration: configuration)
    }()

    func send(_ body: Data) async throws {
        guard let base = settings.baseURL, let token = settings.token, !token.isEmpty else {
            throw TransportError.notConfigured
        }
        var request = URLRequest(url: base.appending(path: "v1/days"))
        request.httpMethod = "POST"
        request.httpBody = body
        request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")

        let (_, response) = try await Self.session.data(for: request)
        guard let http = response as? HTTPURLResponse else { throw URLError(.badServerResponse) }
        guard (200..<300).contains(http.statusCode) else { throw TransportError.status(http.statusCode) }
    }
}
