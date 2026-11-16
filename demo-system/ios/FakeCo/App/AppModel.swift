import Foundation
import Observation
import OpenTelemetryApi

/// The shared objects every screen uses (Android: FakeCoApp plus MainActivity's Navigator). Screens get it from the
/// environment: `@Environment(AppModel.self) private var app`.
@MainActor
@Observable
final class AppModel {
    let settings: AppSettings
    let session: SessionStore
    let api: ApiClient

    /// The screens pushed on the home screen. Home itself follows `session.person`: sign-in when nil, else the home of
    /// the person's role.
    var path: [Route] = []

    enum Route: Hashable {
        /// The Concierge chat; nil opens a new conversation.
        case chat(conversationId: String?)
    }

    init(settings: AppSettings, session: SessionStore, api: ApiClient) {
        self.settings = settings
        self.session = session
        self.api = api
        api.onUnauthorized = { [weak self] in self?.signOut() }
    }

    /// The app's objects, with telemetry started first (before the API client sends anything), as on Android.
    static func live() -> AppModel {
        let settings = AppSettings()
        let session = SessionStore()
        // Unit tests start telemetry with in-memory exporters themselves.
        if ProcessInfo.processInfo.environment["XCTestConfigurationFilePath"] == nil {
            Telemetry.start(otlpURL: settings.otlpURL, currentPersona: { session.currentPerson })
        }
        let api = ApiClient(settings: settings, session: session, appVersion: Telemetry.appVersion)
        return AppModel(settings: settings, session: session, api: api)
    }

    // MARK: Navigation

    func showChat(conversationId: String? = nil) { path.append(.chat(conversationId: conversationId)) }

    func back() { if !path.isEmpty { path.removeLast() } }

    /// "Switch person": forget the token and go back to sign-in.
    func signOut() {
        path = []
        session.clear()
    }

    // MARK: Sign-in

    /// Signs in as `userId` and returns the person, with account_id for a customer (Android: SignInLogic.signIn).
    ///
    /// The token is stored before GET /api/me, which needs it; when /api/me fails the person from the login response is
    /// kept, as in the web app. Emits app.sign_in after success (it carries the new persona), or logs WARN
    /// "sign in failed: <code>" and rethrows.
    @discardableResult
    func signIn(userId: String) async throws -> Person {
        let person: Person
        do {
            let res = try await api.login(userId: userId)
            session.set(token: res.token, person: res.user)
            if let me = try? await api.me() {
                session.set(token: res.token, person: me)
                person = me
            } else {
                person = res.user
            }
        } catch {
            if error is CancellationError { throw error }
            Telemetry.log(.warn, "sign in failed: \((error as? ApiError)?.code ?? String(describing: type(of: error)))")
            throw error
        }
        path = []
        Telemetry.event("app.sign_in")
        return person
    }
}
