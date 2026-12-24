import Foundation

/// What one read gave, with the types that could not be read at all.
public struct SourceRead: Equatable, Sendable {
    public var summaries: [DaySummary]
    /// Ids of the selected types whose read failed. Not the same as a type without data.
    public var failedTypeIDs: Set<String>

    public init(summaries: [DaySummary], failedTypeIDs: Set<String> = []) {
        (self.summaries, self.failedTypeIDs) = (summaries, failedTypeIDs)
    }
}

/// A source that can say which types failed. A sync skips such a type; an export must not hide it.
public protocol ReportingHealthSource: HealthSource {
    func read(_ days: [Day]) async throws -> SourceRead
}

public enum ExportError: Error, Equatable, LocalizedError {
    /// Titles of the types that could not be read, in catalog order.
    case unreadable([String])

    public var errorDescription: String? {
        switch self {
        case .unreadable(let titles):
            "Could not be read: \(titles.joined(separator: ", ")). No file was made, because it would have gaps. Try again, or switch these types off."
        }
    }
}

/// Reads a period in parts, so that progress can be shown and the run cancelled between parts.
public enum ExportReader {
    public static let defaultChunk = 31

    /// Throws `ExportError.unreadable` as soon as a part reports a type that failed, and `CancellationError` when cancelled.
    public static func read(_ days: [Day], from source: any HealthSource, chunk: Int = defaultChunk, catalog: Catalog = .shared,
                            progress: @Sendable (Double) async -> Void = { _ in }) async throws -> [DaySummary] {
        let days = days.sorted()
        let size = max(chunk, 1)
        var summaries: [DaySummary] = []
        for start in stride(from: 0, to: days.count, by: size) {
            try Task.checkCancellation()
            let part = Array(days[start..<min(start + size, days.count)])
            if let reporting = source as? any ReportingHealthSource {
                let result = try await reporting.read(part)
                guard result.failedTypeIDs.isEmpty else {
                    throw ExportError.unreadable(catalog.types(selected: result.failedTypeIDs).map(\.title))
                }
                summaries += result.summaries
            } else {
                summaries += try await source.summaries(for: part)
            }
            await progress(Double(start + part.count) / Double(days.count))
        }
        try Task.checkCancellation()
        return summaries
    }
}
