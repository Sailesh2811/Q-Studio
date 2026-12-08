"""Secret scanning (Phase 2.5, answer Q11): gitleaks over this repository's history or staged changes.

    python scripts/check_secrets.py --check    every commit on every ref (CI, make release-check, pre-push)
    python scripts/check_secrets.py --staged   only what is staged (pre-commit)

Findings are allowed only by exact fingerprint in ``.gitleaksignore``, each with a reason
(docs/release/INCIDENT_EXPOSED_KEY.md). Output is redacted: secret values are never printed. A missing
gitleaks binary is a failure, never a silent pass.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
#: The pinned scanner. CI downloads exactly this release and checks its SHA-256 (.github/workflows/ci.yml).
GITLEAKS_VERSION = "8.28.0"
INSTALL = (
    f"Install gitleaks {GITLEAKS_VERSION} (MIT): download gitleaks_{GITLEAKS_VERSION}_linux_x64.tar.gz from "
    "https://github.com/gitleaks/gitleaks/releases, check it against that release's checksums file, and put "
    "the binary on PATH or point QSTUDIO_GITLEAKS at it."
)


def binary() -> str | None:
    return os.environ.get("QSTUDIO_GITLEAKS") or shutil.which("gitleaks")


def scan(staged: bool) -> list[dict]:
    exe = binary()
    if not exe:
        sys.exit(f"check_secrets: gitleaks not found. {INSTALL}")
    version = subprocess.run([exe, "version"], capture_output=True, text=True).stdout.strip()
    if version != GITLEAKS_VERSION:
        sys.exit(f"check_secrets: gitleaks {version or '?'} found; this repository pins {GITLEAKS_VERSION}. {INSTALL}")
    with tempfile.TemporaryDirectory() as tmp:
        report = Path(tmp) / "report.json"
        mode = ["git", "--pre-commit", "--staged"] if staged else ["git", "--log-opts=--all"]
        cmd = [exe, *mode, "--redact", "--no-banner", "--exit-code", "0", "-f", "json", "-r", str(report), str(ROOT)]
        done = subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT)
        if done.returncode != 0 or not report.exists():
            sys.exit(f"check_secrets: gitleaks failed:\n{done.stderr[-2000:]}")
        return json.loads(report.read_text() or "[]")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="scan every commit on every ref")
    group.add_argument("--staged", action="store_true", help="scan staged changes (pre-commit)")
    args = ap.parse_args()
    findings = scan(staged=args.staged)
    if not findings:
        print("check_secrets: no secrets found" + (" in staged changes" if args.staged else " in history"))
        return 0
    print(f"check_secrets: {len(findings)} possible secret(s). Values are redacted.", file=sys.stderr)
    for f in findings:
        where = f"{f.get('File')}:{f.get('StartLine')}" + (f" @ {f['Commit'][:7]}" if f.get("Commit") else "")
        print(f"  {f.get('RuleID')}: {where}  fingerprint {f.get('Fingerprint')}", file=sys.stderr)
    print(
        "Remove the secret (and rotate it if it was ever real). Only a reviewed false positive may be added to "
        ".gitleaksignore, by exact fingerprint, with a reason.",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
