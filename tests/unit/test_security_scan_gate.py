"""The image-scan gate of ``scripts/security_scan.py`` (Phase 1.12 decision 8), on a canned trivy report.

No Docker and no network: the trivy JSON below is shaped like ``trivy image --format json`` output and goes
through the same parsing as a real scan (``image_findings`` with ``run`` replaced).
"""

from __future__ import annotations

import datetime as dt
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("security_scan", ROOT / "scripts" / "security_scan.py")
assert _spec and _spec.loader
scan = importlib.util.module_from_spec(_spec)
sys.modules["security_scan"] = scan
_spec.loader.exec_module(scan)

TODAY = dt.date(2026, 10, 29)
TRIVY_REPORT = {
    "Results": [
        {
            "Target": "img (debian 13)",
            "Vulnerabilities": [
                {"VulnerabilityID": "CVE-1-FIXABLE", "PkgName": "openssl", "InstalledVersion": "3.0.1", "FixedVersion": "3.0.2", "Severity": "HIGH", "Title": "fixable"},
                {"VulnerabilityID": "CVE-2-UNFIXED", "PkgName": "util-linux", "InstalledVersion": "2.40", "FixedVersion": "", "Severity": "CRITICAL", "Title": "no fix yet"},
                {"VulnerabilityID": "CVE-3-MEDIUM", "PkgName": "zlib", "InstalledVersion": "1.3", "FixedVersion": "1.3.1", "Severity": "MEDIUM", "Title": "moderate"},
            ],
        }
    ]
}


def findings(image: str = "qstudio-api:dev", monkeypatch: pytest.MonkeyPatch | None = None) -> list[dict[str, Any]]:
    def fake_run(cmd: list[str], cwd: Path = ROOT, check: bool = False) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "save"]:
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"")
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 0, json.dumps(TRIVY_REPORT), "")

    assert monkeypatch is not None
    monkeypatch.setattr(scan, "run", fake_run)
    return scan.image_findings((image,))


def entry(cid: str, **kw: Any) -> dict[str, Any]:
    return {"id": cid, "package": "p", "reason": "reviewed: not reachable", "expires": "2026-12-31", **kw}


def ids(rows: list[dict[str, Any]]) -> set[str]:
    return {r["id"] for r in rows}


def test_a_fixable_high_fails_and_an_unfixed_one_is_only_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    out = scan.classify(findings(monkeypatch=monkeypatch), [], TODAY)
    assert ids(out["failing"]) == {"CVE-1-FIXABLE"}
    assert ids(out["unfixed"]) == {"CVE-2-UNFIXED"}
    assert ids(out["reported"]) == {"CVE-3-MEDIUM"}


def test_an_accepted_finding_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    out = scan.classify(findings(monkeypatch=monkeypatch), [entry("CVE-1-FIXABLE")], TODAY)
    assert out["failing"] == []
    assert ids(out["accepted"]) == {"CVE-1-FIXABLE"} and "until 2026-12-31" in out["accepted"][0]["accepted"]


def test_an_acceptance_scoped_to_another_image_does_not_apply(monkeypatch: pytest.MonkeyPatch) -> None:
    out = scan.classify(findings(monkeypatch=monkeypatch), [entry("CVE-1-FIXABLE", images=["qstudio-web"])], TODAY)
    assert ids(out["failing"]) == {"CVE-1-FIXABLE"}
    out = scan.classify(findings(monkeypatch=monkeypatch), [entry("CVE-1-FIXABLE", images=["qstudio-api"])], TODAY)
    assert out["failing"] == []


def test_an_expired_entry_fails_even_when_its_finding_is_gone(monkeypatch: pytest.MonkeyPatch) -> None:
    out = scan.classify(findings(monkeypatch=monkeypatch), [entry("CVE-1-FIXABLE", expires="2026-10-28")], TODAY)
    assert ids(out["failing"]) == {"CVE-1-FIXABLE"}
    gone = scan.classify([], [entry("CVE-9-GONE", expires="2026-01-01")], TODAY)
    assert [f["id"] for f in gone["failing"]] == ["CVE-9-GONE"] and "expired 2026-01-01" in gone["failing"][0]["title"]
    # The last day of an acceptance still counts.
    assert scan.classify([], [entry("CVE-9-GONE", expires="2026-10-29")], TODAY)["failing"] == []


@pytest.mark.parametrize("missing", ["reason", "expires"])
def test_an_entry_without_reason_or_expiry_fails(missing: str) -> None:
    e = entry("CVE-1-FIXABLE")
    del e[missing]
    out = scan.classify([], [e], TODAY)
    assert len(out["failing"]) == 1 and missing in out["failing"][0]["title"]


def test_one_entry_can_accept_several_advisories_of_one_root_cause(monkeypatch: pytest.MonkeyPatch) -> None:
    e = {"ids": ["CVE-1-FIXABLE", "CVE-2-UNFIXED"], "reason": "one helper binary", "expires": "2026-12-31"}
    out = scan.classify(findings(monkeypatch=monkeypatch), [e], TODAY)
    assert out["failing"] == [] and ids(out["accepted"]) == {"CVE-1-FIXABLE", "CVE-2-UNFIXED"}
    assert "id" in scan.classify([], [{"reason": "r", "expires": "2026-12-31"}], TODAY)["failing"][0]["title"]


def test_an_old_review_by_key_is_not_an_expiry() -> None:
    e = entry("CVE-1-FIXABLE")
    del e["expires"]
    e["review_by"] = "2027-01-01"
    assert "expires" in scan.classify([], [e], TODAY)["failing"][0]["title"]


def test_engine_images_of_features_off_in_production_are_reported_not_gated(monkeypatch: pytest.MonkeyPatch) -> None:
    features = {"storage": False, "functions": False, "databases": False, "compute": False, "monitor": True}
    ungated = scan.ungated_images(features)
    assert "mariadb:11.8.9" in ungated and "node:22.23.4-alpine3.24" in ungated and "busybox:1.37.0" in ungated
    # Monitor's stores (on in production) and the laptop stack's own stores (feature None) still gate.
    assert "qstudio-logs:dev" not in ungated and "postgres:17.11-alpine" not in ungated and "rustfs/rustfs:1.0.4" not in ungated
    off = scan.classify(findings("mariadb:11.8.9", monkeypatch), [], TODAY, ungated)
    assert off["failing"] == [] and ids(off["ungated"]) == {"CVE-1-FIXABLE", "CVE-2-UNFIXED"}
    on = scan.classify(findings("qstudio-logs:dev", monkeypatch), [], TODAY, ungated)
    assert ids(on["failing"]) == {"CVE-1-FIXABLE"}


def test_the_committed_allowlist_is_well_formed() -> None:
    entries = scan.accepted()
    assert entries, "config/security-accepted.yaml has no entries"
    for e in entries:
        assert (e.get("id") or e.get("ids")) and str(e.get("reason") or "").strip() and dt.date.fromisoformat(str(e["expires"])), e
        assert "review_by" not in e, "review_by was renamed to expires"
    # Expiry itself is enforced by the CI security job (not here, so the unit suite does not start failing on a date).
    problems = scan.classify([], entries, dt.date(2000, 1, 1))["failing"]
    assert problems == []


def test_each_image_archive_is_removed_before_the_next_is_saved(monkeypatch: pytest.MonkeyPatch) -> None:
    """0.9.0-beta.1: every docker save archive was kept until the end, and CI's disk ran out."""
    saved: list[Path] = []

    def fake_run(cmd: list[str], cwd: Path = ROOT, check: bool = False) -> subprocess.CompletedProcess[str]:
        if cmd[:2] == ["docker", "save"]:
            assert all(not p.exists() for p in saved), "an earlier image's archive is still on disk"
            tar = Path(cmd[cmd.index("-o") + 1])
            tar.write_bytes(b"")
            saved.append(tar)
            return subprocess.CompletedProcess(cmd, 0, "", "")
        return subprocess.CompletedProcess(cmd, 0, json.dumps(TRIVY_REPORT), "")

    monkeypatch.setattr(scan, "run", fake_run)
    rows = scan.image_findings(("a:1", "b:2", "c:3"))
    assert len(saved) == 3 and not any(p.exists() for p in saved)
    assert {r["source"] for r in rows} == {"trivy (a:1)", "trivy (b:2)", "trivy (c:3)"}
