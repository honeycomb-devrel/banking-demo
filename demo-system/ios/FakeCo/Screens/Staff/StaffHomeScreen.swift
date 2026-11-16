import SwiftUI

/// Placeholder: the staff-home helper thread replaces this with the full screen (Android: ui/staff/).
struct StaffHomeScreen: View {
    let person: Person

    var body: some View {
        Text(Theme.roleLabel(person.role))
            .appTopBar("Home", person: person)
            .telemetryScreen("StaffHomeScreen")
    }
}
