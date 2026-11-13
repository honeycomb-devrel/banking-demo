# End-to-end telemetry check for the Android app

Runs the app on an Android emulator and checks that its telemetry reaches a collector and joins the backend traces,
against the contract in `../../README.md` (Telemetry).

```
Mac satellite                                   Linux orb
emulator --10.0.2.2:30080--> Mac localhost:30080 ==forwarded==> nginx :30080 (nginx.conf, = the web pod)
                                                                 /api/  -> concierge-api :9000 -> the other services
                                                                 /otlp/ -> otelcol-contrib :4318 <- the services' OTLP
                                                                           -> ~/fakeco-e2e/out/{traces,logs,metrics}.json
```

| File | Runs on | What |
| --- | --- | --- |
| `stack.sh` | orb | `setup` (Postgres, nginx, jq, otelcol-contrib, the services' venv), `up`, `clear`, `status`, `down`. Supervised with `amp orb service start` (`fakeco-e2e-*`). |
| `collector.yaml` | orb | OTLP/HTTP in, file exporters out. Nothing goes to Honeycomb. |
| `nginx.conf` | orb | The web pod's `/api/` and `/otlp/` locations on 30080, plus `/__e2e/app-debug.apk` for the Mac. |
| `mac-emulator.sh` | Mac | `setup` (JDK, SDK, arm64 image, AVD `fakeco`), `boot`, `install`, `signin`, `stop`. |
| `check.sh` | orb | Reads the collector output, prints the evidence and PASS/FAIL per check; exit status = failures. |

## Run

From an Amp thread on an orb: start the Mac with `mac_sidecar start` and `forward_ports: ["30080"]`, then

```sh
# orb, once
demo-system/android/scripts/e2e/stack.sh setup
demo-system/android/scripts/install-android-sdk.sh
demo-system/android/scripts/e2e/stack.sh up
# Mac (mac_shell), once
demo-system/android/scripts/e2e/mac-emulator.sh setup
demo-system/android/scripts/e2e/mac-emulator.sh boot      # about 20-30 min without hardware acceleration

# each check
(cd demo-system/android && ./gradlew assembleDebug)        # orb
demo-system/android/scripts/e2e/stack.sh clear             # orb: empty collector output
demo-system/android/scripts/e2e/mac-emulator.sh install    # Mac: fetches the orb's APK through :30080
demo-system/android/scripts/e2e/mac-emulator.sh signin     # Mac: start, tap "Sign in as CUS-0001", home, back
demo-system/android/scripts/e2e/check.sh                   # orb
```

The Mac satellite is a VM without nested virtualization (`sysctl kern.hv_support` is 0), so the emulator's Hypervisor
framework acceleration fails with `HVF error: HV_UNSUPPORTED`. `mac-emulator.sh boot` then starts it with
`-accel off -feature -HVF` (software CPU emulation): it works, but boots slowly and the app is slow. On a Mac with
hardware acceleration the same script boots in about a minute.
