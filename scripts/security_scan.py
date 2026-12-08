#!/usr/bin/env python3
"""Dependency and container scans (Phase 1.6 M9): ``uv run python scripts/security_scan.py``.

* Python: ``pip-audit`` (pinned) over every locked package (``uv export``);
* npm: ``npm audit`` in ``frontend/`` and ``docs/``;
* containers: ``trivy`` (an image pinned by digest) over the platform images,
  given to it as ``docker save`` archives (it never gets the Docker socket);
  ``--engines`` adds the third-party engine, runtime and store images the
  platform starts (``ENGINE_IMAGES``; ``--pull`` pulls the missing ones and
  builds ``qstudio/postgres`` and ``qstudio-logs`` from this tree first).

The gate (Phase 1.12 decision 8):

* A **high or critical** finding **with a fix available** fails the scan unless
  ``config/security-accepted.yaml`` accepts it.
* An image package finding with **no fixed version released** is reported in its
  own section, not failed: there is nothing to move the pin to yet; the next
  image build picks up the fix once the distribution ships it. (pip-audit and
  npm findings without a fix still fail until accepted: they are not base-image
  packages.)
* **Engine images of a feature that is off in the production profile**
  (``config/platform.production.yaml`` ``features``; ``config/platform.yaml``
  when that file does not exist) are scanned and reported, not gated: nothing of
  theirs runs in production. Engine images of features that are on there (the
  Monitor stores), and the laptop stack's own stores (``feature: None``), gate.
* Every allowlist entry needs ``id`` (or ``ids``, a list for one root cause),
  ``reason`` and ``expires`` (a date); an
  optional ``images`` list limits it to findings in those images. An entry
  without a reason or an expiry fails the scan, and so does an entry **past its
  expiry, whether or not its finding still appears**, so a stale acceptance is
  reviewed (renewed with a new reason, or deleted) rather than lingering.
* Moderate and low findings are reported, not failed.

``--skip-images`` leaves out the container scan (no Docker), ``--report FILE``
writes the findings as Markdown.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from collections.abc import Set as AbstractSet
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
PIP_AUDIT = "pip-audit==2.10.1"
TRIVY = "aquasec/trivy:0.75.0@sha256:af6acf9a6b85dfe389a1941505c0ce9efef52a4719635e1a962f022a3d855daa"
IMAGES = ("qstudio-api:dev", "qstudio-web:dev", "qstudio-sandbox:latest")
#: Phase 1.11: what the platform runs for users and next to itself (``--engines``): database engines and the
#: pooler (config/platform.yaml), the function runtimes' bases, the volume helper, and the compose stores.
#: Third-party images pinned by tag; their findings are fixed by moving the pin (or accepted with a reason).
#: The value is the ``features`` key of config/platform*.yaml whose service runs the image; ``None`` is the
#: laptop stack itself (compose), which always gates.
ENGINE_IMAGES: dict[str, str | None] = {
    "qstudio/postgres:17.11-walg3.0.9": "databases",
    "mariadb:11.8.9": "databases",
    "valkey/valkey:8.1.11-alpine": "databases",
    "ghcr.io/documentdb/documentdb/documentdb-local:pg17-1.0.0": "databases",
    "edoburu/pgbouncer:v1.26.1-p0": "databases",
    "python:3.12.15-slim": "functions",
    "node:22.23.4-alpine3.24": "functions",
    "busybox:1.37.0": "compute",
    "postgres:17.11-alpine": None,
    "rustfs/rustfs:1.0.4": None,
    "otel/opentelemetry-collector:0.164.0": "monitor",
    "victoriametrics/victoria-metrics:v1.155.0": "monitor",
    "qstudio-logs:dev": "monitor",
}
#: Images ``--pull`` builds from this tree instead of pulling.
BUILT = {
    "qstudio/postgres:17.11-walg3.0.9": ["docker", "build", "-q", "-t", "qstudio/postgres:17.11-walg3.0.9", "backend/qstudio_api/qstudio_api/platform/services/databases/image/postgres"],
    "qstudio-logs:dev": ["docker", "build", "-q", "-t", "qstudio-logs:dev", "-f", "deploy/monitor/logs.Dockerfile", "."],
}
ACCEPTED_FILE = ROOT / "config" / "security-accepted.yaml"
FAILING = {"high", "critical"}


def run(cmd: list[str], cwd: Path = ROOT, check: bool = False) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, text=True, capture_output=True, check=check)


def accepted(path: Path = ACCEPTED_FILE) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    return list(data.get("accepted") or [])


def production_features(root: Path = ROOT) -> dict[str, bool]:
    """``features`` of the production profile (or of the laptop config when there is no production file)."""
    for name in ("platform.production.yaml", "platform.yaml"):
        f = root / "config" / name
        if f.exists():
            return {str(k): bool(v) for k, v in ((yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("features") or {}).items()}
    return {}


def ungated_images(features: dict[str, bool]) -> set[str]:
    """Engine images whose feature is off in production: reported, not gated."""
    return {img for img, feat in ENGINE_IMAGES.items() if feat is not None and not features.get(feat, False)}


def _ids(entry: dict[str, Any]) -> set[str]:
    """An entry names one advisory (``id``) or several of the same root cause (``ids``)."""
    raw = entry.get("ids") or ([entry["id"]] if entry.get("id") else [])
    return {str(i).strip() for i in raw if str(i).strip()}


def _matches(entry: dict[str, Any], finding: dict[str, Any]) -> bool:
    images = entry.get("images")
    return not images or any(str(i) in finding["source"] for i in images)


def classify(findings: list[dict[str, Any]], entries: list[dict[str, Any]], today: dt.date, ungated: AbstractSet[str] = frozenset()) -> dict[str, list[dict[str, Any]]]:
    """Sort findings into the report's sections; ``failing`` non-empty means the scan fails."""
    out: dict[str, list[dict[str, Any]]] = {"failing": [], "accepted": [], "unfixed": [], "ungated": [], "reported": []}
    valid: list[dict[str, Any]] = []
    for e in entries:
        problems = [k for k in ("reason", "expires") if not str(e.get(k) or "").strip()]
        if not _ids(e):
            problems.insert(0, "id")
        expires: dt.date | None = None
        if "expires" not in problems:
            try:
                expires = dt.date.fromisoformat(str(e["expires"]))
            except ValueError:
                problems.append("expires (not a YYYY-MM-DD date)")
        where = {"source": "config/security-accepted.yaml", "id": ", ".join(sorted(_ids(e))) or "?", "package": str(e.get("package") or ""), "severity": "high", "fix": None}
        if problems:
            out["failing"].append({**where, "title": f"allowlist entry without {', '.join(problems)}"})
        elif expires is not None and expires < today:
            out["failing"].append({**where, "title": f"acceptance expired {expires}: review it (renew with a reason, or remove it)"})
        else:
            valid.append(e)
    for f in findings:
        image = f["source"][len("trivy ("):-1] if f["source"].startswith("trivy (") else None
        entry = next((e for e in valid if f["id"] in _ids(e) and _matches(e, f)), None)
        if f["severity"] not in FAILING:
            out["reported"].append(f)
        elif image is not None and image in ungated:
            out["ungated"].append(f)
        elif f["source"].startswith("trivy") and not f.get("fix") and entry is None:
            out["unfixed"].append(f)
        elif entry is None:
            out["failing"].append(f)
        else:
            out["accepted"].append({**f, "accepted": f"until {entry['expires']}: {entry['reason']}"})
    return out


def pull(images: list[str]) -> None:
    """Pull (or build from this tree) the images that are not present locally."""
    for image in images:
        if run(["docker", "image", "inspect", image]).returncode == 0:
            continue
        cmd = BUILT.get(image) or ["docker", "pull", "-q", image]
        done = run(cmd)
        if done.returncode != 0:
            print(f"could not get {image}: {done.stderr.strip()[-200:]}", file=sys.stderr)


def python_findings() -> list[dict[str, Any]]:
    with tempfile.TemporaryDirectory() as tmp:
        req = Path(tmp) / "requirements.txt"
        run(["uv", "export", "--frozen", "--no-hashes", "--no-emit-workspace", "--all-packages", "--all-extras", "-o", str(req), "-q"], check=True)
        out = run(["uvx", "--from", PIP_AUDIT, "pip-audit", "-r", str(req), "-f", "json", "--progress-spinner", "off"])
    data = json.loads(out.stdout or "{}")
    found: list[dict[str, Any]] = []
    for dep in data.get("dependencies", []):
        for v in dep.get("vulns", []):
            # pip-audit reports no severity; a known vulnerability in a locked package fails until reviewed.
            found.append({"source": "pip-audit", "id": v["id"], "package": f"{dep['name']} {dep['version']}", "severity": "high", "title": (v.get("description") or "")[:120], "fix": ", ".join(v.get("fix_versions") or []) or None})
    return found


def npm_findings(folder: str) -> list[dict[str, Any]]:
    out = run(["npm", "audit", "--json"], cwd=ROOT / folder)
    data = json.loads(out.stdout or "{}")
    found: list[dict[str, Any]] = []
    for name, vuln in (data.get("vulnerabilities") or {}).items():
        for via in vuln.get("via", []):
            if isinstance(via, dict):
                ghsa = str(via.get("url", "")).rsplit("/", 1)[-1] or str(via.get("source"))
                found.append({"source": f"npm audit ({folder})", "id": ghsa, "package": f"{name} {via.get('range', '')}".strip(), "severity": str(via.get("severity", vuln.get("severity"))), "title": via.get("title", ""), "fix": "yes" if vuln.get("fixAvailable") else None})
    return found


def image_findings(images: tuple[str, ...]) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    for image in images:
        # One archive at a time, deleted once scanned: together they are as large as the images
        # themselves, and keeping them all filled a CI runner's disk (0.9.0-beta.1).
        with tempfile.TemporaryDirectory() as tmp:
            tar = Path(tmp) / (image.replace(":", "_").replace("/", "_") + ".tar")
            saved = run(["docker", "save", "-o", str(tar), image])
            if saved.returncode != 0:
                found.append({"source": "trivy", "id": "image-missing", "package": image, "severity": "high", "title": f"could not save {image}: {saved.stderr.strip()[:200]}", "fix": "build it first"})
                continue
            os.chmod(tar, 0o644)
            out = run(["docker", "run", "--rm", "-v", f"{tmp}:/scan:ro", "-v", "qstudio-trivy-cache:/root/.cache/trivy", TRIVY, "image", "--input", f"/scan/{tar.name}", "--scanners", "vuln", "--format", "json", "--quiet"])
            if out.returncode != 0:
                found.append({"source": "trivy", "id": "scan-failed", "package": image, "severity": "high", "title": out.stderr.strip()[-300:], "fix": "re-run the scan"})
                continue
            for result in json.loads(out.stdout).get("Results", []):
                for v in result.get("Vulnerabilities") or []:
                    found.append({"source": f"trivy ({image})", "id": v["VulnerabilityID"], "package": f"{v['PkgName']} {v.get('InstalledVersion', '')}", "severity": str(v.get("Severity", "")).lower(), "title": (v.get("Title") or "")[:120], "fix": v.get("FixedVersion") or None})
    return found


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-images", action="store_true", help="no container scan (no Docker here)")
    parser.add_argument("--images", nargs="*", default=list(IMAGES))
    parser.add_argument("--engines", action="store_true", help="also scan the engine and store images the platform runs (ENGINE_IMAGES)")
    parser.add_argument("--pull", action="store_true", help="pull (or build) missing engine images before scanning them")
    parser.add_argument("--skip-deps", action="store_true", help="no pip-audit / npm audit (images only)")
    parser.add_argument("--report", type=Path, help="write the findings as Markdown")
    args = parser.parse_args()
    findings = [] if args.skip_deps else python_findings() + npm_findings("frontend") + npm_findings("docs")
    if not args.skip_images:
        images = list(args.images) + (list(ENGINE_IMAGES) if args.engines else [])
        if args.pull:
            pull([i for i in images if i in ENGINE_IMAGES])
        findings += image_findings(tuple(images))
    features = production_features()
    ungated = ungated_images(features)
    sections = classify(findings, accepted(), dt.date.today(), ungated)
    off = sorted(k for k, v in features.items() if not v)
    lines = ["# Security scan", "", f"{dt.datetime.now(dt.UTC):%Y-%m-%d %H:%M} UTC · pip-audit {PIP_AUDIT.split('==')[1]} · {TRIVY.split('@')[0]}", ""]
    titles = (
        ("failing", "Failing (high or critical with a fix, not accepted; invalid or expired allowlist entries)"),
        ("accepted", "Accepted (high or critical, reviewed, until the entry's expiry)"),
        ("unfixed", "No fix released yet (high or critical, image packages)"),
        ("ungated", f"Engine images of features off in production ({', '.join(off) or 'none'}): high or critical, reported"),
        ("reported", "Reported (moderate or low)"),
    )
    for key, title in titles:
        rows = sections[key]
        lines += [f"## {title}: {len(rows)}", ""]
        if rows:
            lines += ["| source | id | package | severity | fix | note |", "|---|---|---|---|---|---|"]
            seen = set()
            for f in rows:
                k = (f["source"], f["id"], f["package"])
                if k in seen:
                    continue
                seen.add(k)
                lines.append(f"| {f['source']} | {f['id']} | {f['package']} | {f['severity']} | {f.get('fix') or '—'} | {(f.get('accepted') or f.get('title') or '').replace('|', '/')} |")
        lines.append("")
    text = "\n".join(lines)
    print(text)
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(text, encoding="utf-8")
    return 1 if sections["failing"] else 0


if __name__ == "__main__":
    sys.exit(main())
