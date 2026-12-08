#!/usr/bin/env bash
# Install the .deb in clean Ubuntu containers with networking off: scripts/test-deb.sh 22.04 24.04
set -euo pipefail
cd "$(dirname "$0")/.."
DEB=$(ls out/qaulium-studio_*_amd64.deb | tail -1)
# The extension check uses the example package.
uv run python scripts/build_qext.py examples/hello-extension >/dev/null
for r in "$@"; do
  out="out/test-deb-$r"; rm -rf "$out"; mkdir -p "$out"
  echo "### Ubuntu $r: $DEB"
  podman run --rm --network none -v "$PWD/$DEB:/pkg.deb:ro" -v "$PWD/packaging/test/in-container.sh:/t.sh:ro" -v "$PWD/$out:/out" \
    -v "$PWD/out/extensions/examples.hello-1.0.0.qext:/hello.qext:ro" \
    "qstudio-electron-test:$r" bash /t.sh /pkg.deb /out 2>&1 | tee "$out/log.txt"
done
