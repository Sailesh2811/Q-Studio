"""Build a .qext package from an extension folder.

    uv run python scripts/build_qext.py examples/hello-extension                  # unsigned (developer mode only)
    uv run python scripts/build_qext.py <folder> --key /path/to/publisher.pem    # signed
    uv run python scripts/build_qext.py <folder> --out out/extensions/

The manifest is checked first (the same checks as installing). The key file is read only from the path
given; it is never copied, stored or printed. The package is deterministic: the same folder and key give
the same bytes.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    from qstudio_ext import package
    from qstudio_ext.manifest import ManifestError, parse

    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--key", type=Path, help="Ed25519 private key (PEM) to sign with")
    ap.add_argument("--out", type=Path, default=ROOT / "out" / "extensions")
    a = ap.parse_args(argv)
    folder = a.folder.resolve()
    files = {p.relative_to(folder).as_posix() for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    try:
        m = parse(json.loads((folder / "extension.json").read_text(encoding="utf-8")), files=files)
    except (OSError, ValueError, ManifestError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    for r in m.rejected:
        print(f"warning: {r['item']}: {r['reason']}", file=sys.stderr)
    for w in m.warnings:
        print(f"warning: {w}", file=sys.stderr)
    data = package.build(folder, private_key_pem=a.key.read_bytes() if a.key else None)
    a.out.mkdir(parents=True, exist_ok=True)
    out = a.out / f"{m.id}-{m.version}.qext"
    out.write_bytes(data)
    print(f"{out}  {len(data):,} bytes  sha256 {hashlib.sha256(data).hexdigest()}  {'signed' if a.key else 'unsigned'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
