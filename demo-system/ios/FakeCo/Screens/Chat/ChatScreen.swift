import SwiftUI

/// Placeholder: the chat helper thread replaces this with the full screen (Android: ui/chat/).
struct ChatScreen: View {
    @Environment(AppModel.self) private var app
    let conversationId: String?

    var body: some View {
        Text("Concierge")
            .appTopBar("Concierge", person: app.session.person)
            .telemetryScreen("ChatScreen")
    }
}
