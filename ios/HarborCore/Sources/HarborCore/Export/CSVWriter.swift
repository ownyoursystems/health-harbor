import Foundation

/// CSV as in RFC 4180: one row per day and metric, in the order date, metric, value, unit.
/// A day or metric without a value gives no row.
public enum CSVWriter {
    public static let header = ["date", "metric", "value", "unit"]

    public static func write(_ table: ExportTable) -> String {
        var rows = [header]
        for day in table.days {
            for column in table.columns {
                guard let value = table.text(day, column) else { continue }
                rows.append([day.description, column.metric.rawValue, value, column.unit])
            }
        }
        return rows.map { $0.map(field).joined(separator: ",") + "\r\n" }.joined()
    }

    /// Quoted when the text holds a comma, a quote or a line break. A quote inside is doubled.
    /// Text that a spreadsheet would run as a formula is neutralised first.
    static func field(_ text: String) -> String {
        let text = ExportText.neutralised(text)
        guard text.contains(where: { $0 == "," || $0 == "\"" || $0.isNewline }) else { return text }
        return "\"" + text.replacingOccurrences(of: "\"", with: "\"\"") + "\""
    }
}
