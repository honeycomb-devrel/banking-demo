import OpenTelemetryApi
import XCTest
@testable import FakeCo

private func msg(_ id: Int64, _ role: String, _ text: String = "", _ cards: Card..., feedback: String? = nil) -> Message {
    Message(id: id, role: role, text: text, cards: cards, feedback: feedback)
}

private let confirm = Card.confirm(kind: "transfer", title: "Deposit $250.00", lines: ["From your bank account"])

/// A value that arrives later (Kotlin's CompletableDeferred).
@MainActor
private final class Deferred<T> {
    private var result: Result<T, Error>?
    private var waiters: [CheckedContinuation<T, Error>] = []

    init() {}
    init(_ value: T) { result = .success(value) }

    func value() async throws -> T {
        if let result { return try result.get() }
        return try await withCheckedThrowingContinuation { waiters.append($0) }
    }

    func complete(_ r: Result<T, Error>) {
        result = r
        waiters.forEach { $0.resume(with: r) }
        waiters = []
    }
}

/// In-memory server: conversations by id; `chatReplies` answers POST /api/chat in order.
@MainActor
private final class FakeBackend: ChatBackend {
    var conversationsById: [String: [Message]] = [:]
    var order: [String] = []
    var chatCalls: [(String?, String, Bool)] = []
    var chatReplies: [Deferred<ChatResult>] = []
    var feedbackError: Error?
    var feedbackCalls: [(Int64, String)] = []

    func config() async throws -> AppConfig { AppConfig(honeycombTraceUrl: "https://ui.honeycomb.io/t/{trace_id}") }

    func conversations() async throws -> [ConversationSummary] {
        order.map { ConversationSummary(id: $0, title: "Title \($0)", updatedAt: "", messageCount: conversationsById[$0]!.count) }
    }

    func conversation(id: String) async throws -> Conversation {
        guard let m = conversationsById[id] else { throw ApiError(status: 404, code: "not_found", message: "No such conversation") }
        return Conversation(id: id, customerId: "CUS-0001", messages: m)
    }

    func chat(conversationId: String?, message: String, chip: Bool) async throws -> ChatResult {
        chatCalls.append((conversationId, message, chip))
        return try await chatReplies.removeFirst().value()
    }

    func feedback(messageId: Int64, rating: String) async throws -> OkResponse {
        feedbackCalls.append((messageId, rating))
        if let feedbackError { throw feedbackError }
        return OkResponse()
    }

    func put(_ id: String, _ messages: [Message]) {
        if conversationsById[id] == nil { order.append(id) }
        conversationsById[id] = messages
    }

    /// Stores the turn on the server as concierge-api does and returns what api.chat returns.
    func answer(_ conversationId: String, _ userText: String, _ reply: Message, span: SpanContext? = nil, spanEnd: Date? = nil) -> ChatResult {
        put(conversationId, (conversationsById[conversationId] ?? []) + [msg(reply.id - 1, "user", userText), reply])
        return ChatResult(response: ChatResponse(conversationId: conversationId, message: reply), clientSpan: span, clientSpanEnd: spanEnd)
    }
}

private struct Recorded {
    var conversationId: String
    var rating: String
    var tappedAt: Date
    var span: SpanContext?
    var spanEnd: Date?
}

/// The chat's state logic against an in-memory backend, as the Android ChatViewModelTest.
@MainActor
final class ChatModelTests: XCTestCase {
    private var backend: FakeBackend!
    private var recorded: [Recorded] = []
    private var now = Date(timeIntervalSince1970: 1_000)

    override func setUp() async throws {
        backend = FakeBackend()
        recorded = []
    }

    private func model(_ conversationId: String? = nil) async -> ChatModel {
        let m = ChatModel(backend: backend, conversationId: conversationId,
                          recorder: { [unowned self] in recorded.append(Recorded(conversationId: $0, rating: $1, tappedAt: $2, span: $3, spanEnd: $4)) },
                          clock: { [unowned self] in now })
        await m.start().value
        return m
    }

    func testLiveConfirmIsTheNewestConfirmWithNoUserMessageAfterIt() {
        // An assistant message without a confirm after the confirm keeps it live.
        XCTAssertEqual(liveConfirmId([msg(1, "user"), msg(2, "assistant", "", confirm), msg(3, "assistant", "Anything else?")]), 2)
        // A support message does not answer it either.
        XCTAssertEqual(liveConfirmId([msg(2, "assistant", "", confirm), msg(3, "support", "Hi")]), 2)
        // Only the newest of two confirm cards.
        XCTAssertEqual(liveConfirmId([msg(2, "assistant", "", confirm), msg(3, "user", "Change trade TRD-1 to 5"), msg(4, "assistant", "", confirm)]), 4)
        // Answered.
        XCTAssertNil(liveConfirmId([msg(2, "assistant", "", confirm), msg(3, "user", "Confirm"), msg(4, "assistant", "Done")]))
        XCTAssertNil(liveConfirmId([]))
    }

    func testStartLoadsTheConversationListAndTraceLink() async {
        backend.put("c1", [msg(1, "user", "Hi"), Message(id: 2, role: "assistant", text: "Hello", traceId: "abc123")])
        let vm = await model("c1")
        XCTAssertEqual(vm.state.title, "Title c1")
        XCTAssertEqual(vm.state.messages.map(\.id), [1, 2])
        XCTAssertFalse(vm.state.loadingConversation)
        XCTAssertEqual(vm.state.traceURL(vm.state.messages[1])?.absoluteString, "https://ui.honeycomb.io/t/abc123")
        XCTAssertNil(vm.state.traceURL(vm.state.messages[0]))

        let fresh = await model()
        XCTAssertTrue(fresh.state.empty)
        XCTAssertEqual(fresh.state.title, "New conversation")
    }

    func testAMessageInFlightAnswersTheConfirmCard() async {
        backend.put("c1", [msg(1, "user", "Transfer"), msg(2, "assistant", "", confirm)])
        let vm = await model("c1")
        XCTAssertEqual(vm.state.liveConfirmId, 2)
        backend.chatReplies.append(Deferred())
        vm.send("Confirm", chip: true)
        XCTAssertNil(vm.state.liveConfirmId)
    }

    func testALateAnswerForAConversationTheUserLeftIsDropped() async {
        backend.put("c1", [msg(1, "user", "Hi"), msg(2, "assistant", "Hello")])
        backend.put("c2", [msg(10, "user", "Other"), msg(11, "assistant", "Other answer")])
        let reply = Deferred<ChatResult>()
        backend.chatReplies.append(reply)
        let vm = await model("c1")
        let sending = vm.send("Show my portfolio", chip: true)
        await vm.open("c2").value
        reply.complete(.success(backend.answer("c1", "Show my portfolio", msg(4, "assistant", "Your portfolio"))))
        await sending.value
        XCTAssertEqual(vm.state.conversationId, "c2")
        XCTAssertEqual(vm.state.messages.map(\.id), [10, 11])
        XCTAssertNil(vm.state.pendingUser)
        XCTAssertEqual(vm.state.phase, .idle)
    }

    func testAFailedSendShowsTheErrorAndTryAgainResendsItAsSent() async {
        let vm = await model()
        let first = Deferred<ChatResult>()
        backend.chatReplies.append(first)
        vm.setDraft("  what is my balance? ")
        let sending = vm.send(vm.state.draft, chip: false)
        XCTAssertEqual(vm.state.draft, "")
        XCTAssertEqual(vm.state.phase, .waiting(since: now))
        // A second send while waiting does nothing.
        await vm.send("Show my portfolio", chip: true).value
        first.complete(.failure(ApiError(status: 502, code: "error", message: "502 Bad Gateway")))
        await sending.value
        XCTAssertEqual(vm.state.phase, .failed("502 Bad Gateway"))
        XCTAssertEqual(vm.state.pendingUser, PendingUser(text: "what is my balance?", chip: false))

        backend.chatReplies.append(Deferred(backend.answer("new-1", "what is my balance?", msg(2, "assistant", "You have $8,421.16"))))
        await vm.retry().value
        XCTAssertEqual(backend.chatCalls.map { "\($0.0 ?? "nil")|\($0.1)|\($0.2)" },
                       ["nil|what is my balance?|false", "nil|what is my balance?|false"])
        XCTAssertEqual(vm.state.phase, .idle)
        XCTAssertNil(vm.state.pendingUser)
        XCTAssertEqual(vm.state.conversationId, "new-1")
        XCTAssertEqual(vm.state.messages.map(\.role), ["user", "assistant"])
        // The new conversation shows up in the list.
        XCTAssertEqual(vm.state.conversations?.map(\.id), ["new-1"])
    }

    func testAStarterChipIsSentAsAChip() async {
        let vm = await model()
        backend.chatReplies.append(Deferred(backend.answer("c7", "Show my portfolio", msg(2, "assistant", "Portfolio"))))
        await vm.send(chatStarters[0].message, chip: true).value
        XCTAssertEqual(backend.chatCalls.map { "\($0.0 ?? "nil")|\($0.1)|\($0.2)" }, ["nil|Show my portfolio|true"])
        // The next message goes to the conversation the server created.
        backend.chatReplies.append(Deferred(backend.answer("c7", "Thanks", msg(4, "assistant", "You are welcome"))))
        await vm.send("Thanks", chip: false).value
        XCTAssertEqual(backend.chatCalls.last?.0, "c7")
        XCTAssertEqual(vm.state.messages.map(\.id), [1, 2, 3, 4])
    }

    func testFeedbackRollsBackWhenTheServerRefusesIt() async {
        backend.put("c1", [msg(1, "user", "Hi"), msg(2, "assistant", "Hello", feedback: "up")])
        let vm = await model("c1")
        backend.feedbackError = ApiError(status: 0, code: "network", message: "Could not reach the server.")
        let rating = vm.rate(2, "down")
        XCTAssertEqual(vm.state.messages[1].feedback, "down")
        await rating.value
        XCTAssertEqual(vm.state.messages[1].feedback, "up")
        XCTAssertTrue(recorded.isEmpty)
    }

    func testFeedbackOnAnAnswerFetchedHereIsTiedToItsClientSpan() async throws {
        let span = SpanContext.create(traceId: TraceId(fromHexString: "0af7651916cd43dd8448eb211c80319c"),
                                      spanId: SpanId(fromHexString: "b7ad6b7169203331"),
                                      traceFlags: TraceFlags().settingIsSampled(true), traceState: TraceState())
        let spanEnd = Date(timeIntervalSince1970: 1_500)
        backend.put("c1", [msg(1, "user", "Hi"), msg(2, "assistant", "Hello")])
        backend.chatReplies.append(Deferred(backend.answer("c1", "Show my portfolio", msg(4, "assistant", "Portfolio"), span: span, spanEnd: spanEnd)))
        let vm = await model("c1")
        await vm.send("Show my portfolio", chip: true).value
        now = Date(timeIntervalSince1970: 2_000)
        await vm.rate(4, "up").value
        await vm.rate(2, "down").value // from history: no span
        XCTAssertEqual(backend.feedbackCalls.map { "\($0.0)\($0.1)" }, ["4up", "2down"])
        XCTAssertEqual(recorded.count, 2)
        let here = recorded[0], old = recorded[1]
        XCTAssertEqual(here.conversationId, "c1")
        XCTAssertEqual(here.rating, "up")
        XCTAssertEqual(here.span, span)
        XCTAssertEqual(here.spanEnd, spanEnd)
        XCTAssertEqual(here.tappedAt, Date(timeIntervalSince1970: 2_000))
        XCTAssertNil(old.span)
        XCTAssertNil(old.spanEnd)
        XCTAssertEqual(old.rating, "down")
    }

    func testAPollPicksUpSupportRepliesButNotWhileWaiting() async {
        backend.put("c1", [msg(1, "user", "Hi"), msg(2, "assistant", "Hello")])
        let vm = await model("c1")
        backend.conversationsById["c1"]! += [msg(3, "support", "I can help")]
        await vm.pollOnce()
        XCTAssertEqual(vm.state.messages.map(\.id), [1, 2, 3])

        backend.chatReplies.append(Deferred())
        vm.send("Thanks", chip: false)
        backend.conversationsById["c1"]! += [msg(5, "support", "Anything else?")]
        await vm.pollOnce()
        XCTAssertEqual(vm.state.messages.map(\.id), [1, 2, 3])
    }

    func testATradeRowFillsTheComposer() async {
        let vm = await model()
        vm.fill("Change trade TRD-00001234 to")
        XCTAssertEqual(vm.state.draft, "Change trade TRD-00001234 to ")
        XCTAssertEqual(vm.state.focusRequest, 1)
    }

    func testTransferFormMessagesAndTexts() {
        XCTAssertEqual(transferMessage(withdraw: false, amount: 250), "Add $250.00 to my account.")
        XCTAssertEqual(transferMessage(withdraw: true, amount: 1234.5), "Withdraw $1234.50 from my account.")
        XCTAssertEqual(statusLabel("partially_filled"), "Partially filled")
        XCTAssertEqual(MessageText.bullet("- Stocks are 55 %"), "Stocks are 55 %")
        XCTAssertNil(MessageText.bullet("Stocks-bonds"))
        XCTAssertEqual(waitingText(7), "The Concierge is thinking…")
        XCTAssertEqual(waitingText(12), "Still working… 12 s. Hard questions can take up to a minute.")
    }
}
