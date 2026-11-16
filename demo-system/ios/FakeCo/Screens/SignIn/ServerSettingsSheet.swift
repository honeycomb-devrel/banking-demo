import SwiftUI

/// Edits the server and the OTLP override (AppSettings) and shows what telemetry uses now (Android:
/// ServerSettingsDialog.kt).
///
/// - serverURL, otlpOverride: the saved values the fields start from.
/// - defaultServerURL: what an empty server field means (the build default).
/// - activeOtlpURL: the OTLP base telemetry was started with (Telemetry.otlpURL); empty when telemetry is off.
/// - sessionId: the telemetry session; empty when telemetry is off.
/// - onSave: gets the trimmed fields; only called when both are empty or valid URLs.
struct ServerSettingsSheet: View {
    let defaultServerURL: String
    let activeOtlpURL: String
    let sessionId: String
    let onSave: (_ server: String, _ otlpOverride: String) -> Void
    let onCancel: () -> Void
    @State private var server: String
    @State private var otlp: String

    init(serverURL: String, otlpOverride: String, defaultServerURL: String, activeOtlpURL: String, sessionId: String,
         onSave: @escaping (_ server: String, _ otlpOverride: String) -> Void, onCancel: @escaping () -> Void) {
        _server = State(initialValue: serverURL)
        _otlp = State(initialValue: otlpOverride)
        self.defaultServerURL = defaultServerURL
        self.activeOtlpURL = activeOtlpURL
        self.sessionId = sessionId
        self.onSave = onSave
        self.onCancel = onCancel
    }

    var body: some View {
        let serverProblem = urlProblem(server)
        let otlpProblem = urlProblem(otlp)
        let nextOtlp = effectiveOtlpURL(server: server, otlpOverride: otlp, defaultServer: defaultServerURL)
        let restartNeeded = serverProblem == nil && otlpProblem == nil && nextOtlp != activeOtlpURL
        NavigationStack {
            Form {
                Section {
                    urlField(defaultServerURL, text: $server, id: "settings.server")
                } header: {
                    Text("Server")
                } footer: {
                    hint(serverProblem ?? "API calls go to <server>/api. Empty means \(defaultServerURL).", problem: serverProblem != nil)
                }
                Section {
                    urlField("<server>/otlp", text: $otlp, id: "settings.otlp")
                } header: {
                    Text("OTLP endpoint")
                } footer: {
                    hint(otlpProblem ?? "Empty means \(effectiveOtlpURL(server: server, otlpOverride: "", defaultServer: defaultServerURL)). The app posts to /v1/traces and /v1/logs under it.",
                         problem: otlpProblem != nil)
                }
                Section {
                    LabeledContent("OTLP endpoint", value: activeOtlpURL.nonEmpty ?? "not started")
                    LabeledContent("Session", value: sessionId.nonEmpty ?? "telemetry is off")
                } header: {
                    Text("Telemetry now")
                } footer: {
                    Text(restartNeeded
                        ? "Telemetry keeps sending to \(activeOtlpURL.nonEmpty ?? "nowhere") until the app restarts; after that it sends to \(nextOtlp)."
                        : "A changed OTLP endpoint applies after the app restarts. A changed server applies at once.")
                        .foregroundStyle(restartNeeded ? Theme.primary : Theme.onSurfaceVariant)
                }
                .textSelection(.enabled)
            }
            .navigationTitle("Server settings")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel", action: onCancel) }
                ToolbarItem(placement: .confirmationAction) {
                    Button("Save") {
                        onSave(server.trimmingCharacters(in: .whitespacesAndNewlines), otlp.trimmingCharacters(in: .whitespacesAndNewlines))
                    }
                    .disabled(serverProblem != nil || otlpProblem != nil)
                    .accessibilityIdentifier("settings.save")
                }
            }
        }
    }

    private func urlField(_ placeholder: String, text: Binding<String>, id: String) -> some View {
        TextField(placeholder, text: text)
            .keyboardType(.URL)
            .textContentType(.URL)
            .textInputAutocapitalization(.never)
            .autocorrectionDisabled()
            .accessibilityIdentifier(id)
    }

    private func hint(_ text: String, problem: Bool) -> some View {
        Text(text).foregroundStyle(problem ? Theme.error : Theme.onSurfaceVariant)
    }
}

#if DEBUG
#Preview {
    ServerSettingsSheet(serverURL: "http://localhost:30080", otlpOverride: "", defaultServerURL: "http://localhost:30080",
                        activeOtlpURL: "http://localhost:30080/otlp", sessionId: "8f2c41d09a7be5f3c6d1e0a9b4f7c2d1",
                        onSave: { _, _ in }, onCancel: {})
}
#endif
