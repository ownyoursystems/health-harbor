import Foundation
import Testing
@testable import HarborCore

/// A receiver that refuses, in a signed answer, every payload that holds one of `refusedDates`.
actor PickyReceiver: Transport {
    let refusedDates: Set<String>
    var failure: TransportError?
    var accepted: [[String]] = []
    var attempts = 0

    init(refusing dates: Set<String>, failure: TransportError? = nil) {
        refusedDates = dates
        self.failure = failure
    }

    func send(_ body: Data) async throws {
        attempts += 1
        let dates = try JSONDecoder().decode(DaysPayload.self, from: body).days.map(\.date)
        if !refusedDates.isDisjoint(with: dates) { throw TransportError.rejected(code: "invalid_payload") }
        if let failure, attempts > 2 { throw failure }
        accepted.append(dates)
    }
}

@Suite struct RejectionTests {
    @Test func oneRefusedDayDoesNotHoldBackTheOthers() async throws {
        let file = temporaryFile()
        defer { try? FileManager.default.removeItem(at: file.deletingLastPathComponent()) }
        let receiver = PickyReceiver(refusing: ["2026-03-06"])
        let engine = SyncEngine(source: FixedSource(), transport: receiver, queueFile: file)
        let report = await engine.run(today: tenth, calendar: utc)

        #expect(report.sent == 6)
        #expect(report.rejected == 1)
        #expect(report.waiting == 0)
        #expect(report.sendError == nil)
        #expect(report.rejectionError == TransportError.rejected(code: "invalid_payload").errorDescription)
        #expect(await receiver.accepted.flatMap { $0 } == ["2026-03-04", "2026-03-05", "2026-03-07", "2026-03-08", "2026-03-09", "2026-03-10"])
        #expect(!FileManager.default.fileExists(atPath: file.path))
    }

    @Test func aSingleRefusedDayLeavesTheQueue() async {
        let receiver = PickyReceiver(refusing: ["2026-03-10"])
        let report = await SyncEngine(source: FixedSource(), transport: receiver, queueFile: nil)
            .run(today: tenth, calendar: utc, days: 1)
        #expect(report.sent == 0)
        #expect(report.rejected == 1)
        #expect(report.waiting == 0)
        #expect(!report.delivered)
    }

    @Test func anUnsignedRefusalNeverRemovesADay() async {
        for failure in [TransportError.refused(status: 400, code: "invalid_payload"), .answerNotSigned, .wrongTLSKey, .unreachable] {
            let receiver = PickyReceiver(refusing: [], failure: failure)
            await receiver.failNow()
            let report = await SyncEngine(source: FixedSource(), transport: receiver, queueFile: nil).run(today: tenth, calendar: utc)
            #expect(report.sent == 0)
            #expect(report.rejected == 0)
            #expect(report.waiting == 7)
            #expect(report.sendError == failure.errorDescription)
        }
    }

    @Test func aFailureWhileSendingOneByOneKeepsTheRest() async {
        // The batch is refused, the first day is stored, the second is refused; then the receiver is gone.
        let receiver = PickyReceiver(refusing: ["2026-03-05"], failure: .unreachable)
        let report = await SyncEngine(source: FixedSource(), transport: receiver, queueFile: nil).run(today: tenth, calendar: utc)
        #expect(report.sent == 1)
        #expect(report.rejected == 1)
        #expect(report.waiting == 5)
        #expect(report.sendError == TransportError.unreachable.errorDescription)
    }
}

extension PickyReceiver {
    func failNow() { attempts = 2 }
}

@Suite struct CalendarTests {
    @Test func datesAreGregorianWhateverCalendarThePhoneUses() throws {
        let zone = try #require(TimeZone(identifier: "Asia/Bangkok"))
        let moment = Date(timeIntervalSince1970: 1_773_000_000)
        var buddhist = Calendar(identifier: .buddhist)
        buddhist.timeZone = zone
        #expect(Day(date: moment, calendar: buddhist).year == 2569)
        #expect(Day(date: moment, calendar: .harbor(timeZone: zone)).description == "2026-03-09")
        #expect(Calendar.harbor().identifier == .gregorian)
        #expect(Calendar.harbor().timeZone == .current)
    }
}
