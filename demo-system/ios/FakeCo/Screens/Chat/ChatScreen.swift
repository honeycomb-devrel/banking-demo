// The Concierge chat screen, as in the Android app (ui/chat/ChatScreen.kt and ChatFragment.kt) and the web's
// pages/customer/Chat.tsx in its phone layout: a conversation list and a chat view. `ChatScreen` connects the model to
// the app; `ChatView` only draws a ChatState.
import SwiftUI

/// The Concierge chat; nil `conversationId` starts a new conversation.
struct ChatScreen: View {
    @Environment(AppModel.self) private var app
    let conversationId: String?
    @State private var model: ChatModel?

    init(conversationId: String?) { self.conversationId = conversationId }

    var body: some View {
        Group {
            if let model {
                ChatView(state: model.state, now: nil, actions: ChatActions(model))
                    .task { await model.pollWhileVisible() }
            } else {
                Theme.background
            }
        }
        .appTopBar("Concierge", person: app.session.person)
        .telemetryScreen("ChatScreen")
        .onAppear {
            guard model == nil else { return }
            let m = ChatModel(backend: app.api, conversationId: conversationId)
            model = m
            m.start()
        }
    }
}

/// The five starter chips of a new conversation: label and the message it sends (SPEC 3.3).
let chatStarters: [(label: String, message: String)] = [
    ("Show my portfolio", "Show my portfolio"),
    ("Show my pending trades", "Show my pending trades"),
    ("Transfer money", "Transfer money"),
    ("Rebalance my portfolio", "Rebalance my portfolio"),
    ("Value every holding", "What is each of my investments worth right now?"),
]

/// What the screen's buttons do; the defaults do nothing (screenshots).
struct ChatActions {
    var showList: () -> Void = {}
    var showChat: () -> Void = {}
    /// Opens a conversation; nil starts a new one.
    var open: (String?) -> Void = { _ in }
    var draftChange: (String) -> Void = { _ in }
    var send: (_ text: String, _ chip: Bool) -> Void = { _, _ in }
    var fill: (String) -> Void = { _ in }
    var retry: () -> Void = {}
    var rate: (_ messageId: Int64, _ rating: String) -> Void = { _, _ in }
}

extension ChatActions {
    @MainActor
    init(_ m: ChatModel) {
        self.init(showList: m.showList, showChat: m.showChat, open: { m.open($0) }, draftChange: m.setDraft,
                  send: { m.send($0, chip: $1) }, fill: m.fill, retry: { m.retry() }, rate: { m.rate($0, $1) })
    }
}

/// `now` is the current time for the waiting bubble's seconds; nil follows the clock.
struct ChatView: View {
    let state: ChatState
    let now: Date?
    let actions: ChatActions

    var body: some View {
        VStack(spacing: 0) {
            Divider().overlay(Theme.outline)
            if state.showingList {
                ConversationList(state: state, actions: actions)
            } else {
                ChatToolbar(title: state.title, actions: actions)
                MessageList(state: state, now: now, actions: actions)
                Composer(state: state, actions: actions)
            }
        }
        .background(Theme.background)
    }
}

private struct ChatToolbar: View {
    let title: String
    let actions: ChatActions

    var body: some View {
        HStack(spacing: 10) {
            Button("☰ Chats", action: actions.showList).buttonStyle(.bordered).controlSize(.small)
            Text(title).fontWeight(.semibold).lineLimit(1).truncationMode(.tail).frame(maxWidth: .infinity, alignment: .leading)
            Button("New") { actions.open(nil) }.buttonStyle(.bordered).controlSize(.small)
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 6)
        .background(Theme.surface)
        Divider().overlay(Theme.outline)
    }
}

private struct ConversationList: View {
    let state: ChatState
    let actions: ChatActions

    var body: some View {
        ScrollView {
            VStack(alignment: .leading, spacing: 6) {
                HStack {
                    Button("Back to chat", systemImage: "chevron.left", action: actions.showChat)
                        .labelStyle(.iconOnly)
                    Text("Conversations").font(.title3.bold()).frame(maxWidth: .infinity, alignment: .leading)
                    Button("New chat") { actions.open(nil) }.buttonStyle(.borderedProminent).controlSize(.small)
                }
                .padding(.bottom, 6)
                ErrorBox(message: state.conversationsError)
                if state.conversations == nil && state.conversationsError == nil {
                    LoadingView()
                } else if state.conversations?.isEmpty == true {
                    Text("No conversations yet.").foregroundStyle(Theme.onSurfaceVariant)
                }
                ForEach(state.conversations ?? []) { c in
                    ConversationRowView(c: c, current: c.id == state.conversationId) { actions.open(c.id) }
                }
            }
            .padding(16)
        }
    }
}

private struct ConversationRowView: View {
    let c: ConversationSummary
    let current: Bool
    let onClick: () -> Void

    var body: some View {
        Button(action: onClick) {
            VStack(alignment: .leading, spacing: 2) {
                Text(c.title).fontWeight(.semibold).lineLimit(1).foregroundStyle(Theme.onSurface)
                Text("\(c.messageCount) messages · \(whenText(c.updatedAt))").font(.footnote).foregroundStyle(Theme.onSurfaceVariant)
            }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(current ? Theme.primaryContainer : Theme.surface, in: RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(current ? Theme.primary : Theme.outline))
            .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
    }
}

private struct MessageList: View {
    let state: ChatState
    let now: Date?
    let actions: ChatActions

    var body: some View {
        if state.empty {
            VStack(spacing: 16) {
                ErrorBox(message: state.loadError)
                Welcome(enabled: !state.waiting) { actions.send($0, true) }
            }
            .padding(16)
            .frame(maxWidth: .infinity, maxHeight: .infinity)
        } else {
            let liveConfirm = state.liveConfirmId
            ScrollViewReader { proxy in
                ScrollView {
                    VStack(spacing: 14) {
                        ErrorBox(message: state.loadError)
                        if state.loadingConversation { LoadingView() }
                        ForEach(state.messages) { m in
                            let cardActions = CardActions(send: { actions.send($0, true) }, fill: actions.fill,
                                                          disabled: state.waiting, confirmLive: liveConfirm == m.id)
                            MessageRow(m: m, actions: cardActions, traceURL: state.traceURL(m), onRate: actions.rate)
                        }
                        if let p = state.pendingUser {
                            Side(user: true) { Bubble(kind: .user) { MessageText(text: p.text) } }
                        }
                        switch state.phase {
                        case let .waiting(since):
                            Side(user: false) { WaitingBubble(since: since, now: now) }
                        case let .failed(error):
                            if state.pendingUser != nil {
                                Side(user: false) { ErrorBubble(error: error, onRetry: actions.retry) }
                            }
                        case .idle:
                            EmptyView()
                        }
                        Color.clear.frame(height: 1).id("bottom")
                    }
                    .padding(16)
                }
                .defaultScrollAnchor(.bottom)
                .scrollDismissesKeyboard(.interactively)
                // Keep the newest message in view, as the web app scrolls to the bottom.
                .onChange(of: scrollKey) { proxy.scrollTo("bottom", anchor: .bottom) }
            }
        }
    }

    private var scrollKey: [String] {
        let phase = switch state.phase {
        case .idle: "idle"
        case .waiting: "waiting"
        case .failed: "failed"
        }
        return ["\(state.messages.count)", state.pendingUser?.text ?? "", phase]
    }
}

private struct Welcome: View {
    let enabled: Bool
    let onStarter: (String) -> Void

    var body: some View {
        VStack(spacing: 14) {
            Text("Hi, I’m your FakeCo Concierge").font(.title2.bold()).multilineTextAlignment(.center)
            Text("Ask about your portfolio, trades and transfers, or start with one of these.")
                .foregroundStyle(Theme.onSurfaceVariant)
                .multilineTextAlignment(.center)
            ChipRow(options: chatStarters.map(\.label), enabled: enabled, center: true) { label in
                onStarter(chatStarters.first { $0.label == label }?.message ?? label)
            }
        }
    }
}

/// One message: its bubble, its cards, and for assistant answers the feedback row.
private struct MessageRow: View {
    let m: Message
    let actions: CardActions
    let traceURL: URL?
    let onRate: (Int64, String) -> Void

    var body: some View {
        Side(user: m.role == "user") {
            if !m.text.isEmpty {
                let kind: BubbleKind = switch m.role {
                case "user": .user
                case "support": .support
                default: .assistant
                }
                Bubble(kind: kind) {
                    if kind == .support {
                        Text("Support" + (m.author.map { " · \($0)" } ?? ""))
                            .font(.system(size: 12, weight: .bold))
                            .kerning(0.5)
                            .foregroundStyle(ChatColors.warn)
                    }
                    MessageText(text: m.text)
                }
                .accessibilityElement(children: .combine)
                .accessibilityIdentifier(kind == .assistant ? "chat.assistantMessage" : "")
            }
            ForEach(Array(m.cards.enumerated()), id: \.offset) { _, card in CardView(card: card, actions: actions) }
            if m.role == "assistant" && m.id > 0 {
                HStack(spacing: 4) {
                    Thumb(symbol: "hand.thumbsup", label: "Good answer", pressed: m.feedback == "up", bad: false) { onRate(m.id, "up") }
                        .accessibilityIdentifier("chat.thumbsUp")
                    Thumb(symbol: "hand.thumbsdown", label: "Bad answer", pressed: m.feedback == "down", bad: true) { onRate(m.id, "down") }
                        .accessibilityIdentifier("chat.thumbsDown")
                    if let traceURL {
                        Link("View trace", destination: traceURL).font(.system(size: 13)).padding(.horizontal, 8)
                    }
                }
            }
        }
    }
}

/// A message column: at most about 92 % of the width, on the right for the user, on the left otherwise.
private struct Side<Content: View>: View {
    let user: Bool
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: user ? .trailing : .leading, spacing: 6) { content }
            .frame(maxWidth: 680, alignment: user ? .trailing : .leading)
            .padding(user ? .leading : .trailing, 28)
            .frame(maxWidth: .infinity, alignment: user ? .trailing : .leading)
    }
}

private enum BubbleKind { case user, assistant, support, error }

private struct Bubble<Content: View>: View {
    let kind: BubbleKind
    @ViewBuilder let content: Content

    var body: some View {
        let (bg, fg, border): (Color, Color, Color?) = switch kind {
        case .user: (ChatColors.bubbleUser, .white, nil)
        case .assistant: (ChatColors.surface2, Theme.onSurface, Theme.outline)
        case .support: (ChatColors.bubbleSupport, Theme.onSurface, ChatColors.bubbleSupportBorder)
        case .error: (ChatColors.badSoft, ChatColors.bad, ChatColors.bad)
        }
        let shape = kind == .user
            ? UnevenRoundedRectangle(topLeadingRadius: 16, bottomLeadingRadius: 16, bottomTrailingRadius: 4, topTrailingRadius: 16)
            : UnevenRoundedRectangle(topLeadingRadius: 16, bottomLeadingRadius: 4, bottomTrailingRadius: 16, topTrailingRadius: 16)
        VStack(alignment: .leading, spacing: 2) { content }
            .foregroundStyle(fg)
            .padding(.horizontal, 14)
            .padding(.vertical, 10)
            .background(bg, in: shape)
            .overlay { if let border { shape.stroke(border) } }
    }
}

/// "The Concierge is thinking…", then after 8 s "Still working… N s".
private struct WaitingBubble: View {
    let since: Date
    let now: Date?

    var body: some View {
        if let now {
            content(now)
        } else {
            TimelineView(.periodic(from: .now, by: 0.4)) { context in content(context.date) }
        }
    }

    private func content(_ now: Date) -> some View {
        let seconds = max(Int(now.timeIntervalSince(since)), 0)
        let lit = Int(now.timeIntervalSinceReferenceDate / 0.4) % 3
        return Bubble(kind: .assistant) {
            HStack(spacing: 10) {
                HStack(spacing: 4) {
                    ForEach(0..<3, id: \.self) { i in
                        Circle().fill(Theme.onSurfaceVariant).frame(width: 7, height: 7).opacity(i == lit ? 1 : 0.4)
                    }
                }
                .accessibilityHidden(true)
                Text(waitingText(seconds))
            }
        }
    }
}

func waitingText(_ seconds: Int) -> String {
    seconds < 8 ? "The Concierge is thinking…" : "Still working… \(seconds) s. Hard questions can take up to a minute."
}

private struct ErrorBubble: View {
    let error: String
    let onRetry: () -> Void

    var body: some View {
        Bubble(kind: .error) {
            Text("The Concierge could not answer.").fontWeight(.bold)
            Text(error).font(.system(size: 13)).padding(.top, 2)
            Button(action: onRetry) {
                Text("Try again").foregroundStyle(ChatColors.bad).padding(.horizontal, 12).padding(.vertical, 4)
                    .overlay(Capsule().stroke(ChatColors.bad))
            }
            .buttonStyle(.plain)
            .padding(.top, 8)
        }
    }
}

private struct Thumb: View {
    let symbol: String
    let label: String
    let pressed: Bool
    let bad: Bool
    let onClick: () -> Void

    var body: some View {
        let tint = !pressed ? Theme.onSurfaceVariant : bad ? ChatColors.bad : Theme.primary
        Button(action: onClick) {
            Image(systemName: pressed ? symbol + ".fill" : symbol)
                .font(.system(size: 15))
                .foregroundStyle(tint)
                .frame(width: 36, height: 36)
                .background(pressed ? (bad ? ChatColors.badSoft : Theme.primaryContainer) : .clear, in: RoundedRectangle(cornerRadius: 8))
                .overlay { if pressed { RoundedRectangle(cornerRadius: 8).stroke(tint) } }
                .contentShape(Rectangle())
        }
        .buttonStyle(.plain)
        .accessibilityLabel(label)
        .accessibilityAddTraits(pressed ? .isSelected : [])
    }
}

private struct Composer: View {
    let state: ChatState
    let actions: ChatActions
    @FocusState private var focused: Bool

    var body: some View {
        let canSend = !state.waiting && !state.draft.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty
        Divider().overlay(Theme.outline)
        HStack(spacing: 8) {
            TextField("Message the Concierge…", text: Binding(get: { state.draft }, set: actions.draftChange))
                .textFieldStyle(.plain)
                .padding(.horizontal, 12)
                .frame(minHeight: 44)
                .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
                .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.outline))
                .focused($focused)
                .submitLabel(.send)
                .onSubmit { if canSend { actions.send(state.draft, false) } }
                .disabled(state.waiting)
                .accessibilityLabel("Message")
                .accessibilityIdentifier("chat.input")
            Button("Send") { actions.send(state.draft, false) }
                .buttonStyle(.borderedProminent)
                .controlSize(.large)
                .disabled(!canSend)
                .accessibilityIdentifier("chat.send")
        }
        .padding(.horizontal, 12)
        .padding(.vertical, 10)
        .background(Theme.surface)
        .onChange(of: state.focusRequest) { if state.focusRequest > 0 { focused = true } }
    }
}
