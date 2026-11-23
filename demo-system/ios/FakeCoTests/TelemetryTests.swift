import InMemoryExporter
import OpenTelemetryApi
import OpenTelemetrySdk
import XCTest
@testable import FakeCo

/// The telemetry contract of README.md against in-memory exporters and a stub server: API spans with traceparent,
/// persona and session attributes, the chat records and the feedback record.
@MainActor
final class TelemetryTests: XCTestCase {
    nonisolated(unsafe) static let spans = InMemoryExporter()
    nonisolated(unsafe) static let logs = MemoryLogs()
    static let session = SessionStore(defaults: UserDefaults(suiteName: "TelemetryTests")!)
    static let started: Void = {
        session.clear()
        Telemetry.start(otlpURL: "http://127.0.0.1:1/otlp", currentPersona: { session.currentPerson }, spanExporter: spans, logExporter: logs)
    }()

    private var app: AppModel!
    private var logsBefore = 0

    /// The log records of this test (the in-memory log exporter cannot be emptied).
    private func newLogs() -> [ReadableLogRecord] { Array(Self.logs.getFinishedLogRecords().dropFirst(logsBefore)) }

    override func setUp() async throws {
        _ = Self.started
        Self.session.clear()
        Self.spans.reset()
        logsBefore = Self.logs.getFinishedLogRecords().count
        StubServer.reset()
        let settings = AppSettings(defaults: UserDefaults(suiteName: "TelemetryTests.settings")!)
        settings.serverURL = "http://stub.test"
        app = AppModel(settings: settings, session: Self.session,
                       api: ApiClient(settings: settings, session: Self.session, appVersion: "0.2.0-demo", configuration: StubServer.configuration))
    }

    private func apiSpans() -> [SpanData] { Self.spans.getFinishedSpanItems().filter { $0.kind == .client } }

    /// The newest finished client span whose url.full ends with `path`. The instrumentation can end the span just after
    /// the completion handler has returned the response, so wait for it up to 2 s.
    private func apiSpan(_ path: String) async throws -> SpanData {
        for _ in 0..<40 {
            if let span = apiSpans().last(where: { $0.attributes["url.full"]?.description.hasSuffix(path) == true }) { return span }
            try await Task.sleep(for: .milliseconds(50))
        }
        return try XCTUnwrap(nil as SpanData?, "no client span for \(path)")
    }

    func testSignInSpansCarryTraceparentAndPersona() async throws {
        StubServer.reply("POST /api/login", #"{"token": "t1", "user": {"id": "CUS-0001", "role": "customer", "name": "Ana Diaz"}}"#)
        StubServer.reply("GET /api/me", #"{"id": "CUS-0001", "role": "customer", "name": "Ana Diaz", "account_id": "ACC-0001"}"#)
        try await app.signIn(userId: "CUS-0001")

        let login = try await apiSpan("/api/login")
        XCTAssertEqual(login.name, "POST")
        XCTAssertEqual(login.attributes["http.response.status_code"], .int(200))
        XCTAssertNotNil(login.attributes["session.id"])
        // The request the server saw carries this span as its parent.
        let req = try XCTUnwrap(StubServer.seen.first { $0.url?.path == "/api/login" })
        XCTAssertEqual(req.value(forHTTPHeaderField: "traceparent"), "00-\(login.traceId.hexString)-\(login.spanId.hexString)-01")
        XCTAssertEqual(req.value(forHTTPHeaderField: "x-app-version"), "0.2.0-demo")

        // GET /api/me runs after the token is stored, so it carries the persona; the login call did not have one yet.
        let me = try await apiSpan("/api/me")
        XCTAssertEqual(me.attributes["app.customer.id"], .string("CUS-0001"))
        XCTAssertEqual(me.attributes["app.customer.name"], .string("Ana Diaz"))
        XCTAssertEqual(me.attributes["app.persona.role"], .string("customer"))
        XCTAssertNil(me.attributes["app.staff.id"])
        XCTAssertNil(login.attributes["app.customer.id"])

        let signIn = try XCTUnwrap(newLogs().first { $0.eventName == "app.sign_in" })
        XCTAssertEqual(signIn.attributes["app.customer.id"], .string("CUS-0001"))
        XCTAssertEqual(signIn.attributes["session.id"], me.attributes["session.id"])
    }

    func testStaffPersonaAndFailedSignIn() async throws {
        StubServer.reply("POST /api/login", status: 404, #"{"error": {"code": "unknown_user", "message": "No such person"}}"#)
        do {
            try await app.signIn(userId: "NOPE")
            XCTFail("sign-in should fail")
        } catch let e as ApiError {
            XCTAssertEqual(e.code, "unknown_user")
        }
        let warn = try XCTUnwrap(newLogs().first { $0.body == .string("sign in failed: unknown_user") })
        XCTAssertEqual(warn.severity, .warn)

        Self.session.set(token: "t2", person: Person(id: "OPS-kai", role: .operations, name: "Kai"))
        // GET /api/me, because no screen polls it: other tests' screens may still be polling the staff lists.
        StubServer.reply("GET /api/me", #"{"id": "OPS-kai", "role": "operations", "name": "Kai"}"#)
        _ = try await app.api.me()
        let span = try await apiSpan("/api/me")
        XCTAssertEqual(span.attributes["app.staff.id"], .string("OPS-kai"))
        XCTAssertEqual(span.attributes["app.persona.role"], .string("operations"))
        XCTAssertNil(span.attributes["app.customer.id"])
    }

    func testChatSpanRecordsAndFeedback() async throws {
        Self.session.set(token: "t1", person: Person(id: "CUS-0002", role: .customer, name: "Bo"))
        StubServer.reply("POST /api/chat", #"{"conversation_id": "c1", "message": {"id": 41, "role": "assistant", "text": "Your portfolio"}}"#)
        Telemetry.screenAppeared("ChatScreen")
        defer { Telemetry.screenDisappeared("ChatScreen") }
        let result = try await app.api.chat(conversationId: nil, message: "Show my portfolio", chip: true)

        let span = try await apiSpan("/api/chat")
        XCTAssertEqual(span.attributes["app.chat.chip"], .bool(true))
        XCTAssertEqual(span.attributes["app.screen.name"], .string("ChatScreen"))
        XCTAssertEqual(result.clientSpan?.spanId, span.spanId)

        let chatLogs = newLogs().filter { $0.spanContext?.spanId == span.spanId }.compactMap { $0.body?.description }
        XCTAssertEqual(chatLogs, ["chat message sent", "chat reply complete"])

        StubServer.reply("POST /api/messages/41/feedback", #"{"ok": true}"#)
        let tapped = Date()
        try await app.api.feedback(messageId: 41, rating: "down")
        UserFeedback.record(conversationId: "c1", rating: "down", tappedAt: tapped, span: result.clientSpan, spanEnd: result.clientSpanEnd)
        let fb = try XCTUnwrap(newLogs().first { $0.eventName == "gen_ai.evaluation.result" })
        XCTAssertEqual(fb.spanContext?.traceId, span.traceId)
        XCTAssertEqual(fb.attributes["gen_ai.evaluation.score.label"], .string("down"))
        XCTAssertEqual(fb.attributes["gen_ai.evaluation.score.value"], .int(0))
        XCTAssertNil(fb.attributes["gen_ai.operation.name"])
        XCTAssertEqual(fb.timestamp, result.clientSpanEnd)
    }

    func testFailedChatLogsError() async throws {
        Self.session.set(token: "t1", person: Person(id: "CUS-0003", role: .customer, name: "Cy"))
        StubServer.reply("POST /api/chat", status: 502, #"{"error": {"code": "upstream", "message": "Concierge is down"}}"#)
        do {
            _ = try await app.api.chat(conversationId: "c9", message: "hi", chip: false)
            XCTFail("chat should fail")
        } catch {}
        let span = try await apiSpan("/api/chat")
        XCTAssertEqual(span.attributes["app.chat.chip"], .bool(false))
        let err = try XCTUnwrap(newLogs().first { $0.spanContext?.spanId == span.spanId && $0.severity == .error })
        XCTAssertEqual(err.body, .string("chat request failed: HTTP 502"))
    }
}

/// Keeps exported log records (the SDK's InMemoryLogRecordExporter has no public initializer).
final class MemoryLogs: LogRecordExporter, @unchecked Sendable {
    private let lock = NSLock()
    private var records: [ReadableLogRecord] = []

    func getFinishedLogRecords() -> [ReadableLogRecord] { lock.withLock { records } }

    func export(logRecords: [ReadableLogRecord], explicitTimeout: TimeInterval?) -> ExportResult {
        lock.withLock { records.append(contentsOf: logRecords) }
        return .success
    }

    func shutdown(explicitTimeout: TimeInterval?) {}
    func forceFlush(explicitTimeout: TimeInterval?) -> ExportResult { .success }
}
