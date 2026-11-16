import SwiftUI

@main
struct FakeCoApp: App {
    @State private var app = AppModel.live()

    var body: some Scene {
        WindowGroup {
            RootView()
                .environment(app)
                .tint(Theme.primary)
        }
    }
}

/// Sign-in, or the home of the signed-in person's role with the chat pushed on it (Android: MainActivity).
struct RootView: View {
    @Environment(AppModel.self) private var app

    var body: some View {
        @Bindable var app = app
        if let person = app.session.person {
            NavigationStack(path: $app.path) {
                Group {
                    if person.role == .customer {
                        CustomerHomeScreen(person: person)
                    } else {
                        StaffHomeScreen(person: person)
                    }
                }
                .navigationDestination(for: AppModel.Route.self) { route in
                    switch route {
                    case let .chat(conversationId):
                        ChatScreen(conversationId: conversationId)
                    }
                }
            }
            .id(person.id) // a new person starts from a fresh home screen
        } else {
            SignInScreen()
        }
    }
}
