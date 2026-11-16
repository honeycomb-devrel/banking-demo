#!/usr/bin/env zsh
# The iOS half of the end-to-end check: the scenario in the iOS Simulator, on a Mac with Xcode 26 or newer.
#
#   mac-simulator.sh boot        boot the simulator (FAKECO_SIM, default "iPhone 17", newest runtime)
#   mac-simulator.sh scenario    uninstall the app (no one signed in), then run FakeCoUITests (scheme FakeCoE2E):
#                                cold start; sign in as CUS-0001; open the chat; chip "Show my portfolio"; thumbs up;
#                                Switch person; sign in as OPS-kai; background and foreground.
#                                Result bundle and screenshots in ~/fakeco-e2e/ios/.
#   mac-simulator.sh stop        shut the simulator down
#
# The app's default server is http://localhost:30080, which the Simulator reaches as the Mac's localhost: the orb's
# port 30080 forwarded to the Mac (mac_sidecar start forward_ports ["30080"]), or the web NodePort on a Mac with the
# cluster. Extra arguments after "scenario" go to xcodebuild, for example FAKECO_SERVER_URL=http://10.0.0.5:30080.
set -euo pipefail
IOS_DIR=${0:A:h:h:h}
SIM=${FAKECO_SIM:-iPhone 17}
OUT=$HOME/fakeco-e2e/ios
BUNDLE=com.fakeco.securities
mkdir -p "$OUT"

# UDID of the device named $SIM on the newest iOS runtime that has one.
udid() {
  xcrun simctl list devices available -j | /usr/bin/python3 -c '
import json, sys, re
name = sys.argv[1]
runtimes = json.load(sys.stdin)["devices"]
def ver(r): return [int(x) for x in re.findall(r"\d+", r)]
for rt in sorted((r for r in runtimes if "iOS" in r), key=ver, reverse=True):
    for d in runtimes[rt]:
        if d["name"] == name:
            print(d["udid"]); sys.exit(0)
sys.exit("no available simulator named " + name)' "$SIM"
}

boot() {
  local id=$(udid)
  xcrun simctl boot "$id" 2>/dev/null || true
  xcrun simctl bootstatus "$id" -b >/dev/null
  echo "$SIM booted: $id"
}

case ${1:-} in
boot)
  boot
  ;;
scenario)
  shift
  boot
  id=$(udid)
  curl -sf -o /dev/null http://localhost:30080/api/config \
    || echo "warning: http://localhost:30080/api/config does not answer; is the orb's port 30080 forwarded?"
  xcrun simctl uninstall "$id" "$BUNDLE" 2>/dev/null || true
  rm -rf "$OUT/scenario.xcresult" "$OUT/shots"
  cd "$IOS_DIR"
  set +e
  xcodebuild test -project FakeCo.xcodeproj -scheme FakeCoE2E -destination "id=$id" \
    -clonedSourcePackagesDirPath ~/fakeco-spm -derivedDataPath ~/fakeco-dd \
    -resultBundlePath "$OUT/scenario.xcresult" "$@" 2>&1 | tee "$OUT/xcodebuild.log" \
    | grep -E '^E2E |error:|failed|passed|\*\* TEST|Test Case|XCTAssert|XCTFail'
  rc=${pipestatus[1]}
  set -e
  # The test's screenshots as shots/NN-step.png.
  rm -rf "$OUT/attachments" && mkdir -p "$OUT/shots"
  if xcrun xcresulttool export attachments --path "$OUT/scenario.xcresult" --output-path "$OUT/attachments" >/dev/null 2>&1; then
    /usr/bin/python3 -c '
import json, shutil, sys
src, dst = sys.argv[1:]
for test in json.load(open(src + "/manifest.json")):
    for a in test["attachments"]:
        if a["exportedFileName"].endswith(".png"):
            shutil.copy(src + "/" + a["exportedFileName"], dst + "/" + a["suggestedHumanReadableName"].split("_0_")[0] + ".png")' \
      "$OUT/attachments" "$OUT/shots"
    echo "screenshots: $(ls "$OUT/shots" | tr '\n' ' ')in $OUT/shots"
  fi
  echo "xcodebuild exit $rc; log $OUT/xcodebuild.log"
  exit $rc
  ;;
stop)
  xcrun simctl shutdown "$(udid)" 2>/dev/null || true
  echo stopped
  ;;
*)
  sed -n '2,14p' "$0"; exit 2 ;;
esac
