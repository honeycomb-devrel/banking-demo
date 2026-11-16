import Foundation

/// Where the app sends API calls and telemetry, as in the Android app (AppSettings.kt). The defaults come from the
/// build settings FAKECO_SERVER_URL and FAKECO_OTLP_URL (Info.plist); the sign-in screen can change them at run time.
///
/// - `serverURL`: the web pod, for example http://localhost:30080 in the Simulator. API calls go to <serverURL>/api/...
/// - `otlpURL`: the OTLP/HTTP base; the exporters add /v1/traces and /v1/logs. Without an override it is
///   <serverURL>/otlp, which the web pod's nginx forwards to otel-collector:4318.
///
/// The API client reads `serverURL` on every call. Telemetry reads `otlpURL` once at launch, so a changed OTLP
/// endpoint applies after the app restarts.
final class AppSettings: @unchecked Sendable {
    private let defaults: UserDefaults
    let defaultServerURL: String
    let defaultOtlpURL: String

    init(defaults: UserDefaults = .standard, bundle: Bundle = .main) {
        self.defaults = defaults
        defaultServerURL = Self.clean(bundle.object(forInfoDictionaryKey: "FakeCoServerURL") as? String).nonEmpty ?? "http://localhost:30080"
        defaultOtlpURL = Self.clean(bundle.object(forInfoDictionaryKey: "FakeCoOtlpURL") as? String)
    }

    var serverURL: String {
        get { Self.clean(defaults.string(forKey: Keys.server)).nonEmpty ?? defaultServerURL }
        set { defaults.set(Self.clean(newValue), forKey: Keys.server) }
    }

    /// Empty means "<serverURL>/otlp".
    var otlpOverride: String {
        get { Self.clean(defaults.string(forKey: Keys.otlp) ?? defaultOtlpURL) }
        set { defaults.set(Self.clean(newValue), forKey: Keys.otlp) }
    }

    var otlpURL: String { otlpOverride.nonEmpty ?? "\(serverURL)/otlp" }

    static func clean(_ url: String?) -> String {
        var s = (url ?? "").trimmingCharacters(in: .whitespacesAndNewlines)
        while s.hasSuffix("/") { s.removeLast() }
        return s
    }

    private enum Keys {
        static let server = "fakeco.server_url"
        static let otlp = "fakeco.otlp_url"
    }
}

extension String {
    /// Nil when empty, so `a.nonEmpty ?? b` picks the first non-empty string.
    var nonEmpty: String? { isEmpty ? nil : self }
}
