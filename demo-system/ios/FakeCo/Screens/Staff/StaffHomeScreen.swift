// Home of support, operations and compliance staff: a read-only view of their role's main list, refreshed every 5 s
// as in the web app (Android: ui/staff/StaffHomeFragment.kt). The views that draw the lists are in StaffHome.swift.
import SwiftUI

struct StaffHomeScreen: View {
    let person: Person

    var body: some View {
        StaffHome(person: person) {
            switch person.role {
            case .support: SupportSection()
            case .operations: OperationsSection()
            case .compliance: ComplianceSection()
            case .customer: EmptyView()
            }
        }
        .appTopBar("FakeCo Securities", person: person)
        .telemetryScreen("StaffHomeScreen")
    }
}

/// The filters of the support list, as on the web page support/Conversations.tsx.
struct SupportFilter: Equatable {
    /// "" for any outcome, else one of `outcomes`.
    var outcome = ""
    /// Only conversations with a thumbs-down.
    var downOnly = false

    static let outcomes = ["ok", "tool_timeout_recovered", "context_overflow", "agent_bug", "error"]

    func fetch(_ api: ApiClient) async throws -> [ConversationRow] {
        try await api.supportConversations(outcome: outcome.isEmpty ? nil : outcome, feedback: downOnly ? "down" : nil, limit: 30)
    }
}

/// The support list with its filters; a changed filter loads at once and then polls.
struct SupportSection: View {
    @Environment(AppModel.self) private var app
    @State private var filter: SupportFilter
    @State private var conversations = Load<[ConversationRow]>()

    init(filter: SupportFilter = SupportFilter()) { _filter = State(initialValue: filter) }

    var body: some View {
        let filter = filter
        SupportHome(conversations: conversations, filter: $filter)
            .load($conversations, id: filter, poll: pollInterval) { try await filter.fetch(app.api) }
    }
}

struct OperationsSection: View {
    @Environment(AppModel.self) private var app
    @State private var services = Load<[Service]>()
    @State private var queues = Load<[Queue]>()

    var body: some View {
        OperationsHome(services: services, queues: queues)
            .load($services, id: 0, poll: pollInterval) { try await app.api.opsServices() }
            .load($queues, id: 0, poll: pollInterval) { try await app.api.opsQueues() }
    }
}

struct ComplianceSection: View {
    @Environment(AppModel.self) private var app
    @State private var holds = Load<[Hold]>()

    var body: some View {
        ComplianceHome(holds: holds)
            .load($holds, id: 0, poll: pollInterval) { try await app.api.holds() }
    }
}
