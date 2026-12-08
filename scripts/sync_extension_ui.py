"""Copy the shared view files (extensions/_shared/ui) into every first-party extension's ui/ folder.

    uv run python scripts/sync_extension_ui.py          # copy
    uv run python scripts/sync_extension_ui.py --check  # fail if a copy differs (tests run this)
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SHARED = ROOT / "extensions" / "_shared" / "ui"
EXTENSIONS = sorted(p for p in (ROOT / "extensions").iterdir() if p.is_dir() and not p.name.startswith("_") and (p / "extension.json").exists())


def main(argv: list[str]) -> int:
    check = "--check" in argv
    stale = []
    for ext in EXTENSIONS:
        for f in SHARED.iterdir():
            dest = ext / "ui" / f.name
            if check:
                if not dest.exists() or dest.read_bytes() != f.read_bytes():
                    stale.append(str(dest.relative_to(ROOT)))
            else:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(f.read_bytes())
    if stale:
        print("stale copies (run scripts/sync_extension_ui.py):", *stale, sep="\n  ")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
