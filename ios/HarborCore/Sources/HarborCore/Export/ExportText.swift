import Foundation

enum ExportText {
    private static let triggers: Set<Character> = ["=", "+", "-", "@", "\u{FF20}", "\t", "\r", "\r\n"]

    /// A cell that starts like a spreadsheet formula gets a leading apostrophe, so it is read as text.
    /// A plain number such as -1.5 stays as it is.
    static func neutralised(_ text: String) -> String {
        guard let first = text.first, triggers.contains(first), Double(text) == nil else { return text }
        return "'" + text
    }
}
