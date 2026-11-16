import SwiftUI
import UIKit
import XCTest
@testable import FakeCo

/// The staff home of each role against the stub server: what it asks for, that it polls, and screenshots of each role
/// in light and dark (attached to the test result and written to /tmp/fakeco-staff/StaffHome_*.png).
@MainActor
final class StaffHomeTests: XCTestCase {
    private var app: AppModel!
    private var window: UIWindow?

    override func setUp() async throws {
        StubServer.reset()
        let session = SessionStore(defaults: UserDefaults(suiteName: "StaffHomeTests")!)
        session.clear()
        session.set(token: "t1", person: Self.ava)
        let settings = AppSettings(defaults: UserDefaults(suiteName: "StaffHomeTests.settings")!)
        settings.serverURL = "http://stub.test"
        app = AppModel(settings: settings, session: session,
                       api: ApiClient(settings: settings, session: session, appVersion: "0.2.0-demo", configuration: StubServer.configuration))
    }

    override func tearDown() async throws {
        // Removing the screen cancels its polling, so it does not call the next test's stubs.
        window?.rootViewController = nil
        window?.isHidden = true
        window = nil
        try await Task.sleep(for: .milliseconds(100))
    }

    // MARK: Logic

    func testFormatting() {
        XCTAssertEqual(StaffFormat.label("tool_timeout_recovered"), "Tool timeout recovered")
        XCTAssertEqual(StaffFormat.outcomeTone("ok"), .ok)
        XCTAssertEqual(StaffFormat.outcomeTone("tool_timeout_recovered"), .warn)
        XCTAssertEqual(StaffFormat.outcomeTone("agent_bug"), .bad)
        XCTAssertEqual(StaffFormat.outcomeTone("something_new"), .neutral)
        XCTAssertEqual(StaffFormat.riskPercent(0.745), 75)
        XCTAssertEqual(StaffFormat.riskTone(75), .bad)
        XCTAssertEqual(StaffFormat.riskTone(74), .warn)
        XCTAssertEqual(StaffFormat.riskTone(40), .warn)
        XCTAssertEqual(StaffFormat.riskTone(39), .info)
        // Down services first, then by name.
        let order = StaffFormat.servicesInOrder(Self.services).map(\.name)
        XCTAssertEqual(order, ["venue-gateway", "PortfolioSpecialist", "concierge-api", "ledger-service", "notification-service", "portfolio-service"])
    }

    func testSupportFilterQuery() async throws {
        StubServer.reply("GET /api/support/conversations", "[]")
        _ = try await SupportFilter().fetch(app.api)
        _ = try await SupportFilter(outcome: "agent_bug", downOnly: true).fetch(app.api)
        let queries = StubServer.seen.map { $0.url?.query }
        XCTAssertEqual(queries, ["limit=30", "outcome=agent_bug&feedback=down&limit=30"])
    }

    // MARK: Screens

    func testSupport() async throws {
        StubServer.reply("GET /api/support/conversations", try Self.json(Self.conversations))
        try await shoot("support", Self.ava, StaffHomeScreen(person: Self.ava), waitFor: ["/api/support/conversations"])
        try await shoot("support_dark", Self.ava, StaffHomeScreen(person: Self.ava), dark: true, waitFor: ["/api/support/conversations"])

        // Polls every 5 s.
        let before = calls("/api/support/conversations")
        try await waitUntil(seconds: 8) { self.calls("/api/support/conversations") > before }
    }

    func testSupportFiltered() async throws {
        StubServer.reply("GET /api/support/conversations", try Self.json(Self.conversations.filter { $0.hasNegativeFeedback && $0.lastOutcome == "context_overflow" }))
        let screen = StaffHome(person: Self.ava) { SupportSection(filter: SupportFilter(outcome: "context_overflow", downOnly: true)) }
            .appTopBar("FakeCo Securities", person: Self.ava)
        try await shoot("support_filtered", Self.ava, screen, waitFor: ["/api/support/conversations"])
        XCTAssertEqual(StubServer.seen.last?.url?.query, "outcome=context_overflow&feedback=down&limit=30")
    }

    func testOperations() async throws {
        StubServer.reply("GET /api/ops/services", try Self.json(Self.services))
        StubServer.reply("GET /api/ops/queues", try Self.json(Self.queues))
        try await shoot("operations", Self.kai, StaffHomeScreen(person: Self.kai), height: 1300, waitFor: ["/api/ops/services", "/api/ops/queues"])
        try await shoot("operations_dark", Self.kai, StaffHomeScreen(person: Self.kai), dark: true, height: 1300, waitFor: ["/api/ops/services", "/api/ops/queues"])
    }

    func testCompliance() async throws {
        StubServer.reply("GET /api/compliance/holds", try Self.json(Self.holds))
        try await shoot("compliance", Self.mira, StaffHomeScreen(person: Self.mira), waitFor: ["/api/compliance/holds"])
        try await shoot("compliance_dark", Self.mira, StaffHomeScreen(person: Self.mira), dark: true, waitFor: ["/api/compliance/holds"])
    }

    /// Services fail (error, no data); queues still load.
    func testLoadError() async throws {
        StubServer.reply("GET /api/ops/services", status: 500, #"{"error": {"code": "internal", "message": "500 Internal Server Error"}}"#)
        StubServer.reply("GET /api/ops/queues", try Self.json(Array(Self.queues.prefix(2))))
        try await shoot("error", Self.kai, StaffHomeScreen(person: Self.kai), waitFor: ["/api/ops/services", "/api/ops/queues"])
    }

    // MARK: Helpers

    private func calls(_ path: String) -> Int { StubServer.seen.filter { $0.url?.path == path }.count }

    private func waitUntil(seconds: Double, _ condition: @escaping () -> Bool) async throws {
        let end = Date().addingTimeInterval(seconds)
        while !condition() {
            if Date() > end { return XCTFail("timed out") }
            try await Task.sleep(for: .milliseconds(50))
        }
    }

    /// Shows `screen` in a navigation stack in its own window, waits for its API calls, and saves a screenshot.
    private func shoot(_ name: String, _ person: Person, _ screen: some View, dark: Bool = false, height: CGFloat = 874,
                       waitFor paths: [String]) async throws {
        await tearDownWindow()
        let before = paths.map(calls)
        app.session.set(token: "t1", person: person)
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.first as? UIWindowScene)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 402, height: height)
        window.overrideUserInterfaceStyle = dark ? .dark : .light
        window.rootViewController = UIHostingController(rootView: NavigationStack { screen }.environment(app).tint(Theme.primary))
        window.makeKeyAndVisible()
        self.window = window
        try await waitUntil(seconds: 5) { zip(paths, before).allSatisfy { self.calls($0) > $1 } }
        try await Task.sleep(for: .milliseconds(600))

        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        let png = try XCTUnwrap(image.pngData())
        let attachment = XCTAttachment(data: png, uniformTypeIdentifier: "public.png")
        attachment.name = "StaffHome_\(name).png"
        attachment.lifetime = .keepAlways
        add(attachment)
        let dir = URL(fileURLWithPath: "/tmp/fakeco-staff")
        try? FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
        try? png.write(to: dir.appendingPathComponent("StaffHome_\(name).png"))
    }

    private func tearDownWindow() async {
        window?.rootViewController = nil
        window?.isHidden = true
        window = nil
    }

    // MARK: Sample data (as in the Android StaffHomeTest)

    private static func json<T: Encodable>(_ value: T) throws -> String { String(decoding: try ApiJSON.encoder.encode(value), as: UTF8.self) }

    private static func ago(_ seconds: Double) -> String { ISO8601DateFormatter().string(from: Date().addingTimeInterval(-seconds)) }

    static let ava = Person(id: "SUP-ava", role: .support, name: "Ava Chen")
    static let kai = Person(id: "OPS-kai", role: .operations, name: "Kai Morgan")
    static let mira = Person(id: "CMP-mira", role: .compliance, name: "Mira Patel")

    static let conversations = [
        ConversationRow(id: "c-9", customerId: "CUS-0007", customerName: "Sam Okafor", title: "Where is my withdrawal?", lastOutcome: "tool_timeout_recovered", hasNegativeFeedback: true, messageCount: 6, updatedAt: ago(40)),
        ConversationRow(id: "c-8", customerId: "CUS-0001", customerName: "Dana Ruiz", title: "Show my portfolio", lastOutcome: "ok", messageCount: 4, updatedAt: ago(9 * 60)),
        ConversationRow(id: "c-7", customerId: "CUS-0012", customerName: "Lee Novak", title: "Rebalance to 60/40 and explain every trade it will place on my account", lastOutcome: "agent_bug", messageCount: 8, updatedAt: ago(2 * 3600)),
        ConversationRow(id: "c-6", customerId: "CUS-0003", customerName: "Priya Shah", title: "Did my trade go through?", lastOutcome: "context_overflow", hasNegativeFeedback: true, messageCount: 11, updatedAt: ago(4 * 3600)),
        ConversationRow(id: "c-5", customerId: "CUS-0021", customerName: "Jo Alvarez", title: "New conversation", messageCount: 1, updatedAt: ago(6 * 3600)),
    ]

    static let services = [
        Service(name: "portfolio-service", kind: "backend", healthy: true, latencyMs: 4),
        Service(name: "venue-gateway", kind: "backoffice", healthy: false, latencyMs: 0),
        Service(name: "concierge-api", kind: "edge", healthy: true, latencyMs: 12),
        Service(name: "PortfolioSpecialist", kind: "agent", healthy: true, latencyMs: 230),
        Service(name: "ledger-service", kind: "backoffice", healthy: true, latencyMs: 7),
        Service(name: "notification-service", kind: "backoffice", healthy: true, latencyMs: 3),
    ]

    static let queues = [
        Queue(queue: "orders", ready: 3, inflight: 1, retry: 0, dlq: 2, oldestReadyAgeS: 14.2, consumer: "order-router", processed5m: 40, failed5m: 1),
        Queue(queue: "transfers.outbound", ready: 0, inflight: 0, retry: 1, dlq: 0, consumer: "ach-gateway", processed5m: 12),
        Queue(queue: "sweeps", ready: 41, inflight: 4, retry: 0, dlq: 0, oldestReadyAgeS: 95, consumer: "sweep-service", processed5m: 120),
        Queue(queue: "notifications", ready: 1250, inflight: 8, retry: 3, dlq: 17, oldestReadyAgeS: 300, consumer: "notification-service", processed5m: 3200, failed5m: 17),
    ]

    static let holds = [
        Hold(transfer: Transfer(id: "TRF-00000412", direction: "out", amount: 12500, counterparty: "bank", status: "held", ticketId: "TKT-7F3A9C21", createdAt: ago(20 * 60)),
             customer: Person(id: "CUS-0007", role: .customer, name: "Sam Okafor"), ticketId: "TKT-7F3A9C21", riskScore: 0.83, holdReason: "amount over $10,000"),
        Hold(transfer: Transfer(id: "TRF-00000409", direction: "in", amount: 4800, counterparty: "card", status: "held", ticketId: "TKT-1B2C3D4E", createdAt: ago(3 * 3600)),
             customer: Person(id: "CUS-0012", role: .customer, name: "Lee Novak"), ticketId: "TKT-1B2C3D4E", riskScore: 0.52, holdReason: "new counterparty and three deposits in an hour"),
        Hold(transfer: Transfer(id: "TRF-00000401", direction: "out", amount: 950, counterparty: "bank", status: "held", ticketId: "TKT-99AA00BB", createdAt: ago(5 * 3600)),
             customer: Person(id: "CUS-0003", role: .customer, name: "Priya Shah"), ticketId: "TKT-99AA00BB", riskScore: 0.21, holdReason: "first withdrawal after a password reset"),
    ]
}
