#!/usr/bin/env python3
"""The release version in every place it lives, kept in step (Phase 1.12 M5).

    uv run python scripts/release_version.py              # print the release version (0.9.0-beta.1)
    uv run python scripts/release_version.py --pep440     # print the Python spelling (0.9.0b1)
    uv run python scripts/release_version.py --check      # every pyproject.toml / package.json agrees (CI)
    uv run python scripts/release_version.py --tag v0.9.0-beta.1   # the tag names this version (release workflows)

The single source is ``backend/qstudio_api/qstudio_api/version.py`` (``RELEASE``). The git tag, image
tags, npm packages, OpenAPI ``info.version`` and the docs use the semantic spelling; ``pyproject.toml``
files and ``uv.lock`` use PEP 440 (``-beta.1`` → ``b1``, ``-alpha.N`` → ``aN``, ``-rc.N`` → ``rcN``).
Node manifests carry their own per-node versions and are not product versions.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "backend" / "qstudio_api"))

from qstudio_api.version import PEP440, RELEASE, to_semver  # noqa: E402

PYPROJECTS = [ROOT / "pyproject.toml", *sorted((ROOT / "backend").glob("*/pyproject.toml"))]
PACKAGES = [ROOT / "frontend" / "package.json", ROOT / "docs" / "package.json", *sorted((ROOT / "packages").glob("*/package.json"))]
LOCKS = [ROOT / "frontend" / "package-lock.json", ROOT / "docs" / "package-lock.json"]
_VERSION = re.compile(r'^version\s*=\s*"([^"]+)"', re.M)


def problems() -> list[str]:
    out: list[str] = []
    for p in PYPROJECTS:
        m = _VERSION.search(p.read_text())
        found = m[1] if m else None
        if found != PEP440:
            out.append(f"{p.relative_to(ROOT)}: version {found!r}, expected {PEP440!r} (PEP 440 of {RELEASE})")
    for p in PACKAGES:
        found = json.loads(p.read_text()).get("version")
        if found != RELEASE:
            out.append(f"{p.relative_to(ROOT)}: version {found!r}, expected {RELEASE!r}")
    for p in LOCKS:
        found = json.loads(p.read_text()).get("version")
        if found != RELEASE:
            out.append(f"{p.relative_to(ROOT)}: version {found!r}, expected {RELEASE!r} (run npm install --package-lock-only)")
    lock = (ROOT / "uv.lock").read_text()
    for name in ("qstudio-platform", "qstudio-api"):
        m = re.search(rf'\[\[package\]\]\nname = "{name}"\nversion = "([^"]+)"', lock)
        if not m or m[1] != PEP440:
            out.append(f"uv.lock: {name} version {m[1] if m else None!r}, expected {PEP440!r} (run uv lock)")
    if to_semver(PEP440) != RELEASE:
        out.append(f"version.py: {PEP440!r} does not map back to {RELEASE!r}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="fail when a package file disagrees with version.py")
    ap.add_argument("--pep440", action="store_true", help="print the PEP 440 spelling")
    ap.add_argument("--tag", help="fail unless this git tag is v<release version>")
    a = ap.parse_args(argv)
    if a.check:
        found = problems()
        for line in found:
            print(line, file=sys.stderr)
        if found:
            return 1
        print(f"release version {RELEASE} (PEP 440 {PEP440}) in {len(PYPROJECTS)} pyproject.toml and {len(PACKAGES)} package.json files")
        return 0
    if a.tag is not None:
        if a.tag != f"v{RELEASE}":
            print(f"tag {a.tag} does not match the release version v{RELEASE} (backend/qstudio_api/qstudio_api/version.py)", file=sys.stderr)
            return 1
        print(RELEASE)
        return 0
    print(PEP440 if a.pep440 else RELEASE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
