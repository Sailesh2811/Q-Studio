#!/usr/bin/env bash
# The whole update cycle on real packages, in a clean container with networking off:
#   build N and N+1 (both trusting a throwaway key made here), publish N+1 to a registry folder, install N,
#   let the running app find, download, verify and install N+1, restart it, and check that the data survived.
# The normal build (desktop/build/studio-linux) and config/extension-keys.json are not changed.
#   packaging/test/update-cycle.sh [ubuntu release, default 24.04]
set -euo pipefail
cd "$(dirname "$0")/../.."
R="${1:-24.04}"
W="out/update-cycle"; rm -rf "$W"; mkdir -p "$W"
N="0.9.0-beta.1"; N1="0.9.0-beta.2"
uv run python - "$W" <<'PY'
import sys
from pathlib import Path
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
k = Ed25519PrivateKey.generate()
Path(sys.argv[1], "throwaway-test-key.pem").write_bytes(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
PY
uv run python scripts/publish.py --key "$W/throwaway-test-key.pem" --print-public-key --publisher "update-cycle test" > "$W/pub.json"
[ -d desktop/build/studio-linux ] || uv run python scripts/build_studio.py linux
mv desktop/build/studio-linux desktop/build/studio-linux.kept
restore() { rm -rf desktop/build/studio-linux; mv desktop/build/studio-linux.kept desktop/build/studio-linux; }
trap restore EXIT
for V in "$N" "$N1"; do
  rm -rf desktop/build/studio-linux; cp -a desktop/build/studio-linux.kept desktop/build/studio-linux
  B=desktop/build/studio-linux
  python3 -c "import json,sys; open(sys.argv[2],'w').write(json.dumps([json.load(open(sys.argv[1]))]))" "$W/pub.json" "$B/config/extension-keys.json"
  if [ "$V" != "$N" ]; then
    sed -i "s/^RELEASE = \"$N\"/RELEASE = \"$V\"/" "$B/backend/qstudio_api/qstudio_api/version.py"
    sed -i "s/^STUDIO_VERSION = \"$N\"/STUDIO_VERSION = \"$V\"/" "$B/backend/qstudio_ext/qstudio_ext/__init__.py"
    uv run python -m compileall -q -f --invalidation-mode unchecked-hash "$B/backend/qstudio_api/qstudio_api/version.py" "$B/backend/qstudio_ext/qstudio_ext/__init__.py"
  fi
  (cd desktop && npx electron-builder --linux deb --x64 -c.extraMetadata.version="$V" -c.directories.output="../$W/deb-$V" >/dev/null 2>&1)
  ls "$W/deb-$V"/*.deb
done
printf '## %s\n- The update-cycle test release.\n' "$N1" > "$W/notes.md"
uv run python scripts/publish.py --key "$W/throwaway-test-key.pem" --out "$W/registry" --version "$N1" --notes "$W/notes.md" \
  --installer "$(ls "$W/deb-$N1"/*.deb)" --extension examples/hello-extension
rm -f "$W/throwaway-test-key.pem"   # the private half is not needed any more
mkdir -p "$W/result"
podman run --rm --network none -v "$PWD/$(ls "$W/deb-$N"/*.deb):/n.deb:ro" -v "$PWD/$W/registry:/registry:ro" \
  -v "$PWD/packaging/test/update-in-container.sh:/t.sh:ro" -v "$PWD/$W/result:/out" \
  "qstudio-electron-test:$R" bash /t.sh "$N" "$N1" 2>&1 | tee "$W/result/log.txt"
