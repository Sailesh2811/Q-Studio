"""Extensions included with the installation (the first-run Extensions step): listed with their real sizes,
Quantum Architect pre-selected, installed without a download only when their bytes match the
installation's own list, and refused when the files were changed."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import qstudio_config
from qstudio_api.extensions_api import Extensions, make_router
from qstudio_config import app_settings
from qstudio_ext import bundled
from qstudio_ext.store import Store, StoreError

ROOT = Path(__file__).resolve().parents[2]
FIVE = ["quantum-architect", "compiler-observatory", "quantum-profiler", "quantum-debugger", "reliability-analyzer"]


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    dest = tmp_path_factory.mktemp("bundle") / "extensions-bundled"
    bundled.write([ROOT / "extensions" / n for n in FIVE], dest)
    return dest


@pytest.fixture
def api(tmp_path: Path, built: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(qstudio_config, "settings_path", lambda: tmp_path / "settings.toml")
    ext = Extensions(Store(tmp_path / "exts"), bundled_root=built)
    app = FastAPI()
    app.include_router(make_router(ext, lambda: None))
    client = TestClient(app)
    client.ext = ext  # type: ignore[attr-defined]
    yield client
    ext.supervisor.stop_all()
    for i in list(ext.store.installed()):
        app_settings.unregister(i)


def test_the_listing_has_real_sizes_hashes_and_the_architect_preselected(built: Path) -> None:
    doc = bundled.listing(built)
    assert doc["reason"] is None
    rows = doc["extensions"]
    assert [r["id"] for r in rows] == [f"qaulium.{n}" for n in FIVE]
    for r in rows:
        data = (built / r["file"]).read_bytes()
        assert r["size"] == len(data) and r["sha256"] == hashlib.sha256(data).hexdigest() and r["present"]
        assert r["adds"] and r["permissions"]
    assert [r["id"] for r in rows if r["preselected"]] == ["qaulium.quantum-architect"]


def test_a_checkout_without_a_bundle_lists_nothing_and_says_why(tmp_path: Path) -> None:
    doc = bundled.listing(tmp_path / "nothing")
    assert doc["extensions"] == [] and "no bundled extensions" in doc["reason"]


def test_first_run_step_installs_with_consent_and_is_offered_once(api: TestClient) -> None:
    got = api.get("/v1/extensions/bundled").json()
    assert got["first_run_done"] is False and all(e["installed"] is None for e in got["extensions"])
    arch = next(e for e in got["extensions"] if e["preselected"])
    refused = api.post(f"/v1/extensions/bundled/{arch['id']}/install", json={"granted": []})
    assert refused.status_code == 403  # consent to its permissions is required
    ok = api.post(f"/v1/extensions/bundled/{arch['id']}/install", json={"granted": [p["name"] for p in arch["permissions"]]})
    assert ok.status_code == 200, ok.text
    state = api.ext.store.installed()[arch["id"]]  # type: ignore[attr-defined]
    assert state["source"] == "bundled" and state["signed_by"] is None
    # It is active without developer mode, and not reported as an unsigned developer extension.
    contrib = api.get("/v1/extensions/contributions").json()
    assert arch["id"] in contrib["active"] and arch["id"] not in contrib["unsigned"]
    assert api.get("/v1/extensions/bundled").json()["extensions"][0]["installed"] == arch["version"]
    assert api.post("/v1/extensions/bundled/first-run-done").json() == {"first_run_done": True}
    assert api.get("/v1/extensions/bundled").json()["first_run_done"] is True


def test_a_changed_bundled_file_is_refused(api: TestClient, built: Path, tmp_path: Path) -> None:
    import shutil

    copy = tmp_path / "copy"
    shutil.copytree(built, copy)
    doc = json.loads((copy / "bundled.json").read_text())
    f = copy / doc["extensions"][1]["file"]
    data = bytearray(f.read_bytes())
    data[len(data) // 2] ^= 0xFF
    f.write_bytes(bytes(data))
    with pytest.raises(bundled.BundledError, match="does not match bundled.json"):
        bundled.read(doc["extensions"][1]["id"], copy)
    api.ext.bundled_root = copy  # type: ignore[attr-defined]
    r = api.post(f"/v1/extensions/bundled/{doc['extensions'][1]['id']}/install", json={"granted": doc["extensions"][1]["permissions"]})
    assert r.status_code == 409 and "damaged" in r.json()["detail"]["message"]
    assert api.post("/v1/extensions/bundled/acme.not-bundled/install", json={"granted": []}).status_code == 409


def test_an_unsigned_package_from_a_file_is_still_refused(built: Path, tmp_path: Path) -> None:
    """Only the bundled route lets an unsigned package in; the same bytes from a file are refused."""
    from qstudio_ext import package

    store = Store(tmp_path / "exts")
    doc = bundled.listing(built)["extensions"][0]
    pkg = package.read((built / doc["file"]).read_bytes())
    with pytest.raises(StoreError, match="only signed extensions"):
        store.install(pkg, granted=doc["permissions"])
