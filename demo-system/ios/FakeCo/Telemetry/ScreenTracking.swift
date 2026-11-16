import SwiftUI

extension View {
    /// Marks this view as a screen for telemetry: app.screen.name on every span and log record while it is on top, and
    /// `Appeared` and `Disappeared` spans. Use the names of the contract: SignInScreen, CustomerHomeScreen, ChatScreen,
    /// StaffHomeScreen.
    func telemetryScreen(_ name: String) -> some View {
        onAppear { Telemetry.screenAppeared(name) }
            .onDisappear { Telemetry.screenDisappeared(name) }
    }
}
