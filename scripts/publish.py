"""Publish a Qaulium Studio release and its extensions as a static, signed registry folder.

    uv run python scripts/publish.py --key /secure/path/publisher.pem --out out/registry \\
        --channel stable --version 0.9.0-beta.2 --notes notes.md \\
        --installer out/qaulium-studio_0.9.0-beta.2_amd64.deb --installer out/qaulium-studio_0.9.0-beta.2_x64.exe \\
        --extension extensions/quantum-architect --extension extensions/compiler-observatory

Then upload the folder as it is to the update address (any static web server), or point Settings → Network
at it with file:// (or serve it on this computer with scripts/serve_registry.py) to test.

* The key file is read from the path given and nothing else: never from the environment, never copied,
  never printed. Its public half must be in config/extension-keys.json of the Studio builds that should
  trust it (`--print-public-key` prints that line).
* Extensions are built and signed (.qext) from their folders; versions already in the index are kept, so
  people can still install or roll back to them.
* Every artifact is listed with its size and sha256; studio.json and index.json are signed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _artifact(path: Path, rel: str, platform: str) -> dict:
    data = path.read_bytes()
    return {"platform": platform, "url": rel, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), "name": path.name}


def _platform_of(path: Path) -> str:
    if path.suffix == ".deb":
        return "linux-x64-deb"
    if path.suffix == ".exe":
        return "windows-x64-nsis"
    raise SystemExit(f"{path}: an installer is a .deb or an .exe")


def main(argv: list[str] | None = None) -> int:
    from qstudio_ext import package, trust
    from qstudio_ext.manifest import parse
    from qstudio_ext.registry import INDEX_KIND, STUDIO_KIND, sign_document
    from qstudio_ext.semver import Version

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", type=Path, required=True, help="Ed25519 private key (PEM); read only from this path")
    ap.add_argument("--out", type=Path, default=ROOT / "out" / "registry")
    ap.add_argument("--channel", choices=("stable", "preview"), default="stable")
    ap.add_argument("--version", help="the Studio version being released (with --installer)")
    ap.add_argument("--minimum-supported", default=None, help="versions below this are told they must update")
    ap.add_argument("--notes", type=Path, help="release notes (text or Markdown)")
    ap.add_argument("--installer", type=Path, action="append", default=[])
    ap.add_argument("--extension", type=Path, action="append", default=[], help="an extension folder to build, sign and add")
    ap.add_argument("--extension-notes", default="", help="release notes for the extensions published now")
    ap.add_argument("--publisher", default="Qaulium AI")
    ap.add_argument("--print-public-key", action="store_true", help="print the line for config/extension-keys.json and stop")
    a = ap.parse_args(argv)
    pem = a.key.read_bytes()
    if a.print_public_key:
        print(json.dumps(trust.public_key_entry(pem, a.publisher)))
        return 0
    out = a.out.resolve()
    (out / a.channel).mkdir(parents=True, exist_ok=True)
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    if a.installer:
        if not a.version:
            raise SystemExit("--installer needs --version")
        Version(a.version)
        (out / "studio").mkdir(exist_ok=True)
        artifacts = []
        for inst in a.installer:
            dest = out / "studio" / inst.name
            shutil.copy2(inst, dest)
            artifacts.append(_artifact(dest, f"studio/{inst.name}", _platform_of(inst)))
        payload = {
            "kind": STUDIO_KIND,
            "channel": a.channel,
            "generated": now,
            "latest": {"version": a.version, "released": now, "minimum_supported": a.minimum_supported, "notes": a.notes.read_text(encoding="utf-8") if a.notes else "", "artifacts": artifacts},
        }
        (out / a.channel / "studio.json").write_text(json.dumps(sign_document(payload, pem), indent=2), encoding="utf-8")
        print(f"studio {a.version} ({a.channel}): {', '.join(x['name'] for x in artifacts)}")

    index_path = out / a.channel / "index.json"
    if a.extension or not index_path.exists():
        extensions: dict[str, dict] = {}
        if index_path.exists():
            for e in json.loads(index_path.read_text(encoding="utf-8"))["signed"].get("extensions", []):
                extensions[e["id"]] = e
        (out / "extensions").mkdir(exist_ok=True)
        for folder in a.extension:
            data = package.build(folder.resolve(), private_key_pem=pem)
            pkg = package.read(data, check_engines=False)  # the install checks, except compatibility with this checkout
            m = pkg.manifest
            name = f"{m.id}-{m.version}.qext"
            (out / "extensions" / name).write_bytes(data)
            entry = extensions.setdefault(m.id, {"id": m.id, "versions": []})
            entry.update(displayName=m.display_name, description=m.raw.get("description", ""), publisher=m.raw.get("publisher"), categories=m.raw.get("categories", []), contributes=sorted(m.contributes))
            entry["versions"] = [v for v in entry["versions"] if v["version"] != m.version] + [{
                "version": m.version,
                "engines": m.raw["engines"].get("qaulium-studio", "*"),
                "url": f"extensions/{name}",
                "size": len(data),
                "sha256": hashlib.sha256(data).hexdigest(),
                "permissions": m.permissions,
                "released": now,
                "notes": a.extension_notes,
            }]
            entry["versions"].sort(key=lambda v: Version(v["version"]))
            print(f"extension {m.id} {m.version}: {len(data):,} bytes{' (refused contributions: ' + str(len(m.rejected)) + ')' if m.rejected else ''}")
        payload = {"kind": INDEX_KIND, "channel": a.channel, "generated": now, "extensions": sorted(extensions.values(), key=lambda e: e["id"])}
        index_path.write_text(json.dumps(sign_document(payload, pem), indent=2), encoding="utf-8")
    print(f"registry written to {out}")
    _ = parse  # the manifest checks run through package.read above
    return 0


if __name__ == "__main__":
    sys.exit(main())
