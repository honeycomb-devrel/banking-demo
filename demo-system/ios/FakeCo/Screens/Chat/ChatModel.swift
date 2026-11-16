// State and logic of the Concierge chat, as in the Android app (ui/chat/ChatViewModel.kt) and the web app
// (web/src/pages/customer/Chat.tsx). The views in ChatView.swift only draw a ChatState and call back; this class talks
// to the API.
import Foundation
import Observation
import OpenTelemetryApi

/// The calls the chat makes; `ApiClient` is the real one.
protocol ChatBackend: AnyObject {
    func config() async throws -> AppConfig
    func conversations() async throws -> [ConversationSummary]
    func conversation(id: String) async throws -> Conversation
    func chat(conversationId: String?, message: String, chip: Bool) async throws -> ChatResult
    @discardableResult func feedback(messageId: Int64, rating: String) async throws -> OkResponse
}

extension ApiClient: ChatBackend {}

/// A message the user sent that has no answer yet. `chip` is true when it came from a button.
struct PendingUser: Equatable {
    var text: String
    var chip: Bool
}

enum ChatPhase: Equatable {
    case idle
    /// A POST /api/chat is running since `since`.
    case waiting(since: Date)
    /// The last send failed; the error bubble shows the error and "Try again".
    case failed(String)
}

struct ChatState {
    /// True while the conversation list is shown instead of the chat.
    var showingList = false
    var conversations: [ConversationSummary]?
    var conversationsError: String?
    var conversationId: String?
    var messages: [Message] = []
    var loadingConversation = false
    var loadError: String?
    var pendingUser: PendingUser?
    var phase: ChatPhase = .idle
    var draft = ""
    /// Goes up when the composer should take focus (a trade row filled it).
    var focusRequest = 0
    /// Nil, or a URL template with {trace_id} for the "View trace" link.
    var traceUrlTemplate: String?

    var waiting: Bool { if case .waiting = phase { true } else { false } }

    var title: String { conversations?.first { $0.id == conversationId }?.title ?? "New conversation" }

    /// A new conversation: the welcome text and the starter chips.
    var empty: Bool { messages.isEmpty && pendingUser == nil && !loadingConversation }

    /// The message whose confirm card has live buttons, or nil.
    var liveConfirmId: Int64? { pendingUser != nil ? nil : FakeCo.liveConfirmId(messages) }

    func traceURL(_ m: Message) -> URL? {
        guard let template = traceUrlTemplate, let id = m.traceId else { return nil }
        return URL(string: template.replacingOccurrences(of: "{trace_id}", with: id))
    }
}

/// The newest confirm card is live until the user answers it: the newest message with a confirm card, unless a user
/// message came after it.
func liveConfirmId(_ messages: [Message]) -> Int64? {
    for m in messages.reversed() {
        if m.role == "user" { return nil }
        if m.cards.contains(where: { if case .confirm = $0 { true } else { false } }) { return m.id }
    }
    return nil
}

/// Emits the user feedback record; `UserFeedback.record` is the real one. `span` is the client span of POST /api/chat
/// that fetched the rated answer and `spanEnd` its end, both nil when this screen did not fetch it (from history).
typealias FeedbackRecorder = (_ conversationId: String, _ rating: String, _ tappedAt: Date, _ span: SpanContext?, _ spanEnd: Date?) -> Void

/// Every action starts its work at once and returns the task that finishes it, so tests can await it.
@MainActor
@Observable
final class ChatModel {
    private(set) var state = ChatState()

    @ObservationIgnored private let backend: ChatBackend
    @ObservationIgnored private let initialConversationId: String?
    @ObservationIgnored private let recorder: FeedbackRecorder
    @ObservationIgnored private let clock: () -> Date

    /// Goes up when the user opens another conversation: late answers for the old one are dropped.
    @ObservationIgnored private var epoch = 0
    /// Goes up on open and on every send: a poll that started before is dropped.
    @ObservationIgnored private var generation = 0
    /// The client span of each answer this screen fetched, by message id.
    @ObservationIgnored private var answerSpans: [Int64: (span: SpanContext, end: Date)] = [:]

    init(backend: ChatBackend, conversationId: String?,
         recorder: @escaping FeedbackRecorder = { UserFeedback.record(conversationId: $0, rating: $1, tappedAt: $2, span: $3, spanEnd: $4) },
         clock: @escaping () -> Date = Date.init) {
        self.backend = backend
        initialConversationId = conversationId
        self.recorder = recorder
        self.clock = clock
    }

    /// Loads the trace link template, the conversation list and the first conversation.
    @discardableResult
    func start() -> Task<Void, Never> {
        let list = loadConversations()
        let open = open(initialConversationId)
        return Task {
            let url = try? await backend.config().honeycombTraceUrl
            state.traceUrlTemplate = url?.nonEmpty
            await list.value
            await open.value
        }
    }

    @discardableResult
    func loadConversations() -> Task<Void, Never> {
        Task {
            do {
                let list = try await backend.conversations()
                state.conversations = list
                state.conversationsError = nil
            } catch {
                if error is CancellationError { return }
                state.conversationsError = error.localizedDescription
            }
        }
    }

    func showList() {
        state.showingList = true
        loadConversations()
    }

    func showChat() { state.showingList = false }

    /// Opens a conversation, or a new one when `id` is nil.
    @discardableResult
    func open(_ id: String?) -> Task<Void, Never> {
        epoch += 1
        generation += 1
        let myEpoch = epoch
        state.showingList = false
        state.conversationId = id
        state.messages = []
        state.pendingUser = nil
        state.phase = .idle
        state.loadError = nil
        state.loadingConversation = id != nil
        guard let id else { return Task {} }
        return Task {
            do {
                let c = try await backend.conversation(id: id)
                guard epoch == myEpoch else { return }
                state.messages = c.messages
                state.loadingConversation = false
            } catch {
                guard !(error is CancellationError), epoch == myEpoch else { return }
                state.loadError = error.localizedDescription
                state.loadingConversation = false
            }
        }
    }

    func setDraft(_ text: String) { state.draft = text }

    /// A trade row: put text in the composer without sending.
    func fill(_ text: String) {
        state.draft = "\(text) "
        state.focusRequest += 1
    }

    /// Sends `text`; `chip` is true when it came from a button, false when typed.
    @discardableResult
    func send(_ text: String, chip: Bool) -> Task<Void, Never> {
        let body = text.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !body.isEmpty, !state.waiting else { return Task {} }
        let myEpoch = epoch
        let conversationId = state.conversationId
        generation += 1
        state.pendingUser = PendingUser(text: body, chip: chip)
        state.phase = .waiting(since: clock())
        state.draft = ""
        return Task {
            let result: ChatResult
            do {
                result = try await backend.chat(conversationId: conversationId, message: body, chip: chip)
            } catch {
                if !(error is CancellationError), epoch == myEpoch { state.phase = .failed(error.localizedDescription) }
                return
            }
            guard epoch == myEpoch else { return }
            let res = result.response
            if let span = result.clientSpan, span.isValid, let end = result.clientSpanEnd {
                answerSpans[res.message.id] = (span, end)
            }
            state.conversationId = res.conversationId
            // The user's message is now on the server; show it with the reply.
            var messages: [Message]
            do {
                let c = try await backend.conversation(id: res.conversationId)
                messages = c.messages.contains { $0.id == res.message.id } ? c.messages : c.messages + [res.message]
            } catch {
                if error is CancellationError { return }
                let now = clock()
                let mine = Message(id: -Int64(now.timeIntervalSince1970 * 1000), role: "user", text: body,
                                   createdAt: ISO8601DateFormatter().string(from: now))
                messages = state.messages + [mine, res.message]
            }
            guard epoch == myEpoch else { return }
            state.messages = messages
            state.pendingUser = nil
            state.phase = .idle
            await loadConversations().value
        }
    }

    /// "Try again" on the error bubble: sends the failed message again, as it was sent.
    @discardableResult
    func retry() -> Task<Void, Never> {
        guard let p = state.pendingUser, case .failed = state.phase else { return Task {} }
        return send(p.text, chip: p.chip)
    }

    /// Thumbs up or down on an assistant message; rolls back if the server does not take it.
    @discardableResult
    func rate(_ messageId: Int64, _ rating: String) -> Task<Void, Never> {
        guard let conversationId = state.conversationId,
              let before = state.messages.first(where: { $0.id == messageId }) else { return Task {} }
        let tappedAt = clock()
        // A poll that runs while the server stores the rating could bring the old one back.
        generation += 1
        setFeedback(messageId, rating)
        return Task {
            do {
                try await backend.feedback(messageId: messageId, rating: rating)
            } catch {
                generation += 1
                setFeedback(messageId, before.feedback)
                return
            }
            generation += 1
            let span = answerSpans[messageId]
            recorder(conversationId, rating, tappedAt, span?.span, span?.end)
        }
    }

    private func setFeedback(_ messageId: Int64, _ rating: String?) {
        for i in state.messages.indices where state.messages[i].id == messageId { state.messages[i].feedback = rating }
    }

    /// Polls the open conversation for support replies while the chat is idle. Run while the screen is visible.
    func pollWhileVisible() async {
        while !Task.isCancelled {
            try? await Task.sleep(for: pollInterval)
            if Task.isCancelled { return }
            await pollOnce()
        }
    }

    /// One poll: picks up messages written by support since the last load.
    func pollOnce() async {
        guard let id = state.conversationId, state.phase == .idle, !state.loadingConversation else { return }
        let myGeneration = generation
        guard let c = try? await backend.conversation(id: id) else { return } // try again on the next tick
        guard generation == myGeneration, state.phase == .idle else { return }
        state.messages = c.messages
    }
}
