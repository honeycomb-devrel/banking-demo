# FakeCo Securities: iOS app

A native iOS client of the demo broker, next to the web app in `../web` and the Android app in `../android`. SwiftUI
(iOS 17, Observation), URLSession and Codable. It speaks the public API of `../SPEC.md` section 3 and sends OpenTelemetry
traces and logs to the demo collector with [opentelemetry-swift](https://github.com/open-telemetry/opentelemetry-swift)
2.6.0 and its core package [opentelemetry-swift-core](https://github.com/open-telemetry/opentelemetry-swift-core) 2.6.0.

## Build

On a Mac with Xcode 16.3 or newer (tested with 16.4, 26.1.1 and 27.3):

```sh
open FakeCo.xcodeproj           # or, from the command line:
scripts/test.sh                 # build, then run the unit tests in the iPhone 17 simulator
```

`FakeCo.xcodeproj/project.xcworkspace/xcshareddata/swiftpm/Package.resolved` pins the dependencies of
opentelemetry-swift to versions that build with Swift 6.1 (Xcode 16.3). Keep it that way: resolve with Xcode 16.4
(`DEVELOPER_DIR=/Applications/Xcode_16.4.app/Contents/Developer xcodebuild -resolvePackageDependencies ...` after
deleting `Package.resolved`) when you change a package, because newer Xcode versions pin releases of swift-log,
swift-protobuf, swift-crypto and others that need Swift 6.2, and Xcode 16 then shows "Missing package product" for
every OpenTelemetry product. opentelemetry-swift 2.6.0 requires grpc-swift exactly 1.27.6, which needs Swift 6.1, so
Xcode 16.0 to 16.2 cannot build the app.

If Xcode shows "Missing package product" after an earlier failed resolution: File > Packages > Reset Package Caches,
then File > Packages > Resolve Package Versions (or close Xcode and delete `~/Library/Developer/Xcode/DerivedData/FakeCo-*`).

`FakeCo.xcodeproj` is generated from `project.yml` by [XcodeGen](https://github.com/yonaskolb/XcodeGen)
(`brew install xcodegen && xcodegen generate`). Its sources are synced folders: a new file under `FakeCo/` or
`FakeCoTests/` is in the target without regenerating.

## Endpoints

| Setting | Default | Used for |
| --- | --- | --- |
| Server | `http://localhost:30080` | `<server>/api/...`. The Simulator shares the Mac's network, so `localhost:30080` is the web NodePort on the Mac (or a port forwarded to it). On a phone, use the Mac's or cluster's LAN address. |
| OTLP | empty, which means `<server>/otlp` | The exporters post to `<otlp>/v1/traces` and `/v1/logs` (OTLP/HTTP protobuf, gzip). The web pod's nginx forwards `/otlp/` to `otel-collector:4318`, the collector sends to Honeycomb. The app holds no Honeycomb key. |

Set the defaults at build time with `xcodebuild ... FAKECO_SERVER_URL=http://192.168.1.20:30080 FAKECO_OTLP_URL=...` (build
settings in `project.yml`, read through `Info.plist`), or at run time on the sign-in screen under "Server settings". API
calls use a new server at once; telemetry reads the OTLP endpoint at launch, so a changed endpoint applies after the app
restarts. Plain HTTP is allowed (`NSAllowsArbitraryLoads` in `Info.plist`) because the demo is served over HTTP.

## Telemetry

Started in `AppModel.live()` by `Telemetry/Telemetry.swift`, before the API client sends anything. If the collector is
not reachable the export fails quietly and the app is unaffected. The names are the Android app's
(`../android/README.md`), so one Honeycomb query covers both apps.

| What | Where it comes from | Shape |
| --- | --- | --- |
| Resource | `Telemetry.start`, on top of `ResourceExtension` (`DefaultResources`) | `service.name` `concierge-ios`, `service.version` (the app version, `0.2.0-demo`), `service.namespace` `fakeco-securities`, `deployment.environment.name` `demo`, `app.bundle.id`, plus the detectors' `device.model.identifier`, `device.id` (identifierForVendor), `os.type`, `os.name`, `os.version`, `os.description`, `telemetry.sdk.*` |
| Every span and log record | `Sessions` (`SessionSpanProcessor`, `SessionLogRecordProcessor`); the app's global-attribute processors reading `SessionStore.currentPerson` | `session.id` (and `session.previous_id` after a timeout: 30 min idle or 4 h); `app.persona.role` and `app.customer.id` or `app.staff.id` while someone is signed in; `app.screen.name` (the screen on top) |
| Sessions | `Sessions` (`SessionEventInstrumentation`) | `session.start` and `session.end` events |
| App start | the app (`AppLifecycle` in `Telemetry.swift`; the SDK has none) | `AppStart` span, `start.type` cold (from process start to the first active scene) or warm (from foreground to active) |
| Lifecycle | the app (`AppLifecycle`) | `device.app.lifecycle` events with `ios.app.state` active, inactive, background, foreground, terminate (OpenTelemetry semantic conventions); queued telemetry is flushed on background |
| Screens | `.telemetryScreen(_:)` | `Appeared` and `Disappeared` spans with `app.screen.name` `SignInScreen`, `CustomerHomeScreen`, `ChatScreen`, `StaffHomeScreen` |
| API calls | `URLSessionInstrumentation` (method swizzling, stable HTTP conventions); `NetworkStatus` | One CLIENT span per `/api` call, named after the method (`GET`, `POST`) as on Android, with `url.full`, `http.request.method`, `http.response.status_code`, `network.connection.type`; W3C `traceparent` on the request, so `concierge-api`'s server span is its child. Requests carry `x-app-version`. The exporters' own uploads are not traced. |
| Chat send | `ApiClient.chat` (`ChatCallTag`) and the instrumentation callbacks in `Telemetry.swift` | `app.chat.chip` on the `POST` span of `/api/chat`; log records `chat message sent`, then `chat reply complete` or `chat request failed: <error>` (ERROR) in that span's trace |
| Sign-in | `AppModel.signIn` | `app.sign_in` event after a successful sign-in (it carries the new persona); WARN log record `sign in failed: <error code>` on failure |
| Thumbs up or down | `Screens/Chat/ChatModel.swift` with `Telemetry/UserFeedback.swift`, after `POST /api/messages/{id}/feedback` succeeds | `gen_ai.evaluation.result` event with `gen_ai.evaluation.name` `user_feedback`, `gen_ai.evaluation.score.label` up/down, `gen_ai.evaluation.score.value` 1/0, `gen_ai.conversation.id` and `app.feedback.tapped_at_unix_nano`; in the trace of the rated answer and stamped at the end of its client span when this app session fetched it. Never `gen_ai.operation.name`. |
| Network changes | the app (`NetworkChanges`, NWPathMonitor) | `network.change` events with `network.status` available/lost and `network.connection.type` |
| Crashes, hangs | `MetricKitInstrumentation` | MetricKit diagnostics (crash, hang, CPU and disk-write exceptions) as log records, and the daily `MXMetricPayload` span, on a device at the next launch. MetricKit does not deliver in the Simulator (Xcode: Debug > Simulate MetricKit Payloads). |
| Instruments | `SignPostIntegration` (`OSSignposterIntegration`) | Every span is also an os_signpost interval, visible in Instruments |

### Why these instrumentations

- opentelemetry-swift has no separate contrib repository: its contrib code (for example `BaggagePropagationProcessor`) is in
  opentelemetry-swift itself. The products above are the released ones that fit an iOS app; the others are exporters
  for other backends, shims and a baggage processor the app does not need.
- Crash reporting: the KSCrash-based `Crash` product is only on opentelemetry-swift main, not in 2.6.0, so the app uses
  the released MetricKit instrumentation for crashes and hangs. Switch when a release includes `Crash`.
- No OTel metrics: the Android contract has none, and MetricKit already covers launch time, hangs and resource use.
- In the Simulator `network.connection.type` is `unavailable`: `NetworkStatus` only knows Wi-Fi and cellular, and the
  Simulator uses the Mac's wired interface. On a phone it is `wifi` or `cell`.

The end-to-end check in `scripts/e2e/` runs a scenario in the Simulator against the demo services and a local
collector and checks this table.

## Layout of the code

- `FakeCo/App/`: `FakeCoApp.swift` (entry point and `RootView`, the navigation), `AppModel.swift` (shared objects,
  navigation, sign-in), `AppSettings.swift` (server and OTLP endpoints).
- `FakeCo/API/`: `Models.swift` (the API types and chat cards), `ApiClient.swift` (async functions over URLSession),
  `SessionStore.swift` (token and person).
- `FakeCo/Telemetry/`: `Telemetry.swift` (SDK setup, instrumentation, persona attributes, `event()` and `log()`),
  `UserFeedback.swift`, `ScreenTracking.swift` (`.telemetryScreen(_:)`).
- `FakeCo/UI/`: `Theme.swift` (the web palette), `Common.swift` (formatting, `.load(...)`, top bar, error box), `Donut.swift`.
- `FakeCo/Screens/<screen>/`: one folder per screen.
- `FakeCoTests/`: unit tests; `StubServer.swift` answers API calls without a server.

## Accessibility identifiers

The end-to-end scenario (`scripts/e2e/`) finds controls by these identifiers; keep them when changing a screen.

| Identifier | Control |
| --- | --- |
| `persona.<id>` | Sign-in: the row or button that signs in as that person, for example `persona.CUS-0001`, `persona.OPS-kai` |
| `signin.serverSettings` | Sign-in: opens Server settings |
| `settings.server`, `settings.otlp`, `settings.save` | Server settings: the two fields and Save |
| `home.openChat` | Customer home: opens a new Concierge chat |
| `chat.input`, `chat.send` | Chat: the message box and Send |
| `chat.chip` | Chat: every prompt chip (its label is the chip text, for example "Show my portfolio") |
| `chat.thumbsUp`, `chat.thumbsDown` | Chat: feedback buttons of an assistant message |
| `chat.assistantMessage` | Chat: an assistant message bubble |
| `topbar.switchPerson` | Every signed-in screen: "Switch person" |
| `staff.home` | Staff home: its root view |
