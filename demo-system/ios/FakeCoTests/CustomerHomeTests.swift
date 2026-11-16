import SwiftUI
import UIKit
import XCTest
@testable import FakeCo

/// The customer dashboard: its loads against the stub server, its buttons, and screenshots of sample data in light and
/// dark mode (written to ~/fakeco-shots/CustomerHome_*.png on the Mac running the Simulator, and attached to the test
/// result).
@MainActor
final class CustomerHomeTests: XCTestCase {
    private var app: AppModel!
    private var window: UIWindow?

    /// SwiftUI builds its accessibility tree only for an assistive client; this turns it on as XCUITest does, so the
    /// tests find controls by label and press them with accessibilityActivate().
    static let accessibilityOn: Void = {
        guard let lib = dlopen("/usr/lib/libAccessibility.dylib", RTLD_NOW), let fn = dlsym(lib, "_AXSSetAutomationEnabled") else { return }
        typealias SetEnabled = @convention(c) (Bool) -> Void
        unsafeBitCast(fn, to: SetEnabled.self)(true)
    }()

    override func setUp() async throws {
        _ = Self.accessibilityOn
        StubServer.reset()
        let settings = AppSettings(defaults: UserDefaults(suiteName: "CustomerHomeTests.settings")!)
        settings.serverURL = "http://stub.test"
        let session = SessionStore(defaults: UserDefaults(suiteName: "CustomerHomeTests.session")!)
        session.set(token: "t1", person: Self.dana)
        app = AppModel(settings: settings, session: session,
                       api: ApiClient(settings: settings, session: session, appVersion: "0.2.0-demo", configuration: StubServer.configuration))
    }

    override func tearDown() async throws {
        window?.isHidden = true
        window = nil
    }

    // MARK: Loading and navigation

    func testLoadsTheDashboardAndReloadsWhenBackFromTheChat() async throws {
        StubServer.reply("GET /api/summary", Self.summaryJSON)
        StubServer.reply("GET /api/conversations", #"[{"id": "c-2", "title": "Why was my transfer held?", "updated_at": "2026-11-16T10:00:00Z", "message_count": 1}]"#)
        StubServer.reply("GET /api/notifications", #"[{"id": 1, "kind": "transfer.completed", "text": "Your deposit of $250.00 arrived.", "created_at": "2026-11-16T10:00:00Z"}]"#)
        show(RootView().environment(app))

        try await waitFor { self.hasLabel("$85,461.55") }
        XCTAssertTrue(element { $0.hasPrefix("Why was my transfer held?") } != nil)
        XCTAssertEqual(homeCalls(), ["/api/notifications": 1, "/api/summary": 1])

        // Back at once (as a script does) and back after the push has settled (as a person does): one reload each.
        for (n, settle) in [(2, false), (3, true)] {
            app.showChat()
            try await waitFor { Telemetry.currentScreen == "ChatScreen" }
            if settle { try await Task.sleep(for: .seconds(1)) }
            app.back()
            try await waitFor { self.homeCalls() == ["/api/notifications": n, "/api/summary": n] }
            try await Task.sleep(for: .milliseconds(500))
            XCTAssertEqual(homeCalls(), ["/api/notifications": n, "/api/summary": n])
        }
    }

    func testFailedLoadShowsTheErrorPerSection() async throws {
        StubServer.reply("GET /api/summary", status: 503, #"{"error": {"code": "unavailable", "message": "Down for maintenance"}}"#)
        StubServer.reply("GET /api/conversations", "[]")
        StubServer.reply("GET /api/notifications", "[]")
        show(RootView().environment(app))

        try await waitFor { self.hasLabel("Balances: Down for maintenance") }
        XCTAssertTrue(hasLabel("No conversations yet. Ask the Concierge anything about your account."))
        XCTAssertTrue(hasLabel("Nothing yet."))
    }

    func testButtonsOpenTheChat() async throws {
        show(page(Self.loaded()).environment(app))
        try await waitFor { self.element("Ask the Concierge") != nil }

        // SwiftUI's accessibility nodes answer accessibilityIdentifier without declaring UIAccessibilityIdentification.
        XCTAssertEqual(element("Ask the Concierge")?.value(forKey: "accessibilityIdentifier") as? String, "home.openChat")
        XCTAssertTrue(try XCTUnwrap(element("Ask the Concierge")).accessibilityActivate())
        XCTAssertTrue(try XCTUnwrap(element { $0.hasPrefix("Why was my transfer held?") }).accessibilityActivate())
        XCTAssertEqual(app.path, [.chat(conversationId: nil), .chat(conversationId: "c-2")])

        XCTAssertTrue(try XCTUnwrap(element("Switch person")).accessibilityActivate())
        XCTAssertNil(app.session.person)
    }

    // MARK: Screenshots

    func testScreenshots() async throws {
        let failed = "Could not reach the server."
        let error = Page(
            summary: Load(error: failed, loading: false),
            conversations: Load(error: failed, loading: false),
            // A reload that failed after a good one keeps the list and shows the error above it.
            notifications: Load(data: Self.notes, error: failed, loading: false))
        for (name, data, height) in [("data", Self.loaded(), 874.0), ("data_full", Self.loaded(), 1250), ("error", error, 874)] {
            for dark in [false, true] {
                try await shoot(page(data).environment(app), "CustomerHome_\(name)\(dark ? "_dark" : "")", dark: dark, height: height)
            }
        }
    }

    // MARK: Helpers

    struct Page {
        var summary: Load<Summary>
        var conversations: Load<[ConversationSummary]>
        var notifications: Load<[AppNotification]>
    }

    /// The dashboard with fixed data in the navigation stack, with the app's top bar, as RootView shows it.
    private func page(_ p: Page) -> some View {
        NavigationStack {
            CustomerHome(summary: p.summary, conversations: p.conversations, notifications: p.notifications,
                         onAskConcierge: { [app] in app!.showChat() },
                         onOpenConversation: { [app] in app!.showChat(conversationId: $0) })
                .appTopBar("FakeCo Securities", person: Self.dana)
        }
        .tint(Theme.primary)
    }

    private func show(_ view: some View, dark: Bool = false, height: CGFloat = 874) {
        let scene = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first!
        let w = UIWindow(windowScene: scene)
        w.frame = CGRect(x: 0, y: 0, width: 402, height: height)
        w.overrideUserInterfaceStyle = dark ? .dark : .light
        w.rootViewController = UIHostingController(rootView: view)
        w.makeKeyAndVisible()
        window?.isHidden = true
        window = w
    }

    private func shoot(_ view: some View, _ name: String, dark: Bool, height: CGFloat) async throws {
        show(view, dark: dark, height: height)
        try await Task.sleep(for: .milliseconds(600))
        let w = try XCTUnwrap(window)
        let image = UIGraphicsImageRenderer(bounds: w.bounds).image { _ in _ = w.drawHierarchy(in: w.bounds, afterScreenUpdates: true) }
        let png = try XCTUnwrap(image.pngData())
        let attachment = XCTAttachment(data: png, uniformTypeIdentifier: "public.png")
        attachment.name = name
        attachment.lifetime = .keepAlways
        add(attachment)
        if let home = ProcessInfo.processInfo.environment["SIMULATOR_HOST_HOME"] {
            let dir = URL(fileURLWithPath: home).appendingPathComponent("fakeco-shots")
            try FileManager.default.createDirectory(at: dir, withIntermediateDirectories: true)
            try png.write(to: dir.appendingPathComponent("\(name).png"))
        }
    }

    /// The calls only the home screen makes (the chat also loads /api/conversations and /api/config), with how often.
    private func homeCalls() -> [String: Int] { calls().filter { ["/api/summary", "/api/notifications"].contains($0.key) } }

    /// API paths the stub server saw, with how often.
    private func calls() -> [String: Int] {
        StubServer.seen.reduce(into: [:]) { $0[$1.url?.path ?? "", default: 0] += 1 }
    }

    private func waitFor(timeout: Duration = .seconds(5), _ condition: () -> Bool) async throws {
        let end = ContinuousClock.now + timeout
        while !condition() {
            if ContinuousClock.now > end { XCTFail("timed out; calls: \(calls())"); return }
            try await Task.sleep(for: .milliseconds(50))
        }
    }

    private func hasLabel(_ label: String) -> Bool { element { $0 == label } != nil }

    private func element(_ label: String) -> NSObject? { element { $0 == label } }

    /// The first accessibility element in the window whose label matches.
    private func element(_ match: (String) -> Bool) -> NSObject? {
        func walk(_ node: NSObject, depth: Int) -> NSObject? {
            if depth > 40 { return nil }
            if let label = node.accessibilityLabel, match(label), !(node is UIWindow) { return node }
            var children: [NSObject] = []
            if let view = node as? UIView { children += view.subviews }
            children += (node.accessibilityElements as? [NSObject]) ?? []
            let count = node.accessibilityElementCount()
            if count != NSNotFound, count > 0 {
                children += (0..<count).compactMap { node.accessibilityElement(at: $0) as? NSObject }
            }
            for child in children { if let hit = walk(child, depth: depth + 1) { return hit } }
            return nil
        }
        return window.flatMap { walk($0, depth: 0) }
    }

    // MARK: Sample data (the Android CustomerHomeTest's)

    static let dana = Person(id: "CUS-0001", role: .customer, name: "Dana Ruiz", email: "dana@example.com", accountId: "ACC-0001")

    static let summaryJSON = #"""
    {"customer": {"id": "CUS-0001", "role": "customer", "name": "Dana Ruiz"},
     "account": {"id": "ACC-0001", "cash_balance": 8421.16, "wallet_balance": 1250.0, "invested_value": 75790.39, "total_value": 85461.55},
     "allocation": [{"asset_class": "Stocks", "percent": 55, "value": 46316.35}]}
    """#

    static func ago(_ seconds: TimeInterval) -> String { ISO8601DateFormatter().string(from: Date().addingTimeInterval(-seconds)) }

    static func loaded() -> Page {
        Page(
            summary: Load(data: Summary(
                customer: dana,
                account: Account(id: "ACC-0001", cashBalance: 8421.16, walletBalance: 1250.00, investedValue: 75790.39, totalValue: 85461.55),
                allocation: [
                    AllocationItem(assetClass: "Stocks", percent: 55, value: 46316.35),
                    AllocationItem(assetClass: "Bonds", percent: 25, value: 21052.89),
                    AllocationItem(assetClass: "Cash", percent: 10, value: 8421.16),
                    AllocationItem(assetClass: "Real Estate", percent: 6, value: 5052.69),
                    AllocationItem(assetClass: "Commodities", percent: 4, value: 3368.46),
                ]), loading: false),
            conversations: Load(data: [
                ConversationSummary(id: "c-1", title: "Show my portfolio", updatedAt: ago(30), messageCount: 4),
                ConversationSummary(id: "c-2", title: "Why was my transfer held?", updatedAt: ago(25 * 60), messageCount: 1),
                ConversationSummary(id: "c-3", title: "Rebalance to 60/40 stocks and bonds, and tell me what it costs in fees before you do it",
                                    updatedAt: ago(5 * 3600), messageCount: 12),
            ], loading: false),
            notifications: Load(data: notes, loading: false))
    }

    static var notes: [AppNotification] {
        [
            AppNotification(id: 3, kind: "order.confirmed", text: "Your buy of 10 NVD-EQ was filled at $121.40.", createdAt: ago(120)),
            AppNotification(id: 2, kind: "transfer.held", text: "Your withdrawal of $12,500.00 is being reviewed by our compliance team.", createdAt: ago(3 * 3600)),
            AppNotification(id: 1, kind: "transfer.completed", text: "Your deposit of $250.00 arrived.", createdAt: ago(20 * 3600)),
        ]
    }
}
