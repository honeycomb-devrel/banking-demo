// Small pieces every screen uses: formatting, loading state, error box, avatar and the top bar (Android: ui/Common.kt).
import SwiftUI

/// How often lists refresh, as in the web app (hooks.ts POLL).
let pollInterval: Duration = .seconds(5)

private let usdFormat: NumberFormatter = {
    let f = NumberFormatter()
    f.numberStyle = .currency
    f.locale = Locale(identifier: "en_US")
    return f
}()

private let numFormat: NumberFormatter = {
    let f = NumberFormatter()
    f.numberStyle = .decimal
    f.locale = Locale(identifier: "en_US")
    f.maximumFractionDigits = 3
    return f
}()

func usd(_ n: Double?) -> String { n.flatMap { usdFormat.string(from: NSNumber(value: $0)) } ?? "–" }

func num(_ n: Double) -> String { numFormat.string(from: NSNumber(value: n)) ?? "\(n)" }

/// "just now", "5 min ago", "3 h ago" or "Nov 12 4:05 PM", like format.ts when().
func whenText(_ iso: String?, now: Date = Date()) -> String {
    guard let iso, !iso.isEmpty else { return "–" }
    guard let t = parseISO(iso) else { return iso }
    let s = Int(now.timeIntervalSince(t))
    if s < 60 { return "just now" }
    if s < 3600 { return "\(s / 60) min ago" }
    if s < 86400 { return "\(s / 3600) h ago" }
    let f = DateFormatter()
    f.locale = Locale(identifier: "en_US")
    f.dateFormat = "MMM d h:mm a"
    return f.string(from: t)
}

func parseISO(_ iso: String) -> Date? {
    let f = ISO8601DateFormatter()
    f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
    if let d = f.date(from: iso) { return d }
    f.formatOptions = [.withInternetDateTime]
    return f.date(from: iso)
}

/// The state of one API load. Keeps the last data while a reload runs or fails, like the web app's useApi.
struct Load<T> {
    var data: T?
    var error: String?
    var loading = true
}

extension View {
    /// Loads `fetch` into `state` when the view appears and when `id` changes, and again every `poll` when set. The
    /// task is cancelled when the view goes away.
    func load<T, ID: Equatable>(_ state: Binding<Load<T>>, id: ID, poll: Duration? = nil,
                                _ fetch: @escaping () async throws -> T) -> some View {
        task(id: id) {
            while !Task.isCancelled {
                state.wrappedValue.loading = true
                do {
                    let data = try await fetch()
                    state.wrappedValue = Load(data: data, error: nil, loading: false)
                } catch {
                    if Task.isCancelled { return }
                    state.wrappedValue.error = error.localizedDescription
                    state.wrappedValue.loading = false
                }
                guard let poll else { return }
                try? await Task.sleep(for: poll)
            }
        }
    }
}

struct ErrorBox: View {
    let message: String?

    var body: some View {
        if let message {
            Text(message)
                .foregroundStyle(Theme.error)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(12)
                .background(Theme.errorContainer, in: RoundedRectangle(cornerRadius: 8))
        }
    }
}

struct LoadingView: View {
    var body: some View {
        ProgressView().frame(maxWidth: .infinity).padding(24)
    }
}

/// Initials in a circle of the role's color.
struct Avatar: View {
    let person: Person
    var size: CGFloat = 40

    var body: some View {
        let initials = person.name.split(separator: " ").prefix(2).compactMap(\.first).map { String($0).uppercased() }.joined()
        Text(initials)
            .font(.system(size: size * 0.38, weight: .bold))
            .foregroundStyle(.white)
            .frame(width: size, height: size)
            .background(Theme.roleColor(person.role), in: Circle())
    }
}

/// A rounded card on the screen background, as the web app's .card.
struct CardBox<Content: View>: View {
    @ViewBuilder let content: Content

    var body: some View {
        VStack(alignment: .leading, spacing: 8) { content }
            .frame(maxWidth: .infinity, alignment: .leading)
            .padding(16)
            .background(Theme.surface, in: RoundedRectangle(cornerRadius: 12))
            .overlay(RoundedRectangle(cornerRadius: 12).stroke(Theme.outline))
    }
}

extension View {
    /// The navigation bar of a signed-in screen: the title, the signed-in person, and "Switch person", as in the web
    /// header.
    func appTopBar(_ title: String, person: Person?) -> some View {
        modifier(AppTopBar(title: title, person: person))
    }
}

private struct AppTopBar: ViewModifier {
    @Environment(AppModel.self) private var app
    let title: String
    let person: Person?

    func body(content: Content) -> some View {
        content
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .principal) {
                    VStack(spacing: 0) {
                        Text(title).font(.headline)
                        if let person {
                            Text("\(person.name) · \(Theme.roleLabel(person.role)) · \(person.id)")
                                .font(.caption)
                                .foregroundStyle(Theme.onSurfaceVariant)
                                .lineLimit(1)
                                .minimumScaleFactor(0.75)
                        }
                    }
                }
                ToolbarItem(placement: .topBarTrailing) {
                    Button("Switch person") { app.signOut() }
                        .accessibilityIdentifier("topbar.switchPerson")
                }
            }
    }
}
