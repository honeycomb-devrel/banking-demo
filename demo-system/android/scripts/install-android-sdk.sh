#!/usr/bin/env bash
# Installs what ./gradlew assembleDebug needs on a Linux machine without Android Studio
# (for example an Amp orb): a JDK 21, the Android command-line tools, platform 37,
# build-tools 37 and platform-tools. Writes local.properties with sdk.dir.
# Usage: demo-system/android/scripts/install-android-sdk.sh   (ANDROID_HOME defaults to ~/android-sdk)
set -euo pipefail
cd "$(dirname "$0")/.."
ANDROID_HOME=${ANDROID_HOME:-$HOME/android-sdk}
CMDLINE_TOOLS=commandlinetools-linux-16111833_latest.zip

if ! command -v java >/dev/null; then
  sudo apt-get update -qq
  sudo apt-get install -y -qq openjdk-21-jdk-headless unzip
fi

if [ ! -x "$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" ]; then
  tmp=$(mktemp -d)
  curl -sSLo "$tmp/clt.zip" "https://dl.google.com/android/repository/$CMDLINE_TOOLS"
  unzip -q "$tmp/clt.zip" -d "$tmp"
  mkdir -p "$ANDROID_HOME/cmdline-tools"
  rm -rf "$ANDROID_HOME/cmdline-tools/latest"
  mv "$tmp/cmdline-tools" "$ANDROID_HOME/cmdline-tools/latest"
  rm -rf "$tmp"
fi

sdkmanager="$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager"
yes | "$sdkmanager" --licenses >/dev/null 2>&1 || true
"$sdkmanager" --install "platforms;android-37.0" "build-tools;37.0.0" "platform-tools" >/dev/null

echo "sdk.dir=$ANDROID_HOME" > local.properties
echo "Android SDK ready in $ANDROID_HOME; run ./gradlew assembleDebug in $(pwd)"
