import HarborCore
import UIKit

/// A PDF with one table per catalog group. Tables only: a row per day, a column per metric.
enum PDFWriter {
    static let footer = "Health Harbor is not a medical device. This file is not medical advice."

    private static let page = CGRect(x: 0, y: 0, width: 595, height: 842)
    private static let margin: CGFloat = 40
    private static let dateWidth: CGFloat = 70
    private static let rowHeight: CGFloat = 15
    /// Metric columns in one table. A group with more gets several tables.
    private static let columnsPerTable = 5

    private static let titleFont = UIFont.boldSystemFont(ofSize: 20)
    private static let groupFont = UIFont.boldSystemFont(ofSize: 13)
    private static let headFont = UIFont.boldSystemFont(ofSize: 8)
    private static let bodyFont = UIFont.monospacedDigitSystemFont(ofSize: 9, weight: .regular)
    private static let noteFont = UIFont.systemFont(ofSize: 9)

    /// `isCancelled` is asked before every table and row. After a cancel the data is incomplete and must be dropped.
    static func write(_ table: ExportTable, catalog: Catalog = .shared, isCancelled: () -> Bool = { false }) -> Data {
        let format = UIGraphicsPDFRendererFormat()
        format.documentInfo = [kCGPDFContextTitle as String: "Health Harbor export", kCGPDFContextCreator as String: "Health Harbor"]
        return UIGraphicsPDFRenderer(bounds: page, format: format).pdfData { context in
            var layout = Layout(context: context)
            layout.newPage()
            layout.text("Health Harbor export", font: titleFont)
            if let first = table.days.first, let last = table.days.last {
                layout.text("Period: \(first) to \(last) (\(table.days.count) days). Source: \(table.source).", font: noteFont, color: .darkGray)
            }
            layout.y += 8

            for group in catalog.groups {
                let columns = table.columns(in: group)
                for start in stride(from: 0, to: columns.count, by: columnsPerTable) {
                    if isCancelled() { return }
                    let part = Array(columns[start..<min(start + columnsPerTable, columns.count)])
                    draw(part, of: table, title: group.title, in: &layout, isCancelled: isCancelled)
                }
            }
            if !table.emptyColumns.isEmpty {
                layout.text("No data in this period: " + table.emptyColumns.map(\.label).joined(separator: ", ") + ".", font: noteFont, color: .darkGray)
            }
        }
    }

    private static func draw(_ columns: [ExportColumn], of table: ExportTable, title: String, in layout: inout Layout,
                             isCancelled: () -> Bool) {
        let width = (page.width - 2 * margin - dateWidth) / CGFloat(columnsPerTable)
        let heads = columns.map { "\($0.label)\n\($0.unit)" }
        let headHeight = heads.map { Layout.height(of: $0, font: headFont, width: width - 6) }.max() ?? rowHeight

        func head() {
            layout.text(title, font: groupFont)
            let y = layout.y
            Layout.draw("Date", at: CGRect(x: margin, y: y, width: dateWidth, height: headHeight), font: headFont)
            for (index, text) in heads.enumerated() {
                let x = margin + dateWidth + CGFloat(index) * width
                Layout.draw(text, at: CGRect(x: x, y: y, width: width - 6, height: headHeight), font: headFont, alignment: .right)
            }
            layout.y += headHeight + 3
            layout.line(color: .black)
        }

        // A table starts on a page that has room for its head and a few rows.
        layout.ensure(groupFont.lineHeight + headHeight + 4 * rowHeight)
        layout.y += 6
        head()
        for day in table.days {
            if isCancelled() { return }
            if layout.y + rowHeight > layout.bottom {
                layout.newPage()
                head()
            }
            let y = layout.y + 2
            Layout.draw(day.description, at: CGRect(x: margin, y: y, width: dateWidth, height: rowHeight), font: bodyFont)
            for (index, column) in columns.enumerated() {
                guard let value = table.text(day, column) else { continue }
                let x = margin + dateWidth + CGFloat(index) * width
                Layout.draw(value, at: CGRect(x: x, y: y, width: width - 6, height: rowHeight), font: bodyFont, alignment: .right)
            }
            layout.y += rowHeight
            layout.line(color: UIColor(white: 0.85, alpha: 1))
        }
        layout.y += 10
    }

    /// Keeps the vertical position and starts pages, each with the footer line and its number.
    private struct Layout {
        let context: UIGraphicsPDFRendererContext
        var y: CGFloat = 0
        var number = 0
        var bottom: CGFloat { page.height - margin - 16 }

        mutating func newPage() {
            context.beginPage()
            number += 1
            let rect = CGRect(x: margin, y: page.height - margin - 4, width: page.width - 2 * margin, height: 14)
            Self.draw(footer, at: rect, font: UIFont.systemFont(ofSize: 8), color: .darkGray)
            Self.draw("Page \(number)", at: rect, font: UIFont.systemFont(ofSize: 8), color: .darkGray, alignment: .right)
            y = margin
        }

        mutating func ensure(_ height: CGFloat) {
            if y + height > bottom { newPage() }
        }

        mutating func text(_ text: String, font: UIFont, color: UIColor = .black) {
            let width = page.width - 2 * margin
            let height = Self.height(of: text, font: font, width: width)
            ensure(height)
            Self.draw(text, at: CGRect(x: margin, y: y, width: width, height: height), font: font, color: color)
            y += height + 4
        }

        func line(color: UIColor) {
            let path = UIBezierPath()
            path.move(to: CGPoint(x: margin, y: y))
            path.addLine(to: CGPoint(x: page.width - margin, y: y))
            path.lineWidth = 0.5
            color.setStroke()
            path.stroke()
        }

        static func height(of text: String, font: UIFont, width: CGFloat) -> CGFloat {
            let box = (text as NSString).boundingRect(
                with: CGSize(width: width, height: .greatestFiniteMagnitude), options: [.usesLineFragmentOrigin],
                attributes: [.font: font], context: nil)
            return ceil(box.height)
        }

        static func draw(_ text: String, at rect: CGRect, font: UIFont, color: UIColor = .black, alignment: NSTextAlignment = .left) {
            let style = NSMutableParagraphStyle()
            style.alignment = alignment
            (text as NSString).draw(in: rect, withAttributes: [.font: font, .foregroundColor: color, .paragraphStyle: style])
        }
    }
}
