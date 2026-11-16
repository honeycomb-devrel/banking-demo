import SwiftUI
import XCTest
@testable import FakeCo

/// Renders the sign-in screen and the server settings, light and dark, in a window of the test host (as
/// SignInScreenshotTest.kt). Writes SignIn_<state>_<light|dark>.png when FAKECO_SHOTS_DIR is set, for example
/// `TEST_RUNNER_FAKECO_SHOTS_DIR=/tmp/shots scripts/test.sh -only-testing:FakeCoTests/SignInScreenshotTests`.
@MainActor
final class SignInScreenshotTests: XCTestCase {
    private let server = "http://localhost:30080"

    private func screen(_ load: Load<Personas> = Load(data: SignInSamples.personas, loading: false), query: String = "",
                        busyId: String? = nil, signInError: String? = nil) -> some View {
        SignInContent(personas: load, query: .constant(query), busyId: busyId, signInError: signInError, serverURL: server,
                      onPick: { _ in }, onRetry: {}, onOpenSettings: {})
    }

    private func settings(otlpOverride: String = "") -> some View {
        ServerSettingsSheet(serverURL: server, otlpOverride: otlpOverride, defaultServerURL: server,
                            activeOtlpURL: "\(server)/otlp", sessionId: "8f2c41d09a7be5f3c6d1e0a9b4f7c2d1",
                            onSave: { _, _ in }, onCancel: {})
    }

    private func shot(_ name: String, dark: Bool = false, _ view: some View) async throws {
        // A window of the test host's scene: a window without a scene draws nothing.
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.first as? UIWindowScene)
        let window = UIWindow(windowScene: scene)
        window.frame = CGRect(x: 0, y: 0, width: 402, height: 874)
        window.overrideUserInterfaceStyle = dark ? .dark : .light
        window.rootViewController = UIHostingController(rootView: view.tint(Theme.primary))
        window.makeKeyAndVisible()
        try await Task.sleep(for: .milliseconds(400)) // let the toolbar and lazy grids lay out
        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
            window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        window.isHidden = true
        let png = try XCTUnwrap(image.pngData())
        XCTAssertGreaterThan(png.count, 100_000, name) // not a blank window (about 31 kB)
        if let dir = ProcessInfo.processInfo.environment["FAKECO_SHOTS_DIR"] {
            try FileManager.default.createDirectory(atPath: dir, withIntermediateDirectories: true)
            try png.write(to: URL(fileURLWithPath: dir).appendingPathComponent("SignIn_\(name)_\(dark ? "dark" : "light").png"))
        }
    }

    func testLoaded() async throws {
        try await shot("loaded", screen())
        try await shot("loaded", dark: true, screen())
    }

    func testSearch() async throws {
        try await shot("search_whale", screen(query: "whale"))
        try await shot("no_match", dark: true, screen(query: "zebra"))
    }

    func testLoadError() async throws {
        let failed = Load<Personas>(error: "Could not connect to the server.", loading: false)
        try await shot("load_error", screen(failed))
        try await shot("load_error", dark: true, screen(failed))
    }

    func testSigningInAndFailed() async throws {
        try await shot("signing_in", screen(busyId: "OPS-kai"))
        try await shot("sign_in_failed", dark: true, screen(signInError: "Could not sign in as Kai Jensen: Could not connect to the server."))
    }

    func testSettings() async throws {
        try await shot("settings", settings())
        try await shot("settings", dark: true, settings())
        try await shot("settings_changed", settings(otlpOverride: "http://192.168.1.20:4318"))
        try await shot("settings_bad_url", settings(otlpOverride: "192.168.1.20:4318"))
    }
}
