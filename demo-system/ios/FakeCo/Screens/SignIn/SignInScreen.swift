import SwiftUI

/// Placeholder: the sign-in helper thread replaces this with the full screen (Android: ui/signin/).
struct SignInScreen: View {
    @Environment(AppModel.self) private var app
    @State private var error: String?

    var body: some View {
        VStack(spacing: 16) {
            Text("FakeCo Securities").font(.title.bold())
            Button("Sign in as CUS-0001") {
                Task {
                    do { try await app.signIn(userId: "CUS-0001") } catch { self.error = error.localizedDescription }
                }
            }
            .accessibilityIdentifier("persona.CUS-0001")
            ErrorBox(message: error)
        }
        .padding()
        .telemetryScreen("SignInScreen")
    }
}
