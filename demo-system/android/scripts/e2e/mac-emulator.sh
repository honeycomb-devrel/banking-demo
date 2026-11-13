#!/usr/bin/env zsh
# Android emulator on the Mac satellite (Apple Silicon, arm64 system image). Runs on the Mac, not the orb.
#
#   mac-emulator.sh setup              JDK 21, SDK command-line tools, emulator, platform-tools, system image, AVD "fakeco-<tag>-<api>"
#   mac-emulator.sh boot               start the AVD headless and wait for sys.boot_completed (log: ~/fakeco-e2e/emulator.log)
#   mac-emulator.sh install [apk|url]  install the APK and clear its data (default: the orb's build, via the proxy)
#   mac-emulator.sh scenario           cold start; sign in as CUS-0001; chat chip "Show my portfolio"; thumbs up;
#                                      Switch person to OPS-kai; background/foreground; screenshots in ~/fakeco-e2e
#   mac-emulator.sh tap <regex> | shot <name>   one step by hand
#   mac-emulator.sh stop               kill the emulator
#
# The orb's port 30080 must be forwarded to the Mac (mac_sidecar start forward_ports ["30080"]); the emulator
# reaches the Mac's localhost as 10.0.2.2, the app's default server URL.
set -euo pipefail
export ANDROID_HOME=${ANDROID_HOME:-$HOME/android-sdk}
export ANDROID_AVD_HOME=${ANDROID_AVD_HOME:-$HOME/.android/avd}
# Without hardware acceleration (see boot) the full google_apis image of API 36 does not finish booting:
# system_server is restarted by its watchdog. The Automated Test Device image of API 34 is lighter and boots.
if [ "$(sysctl -n kern.hv_support)" = 1 ]; then API=${FAKECO_AVD_API:-36}; TAG=${FAKECO_AVD_TAG:-google_apis}
else API=${FAKECO_AVD_API:-34}; TAG=${FAKECO_AVD_TAG:-aosp_atd}; fi
IMAGE="system-images;android-$API;$TAG;arm64-v8a"
AVD=fakeco-$TAG-$API
PKG=com.fakeco.securities
STATE=$HOME/fakeco-e2e
CLT=commandlinetools-mac-15641748_latest.zip
mkdir -p "$STATE"

java_home() {
  if [ -d /opt/homebrew/opt/openjdk@21 ]; then echo /opt/homebrew/opt/openjdk@21/libexec/openjdk.jdk/Contents/Home; fi
}
export JAVA_HOME=${JAVA_HOME:-$(java_home)}
export PATH=$ANDROID_HOME/platform-tools:$ANDROID_HOME/emulator:$ANDROID_HOME/cmdline-tools/latest/bin:$PATH

adb_shell() { adb -e shell "$@"; }

# The view hierarchy, one node per line (Compose exposes texts and content descriptions to uiautomator).
dump_ui() { adb_shell uiautomator dump /sdcard/ui.xml >/dev/null 2>&1 || true; adb_shell cat /sdcard/ui.xml 2>/dev/null | tr '>' '\n'; }
# Bounds of the first node whose text or content-desc starts with the extended regex $1.
find_node() { dump_ui | grep -E "(text|content-desc)=\"$1" | grep -o 'bounds="[^"]*"' | head -1 || true; }
visible() { dump_ui | grep -oE '(text|content-desc)="[^"]+"' | sort -u | head -60; }
wait_for() {  # wait_for <regex> [seconds]: until a node matches; prints its bounds
  local deadline=$((SECONDS + ${2:-60})) b
  while [ $SECONDS -lt $deadline ]; do
    b=$(find_node "$1"); [ -n "$b" ] && { echo "$b"; return 0; }
    sleep 2
  done
  echo "\"$1\" not on screen after ${2:-60}s; visible:" >&2; visible >&2; shot "missing-${1//[^A-Za-z0-9]/_}" >&2; return 1
}
tap() {  # tap <regex> [seconds]: tap the centre of the first matching node
  local b n
  b=$(wait_for "$1" "${2:-60}") || return 1
  n=(${(s:,:)${${${b#bounds=\"\[}%\]\"}//\]\[/,}})
  adb_shell input tap $(( (n[1] + n[3]) / 2 )) $(( (n[2] + n[4]) / 2 ))
  echo "tapped \"$1\""
}
shot() { adb_shell screencap -p /sdcard/shot.png && adb -e pull /sdcard/shot.png "$STATE/$1.png" >/dev/null && echo "screenshot $STATE/$1.png"; }

case ${1:-} in
setup)
  [ -d /opt/homebrew/opt/openjdk@21 ] || brew install openjdk@21
  export JAVA_HOME=$(java_home)
  if [ ! -x "$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" ]; then
    tmp=$(mktemp -d)
    curl -sSLfo "$tmp/clt.zip" "https://dl.google.com/android/repository/$CLT"
    unzip -q "$tmp/clt.zip" -d "$tmp"
    mkdir -p "$ANDROID_HOME/cmdline-tools"
    mv "$tmp/cmdline-tools" "$ANDROID_HOME/cmdline-tools/latest"
    rm -rf "$tmp"
  fi
  yes | sdkmanager --licenses >/dev/null 2>&1 || true
  sdkmanager --install emulator platform-tools "$IMAGE" >/dev/null
  if ! avdmanager list avd -c | grep -qx $AVD; then
    echo no | avdmanager create avd -n $AVD -k "$IMAGE" -d pixel_7 --force
  fi
  # A small screen (cheaper to render in software), 4 cores, enough RAM; no audio or camera.
  cfg=$ANDROID_AVD_HOME/$AVD.avd/config.ini
  for kv in hw.ramSize=3072 hw.cpu.ncore=4 hw.lcd.width=720 hw.lcd.height=1440 hw.lcd.density=320 hw.audioInput=no hw.audioOutput=no hw.camera.back=none hw.camera.front=none hw.keyboard=yes; do
    k=${kv%%=*}; sed -i '' "/^$k *=/d" "$cfg"; echo "$kv" >> "$cfg"
  done
  echo "emulator $(emulator -version 2>/dev/null | head -1)"
  echo "AVD $AVD ready ($IMAGE)"
  ;;
boot)
  if adb devices | grep -q '^emulator-.*device$'; then echo "emulator already running"; exit 0; fi
  # The Mac satellite is itself a VM without nested virtualization (sysctl kern.hv_support: 0), so the
  # Hypervisor framework fails (HVF error: HV_UNSUPPORTED). `-accel off` alone still passes -enable-hvf to
  # QEMU for arm64 images; `-feature -HVF` is what makes it fall back to TCG (software CPU emulation, slow).
  # ${=VAR} splits the flags (zsh); set FAKECO_EMULATOR_FLAGS to override.
  if [ "$(sysctl -n kern.hv_support)" = 1 ]; then default_flags=""; else default_flags="-accel off -feature -HVF"; fi
  nohup emulator -avd $AVD -no-window -no-audio -no-snapshot -no-boot-anim -gpu swiftshader_indirect \
    ${=FAKECO_EMULATOR_FLAGS-$default_flags} > "$STATE/emulator.log" 2>&1 &
  echo $! > "$STATE/emulator.pid"
  # No `adb wait-for-device`: it waits forever when the emulator exits at start (HVF error: HV_UNSUPPORTED).
  for i in {1..360}; do
    [ "$(adb_shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = 1 ] && { echo "booted after ~$((i * 5)) s"; break; }
    kill -0 "$(cat "$STATE/emulator.pid")" 2>/dev/null || { echo "emulator exited:"; tail -40 "$STATE/emulator.log"; exit 1; }
    sleep 5
  done
  [ "$(adb_shell getprop sys.boot_completed | tr -d '\r')" = 1 ] || { echo "not booted after 30 min"; tail -40 "$STATE/emulator.log"; exit 1; }
  adb_shell settings put global window_animation_scale 0
  adb_shell settings put global transition_animation_scale 0
  adb_shell settings put global animator_duration_scale 0
  adb_shell input keyevent 82   # dismiss the lock screen
  ;;
install)
  # Default: the APK the orb just built, served by the orb's proxy through the forwarded port.
  apk=${2:-http://localhost:30080/__e2e/app-debug.apk}
  if [[ $apk == http* ]]; then curl -sSLfo "$STATE/app-debug.apk" "$apk"; apk=$STATE/app-debug.apk; fi
  adb -e install -r -g "$apk"
  adb_shell pm clear $PKG >/dev/null
  echo "installed $(adb_shell dumpsys package $PKG | grep -m1 versionName | tr -d ' \r')"
  ;;
tap)
  tap "${2:?usage: mac-emulator.sh tap <regex> [seconds]}" "${3:-60}"
  ;;
shot)
  shot "${2:?usage: mac-emulator.sh shot <name>}"
  ;;
scenario)
  # The flow the check expects. Screenshots go to $STATE/<n>-<name>.png.
  # Reach the stack through the forwarded port first, so a failure says where it is.
  adb_shell "printf 'GET /healthz HTTP/1.0\\r\\n\\r\\n' | toybox nc -w 3 10.0.2.2 30080 | head -1" || true
  adb_shell am force-stop $PKG
  adb logcat -c
  adb_shell am start -W -n $PKG/.MainActivity
  # Sign in as CUS-0001: customers come after the staff, so filter the list, then tap the card.
  tap "Dana, CUS-0042" 180
  adb_shell input text CUS-0001
  sleep 2
  wait_for "CUS-0001 ·" 60
  shot 1-sign-in
  tap "CUS-0001 ·" 30
  wait_for "Ask the Concierge" 120
  sleep 3
  shot 2-customer-home
  # Concierge chat: the "Show my portfolio" chip, wait for the answer, thumbs up.
  tap "Ask the Concierge" 30
  tap "Show my portfolio" 60
  wait_for "Good answer" 240
  sleep 2
  tap "Good answer" 30
  sleep 3
  shot 3-chat-answer
  # Switch to the operations person OPS-kai.
  tap "Back" 30
  tap "Switch person" 60
  wait_for "Who are you today" 60
  tap "OPS-kai" 60
  sleep 15
  shot 4-ops-home
  # Background and foreground once (Paused/Stopped/Resumed with the staff persona), then give the batch
  # processors time to export.
  adb_shell input keyevent KEYCODE_HOME
  sleep 3
  adb_shell am start -n $PKG/.MainActivity >/dev/null
  sleep 20
  adb logcat -d -s fakeco.otel:* AndroidRuntime:E | tail -20
  ls -1 "$STATE"/[0-9]-*.png
  ;;
stop)
  adb -e emu kill 2>/dev/null || true
  [ -f "$STATE/emulator.pid" ] && kill "$(cat "$STATE/emulator.pid")" 2>/dev/null || true
  ;;
*)
  sed -n '2,13p' "$0"; exit 2 ;;
esac
