import XCTest
@testable import FakeCo

final class ModelsTests: XCTestCase {
    func testMessageWithCardsAndMissingFields() throws {
        let json = #"""
        {"id": 7, "role": "assistant", "text": "Here you go", "trace_id": "abc",
         "cards": [
           {"type": "allocation", "items": [{"asset_class": "Stocks", "percent": 60, "value": 6000}]},
           {"type": "chips", "options": ["Show my portfolio"]},
           {"type": "ticket", "ticket_id": "TKT-1", "kind": "transfer", "state": "open"},
           {"type": "rebalance_plan", "moves": [{"asset_class": "Bonds", "from": 10, "to": 20}]},
           {"type": "something_new", "x": 1}
         ]}
        """#
        let m = try ApiJSON.decoder.decode(Message.self, from: Data(json.utf8))
        XCTAssertEqual(m.traceId, "abc")
        XCTAssertEqual(m.createdAt, "")
        XCTAssertNil(m.feedback)
        XCTAssertEqual(m.cards, [
            .allocation(items: [AllocationItem(assetClass: "Stocks", percent: 60, value: 6000)]),
            .chips(options: ["Show my portfolio"]),
            .ticket(ticketId: "TKT-1", kind: "transfer", state: "open"),
            .rebalancePlan(moves: [Card.Move(assetClass: "Bonds", from: 10, to: 20)]),
            .unknown(type: "something_new"),
        ])
    }

    func testQueueKeysWithDigits() throws {
        let json = #"{"queue": "sweeps", "ready": 1, "inflight": 2, "retry": 0, "dlq": 3, "oldest_ready_age_s": 4.5, "processed_5m": 9, "failed_5m": 1}"#
        let q = try ApiJSON.decoder.decode(Queue.self, from: Data(json.utf8))
        XCTAssertEqual(q.processed5m, 9)
        XCTAssertEqual(q.failed5m, 1)
        XCTAssertEqual(q.oldestReadyAgeS, 4.5)
        XCTAssertEqual(q.consumer, "")
    }

    func testChatRequestSendsNullConversation() throws {
        let data = try ApiJSON.encoder.encode(ChatRequest(conversationId: nil, message: "Show my portfolio", chip: true))
        let obj = try JSONSerialization.jsonObject(with: data) as! [String: Any]
        XCTAssertTrue(obj["conversation_id"] is NSNull)
        XCTAssertEqual(obj["chip"] as? Bool, true)
    }
}
