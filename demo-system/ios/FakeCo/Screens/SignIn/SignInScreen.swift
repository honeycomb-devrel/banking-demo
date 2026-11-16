// Persona sign-in: pick a person, get a token, go to their home screen; also the server settings (Android: ui/signin/,
// which matches demo-system/web/src/pages/SignIn.tsx).
import Sessions
import SwiftUI

/// The screen with its state. RootView shows the person's home once `AppModel.signIn` has set the session.
struct SignInScreen: View {
    @Environment(AppModel.self) private var app
    @State private var personas = Load<Personas>()
    /// Bumped by "Try again" and Save, which reload the list.
    @State private var reloads = 0
    @State private var query = ""
    @State private var busyId: String?
    @State private var signInError: String?
    @State private var showSettings = false

    var body: some View {
        SignInContent(
            personas: personas,
            query: $query,
            busyId: busyId,
            signInError: signInError,
            serverURL: app.settings.serverURL,
            onPick: pick,
            onRetry: { reloads += 1 },
            onOpenSettings: { showSettings = true }
        )
        .load($personas, id: reloads) { try await app.api.personas() }
        .sheet(isPresented: $showSettings) {
            ServerSettingsSheet(
                serverURL: app.settings.serverURL,
                otlpOverride: app.settings.otlpOverride,
                defaultServerURL: app.settings.defaultServerURL,
                activeOtlpURL: Telemetry.otlpURL,
                sessionId: Telemetry.otlpURL.isEmpty ? "" : SessionManagerProvider.getInstance().peekSession()?.id ?? "",
                onSave: { server, otlp in
                    let oldServer = app.settings.serverURL
                    app.settings.serverURL = server
                    app.settings.otlpOverride = otlp
                    showSettings = false
                    signInError = nil
                    // A new server starts a fresh load (no stale list from the old one).
                    if app.settings.serverURL != oldServer { personas = Load() }
                    reloads += 1
                },
                onCancel: { showSettings = false }
            )
        }
        .telemetryScreen("SignInScreen")
    }

    private func pick(_ p: Person) {
        busyId = p.id
        signInError = nil
        Task {
            do {
                try await app.signIn(userId: p.id)
            } catch is CancellationError {
            } catch {
                signInError = "Could not sign in as \(p.name): \(error.localizedDescription)"
            }
            busyId = nil
        }
    }
}

/// The persona picker, drawn from the state passed in, so previews and tests render it.
///
/// - busyId: the person a sign-in is running for; while set, every card is disabled.
/// - serverURL: shown with a load error, so a wrong address is easy to spot.
struct SignInContent: View {
    let personas: Load<Personas>
    @Binding var query: String
    let busyId: String?
    let signInError: String?
    let serverURL: String
    let onPick: (Person) -> Void
    let onRetry: () -> Void
    let onOpenSettings: () -> Void

    private let columns = [GridItem(.adaptive(minimum: 280), spacing: 10)]

    var body: some View {
        NavigationStack {
            ScrollView {
                VStack(alignment: .leading, spacing: 10) {
                    VStack(alignment: .leading, spacing: 4) {
                        Text("Who are you today?").font(.title2.bold())
                        Text("Pick a person to sign in. There are no passwords; this is a demo.")
                            .foregroundStyle(Theme.onSurfaceVariant)
                    }
                    .padding(.bottom, 6)
                    ErrorBox(message: signInError)
                    if let data = personas.data {
                        if let error = personas.error { ErrorBox(message: "Could not refresh the list: \(error)") }
                        sections(data)
                    } else if let error = personas.error {
                        LoadFailed(error: error, serverURL: serverURL, retrying: personas.loading, onRetry: onRetry, onOpenSettings: onOpenSettings)
                    } else {
                        LoadingView()
                    }
                }
                .padding(.horizontal, 16)
                .padding(.top, 8)
                .padding(.bottom, 24)
            }
            .scrollDismissesKeyboard(.interactively)
            .background(Theme.background)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                // Principal, not leading: iOS 26 puts a leading item in a glass capsule that cuts off the name.
                ToolbarItem(placement: .principal) {
                    HStack(spacing: 10) {
                        BrandMark()
                        Text("FakeCo Securities").font(.headline)
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Server settings", action: onOpenSettings)
                        .accessibilityIdentifier("signin.serverSettings")
                }
            }
        }
    }

    @ViewBuilder
    private func sections(_ data: Personas) -> some View {
        ForEach(staffByRole(data.staff), id: \.role) { section in
            SectionTitle(title: Theme.roleLabel(section.role))
            grid(section.people)
        }
        let customers = filterCustomers(data.customers, query: query)
        SectionTitle(title: "Account holders", count: "\(customers.count) of \(data.customers.count)")
        SearchField(query: $query)
        grid(customers)
        if customers.isEmpty {
            Text("Nobody matches “\(query.trimmingCharacters(in: .whitespacesAndNewlines))”.")
                .foregroundStyle(Theme.onSurfaceVariant)
                .padding(.vertical, 16)
        }
    }

    private func grid(_ people: [Person]) -> some View {
        LazyVGrid(columns: columns, spacing: 10) {
            ForEach(people) { p in PersonaCard(person: p, busyId: busyId, onPick: onPick) }
        }
    }
}

private struct BrandMark: View {
    var body: some View {
        Text("F")
            .font(.system(size: 15, weight: .bold))
            .foregroundStyle(.white)
            .frame(width: 28, height: 28)
            .background(Theme.primary, in: RoundedRectangle(cornerRadius: 7))
    }
}

private struct SectionTitle: View {
    let title: String
    var count: String?

    var body: some View {
        HStack(alignment: .firstTextBaseline, spacing: 10) {
            Text(title).font(.headline)
            if let count {
                Text(count).font(.caption).foregroundStyle(Theme.onSurfaceVariant)
            }
        }
        .padding(.top, 14)
    }
}

/// A label above the field, as on the web, so the example placeholder shows while it is empty.
private struct SearchField: View {
    @Binding var query: String
    private let label = "Search by name, ID or email"

    var body: some View {
        VStack(alignment: .leading, spacing: 4) {
            Text(label).font(.caption.weight(.medium)).foregroundStyle(Theme.onSurfaceVariant)
            HStack {
                TextField("Dana, CUS-0042, whale…", text: $query)
                    .textInputAutocapitalization(.never)
                    .autocorrectionDisabled()
                    .submitLabel(.search)
                    .accessibilityLabel(label)
                if !query.isEmpty {
                    Button("Clear") { query = "" }.font(.subheadline)
                }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: 8))
            .overlay(RoundedRectangle(cornerRadius: 8).stroke(Theme.outline))
        }
    }
}

/// The list did not load (often: the server is not reachable on first start).
private struct LoadFailed: View {
    let error: String
    let serverURL: String
    let retrying: Bool
    let onRetry: () -> Void
    let onOpenSettings: () -> Void

    var body: some View {
        VStack(alignment: .leading, spacing: 10) {
            ErrorBox(message: "Could not load the list of people: \(error)")
            Text("Server: \(serverURL)").font(.caption).foregroundStyle(Theme.onSurfaceVariant).textSelection(.enabled)
            HStack(spacing: 10) {
                Button("Try again", action: onRetry).buttonStyle(.borderedProminent).disabled(retrying)
                Button("Change server", action: onOpenSettings).buttonStyle(.bordered)
                if retrying { ProgressView() }
            }
        }
    }
}

/// One person: role stripe, avatar, name and "id · note".
private struct PersonaCard: View {
    let person: Person
    let busyId: String?
    let onPick: (Person) -> Void

    var body: some View {
        Button { onPick(person) } label: {
            HStack(spacing: 12) {
                Avatar(person: person, size: 36)
                VStack(alignment: .leading, spacing: 2) {
                    Text(person.name).fontWeight(.semibold).foregroundStyle(Theme.onSurface)
                    Text(person.note.isEmpty ? person.id : "\(person.id) · \(person.note)")
                        .font(.caption)
                        .foregroundStyle(Theme.onSurfaceVariant)
                }
                .lineLimit(1)
                Spacer(minLength: 0)
                if busyId == person.id { ProgressView() }
            }
            .padding(.horizontal, 12)
            .padding(.vertical, 10)
            .padding(.leading, 4)
            .frame(maxWidth: .infinity, alignment: .leading)
            .background(alignment: .leading) { Theme.roleColor(person.role).frame(width: 4) }
            .background(Theme.surface)
            .clipShape(RoundedRectangle(cornerRadius: 10))
            .overlay(RoundedRectangle(cornerRadius: 10).stroke(Theme.outline))
            .contentShape(RoundedRectangle(cornerRadius: 10))
        }
        .buttonStyle(.plain)
        .disabled(busyId != nil)
        .opacity(busyId != nil && busyId != person.id ? 0.55 : 1)
        .accessibilityIdentifier("persona.\(person.id)")
    }
}

#if DEBUG
#Preview("Loaded") {
    SignInContent(personas: Load(data: SignInSamples.personas, loading: false), query: .constant(""), busyId: nil,
                  signInError: nil, serverURL: "http://localhost:30080", onPick: { _ in }, onRetry: {}, onOpenSettings: {})
}

#Preview("Load error") {
    SignInContent(personas: Load(error: "Could not connect to the server.", loading: false), query: .constant(""), busyId: nil,
                  signInError: nil, serverURL: "http://localhost:30080", onPick: { _ in }, onRetry: {}, onOpenSettings: {})
}

/// Sample people for previews and screenshot tests, like SignInScreenshotTest.kt.
enum SignInSamples {
    static let personas = Personas(
        customers: (1...60).map { n in
            let first = ["Dana", "Marcus", "Priya", "Jordan", "Elena", "Tomás", "Aisha", "Wei"][n % 8]
            let last = ["Ruiz", "Okafor", "Shah", "Lindqvist", "Moreau", "Park", "Hassan"][n % 7]
            return Person(id: String(format: "CUS-%04d", n), role: .customer, name: "\(first) \(last)",
                          email: "\(first.lowercased()).\(last.lowercased())@example.com",
                          note: n >= 58 ? "Whale: \(100 + n) holdings" : "\(5 + n % 14) holdings")
        },
        staff: [
            Person(id: "CMP-lee", role: .compliance, name: "Lee Tran", note: "Compliance"),
            Person(id: "OPS-kai", role: .operations, name: "Kai Jensen", note: "Operations"),
            Person(id: "OPS-mia", role: .operations, name: "Mia Rossi", note: "Operations"),
            Person(id: "SUP-ava", role: .support, name: "Ava Chen", note: "Support"),
            Person(id: "SUP-ben", role: .support, name: "Ben Ortiz", note: "Support"),
        ]
    )
}
#endif
