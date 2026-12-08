"""Against the real https://open-vsx.org (marked network; skipped cleanly when offline)."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import httpx
import pytest
from qstudio_ext.vsx import compat as C
from qstudio_ext.vsx.manifest import STUDIO_CATEGORIES
from qstudio_ext.vsx.openvsx import NotFound, OpenVsxClient
from qstudio_ext.vsx.store import VsxStore
from qstudio_ext.vsx.vsix import extract_to_staging, inspect_vsix

pytestmark = pytest.mark.network
EXT = "DavidAnson.vscode-markdownlint"


def _online() -> bool:
    try:
        return httpx.get("https://open-vsx.org/api/-/search?size=1", timeout=8).status_code == 200
    except httpx.HTTPError:
        return False


@pytest.fixture(scope="module")
def live():
    if not _online():
        pytest.skip("open-vsx.org is not reachable")
    c = OpenVsxClient(timeout=30, retries=3)
    yield c
    c.close()


@pytest.fixture(scope="module")
def vsix(live):
    scratch = Path(tempfile.mkdtemp(prefix="qext-net-"))
    d = live.get_extension(EXT)
    dl = live.download(d, scratch / "ml.vsix")
    yield d, dl
    shutil.rmtree(scratch, ignore_errors=True)


def test_search_markdownlint(live):
    r = live.search("markdownlint", size=10)
    assert r["total"] >= 1
    ids = [i["id"] for i in r["items"]]
    assert "davidanson.vscode-markdownlint" in ids
    it = next(i for i in r["items"] if i["id"] == "davidanson.vscode-markdownlint")
    assert it["downloads"] > 1000 and all(c in STUDIO_CATEGORIES for c in it["studioCategories"])
    page2 = live.search("markdown", offset=5, size=5, sort_by="downloads")
    assert len(page2["items"]) <= 5 and page2["offset"] == 5


def test_details_versions_readme(live):
    d = live.get_extension(EXT)
    assert d["namespace"] == "DavidAnson" and d["engines"]["vscode"]
    older = live.versions(EXT)
    assert len(older) > 3
    v = older[-1]["version"]
    assert live.get_extension(EXT, v)["version"] == v
    assert "markdown" in (live.readme(d) or "").lower()
    assert live.changelog(d)
    pj = live.package_json(d)
    assert pj["name"] == "vscode-markdownlint" and pj["publisher"].lower() == "davidanson"
    with pytest.raises(NotFound):
        live.get_extension("DavidAnson.no-such-extension-qaulium-zz")


def test_download_validate_compat(vsix, tmp_path):
    d, dl = vsix
    assert dl.hash_verified and dl.registry_sha256 == dl.sha256
    info = inspect_vsix(dl.path)
    assert info.manifest.id == "davidanson.vscode-markdownlint" and info.manifest.main
    ex = extract_to_staging(dl.path, tmp_path / "stage")
    r = C.analyze(info.manifest, ex.root)
    assert r["status"] in ("supported", "partial", "unknown") and r["filesScanned"] >= 1
    assert "window.createOutputChannel" in r["usedApis"] or "languages.createDiagnosticCollection" in r["usedApis"] \
        or len(r["usedApis"]) > 3, r


def test_real_install_enable_uninstall(live, vsix, cfg):
    d, dl = vsix
    store = VsxStore(cfg, client=live)
    res = store.install(EXT.lower(), granted=["network", "process", "workspace.write"], allow_unsigned=True)
    assert res.installed[-1]["id"] == "davidanson.vscode-markdownlint"
    assert store.verify("davidanson.vscode-markdownlint")["ok"]
    store.disable("davidanson.vscode-markdownlint")
    store.enable("davidanson.vscode-markdownlint")
    schema = store.settings_schema("davidanson.vscode-markdownlint")
    assert schema, "markdownlint contributes configuration"
    store.uninstall("davidanson.vscode-markdownlint")
    assert store.state() == {}
