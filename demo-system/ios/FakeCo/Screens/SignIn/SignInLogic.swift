// The parts of the sign-in screen that do not draw: grouping, search and the URL checks (Android: SignInLogic.kt).
// Signing in itself is AppModel.signIn(userId:).
import Foundation

/// The staff sections in screen order, as in the web app.
let staffRoles: [Role] = [.support, .operations, .compliance]

/// One staff section of the sign-in screen.
struct StaffSection: Equatable {
    var role: Role
    var people: [Person]
}

/// Staff by role in `staffRoles` order, each in server order. Roles without anyone are left out.
func staffByRole(_ staff: [Person]) -> [StaffSection] {
    let byRole = Dictionary(grouping: staff, by: \.role)
    return staffRoles.compactMap { role in byRole[role].map { StaffSection(role: role, people: $0) } }
}

/// The customers whose name, id, email or note contains `query`, ignoring case. A blank query matches all.
func filterCustomers(_ customers: [Person], query: String) -> [Person] {
    let needle = query.trimmingCharacters(in: .whitespacesAndNewlines)
    if needle.isEmpty { return customers }
    return customers.filter { c in [c.name, c.id, c.email, c.note].contains { $0.localizedCaseInsensitiveContains(needle) } }
}

/// Why `url` cannot be a server or OTLP address, or nil when it can. Blank is allowed (it means the default). The same
/// test as ApiClient: an http or https URL with a host.
func urlProblem(_ url: String) -> String? {
    let u = url.trimmingCharacters(in: .whitespacesAndNewlines)
    if u.isEmpty { return nil }
    if let parsed = URL(string: u), let scheme = parsed.scheme?.lowercased(), ["http", "https"].contains(scheme),
       let host = parsed.host, !host.isEmpty {
        return nil
    }
    return "Enter an http:// or https:// address, for example http://192.168.1.20:30080"
}

/// The OTLP base URL `AppSettings` will give for these entries: the override, or <server>/otlp.
func effectiveOtlpURL(server: String, otlpOverride: String, defaultServer: String) -> String {
    AppSettings.clean(otlpOverride).nonEmpty ?? "\(AppSettings.clean(server).nonEmpty ?? AppSettings.clean(defaultServer))/otlp"
}
