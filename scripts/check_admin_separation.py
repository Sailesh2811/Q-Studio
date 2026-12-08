"""Fail when the Studio repository references the admin app's code (Phase 2.2 B1; brief B1, B6 item 1).

Run:    uv run python scripts/check_admin_separation.py --check

The admin dashboard (Qaulium Admin) lives in its own repository (directory ``qualium-admin``; the name on disk
is kept) and reaches Studio only through the
``admin_contract`` database schema. So Studio contains no admin code, imports, submodules, symlinks or
workspace entries pointing at it. The only places that may name the admin repository are the contract
document, the contract migration and the generated SQL fixtures, plus this check and the phase and release
docs (which name the repository's directory). Both spellings of the admin app's name are caught.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ALLOWED = {
    "docs/architecture/ADMIN_CONTRACT.md",
    "backend/qstudio_api/qstudio_api/admin_contract/pg.py",
    "contracts/admin_contract_v1.sql",
    "contracts/admin_contract_v2.sql",
    "scripts/check_admin_separation.py",
    "CLAUDE.md",  # the agent guide names the admin repository's directory (architecture notes)
    # The naming check and its reviewed exemptions name the admin repository's directory as text to allow.
    "scripts/check_naming.py",
    "config/naming_exemptions.yaml",
}
ALLOWED_PREFIXES = ("docs/phase2_2/", "docs/components/", "docs/datasets/", "docs/release/")
PATTERN = re.compile(r"q(?:ua|au)lium[-_]admin\b(?!_contract)|\bfrom\s+admin\b|\bimport\s+admin\b|\.\./q(?:ua|au)lium-admin", re.I)


def files() -> list[str]:
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return [f for f in out.splitlines() if f]


def main(argv: list[str]) -> int:
    hits = []
    for rel in files():
        p = ROOT / rel
        if p.is_symlink():
            target = str(p.readlink())
            if "admin" in target:
                hits.append(f"{rel}: symlink to {target}")
            continue
        if rel in ALLOWED or rel.startswith(ALLOWED_PREFIXES) or not p.is_file() or p.stat().st_size > 2_000_000:
            continue
        try:
            text = p.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if PATTERN.search(line):
                hits.append(f"{rel}:{n}: {line.strip()[:120]}")
    gitmodules = ROOT / ".gitmodules"
    if gitmodules.exists() and "admin" in gitmodules.read_text():
        hits.append(".gitmodules: names an admin submodule")
    for h in hits:
        print(h)
    print(f"{len(hits)} reference(s) to the admin app outside the contract")
    return 1 if hits and "--check" in argv else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
