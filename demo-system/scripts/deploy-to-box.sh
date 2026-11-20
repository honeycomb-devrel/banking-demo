#!/usr/bin/env bash
# Deploy the demo to the k3s cluster on an Amp Box:  demo-system/scripts/deploy-to-box.sh [namespace/box]   (default kenrimple/k8s-box)
# Run scripts/build-images.sh first. Pass --no-images to apply only the manifests (nothing in services/, web/ or browser-loadgen/ changed).
#
# What it does on the Box: imports the three images into k3s, applies k8s/ (namespace fakeco), makes an empty Secret `honeycomb` when there
# is none (so the collector starts; scripts/set-honeycomb-keys.sh fills it), and restarts the pods so that they run the new images.
# `amp boxes exec` stops a command after 60 s, so the slow steps run in the background on the Box and this script waits for them.
set -euo pipefail
cd "$(dirname "$0")/.."
BOX=kenrimple/k8s-box; IMAGES=1
for a in "$@"; do case $a in --no-images) IMAGES=0;; *) BOX=$a;; esac; done
DIR=fakeco-deploy                       # under /home/user/workspace on the Box
K="sudo k3s kubectl"
box() { amp boxes exec "$BOX" "$1"; }

python3 scripts/render_services.py --check
tar czf .build/fakeco-manifests.tar.gz k8s scripts/set-honeycomb-keys.sh
box "mkdir -p /home/user/workspace/$DIR"
amp boxes cp .build/fakeco-manifests.tar.gz "$BOX:$DIR/fakeco-manifests.tar.gz"
box "cd /home/user/workspace/$DIR && rm -rf k8s scripts && tar xzf fakeco-manifests.tar.gz"

if [ "$IMAGES" = 1 ]; then
  [ -f .build/fakeco-images.tar.gz ] || { echo "run scripts/build-images.sh first" >&2; exit 1; }
  amp boxes cp .build/fakeco-images.tar.gz "$BOX:$DIR/fakeco-images.tar.gz"
  box "cd /home/user/workspace/$DIR && rm -f import.done && (nohup sh -c 'gunzip -c fakeco-images.tar.gz | sudo k3s ctr -n k8s.io images import - && rm -f fakeco-images.tar.gz && touch import.done' > import.log 2>&1 &)"
  echo "importing the images on the Box..."
  for _ in $(seq 60); do
    sleep 10
    if box "test -f /home/user/workspace/$DIR/import.done" >/dev/null 2>&1; then break; fi
    if ! box "pgrep -f 'images import' >/dev/null"; then box "cat /home/user/workspace/$DIR/import.log"; echo "the image import failed" >&2; exit 1; fi
  done
  box "test -f /home/user/workspace/$DIR/import.done" || { echo "the image import did not finish in 10 minutes" >&2; exit 1; }
fi

# on a first deploy the pods already start with the new images; a restart on top would start everything twice
DEPLOY_START=$(date +%s); DEPLOY_REV=$(git describe --always --dirty 2>/dev/null || echo unknown)
EXISTED=0; box "$K -n fakeco get deploy concierge-api >/dev/null 2>&1" && EXISTED=1
box "cd /home/user/workspace/$DIR && $K apply -k k8s | grep -v unchanged || true"
box "$K -n fakeco get secret honeycomb >/dev/null 2>&1 || KUBECTL='$K' /home/user/workspace/$DIR/scripts/set-honeycomb-keys.sh --clear"
if [ "$IMAGES" = 1 ] && [ "$EXISTED" = 1 ]; then
  box "$K -n fakeco rollout restart deploy -l fakeco/kind >/dev/null; $K -n fakeco rollout restart deploy/web deploy/loadgen deploy/browser-loadgen >/dev/null"
fi
echo "waiting for the pods..."
for _ in $(seq 60); do
  sleep 10
  not_ready=$(box "$K -n fakeco get deploy --no-headers | awk '{split(\$2, a, \"/\"); if (a[1] != a[2]) print \$1}' | tr '\n' ' '")
  if [ -z "${not_ready// /}" ]; then
    echo "all deployments are ready"; box "$K -n fakeco get pods --no-headers | awk '{print \$3}' | sort | uniq -c"
    # a "deploy" marker from the apply to now, with the configuration key that concierge-api holds; best effort
    box "$K -n fakeco exec deploy/concierge-api -- python -m fakeco.honeycomb deploy 'deploy $DEPLOY_REV' $DEPLOY_START" || echo "no deploy marker" >&2
    exit 0
  fi
done
echo "not ready after 10 minutes: $not_ready" >&2
exit 1
