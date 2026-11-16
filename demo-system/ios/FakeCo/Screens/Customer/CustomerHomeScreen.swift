import SwiftUI

/// Placeholder: the customer-home helper thread replaces this with the full screen (Android: ui/customer/).
struct CustomerHomeScreen: View {
    @Environment(AppModel.self) private var app
    let person: Person

    var body: some View {
        VStack(spacing: 16) {
            Button("Ask the Concierge") { app.showChat() }
                .accessibilityIdentifier("home.openChat")
        }
        .appTopBar("Home", person: person)
        .telemetryScreen("CustomerHomeScreen")
    }
}
