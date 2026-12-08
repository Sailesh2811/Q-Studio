"""Regenerate derived artifacts: schemas/port-compat.json and the frontend node catalogue data.

Run:    uv run python scripts/export_schemas.py
Check:  uv run python scripts/export_schemas.py --check   (exit 1 if any output is stale)
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from qstudio_nodes import compat_table, default_registry

ROOT = Path(__file__).resolve().parent.parent
FRONTEND = ROOT / "frontend" / "src" / "data" / "generated"


def render() -> dict[Path, str]:
    """Every generated file and its expected content."""
    table = json.dumps(compat_table(), indent=2, sort_keys=True) + "\n"
    manifests = json.dumps([m.to_json() for m in default_registry().manifests()], indent=2, sort_keys=True) + "\n"
    out = {ROOT / "schemas" / "port-compat.json": table}
    if FRONTEND.parent.is_dir():
        out[FRONTEND / "port-compat.json"] = table
        out[FRONTEND / "node-manifests.json"] = manifests
    return out


def stale() -> list[Path]:
    return [p for p, text in render().items() if not p.is_file() or p.read_text(encoding="utf-8") != text]


def main() -> int:
    if "--check" in sys.argv[1:]:
        paths = stale()
        for p in paths:
            print(f"stale: {p.relative_to(ROOT)}")
        if paths:
            print("run: uv run python scripts/export_schemas.py")
        return 1 if paths else 0
    for path, text in render().items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
