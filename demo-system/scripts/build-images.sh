#!/usr/bin/env bash
# Build the three images (fakeco-services:dev, fakeco-web:dev, fakeco-browser-loadgen:dev) and save them to demo-system/.build/fakeco-images.tar.gz,
# for a cluster without a registry (scripts/deploy-to-box.sh imports that file into k3s).
# DOCKER="sudo docker" when your user may not use the Docker socket.
set -euo pipefail
cd "$(dirname "$0")/.."
DOCKER=${DOCKER:-docker}
python3 scripts/render_services.py
$DOCKER build -q -t fakeco-services:dev services
$DOCKER build -q -t fakeco-web:dev web
$DOCKER build -q -t fakeco-browser-loadgen:dev browser-loadgen
mkdir -p .build
$DOCKER save fakeco-services:dev fakeco-web:dev fakeco-browser-loadgen:dev | gzip -1 > .build/fakeco-images.tar.gz
ls -lh .build/fakeco-images.tar.gz
