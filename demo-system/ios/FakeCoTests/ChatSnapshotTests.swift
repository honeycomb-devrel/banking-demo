import SwiftUI
import UIKit
import XCTest
@testable import FakeCo

/// The chat screen in its main states, light and dark, as the Android ChatScreenshotTest. Writes Chat_<state>_<mode>.png
/// to ~/fakeco-shots on the Mac running the Simulator (or the test's tmp directory on a device). The test passes when
/// every state renders; look at the pictures to judge them.
@MainActor
final class ChatSnapshotTests: XCTestCase {
    private let now = Date(timeIntervalSince1970: 1_800_000_000)
    private var app: AppModel!

    override func setUp() async throws {
        let settings = AppSettings(defaults: UserDefaults(suiteName: "ChatSnapshotTests")!)
        let session = SessionStore(defaults: UserDefaults(suiteName: "ChatSnapshotTests.session")!)
        session.set(token: "t", person: Person(id: "CUS-0007", role: .customer, name: "Priya Shah"))
        app = AppModel(settings: settings, session: session,
                       api: ApiClient(settings: settings, session: session, appVersion: "test", configuration: StubServer.configuration))
    }

    private static var outDir: URL {
        let base = ProcessInfo.processInfo.environment["SIMULATOR_HOST_HOME"].map { URL(fileURLWithPath: $0) }
            ?? FileManager.default.temporaryDirectory
        return base.appendingPathComponent("fakeco-shots")
    }

    private func capture(_ name: String, _ state: ChatState, height: CGFloat = 874) throws {
        try FileManager.default.createDirectory(at: Self.outDir, withIntermediateDirectories: true)
        for dark in [false, true] {
            let root = NavigationStack {
                ChatView(state: state, now: now, actions: ChatActions())
                    .appTopBar("Concierge", person: app.session.person)
            }
            .environment(app)
            .tint(Theme.primary)
            let host = UIHostingController(rootView: root)
            let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.first as? UIWindowScene)
            let window = UIWindow(windowScene: scene)
            window.frame = CGRect(x: 0, y: 0, width: 402, height: height)
            window.overrideUserInterfaceStyle = dark ? .dark : .light
            window.rootViewController = host
            window.isHidden = false
            // Let SwiftUI lay out and the scroll view settle at the bottom.
            for _ in 0..<5 { RunLoop.main.run(until: Date().addingTimeInterval(0.1)) }
            let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
                _ = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
            }
            window.isHidden = true
            let url = Self.outDir.appendingPathComponent("Chat_\(name)_\(dark ? "dark" : "light").png")
            try XCTUnwrap(image.pngData()).write(to: url)
            XCTAssertEqual(image.size.height, height)
        }
    }

    func testNewConversationWithStarterChips() throws {
        try capture("empty", ChatState(conversations: []))
    }

    /// Every card type, in two pictures. Part 1: allocation, trades and the transfer form.
    func testEveryCardTypePart1() throws {
        try capture("cards1", cards(Array(Self.everyCard.prefix(6))), height: 1500)
    }

    /// Part 2 (the end of the same conversation, at the bottom): an answered confirm card, a ticket, an unknown card
    /// (draws nothing), a support message, valuations, chips, a rebalance plan and the live confirm card.
    func testEveryCardTypePart2() throws {
        try capture("cards2", cards(Self.everyCard), height: 1900)
    }

    func testWaitingForTheAnswer() throws {
        try capture("waiting", ChatState(
            conversationId: "c1",
            messages: [Self.user(1, "Show my portfolio"),
                       Self.assistant(2, "Here is how your portfolio is split up.", .allocation(items: Self.allocation))],
            pendingUser: PendingUser(text: "What is each of my investments worth right now?", chip: true),
            phase: .waiting(since: now.addingTimeInterval(-12))))
    }

    func testThinking() throws {
        try capture("thinking", ChatState(pendingUser: PendingUser(text: "Show my portfolio", chip: true),
                                          phase: .waiting(since: now.addingTimeInterval(-2))))
    }

    func testTheConciergeCouldNotAnswer() throws {
        try capture("error", ChatState(
            conversations: [ConversationSummary(id: "c1", title: "Show my pending trades", updatedAt: "", messageCount: 2)],
            conversationId: "c1",
            messages: [Self.user(1, "Show my pending trades"), Self.assistant(2, "You have one pending trade.", .trades(items: [Self.trade]))],
            pendingUser: PendingUser(text: "Change trade TRD-00004821 to 20 shares", chip: false),
            phase: .failed("502 Bad Gateway"),
            draft: ""))
    }

    func testConversationList() throws {
        let iso = ISO8601DateFormatter()
        try capture("list", ChatState(
            showingList: true,
            conversations: [
                ConversationSummary(id: "c1", title: "Rebalance my portfolio", updatedAt: iso.string(from: Date().addingTimeInterval(-300)), messageCount: 8),
                ConversationSummary(id: "c2", title: "Transfer money", updatedAt: iso.string(from: Date().addingTimeInterval(-7200)), messageCount: 4),
                ConversationSummary(id: "c3", title: "Show my pending trades", updatedAt: "2026-11-02T16:05:00Z", messageCount: 2),
            ],
            conversationId: "c2"))
    }

    private func cards(_ messages: [Message]) -> ChatState {
        ChatState(conversations: [ConversationSummary(id: "c1", title: "Show my portfolio", updatedAt: "", messageCount: messages.count)],
                  conversationId: "c1", messages: messages, draft: "Change trade TRD-00004821 to ",
                  traceUrlTemplate: "https://ui.honeycomb.io/fakeco/environments/demo/trace?trace_id={trace_id}")
    }

    private static func user(_ id: Int64, _ text: String) -> Message { Message(id: id, role: "user", text: text) }

    private static func assistant(_ id: Int64, _ text: String, _ cards: Card..., feedback: String? = nil) -> Message {
        Message(id: id, role: "assistant", text: text, cards: cards, outcome: "ok", traceId: "0af7651916cd43dd8448eb211c80319c", feedback: feedback)
    }

    private static let allocation = [
        AllocationItem(assetClass: "Stocks", percent: 55, value: 46316.35),
        AllocationItem(assetClass: "Bonds", percent: 25, value: 21052.89),
        AllocationItem(assetClass: "Cash", percent: 10, value: 8421.16),
        AllocationItem(assetClass: "Real Estate", percent: 6, value: 5052.69),
        AllocationItem(assetClass: "Commodities", percent: 4, value: 3368.46),
    ]

    private static let trade = Card.TradeItem(id: "TRD-00004821", side: "buy", symbol: "NVD-EQ", quantity: 10, status: "pending")

    private static let everyCard: [Message] = [
        user(1, "Show my portfolio"),
        assistant(2, "Here is how your portfolio is split up:\n- Stocks are 55 %\n- Bonds are 25 %", .allocation(items: allocation), feedback: "up"),
        user(3, "Show my pending trades"),
        assistant(4, "You have two pending trades.",
                  .trades(items: [trade, Card.TradeItem(id: "TRD-00004822", side: "sell", symbol: "GLD-CM", quantity: 3.5, status: "partially_filled")])),
        user(5, "Transfer money"),
        assistant(6, "How much would you like to move?", .transferForm),
        user(7, "Add $250.00 to my account."),
        assistant(8, "Please confirm the deposit.",
                  .confirm(kind: "transfer", title: "Deposit $250.00", lines: ["From your bank account", "Arrives in 1 to 2 business days"]),
                  feedback: "down"),
        user(9, "Confirm"),
        assistant(10, "Done. Your deposit is queued.", .ticket(ticketId: "TKT-7F3A9C21", kind: "transfer", state: "queued"), .unknown(type: "future_card")),
        Message(id: 11, role: "support", text: "Hi Priya, I checked your deposit; it arrives tomorrow.", author: "SUP-ava"),
        user(12, "What is each of my investments worth right now?"),
        assistant(13, "I valued every holding.", .valuations(count: 12, total: 84211.55), .chips(options: ["Show my portfolio", "Rebalance my portfolio"])),
        user(14, "Risk level: moderate"),
        assistant(15, "Here is the plan for a moderate risk level.",
                  .rebalancePlan(moves: [Card.Move(assetClass: "Stocks", from: 62, to: 55), Card.Move(assetClass: "Bonds", from: 18, to: 25),
                                         Card.Move(assetClass: "Cash", from: 10, to: 10)]),
                  .confirm(kind: "rebalance", title: "Rebalance to moderate", lines: ["3 asset classes change"])),
    ]
}
