import Foundation

/// Which hosts may be reached over plain http. Everything else needs https.
public enum HostPolicy {
    public static func allowsPlainHTTP(host: String) -> Bool {
        var text = host.trimmingCharacters(in: .whitespacesAndNewlines).lowercased()
        if text.hasPrefix("["), text.hasSuffix("]") { text = String(text.dropFirst().dropLast()) }
        if text.contains(":") { return allowsIPv6(text) }
        if text.hasSuffix(".") { text.removeLast() }
        guard !text.isEmpty else { return false }
        if let octets = ipv4(text) { return allowsIPv4(octets) }
        // Looks like an address but is not a valid one, for example 1.2.3 or 999.1.1.1.
        if text.allSatisfy({ $0.isNumber || $0 == "." }) { return false }
        let labels = text.split(separator: ".", omittingEmptySubsequences: false)
        guard labels.allSatisfy({ !$0.isEmpty }) else { return false }
        if labels.count == 1 { return text.contains { $0.isLetter } && !text.hasPrefix("0x") }
        return text.hasSuffix(".local")
    }

    private static func ipv4(_ text: String) -> [UInt8]? {
        let parts = text.split(separator: ".", omittingEmptySubsequences: false)
        guard parts.count == 4 else { return nil }
        let octets = parts.compactMap { part -> UInt8? in
            guard !part.isEmpty, part.count <= 3, part.allSatisfy({ $0.isASCII && $0.isNumber }) else { return nil }
            return UInt8(part)
        }
        return octets.count == 4 ? octets : nil
    }

    private static func allowsIPv4(_ o: [UInt8]) -> Bool {
        switch (o[0], o[1]) {
        case (127, _), (10, _), (192, 168), (169, 254): true
        case (172, 16...31): true
        case (100, 64...127): true
        default: false
        }
    }

    private static func allowsIPv6(_ text: String) -> Bool {
        let address = String(text.split(separator: "%", maxSplits: 1, omittingEmptySubsequences: false).first ?? "")
        var bytes = [UInt8](repeating: 0, count: 16)
        guard inet_pton(AF_INET6, address, &bytes) == 1 else { return false }
        if bytes[0..<15].allSatisfy({ $0 == 0 }) { return bytes[15] == 1 }
        if bytes[0..<10].allSatisfy({ $0 == 0 }), bytes[10] == 0xff, bytes[11] == 0xff {
            return allowsIPv4(Array(bytes[12..<16]))
        }
        return bytes[0] == 0xfe && bytes[1] & 0xc0 == 0x80 || bytes[0] & 0xfe == 0xfc
    }
}
