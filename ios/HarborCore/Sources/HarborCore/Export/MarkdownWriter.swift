import Foundation

/// One Markdown file for the whole period: front matter, then a table with a row per day and a column per metric.
public enum MarkdownWriter {
    public static func write(_ table: ExportTable) -> String {
        var lines = ["---", "title: Health Harbor export"]
        if let first = table.days.first, let last = table.days.last {
            lines += ["period_start: \(first)", "period_end: \(last)"]
        }
        lines += ["days: \(table.days.count)", "source: \(table.source)", "---", ""]

        if table.hasValues {
            lines.append(row(["date"] + table.columns.map { "\($0.metric) (\($0.unit))" }))
            lines.append("| --- |" + table.columns.map { _ in " ---: |" }.joined())
            for day in table.days {
                lines.append(row([day.description] + table.columns.map { table.text(day, $0) ?? "" }))
            }
        } else {
            lines.append("No data in this period.")
        }
        if !table.emptyColumns.isEmpty {
            lines += ["", "No data in this period: " + table.emptyColumns.map(\.metric.rawValue).joined(separator: ", ") + "."]
        }
        return lines.joined(separator: "\n") + "\n"
    }

    static func row(_ cells: [String]) -> String {
        "| " + cells.map(cell).joined(separator: " | ") + " |"
    }

    /// One line, no bare pipe, and nothing that a spreadsheet would run as a formula after a paste.
    static func cell(_ text: String) -> String {
        ExportText.neutralised(text).split(omittingEmptySubsequences: false, whereSeparator: \.isNewline).joined(separator: "<br>")
            .replacingOccurrences(of: "|", with: "\\|")
    }
}
