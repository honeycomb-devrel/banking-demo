// The customer dashboard, as the Android ui/customer/ (CustomerHomeFragment.kt and CustomerHome.kt), which follows
// demo-system/web/src/pages/customer/Dashboard.tsx: balances, the Concierge, allocation, recent conversations and
// notifications.
import SwiftUI

/// How many notifications the dashboard lists, as in the web app.
private let notificationsShown = 8

/// How many recent conversations the dashboard lists.
private let conversationsShown = 5

/// Loads the dashboard and opens the chat (Android: CustomerHomeFragment).
///
/// The loads run when the screen appears, so coming back from the chat loads again and new conversations and
/// notifications show up; they also run again when the app comes back from the background. As on Android, nothing
/// polls while the screen stays open.
struct CustomerHomeScreen: View {
    @Environment(AppModel.self) private var app
    @Environment(\.scenePhase) private var scenePhase
    let person: Person

    @State private var summary = Load<Summary>()
    @State private var conversations = Load<[ConversationSummary]>()
    @State private var notifications = Load<[AppNotification]>()
    /// Bumped when the app becomes active again, which reloads everything.
    @State private var reloads = 0

    var body: some View {
        let api = app.api
        CustomerHome(
            summary: summary,
            conversations: conversations,
            notifications: notifications,
            onAskConcierge: { app.showChat() },
            onOpenConversation: { app.showChat(conversationId: $0) }
        )
        .appTopBar("FakeCo Securities", person: app.session.person ?? person)
        .load($summary, id: reloads) { try await api.summary() }
        .load($conversations, id: reloads) { try await api.conversations() }
        .load($notifications, id: reloads) { try await api.notifications() }
        .onChange(of: app.path.isEmpty) { _, home in
            if home { reloads += 1 }
        }
        .onChange(of: scenePhase) { old, new in
            if old == .background && new != .background { reloads += 1 }
        }
        .telemetryScreen("CustomerHomeScreen")
    }
}

/// The dashboard drawn from loaded data, without loading anything itself, so tests render it directly (Android:
/// CustomerHome).
struct CustomerHome: View {
    let summary: Load<Summary>
    let conversations: Load<[ConversationSummary]>
    let notifications: Load<[AppNotification]>
    let onAskConcierge: () -> Void
    let onOpenConversation: (String) -> Void

    var body: some View {
        ScrollView {
            VStack(spacing: 12) {
                LoadSection(load: summary, title: "Balances") { s in balances(s.account) }

                Button(action: onAskConcierge) {
                    Text("Ask the Concierge")
                        .font(.headline)
                        .foregroundStyle(.white)
                        .frame(maxWidth: .infinity, minHeight: 56)
                        .background(Theme.primary, in: RoundedRectangle(cornerRadius: 12))
                }
                .buttonStyle(.plain)
                .accessibilityIdentifier("home.openChat")

                if let s = summary.data {
                    CardBox {
                        PanelTitle("Allocation")
                        if s.allocation.isEmpty { Muted("No holdings yet.") } else { Donut(items: s.allocation) }
                    }
                }

                LoadSection(load: conversations, title: "Recent conversations") { list in recentConversations(list) }
                LoadSection(load: notifications, title: "Notifications") { list in notificationList(list) }
            }
            .padding(16)
        }
        .foregroundStyle(Theme.onSurface)
        .background(Theme.background)
    }

    private func balances(_ a: Account) -> some View {
        CardBox {
            Text("Total value").font(.subheadline.weight(.medium)).foregroundStyle(Theme.onSurfaceVariant)
            Text(usd(a.totalValue)).font(.title.bold().monospacedDigit())
            HStack(alignment: .top) {
                Stat(label: "Invested", value: usd(a.investedValue))
                Stat(label: "Cash", value: usd(a.cashBalance))
                Stat(label: "Wallet", value: usd(a.walletBalance))
            }
            .padding(.top, 4)
            Muted("Account \(a.id)")
        }
    }

    private func recentConversations(_ list: [ConversationSummary]) -> some View {
        CardBox {
            PanelTitle("Recent conversations")
            if list.isEmpty { Muted("No conversations yet. Ask the Concierge anything about your account.") }
            ForEach(Array(list.prefix(conversationsShown).enumerated()), id: \.element.id) { i, c in
                if i > 0 { Divider().overlay(Theme.outline) }
                Button { onOpenConversation(c.id) } label: {
                    VStack(alignment: .leading, spacing: 2) {
                        Text(c.title).font(.body.weight(.semibold)).lineLimit(1).truncationMode(.tail)
                        Muted("\(c.messageCount) message\(c.messageCount == 1 ? "" : "s") · \(whenText(c.updatedAt))")
                    }
                    .frame(maxWidth: .infinity, alignment: .leading)
                    .padding(.vertical, 4)
                    .contentShape(Rectangle())
                }
                .buttonStyle(.plain)
            }
        }
    }

    private func notificationList(_ list: [AppNotification]) -> some View {
        CardBox {
            PanelTitle("Notifications")
            if list.isEmpty { Muted("Nothing yet.") }
            ForEach(Array(list.prefix(notificationsShown).enumerated()), id: \.element.id) { i, n in
                if i > 0 { Divider().overlay(Theme.outline).padding(.vertical, 4) }
                HStack(alignment: .top, spacing: 12) {
                    Text(n.text).font(.subheadline).frame(maxWidth: .infinity, alignment: .leading)
                    Muted(whenText(n.createdAt))
                }
                .accessibilityElement(children: .combine)
            }
        }
    }
}

/// One loaded part of the screen: a spinner on the first load, the error when there is no data, else `content` (with
/// the error above it when a reload failed), like the web's Async.
private struct LoadSection<T, Content: View>: View {
    let load: Load<T>
    let title: String
    @ViewBuilder let content: (T) -> Content

    var body: some View {
        VStack(spacing: 8) {
            ErrorBox(message: load.error.map { "\(title): \($0)" })
            if let data = load.data {
                content(data)
            } else if load.loading {
                LoadingView()
            }
        }
    }
}

private struct PanelTitle: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text).font(.headline).padding(.bottom, 4).accessibilityAddTraits(.isHeader)
    }
}

private struct Stat: View {
    let label: String
    let value: String

    var body: some View {
        VStack(alignment: .leading, spacing: 2) {
            Muted(label)
            Text(value).font(.subheadline.weight(.semibold).monospacedDigit()).lineLimit(1).minimumScaleFactor(0.8)
        }
        .frame(maxWidth: .infinity, alignment: .leading)
        .accessibilityElement(children: .combine)
    }
}

private struct Muted: View {
    let text: String
    init(_ text: String) { self.text = text }

    var body: some View {
        Text(text).font(.caption).foregroundStyle(Theme.onSurfaceVariant)
    }
}
