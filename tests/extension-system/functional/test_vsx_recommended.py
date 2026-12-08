"""Curated recommendations and live category counts.

The curation file holds ids and reasons only; every detail shown comes from the registry. These tests use the local
Open VSX-shaped registry, so nothing here depends on the network or on third-party packages.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from qstudio_api import vsx_api
from qstudio_ext.vsx import recommended as rec
from qstudio_ext.vsx.manifest import STUDIO_CATEGORIES
from vsxkit import JS_OK, build_vsix, make_manifest

REPO = Path(__file__).resolve().parents[3]


def publish(reg, name, version="1.0.0", **kw):
    return reg.add(build_vsix(make_manifest(name, "acme", version, **kw), js=JS_OK))


# -- the shipped curation file ------------------------------------------------------------------------------------


def test_the_shipped_curation_file_is_valid_and_has_a_real_productivity_list() -> None:
    table = rec.load(REPO / "config" / rec.FILE_NAME)
    assert set(table) <= set(STUDIO_CATEGORIES)
    productivity = table["Productivity"]
    assert len(productivity) >= 8
    for entries in table.values():
        for e in entries:
            assert e["why"] and len(e["why"]) <= rec.MAX_WHY
    ids = [e["id"].lower() for e in productivity]
    assert len(ids) == len(set(ids))
    # Proprietary Microsoft extensions are not redistributable and must never be curated here.
    every = {e["id"].lower() for entries in table.values() for e in entries}
    assert not {"ms-vscode.cpptools", "ms-python.vscode-pylance", "ms-vscode-remote.remote-ssh"} & every


def test_the_loader_finds_the_file_without_being_told_where() -> None:
    assert rec.find_config() is not None and rec.find_config().name == rec.FILE_NAME


@pytest.mark.parametrize("text, problem", [
    ("categories: [1, 2]", "needs a top-level 'categories' mapping"),
    ("nope: 1", "needs a top-level 'categories' mapping"),
    ("categories:\n  Not A Category:\n    - {id: a.b, why: x}", "is not one of the Studio categories"),
    ("categories:\n  Productivity: {id: a.b}", "must be a list"),
    ("categories:\n  Productivity:\n    - {id: a.b}", "each entry needs text 'id' and 'why'"),
    ("categories:\n  Productivity:\n    - {id: not-an-id, why: x}", "is not a publisher.name id"),
    ("categories:\n  Productivity:\n    - {id: '../evil.x', why: x}", "is not a publisher.name id"),
    ("categories:\n  Productivity:\n    - {id: a.b, why: ''}", "'why' must be 1 to 200 characters"),
    ("categories:\n  Productivity:\n    - {id: a.b, why: x}\n    - {id: A.B, why: y}", "is listed twice"),
    ("categories: [\n", "not valid YAML"),
])
def test_the_loader_names_what_is_wrong_in_a_bad_file(text: str, problem: str) -> None:
    with pytest.raises(rec.RecommendedError, match=problem.replace("(", r"\(").replace(")", r"\)")):
        rec.parse(text)


def test_too_many_entries_in_one_category_is_refused() -> None:
    body = "categories:\n  Productivity:\n" + "".join(f"    - {{id: a.e{i}, why: x}}\n" for i in range(rec.MAX_PER_CATEGORY + 1))
    with pytest.raises(rec.RecommendedError, match="at most"):
        rec.parse(body)


# -- the endpoint ---------------------------------------------------------------------------------------------------


@pytest.fixture
def curated(tmp_path: Path) -> Path:
    f = tmp_path / "vsx_recommended.yaml"
    f.write_text(
        "categories:\n"
        "  Productivity:\n"
        "    - {id: acme.alpha, why: Does the first thing.}\n"
        "    - {id: acme.beta, why: Does the second thing.}\n"
        "    - {id: acme.gone, why: Was removed from the registry.}\n"
        "  Markdown:\n"
        "    - {id: acme.alpha, why: Also useful for Markdown.}\n",
        encoding="utf-8",
    )
    return f


@pytest.fixture
def api(cfg, client, curated):
    app = FastAPI()
    app.include_router(vsx_api.make_router(cfg, None, client=client, auto_update_interval=None, recommended_file=curated), prefix="/v1/vsx")
    return TestClient(app)


def test_recommended_returns_live_details_with_the_curators_reason(api, registry):
    publish(registry, "alpha", categories=["Other"], description="First extension")
    publish(registry, "beta", description="Second extension")
    body = api.get("/v1/vsx/recommended", params={"category": "Productivity"}).json()
    assert [i["id"] for i in body["items"]] == ["acme.alpha", "acme.beta"]  # the curated order is kept
    alpha = body["items"][0]
    assert alpha["why"] == "Does the first thing." and alpha["recommendedFor"] == "Productivity"
    assert alpha["version"] == "1.0.0" and "installed" in alpha and alpha["compat"]["status"]  # real fields from the registry
    assert body["source"] == "config/vsx_recommended.yaml"


def test_an_id_missing_from_the_registry_is_reported_not_invented(api, registry):
    publish(registry, "alpha")
    publish(registry, "beta")
    body = api.get("/v1/vsx/recommended", params={"category": "Productivity"}).json()
    assert body["total"] == 2
    assert body["unavailable"] == [{"id": "acme.gone", "reason": "not on Open VSX"}]
    assert "acme.gone" not in [i["id"] for i in body["items"]]


def test_installed_state_is_shown_on_recommended_items(api, registry):
    publish(registry, "alpha")
    publish(registry, "beta")
    assert api.post("/v1/vsx/install", json={"id": "acme.alpha", "granted": []}).status_code == 200
    items = {i["id"]: i for i in api.get("/v1/vsx/recommended", params={"category": "Productivity"}).json()["items"]}
    assert items["acme.alpha"]["installed"] is True and items["acme.alpha"]["installedVersion"] == "1.0.0"
    assert items["acme.beta"]["installed"] is False


def test_without_a_category_the_lists_are_merged_without_duplicates(api, registry):
    publish(registry, "alpha")
    publish(registry, "beta")
    ids = [i["id"] for i in api.get("/v1/vsx/recommended").json()["items"]]
    assert ids == ["acme.alpha", "acme.beta"]  # alpha is in two categories, shown once


def test_an_unknown_category_is_refused(api):
    r = api.get("/v1/vsx/recommended", params={"category": "Made Up"})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "bad_category"


def test_a_category_nobody_curated_is_empty_not_an_error(api, registry):
    body = api.get("/v1/vsx/recommended", params={"category": "Security"}).json()
    assert body["items"] == [] and body["unavailable"] == []


def test_a_broken_curation_file_is_a_clear_server_error(cfg, client, tmp_path):
    bad = tmp_path / "bad.yaml"
    bad.write_text("categories:\n  Nope:\n    - {id: a.b, why: x}\n", encoding="utf-8")
    app = FastAPI()
    app.include_router(vsx_api.make_router(cfg, None, client=client, auto_update_interval=None, recommended_file=bad), prefix="/v1/vsx")
    r = TestClient(app).get("/v1/vsx/recommended")
    assert r.status_code == 500 and r.json()["detail"]["code"] == "recommended_unreadable"
    assert "not one of the Studio categories" in r.json()["detail"]["message"]


# -- category counts ------------------------------------------------------------------------------------------------


def test_category_counts_come_from_the_registry_not_from_what_is_installed(api, registry):
    publish(registry, "p1", description="a productivity helper")
    publish(registry, "p2", description="another productivity tool")
    publish(registry, "other", description="unrelated")
    cats = {c["name"]: c for c in api.get("/v1/vsx/categories").json()["categories"]}
    assert len(cats) == 20 and set(cats) == set(STUDIO_CATEGORIES)
    # The UI filters by this value: a missing `id` once made every chip a no-op that still looked pressed.
    assert all(c["id"] == c["name"] for c in cats.values())
    assert cats["Productivity"]["count"] == 2 and cats["Productivity"]["countKind"] == "keyword"
    assert cats["Productivity"]["installed"] == 0  # nothing installed, yet the count is not zero


def test_when_the_registry_is_unreachable_counts_fall_back_to_installed_and_say_so(api, registry):
    publish(registry, "p1", description="a productivity helper")
    assert api.post("/v1/vsx/install", json={"id": "acme.p1", "granted": []}).status_code == 200
    registry.fail_next(*([500] * 200))  # every call fails
    cats = {c["name"]: c for c in api.get("/v1/vsx/categories").json()["categories"]}
    assert all(c["countKind"] == "unavailable" for c in cats.values())
    assert all(c["count"] == c["installed"] for c in cats.values())  # honest: only what is known locally


def _last_search(registry) -> str:
    return [p for p in registry.requests if "/-/search" in p][-1]


def test_browsing_a_category_with_nothing_typed_asks_the_registry_for_the_most_downloaded_first(api, registry):
    """The backend decides the sort it requests (the local registry does not sort, so the request is what is observable)."""
    publish(registry, "p1", description="productivity")
    assert api.get("/v1/vsx/search", params={"category": "Productivity"}).status_code == 200
    assert "sortBy=downloadCount" in _last_search(registry)
    # Typed text keeps the person's relevance order; an explicit sort is always honoured.
    api.get("/v1/vsx/search", params={"category": "Productivity", "q": "p1"})
    assert "sortBy=relevance" in _last_search(registry)
    api.get("/v1/vsx/search", params={"category": "Productivity", "sort": "updated"})
    assert "sortBy=timestamp" in _last_search(registry)
    # No category: unchanged relevance behaviour.
    api.get("/v1/vsx/search")
    assert "sortBy=relevance" in _last_search(registry)
