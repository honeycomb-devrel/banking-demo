import XCTest

/// The end-to-end telemetry scenario (scripts/e2e/README.md), against a live server at the app's server URL
/// (default http://localhost:30080): cold start; sign in as CUS-0001; open the chat; tap the chip "Show my portfolio";
/// thumbs up on the answer; Switch person; sign in as OPS-kai; background and foreground the app.
///
/// It finds controls by the accessibility identifiers in README.md. A step whose control is missing fails the test and
/// the scenario goes on with the next step it can still do, so one run shows every missing control and still sends
/// the telemetry of the steps that work. scripts/e2e/check.sh then checks what the collector received.
final class E2EScenarioUITests: XCTestCase {
    private let app = XCUIApplication()
    private let chip = "Show my portfolio"
    private var step = 0

    override func setUp() {
        continueAfterFailure = true
    }

    func testScenario() {
        // Cold start. mac-simulator.sh uninstalls the app first, so no one is signed in; if someone is, sign out.
        app.launch()
        if element("topbar.switchPerson").waitForExistence(timeout: 5) {
            tap("topbar.switchPerson")
        }
        snapshot("cold-start")

        // Customer: sign in, chat chip, thumbs up.
        let customer = signIn("CUS-0001", then: "home.openChat")
        if customer, tap("home.openChat") {
            snapshot("chat")
            chatChipAndThumbsUp()
        }

        // Switch person, then staff.
        if tap("topbar.switchPerson") { snapshot("switched") }
        _ = signIn("OPS-kai", then: "staff.home")

        // Background and foreground: device.app.lifecycle events, the background flush and a warm AppStart.
        mark("background")
        // Another app to the front, not XCUIDevice.press(.home): with the staff home polling, the Home press never
        // returned in the iOS 27.3 Simulator.
        XCUIApplication(bundleIdentifier: "com.apple.Preferences").activate()
        sleep(4)
        mark("foreground")
        app.activate()
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 10), "app did not come back to the foreground")
        sleep(2) // the zoom back into the app
        snapshot("foreground")

        // The batch processors export every 2 s; give the last spans and log records time to leave the app.
        sleep(8)
        mark("done")
    }

    // MARK: Steps

    /// Taps persona.<id> on the sign-in screen and waits for `then`, the root of the person's home.
    private func signIn(_ id: String, then home: String) -> Bool {
        guard tap("persona.\(id)", scroll: true) else { return false }
        guard element(home).waitForExistence(timeout: 30) else {
            XCTFail("signed in as \(id), but \(home) did not appear")
            snapshot("signin-\(id)-failed")
            return false
        }
        snapshot("home-\(id)")
        return true
    }

    private func chatChipAndThumbsUp() {
        let chips = app.descendants(matching: .any).matching(identifier: "chat.chip")
        let chipButton = chips.matching(NSPredicate(format: "label == %@", chip)).firstMatch
        guard chipButton.waitForExistence(timeout: 20) else {
            XCTFail("no chat.chip with label \"\(chip)\" (chips: \(chips.allElementsBoundByIndex.map(\.label)))")
            return
        }
        let thumbs = app.descendants(matching: .any).matching(identifier: "chat.thumbsUp")
        let before = thumbs.count
        mark("tap chat.chip \"\(chip)\"")
        chipButton.tap()

        // The answer: a new assistant message with feedback buttons.
        let answered = NSPredicate { _, _ in thumbs.count > before }
        let wait = expectation(for: answered, evaluatedWith: nil)
        guard XCTWaiter().wait(for: [wait], timeout: 120) == .completed else {
            XCTFail("no new chat.thumbsUp within 120 s after the chip (assistant messages: \(element("chat.assistantMessage").exists))")
            snapshot("chat-no-answer")
            return
        }
        snapshot("chat-answer")
        let last = thumbs.element(boundBy: thumbs.count - 1)
        mark("tap chat.thumbsUp")
        last.tap()
        sleep(3) // POST /api/messages/{id}/feedback, then the gen_ai.evaluation.result record
        snapshot("thumbs-up")
    }

    // MARK: Helpers

    private func element(_ id: String) -> XCUIElement {
        app.descendants(matching: .any).matching(identifier: id).firstMatch
    }

    /// Taps the control with accessibility identifier `id` (scrolling down to it if `scroll`); fails the test and
    /// returns false when it is not there.
    @discardableResult
    private func tap(_ id: String, scroll: Bool = false, timeout: TimeInterval = 20) -> Bool {
        let el = element(id)
        var found = el.waitForExistence(timeout: scroll ? 5 : timeout)
        var swipes = 0
        while scroll && swipes < 6 && !(found && el.isHittable) {
            app.swipeUp()
            swipes += 1
            found = el.waitForExistence(timeout: 2)
        }
        guard found else {
            XCTFail("no control with accessibility identifier \(id)")
            snapshot("missing-\(id.replacingOccurrences(of: ".", with: "-"))")
            return false
        }
        mark("tap \(id)")
        el.tap()
        return true
    }

    /// A timestamped line in the test log, to line the scenario up with the telemetry.
    private func mark(_ what: String) {
        print("E2E \(ISO8601DateFormatter.withMillis.string(from: Date())) \(what)")
    }

    private func snapshot(_ name: String) {
        step += 1
        let shot = XCTAttachment(screenshot: XCUIScreen.main.screenshot())
        shot.name = String(format: "%02d-%@", step, name)
        shot.lifetime = .keepAlways
        add(shot)
    }
}

private extension ISO8601DateFormatter {
    static let withMillis: ISO8601DateFormatter = {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f
    }()
}
