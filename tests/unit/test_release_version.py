"""The release version: one source, two spellings, every package file in step (Phase 1.12 M5)."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest
from qstudio_api.version import PEP440, RELEASE, to_pep440, to_semver

ROOT = Path(__file__).resolve().parents[2]


def _script():  # type: ignore[no-untyped-def]
    spec = importlib.util.spec_from_file_location("release_version", ROOT / "scripts" / "release_version.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize(
    ("semver", "pep440"),
    [("0.9.0-beta.1", "0.9.0b1"), ("1.0.0", "1.0.0"), ("1.2.3-rc.4", "1.2.3rc4"), ("0.10.0-alpha.2", "0.10.0a2")],
)
def test_mapping_round_trips(semver: str, pep440: str) -> None:
    assert to_pep440(semver) == pep440
    assert to_semver(pep440) == semver


@pytest.mark.parametrize("bad", ["v0.9.0", "0.9", "0.9.0-beta", "0.9.0.dev1", "0.9.0-preview.1"])
def test_unknown_spellings_are_refused(bad: str) -> None:
    with pytest.raises(ValueError):
        to_pep440(bad)


def test_this_release() -> None:
    assert RELEASE == "0.9.0-beta.1" and PEP440 == "0.9.0b1"


def test_every_package_file_agrees() -> None:
    assert _script().problems() == []


def test_openapi_reports_the_release_version() -> None:
    from qstudio_api.main import app

    assert app.version == RELEASE


def test_tag_check() -> None:
    mod = _script()
    assert mod.main(["--tag", f"v{RELEASE}"]) == 0
    assert mod.main(["--tag", f"v{PEP440}"]) == 1


def test_own_packages_are_proprietary() -> None:
    for rel in ("frontend/package.json", "docs/package.json", "packages/q-orbs/package.json"):
        pkg = json.loads((ROOT / rel).read_text())
        assert pkg["license"] == "UNLICENSED" and pkg["private"] is True, rel
    for manifest in (ROOT / "backend/qstudio_nodes/qstudio_nodes/manifests").glob("*.json"):
        assert json.loads(manifest.read_text())["metadata"]["license"] == "LicenseRef-Proprietary", manifest.name
