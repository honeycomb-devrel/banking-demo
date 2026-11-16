#!/usr/bin/env zsh
# Builds the app and runs the unit tests in the iOS Simulator (on a Mac with Xcode 26 or newer).
#   scripts/test.sh                      iPhone 17 simulator
#   FAKECO_SIM="iPhone 17 Pro" scripts/test.sh
# Packages are resolved into ~/fakeco-spm and builds go to ~/fakeco-dd, so repeated runs are quick.
set -euo pipefail
cd "$(dirname "$0")/.."
xcodebuild test -project FakeCo.xcodeproj -scheme FakeCo \
  -destination "platform=iOS Simulator,name=${FAKECO_SIM:-iPhone 17}" \
  -clonedSourcePackagesDirPath ~/fakeco-spm -derivedDataPath ~/fakeco-dd "$@"
