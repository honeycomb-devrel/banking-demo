# FakeCo Securities: Android app

A native Android client of the demo broker, next to the web app in `../web`. Kotlin, Jetpack Compose (Material 3) in fragments,
OkHttp and kotlinx.serialization. It speaks the public API of `../SPEC.md` section 3, the same as the web app, and sends
OpenTelemetry traces and logs to the demo collector with the
[OpenTelemetry Android agent](https://github.com/open-telemetry/opentelemetry-android) (`io.opentelemetry.android:android-agent` 1.8.1).

## Build

```sh
scripts/install-android-sdk.sh     # once, on a machine without Android Studio: JDK 21, SDK platform 37, build-tools
./gradlew assembleDebug            # app/build/outputs/apk/debug/app-debug.apk
./gradlew testDebugUnitTest        # JVM unit tests
./gradlew recordRoborazziDebug     # JVM screenshot tests (Robolectric): app/build/outputs/roborazzi/*.png
```

Android Studio opens this directory as a project as well.

## Endpoints

| Setting | Default | Used for |
| --- | --- | --- |
| Server | `http://10.0.2.2:30080` | `<server>/api/...`. `10.0.2.2` is the host machine seen from the emulator; 30080 is the web NodePort. |
| OTLP | empty, which means `<server>/otlp` | The exporters post to `<otlp>/v1/traces`, `/v1/logs` and `/v1/metrics` (OTLP/HTTP protobuf, gzip). The web pod's nginx forwards `/otlp/` to `otel-collector:4318`, the collector sends to Honeycomb. |

Set the defaults at build time with `./gradlew assembleDebug -PfakecoServerUrl=http://192.168.1.20:30080 -PfakecoOtlpUrl=...`
(see `gradle.properties`), or at run time on the sign-in screen under "Server settings". API calls use a new server at once; telemetry
reads the OTLP endpoint at process start, so a changed endpoint applies after the app restarts. Plain HTTP is allowed
(`res/xml/network_security_config.xml`) because the demo is served over HTTP.

## Telemetry

Started in `FakeCoApp.onCreate` by `telemetry/Telemetry.kt`, before any OkHttp client is built. If the collector is not reachable the
export fails quietly and the app is unaffected. The table is the contract for the iOS app as well: use the same names there.

| What | Where it comes from | Shape |
| --- | --- | --- |
| Resource | `Telemetry.start` | `service.name` `concierge-android`, `service.version` (the app version, `0.2.0-demo`), `service.namespace` `fakeco-securities`, `deployment.environment.name` `demo`, plus the agent's `device.*`, `os.*`, `android.os.api_level`, `app.installation.id` |
| Every span and log record | agent session manager; `globalAttributesSupplier` reading `SessionStore.person` | `session.id`; `app.persona.role` and `app.customer.id` (with `app.customer.name`) or `app.staff.id` while someone is signed in (same as the web app); `app.screen.name` (the visible fragment or activity) |
| App start | agent startup instrumentation | `AppStart` span (`start.type` cold or warm) |
| Screens | agent activity and fragment instrumentation | `Created`, `Resumed`, `Paused`, ... spans per `MainActivity` and per screen fragment (`SignInFragment`, `CustomerHomeFragment`, `ChatFragment`, `StaffHomeFragment`) |
| Crashes, ANRs | agent crash and ANR instrumentation | `app.crash` and ANR events with the stack trace (the crash is sent at the next start if the process dies first) |
| Slow and frozen frames | agent slow-rendering instrumentation | `app.jank` events per screen with the frame count, period and threshold (polled every second) |
| Network changes | agent network instrumentation | `network.change` events; `network.connection.type` on spans |
| API calls | OpenTelemetry OkHttp instrumentation (ByteBuddy, build time) | One CLIENT span per call, named after the method (`GET`, `POST`) as in the real Concierge Android app, with `url.full`, `http.response.status_code`; W3C `traceparent` on the request, so `concierge-api`'s server span is its child. Requests carry `x-app-version`. |
| Chat send | `Telemetry.ChatAttributesExtractor` | `app.chat.chip` on the `POST` span of `/api/chat`; log records `chat message sent`, then `chat reply complete` or `chat request failed: <error>` (ERROR) in that span's trace |
| Sign-in | `ui/signin/SignInLogic.kt` | `app.sign_in` event after a successful sign-in (it carries the new persona); WARN log record `sign in failed: <error code>` on failure |
| Thumbs up or down | `ui/chat/UserFeedback.kt`, after `POST /api/messages/{id}/feedback` succeeds | `gen_ai.evaluation.result` event with `gen_ai.evaluation.name` `user_feedback`, `gen_ai.evaluation.score.label` up/down, `gen_ai.evaluation.score.value` 1/0, `gen_ai.conversation.id` and `app.feedback.tapped_at_unix_nano`; in the trace of the rated answer and stamped at the end of its client span when this app session fetched it, as the simulator does. Never `gen_ai.operation.name`. |

## Layout of the code

- `api/`: `Models.kt` (the API types and chat cards), `ApiClient.kt` (one OkHttp client; suspend functions), `SessionStore.kt` (token and person).
- `telemetry/Telemetry.kt`: agent setup, persona attributes, `event()` and `log()` helpers.
- `MainActivity.kt`: the one activity; screens are fragments (`ui/<screen>/`), navigation is `ui/Navigator.kt`.
- `ui/`: `Theme.kt` (the web palette), `Common.kt` (formatting, `rememberLoad`, top bar), `Donut.kt` (allocation chart).

## Mirroring on iOS

The iOS app should send the same telemetry through the same path, so one Honeycomb query covers both apps:

- Same endpoint rule: OTLP/HTTP to `<server>/otlp/v1/traces` and `/v1/logs`, overridable; the collector holds the Honeycomb key, the app holds none.
- Same resource: `service.name` `concierge-ios`, `service.namespace` `fakeco-securities`, `service.version` the app version, `deployment.environment.name` `demo`.
- Same attributes on every span and log record: `session.id`, `app.persona.role`, `app.customer.id` (with `app.customer.name`) or `app.staff.id`, `app.screen.name`.
- Same API spans: one CLIENT span per `/api` call with W3C `traceparent`, `app.chat.chip` on the chat call, the three chat log records, the `gen_ai.evaluation.result` user feedback record, and `x-app-version` on requests.
- The OpenTelemetry Swift SDK covers the rest: URLSession instrumentation for the API spans, the OTLP/HTTP exporters, and its app-start, lifecycle and network-status instrumentation where the Android agent has its own.
