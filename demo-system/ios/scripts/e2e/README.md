# End-to-end telemetry check for the iOS app

Runs a scenario in the iOS Simulator and checks that the app's telemetry reaches a collector and joins the backend
traces, against `../../README.md` (Telemetry) and `FakeCo/Telemetry/Telemetry.swift`.

```
Mac satellite                                   Linux orb
Simulator --localhost:30080--> Mac localhost:30080 ==forwarded==> nginx :30080 (= the web pod)
                                                                   /api/  -> concierge-api :9000 -> the other services
                                                                   /otlp/ -> otelcol-contrib :4318 <- the services' OTLP
                                                                             -> ~/fakeco-e2e/out/{traces,logs,metrics}.json
```

The backend half is the Android harness's, used as is: `demo-system/android/scripts/e2e/stack.sh` (Postgres, the
demo services, a local otelcol-contrib writing JSON files, nginx on 30080). Nothing goes to Honeycomb and no
Honeycomb key is needed.

| File | Runs on | What |
| --- | --- | --- |
| `../../FakeCoUITests/E2EScenarioUITests.swift` | Mac | The scenario as an XCUITest (scheme `FakeCoE2E`), driven by the accessibility identifiers of `../../README.md`. |
| `mac-simulator.sh` | Mac | `boot`, `scenario` (uninstall the app, run the UI test, export the screenshots to `~/fakeco-e2e/ios/shots`), `stop`. |
| `check.sh` | orb | Reads the collector output, prints the evidence and PASS/FAIL per check; exit status = failures. |

The scenario: cold start; sign in as CUS-0001; open the chat; tap the chip "Show my portfolio"; thumbs up on the
answer; Switch person; sign in as OPS-kai; background and foreground. A step whose control is missing fails the test,
and the scenario goes on with the steps it can still do.

## Run

From an Amp thread on an orb: start the Mac with `mac_sidecar start` and `forward_ports: ["30080"]`, then

```sh
# orb, once
demo-system/android/scripts/e2e/stack.sh setup
demo-system/android/scripts/e2e/stack.sh up

# each check
demo-system/android/scripts/e2e/stack.sh clear        # orb: empty collector output
demo-system/ios/scripts/e2e/mac-simulator.sh scenario # Mac: builds (first time about 5 min), runs about 1-2 min
demo-system/ios/scripts/e2e/check.sh                  # orb
```

`FAKECO_SIM` picks another simulator (default "iPhone 17", the newest iOS runtime that has it). Arguments after
`scenario` go to xcodebuild, for example `FAKECO_SERVER_URL=http://192.168.1.20:30080`.

The UI test target is in `project.yml`; after changing it, regenerate `FakeCo.xcodeproj` with
`brew install xcodegen && xcodegen generate`.
