# FakeCo Securities: iOS app

A native iOS client of the demo broker, next to the web app in `../web` and the Android app in `../android`. SwiftUI
(iOS 17, Observation), URLSession and Codable. It speaks the public API of `../SPEC.md` section 3 and sends OpenTelemetry
traces and logs to the demo collector with [opentelemetry-swift](https://github.com/open-telemetry/opentelemetry-swift)
2.6.0 and its core package [opentelemetry-swift-core](https://github.com/open-telemetry/opentelemetry-swift-core) 2.6.0.

## Build

On a Mac with Xcode 26 or newer:

```sh
open FakeCo.xcodeproj           # or, from the command line:
scripts/test.sh                 # build, then run the unit tests in the iPhone 17 simulator
```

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

(The full table is filled in as the screens land.)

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
