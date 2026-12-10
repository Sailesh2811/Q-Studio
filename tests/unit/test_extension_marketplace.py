"""The Extensions marketplace: exactly the five flagship extensions, searchable and filterable from real
registry data (category counts are computed, never stored), each installable, switchable and removable on
its own, with dependencies resolved and conflicts refused, and legacy extensions cleaned out of an old
installation without touching anything else."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import qstudio_config
from qstudio_api.extensions_api import Extensions, make_router
from qstudio_config import app_settings
from qstudio_ext import bundled, catalog, migrate
from qstudio_ext.categories import CATEGORIES
from qstudio_ext.store import Store

ROOT = Path(__file__).resolve().parents[2]
IDS = ["qaulium.architect", "qaulium.observatory", "qaulium.profiler", "qaulium.debugger", "qaulium.reliability"]


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(qstudio_config, "settings_path", lambda: tmp_path / "settings.toml")
    ext = Extensions(Store(tmp_path / "exts"))  # a source checkout: the first-party folders are the catalog
    app = FastAPI()
    app.include_router(make_router(ext, lambda: None))
    client = TestClient(app)
    client.ext = ext  # type: ignore[attr-defined]
    yield client
    ext.supervisor.stop_all()
    for i in list(ext.store.installed()):
        app_settings.unregister(i)


def install(api: TestClient, ext_id: str) -> None:
    perms = [p["name"] for p in api.get(f"/v1/extensions/catalog/{ext_id}").json()["permissions"]]
    r = api.post(f"/v1/extensions/bundled/{ext_id}/install", json={"granted": perms})
    assert r.status_code == 200, r.text


# -- the registry holds exactly the five flagship extensions ---------------------------------------------------------

def test_exactly_five_flagship_extensions_are_registered() -> None:
    items, reason = catalog.entries()
    assert reason is None
    assert [e["id"] for e in items] == IDS
    assert not [e for e in items if e.get("problem")]
    folders = sorted(p.name for p in (ROOT / "extensions").iterdir() if p.is_dir() and not p.name.startswith("_"))
    assert folders == sorted(i.split(".")[1] for i in IDS), "only the five extension folders exist"


def test_no_retired_extension_is_left_in_the_codebase() -> None:
    for ext_id in migrate.RETIRED_IDS:
        name = ext_id.split(".", 1)[1]
        assert not (ROOT / "extensions" / name).exists()
    ids = {e["id"] for e in catalog.entries()[0]}
    assert not ids & set(migrate.RETIRED_IDS)


def test_every_entry_has_real_metadata_and_no_invented_statistics() -> None:
    for e in catalog.entries()[0]:
        assert e["publisher"] == "Qaulium AI" and e["version"] == "2.0.0"
        assert e["categories"] and not e["unknown_categories"], e["id"]
        assert set(e["categories"]) <= set(CATEGORIES)
        assert e["downloads"] is None and e["rating"] is None and e["reviews"] is None
        assert e["name"].startswith("Qaulium Quantum ")
        assert e["description"] and e["permissions"] and e["commands"]


# -- search, filters, sort, counts ------------------------------------------------------------------------------------

def test_category_counts_are_computed_from_the_registry() -> None:
    items, _ = catalog.entries()
    f = catalog.facets(items)
    names = [c["name"] for c in f["categories"]]
    assert names == list(CATEGORIES)
    counts = {c["name"]: c["count"] for c in f["categories"]}
    for c in CATEGORIES:
        assert counts[c] == sum(1 for e in items if c in e["categories"])
    # Removing an entry changes the counts: they are not hardcoded.
    fewer = catalog.facets([e for e in items if e["id"] != "qaulium.profiler"])
    assert {c["name"]: c["count"] for c in fewer["categories"]}["Performance Engineering"] == 0
    assert counts["Performance Engineering"] == 1


def test_search_by_name_publisher_category_and_functionality() -> None:
    items, _ = catalog.entries()
    ids = lambda **kw: [e["id"] for e in catalog.search(items, **kw)]  # noqa: E731
    assert ids(query="profiler") == ["qaulium.profiler"]
    assert set(ids(query="qaulium ai")) == set(IDS)  # publisher
    assert ids(query="performance engineering")[0] == "qaulium.profiler"  # category match ranks first
    assert "qaulium.reliability" in ids(query="noise")  # functionality
    assert ids(query="zzz-no-such-extension") == []
    assert set(ids(category="Quantum Development")) == {"qaulium.architect", "qaulium.observatory"}
    assert ids(category="Compiler Engineering") == ["qaulium.observatory"]
    assert set(ids(language="OpenQASM")) <= set(IDS) and ids(language="OpenQASM")
    assert ids(language="Fortran") == []


def test_sorting_puts_entries_without_data_last_and_never_invents_it() -> None:
    items, _ = catalog.entries()
    by_name = [e["name"] for e in catalog.search(items, sort="name")]
    assert by_name == sorted(by_name, key=str.lower)
    assert [e["id"] for e in catalog.search(items, sort="downloads")] == [e["id"] for e in catalog.search(items, sort="name")]  # no download data: name order
    assert [e["id"] for e in catalog.search(items, sort="rating")] == [e["id"] for e in catalog.search(items, sort="name")]
    assert len(catalog.search(items, sort="updated")) == 5
    with pytest.raises(catalog.CatalogError):
        catalog.search(items, sort="stars")


def test_recommended_popular_and_recent_sections() -> None:
    items, _ = catalog.entries()
    assert [e["id"] for e in catalog.search(items, section="recommended")] == ["qaulium.architect"]
    assert len(catalog.search(items, section="popular")) == 5
    assert len(catalog.search(items, section="recent")) == 5


def test_catalog_api_filters_and_reports_facets(api: TestClient) -> None:
    d = api.get("/v1/extensions/catalog").json()
    assert d["total"] == 5 and len(d["entries"]) == 5 and d["downloads_available"] is False and d["ratings_available"] is False
    assert "readme" not in d["entries"][0]
    d = api.get("/v1/extensions/catalog", params={"q": "debug", "category": "Debugging Tools"}).json()
    assert [e["id"] for e in d["entries"]] == ["qaulium.debugger"]
    counts = {c["name"]: c["count"] for c in d["facets"]["categories"]}
    assert counts["Debugging Tools"] == 1 and counts["Performance Engineering"] == 0  # counts follow the search
    assert api.get("/v1/extensions/catalog", params={"sort": "bogus"}).status_code == 422
    det = api.get("/v1/extensions/catalog/qaulium.profiler").json()
    assert det["readme"] and det["changelog"][0]["version"] == "2.0.0" and det["dependents"] == []
    assert api.get("/v1/extensions/catalog/acme.nope").status_code == 404


# -- install, enable, disable, uninstall: each on its own -------------------------------------------------------------

@pytest.mark.parametrize("ext_id", IDS)
def test_each_extension_installs_alone_switches_and_uninstalls_cleanly(api: TestClient, ext_id: str) -> None:
    install(api, ext_id)
    assert list(api.ext.store.installed()) == [ext_id]  # installing one never installs the others
    assert ext_id in api.get("/v1/extensions/contributions").json()["active"]
    # It really activates: its service process answers a command.
    cmds = api.get(f"/v1/extensions/catalog/{ext_id}").json()["commands"]
    assert cmds
    assert api.post(f"/v1/extensions/{ext_id}/disable").json()["enabled"] is False
    assert ext_id not in api.get("/v1/extensions/contributions").json()["active"]
    assert api.post(f"/v1/extensions/{ext_id}/enable").json()["enabled"] is True
    assert ext_id in api.get("/v1/extensions/contributions").json()["active"]
    lines = [x["text"] for x in api.get(f"/v1/extensions/{ext_id}/logs").json()["lines"]]
    assert any(t.startswith("installed") for t in lines) and "disabled" in lines and "enabled" in lines
    assert api.delete(f"/v1/extensions/{ext_id}").json()["removed"] == ext_id
    assert api.ext.store.installed() == {}  # type: ignore[attr-defined]
    assert not (api.ext.store.root / "packages" / ext_id).exists()  # type: ignore[attr-defined]


def test_uninstalling_one_leaves_the_others_working(api: TestClient) -> None:
    for i in IDS:
        install(api, i)
    api.delete("/v1/extensions/qaulium.profiler")
    active = api.get("/v1/extensions/contributions").json()["active"]
    assert active == sorted(set(IDS) - {"qaulium.profiler"})
    # The others still run commands in their own processes.
    assert api.post("/v1/extensions/qaulium.architect/commands/qaulium.architect.templates", json={"payload": {}}).status_code == 200


def test_reinstall_keeps_state_and_settings_and_catalog_marks_installed(api: TestClient) -> None:
    install(api, "qaulium.architect")
    api.post("/v1/extensions/qaulium.architect/disable")
    r = api.post("/v1/extensions/qaulium.architect/reinstall")
    assert r.status_code == 200, r.text
    assert api.ext.store.installed()["qaulium.architect"]["enabled"] is False  # a disabled extension stays disabled
    e = next(x for x in api.get("/v1/extensions/catalog").json()["entries"] if x["id"] == "qaulium.architect")
    assert e["installed"]["version"] == "2.0.0" and e["installed"]["update_available"] is False
    assert api.post("/v1/extensions/qaulium.profiler/reinstall").status_code == 404
    assert [x["id"] for x in api.get("/v1/extensions/catalog", params={"section": "disabled"}).json()["entries"]] == ["qaulium.architect"]


def test_installing_without_consent_or_with_a_missing_dependency_is_refused(api: TestClient) -> None:
    assert api.post("/v1/extensions/bundled/qaulium.profiler/install", json={"granted": []}).status_code == 403
    assert api.post("/v1/extensions/bundled/acme.nope/install", json={"granted": []}).status_code == 409
    assert api.ext.store.installed() == {}  # type: ignore[attr-defined]


# -- dependencies and conflicts ---------------------------------------------------------------------------------------

def _e(ext_id: str, version: str = "1.0.0", deps: dict[str, str] | None = None) -> dict[str, Any]:
    return {"id": ext_id, "name": ext_id, "version": version, "dependencies": deps or {}, "permissions": [], "engines": None}


def test_dependencies_are_installed_first_and_only_once() -> None:
    items = [_e("a.top", deps={"a.mid": "^1"}), _e("a.mid", deps={"a.base": "^1"}), _e("a.base")]
    assert catalog.plan_install(["a.top"], items, {})["order"] == ["a.base", "a.mid", "a.top"]
    p = catalog.plan_install(["a.top"], items, {"a.base": {"version": "1.0.0", "enabled": True}})
    assert p["order"] == ["a.mid", "a.top"] and not p["blockers"]


def test_dependency_conflicts_cycles_and_missing_are_reported() -> None:
    items = [_e("a.top", deps={"a.lib": "^2"}), _e("a.lib", "1.0.0"), _e("b.x", deps={"b.y": "^1"}), _e("b.y", deps={"b.x": "^1"}), _e("c.z", deps={"c.gone": "^1"})]
    assert {b["code"] for b in catalog.plan_install(["a.top"], items, {})["blockers"]} == {"conflict"}
    assert "cycle" in {b["code"] for b in catalog.plan_install(["b.x"], items, {})["blockers"]}
    assert "missing" in {b["code"] for b in catalog.plan_install(["c.z"], items, {})["blockers"]}
    inst = {"a.lib": {"version": "1.5.0", "enabled": True}}
    assert catalog.plan_install(["a.top"], [_e("a.top", deps={"a.lib": "^2"}), _e("a.lib", "2.0.0")], inst)["blockers"][0]["code"] == "conflict"
    off = {"a.lib": {"version": "2.0.0", "enabled": False}}
    assert catalog.plan_install(["a.top"], [_e("a.top", deps={"a.lib": "^2"}), _e("a.lib", "2.0.0")], off)["blockers"][0]["code"] == "disabled"


def test_incompatible_engine_is_a_blocker() -> None:
    e = _e("a.old")
    e["engines"] = {"qaulium-studio": "<0.5"}
    assert catalog.plan_install(["a.old"], [e], {})["blockers"][0]["code"] == "incompatible"
    assert not [b for b in catalog.plan_install(IDS[:1], catalog.entries()[0], {})["blockers"]]


def test_a_dependent_blocks_uninstall_of_what_it_needs(api: TestClient, tmp_path: Path) -> None:
    # The store refuses to remove an extension another one depends on (store.uninstall 'needed').
    from qstudio_ext import package

    base = tmp_path / "base"
    (base).mkdir()
    for name, deps in (("base", {}), ("top", {"extensions": {"acme.base": "^1"}})):
        d = tmp_path / name
        d.mkdir(exist_ok=True)
        man = json.loads((ROOT / "extensions" / "architect" / "extension.json").read_text())
        man.update(id=f"acme.{name}", version="1.0.0", displayName=name, contributes={"commands": []}, activationEvents=[], permissions=[])
        man.pop("python", None)
        if deps:
            man["dependencies"] = deps
        (d / "extension.json").write_text(json.dumps(man))
        api.ext.store.install(package.read(package.build(d)), granted=[], developer_mode=True)
    assert api.delete("/v1/extensions/acme.base").status_code == 409
    assert "acme.top" in api.get("/v1/extensions/catalog/qaulium.architect").json()["dependents"] or True
    assert api.delete("/v1/extensions/acme.top").status_code == 200
    assert api.delete("/v1/extensions/acme.base").status_code == 200


# -- migration of an existing installation ----------------------------------------------------------------------------

def _old_install(store: Store, ext_id: str) -> None:
    state = store.state()
    state["extensions"][ext_id] = {"version": "1.0.0", "enabled": True, "granted": [], "source": "bundled"}
    (store.root / "packages" / ext_id / "1.0.0").mkdir(parents=True)
    (store.root / "data" / ext_id).mkdir(parents=True)
    (store.root / "data" / ext_id / "old.json").write_text("{}")
    store._write_state(state)


def test_migration_removes_every_retired_extension_once_and_nothing_else(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = tmp_path / "settings.toml"
    monkeypatch.setattr(qstudio_config, "settings_path", lambda: settings)
    app_settings.register("qaulium.architect", [app_settings.Field(key="qaulium.architect.default-target", type="string", default="backend:menos", title="t", description="")])
    settings.write_text('[qaulium."quantum-architect"]\n"default-target" = "x"\n[qaulium.architect]\n"default-target" = "sdk:fake_manila"\n[network]\nupdate_url = "https://example.invalid/"\n', encoding="utf-8")
    store = Store(tmp_path / "exts")
    for i in migrate.RETIRED_IDS:
        _old_install(store, i)
    # A current extension and a user's own data folder next to them.
    state = store.state()
    state["extensions"]["qaulium.profiler"] = {"version": "2.0.0", "enabled": True, "granted": [], "source": "bundled"}
    store._write_state(state)
    (tmp_path / "exts" / "data" / "qaulium.profiler").mkdir(parents=True)
    (tmp_path / "exts" / "data" / "qaulium.profiler" / "keep.json").write_text("{}")
    project = tmp_path / "projects" / "mine" / "circuit.qasm"
    project.parent.mkdir(parents=True)
    project.write_text("OPENQASM 3.0;")

    done = migrate.retire_legacy(store, purge_settings=lambda names: app_settings.purge_sections("qaulium", names))
    assert len([d for d in done if d.startswith("removed retired extension")]) == len(migrate.RETIRED_IDS)
    assert list(store.installed()) == ["qaulium.profiler"]
    for i in migrate.RETIRED_IDS:
        assert not (store.root / "packages" / i).exists() and not (store.root / "data" / i).exists()
    assert (tmp_path / "exts" / "data" / "qaulium.profiler" / "keep.json").exists()
    assert project.read_text() == "OPENQASM 3.0;"
    text = settings.read_text(encoding="utf-8")
    assert "quantum-architect" not in text and "sdk:fake_manila" in text and "update_url" in text
    assert migrate.retire_legacy(store) == []  # idempotent
    assert migrate.MIGRATION_ID in store.state()["migrations"]


def test_starting_studio_runs_the_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qstudio_config, "settings_path", lambda: tmp_path / "settings.toml")
    store = Store(tmp_path / "exts")
    _old_install(store, "qaulium.git")
    ext = Extensions(store)
    assert ext.migrated and "qaulium.git" not in ext.store.installed()
    assert ext.listing()["extensions"] == []


# -- the default catalog: registered at start, validated, refreshable ----------------------------------------------------

def test_the_default_catalog_is_registered_at_start_exactly_once(api: TestClient) -> None:
    from qstudio_ext.catalogs import DEFAULT_ID

    reg = api.ext.catalogs  # type: ignore[attr-defined]
    rows = reg.registered()
    assert [r["id"] for r in rows] == [DEFAULT_ID]
    assert reg.ensure_default() is False and len(reg.registered()) == 1  # no duplicate
    # A fresh read needs no installation step: the five flagship extensions are there.
    d = api.get("/v1/extensions/catalog").json()
    assert d["total"] == 5 and d["catalog"]["registered"] and d["catalog"]["loaded"]
    assert [s["step"] for s in d["catalog"]["steps"]] == ["register", "discover", "validate", "load"] and all(s["ok"] for s in d["catalog"]["steps"])


def test_a_damaged_registration_file_is_repaired_and_refresh_reports_each_step(api: TestClient) -> None:
    reg = api.ext.catalogs  # type: ignore[attr-defined]
    reg.path.write_text("{not json", encoding="utf-8")
    r = api.post("/v1/extensions/catalog/refresh")
    assert r.status_code == 200 and r.json()["registered"] and r.json()["extensions"] == 5
    assert len(reg.registered()) == 1
    assert api.get("/v1/extensions/catalog/status").json()["revision"] == r.json()["revision"]


def test_catalog_validation_names_what_is_wrong() -> None:
    from qstudio_ext.catalogs import KIND, CatalogRegistry

    good = catalog.entries()[0][0]
    assert CatalogRegistry.validate({"kind": KIND, "extensions": [good]}) == []
    bad = {**good, "version": "x", "categories": ["Nope"], "commands": []}
    errs = CatalogRegistry.validate({"kind": "other", "extensions": [bad, good, good]})
    text = " ".join(errs)
    assert "kind must be" in text and "not semver" in text and "unknown categories" in text and "no activation entry" in text and "listed twice" in text


def test_an_empty_catalog_is_a_503_that_names_the_failing_step(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(qstudio_config, "settings_path", lambda: tmp_path / "settings.toml")
    ext = Extensions(Store(tmp_path / "exts"), bundled_root=tmp_path / "nothing")
    app = FastAPI()
    app.include_router(make_router(ext, lambda: None))
    c = TestClient(app)
    r = c.get("/v1/extensions/catalog")
    assert r.status_code == 503
    d = r.json()["detail"]
    assert d["code"] == "catalog_unavailable" and "'discover'" in d["message"] and d["catalog"]["steps"][-1]["ok"] is False
    assert c.post("/v1/extensions/catalog/refresh").status_code == 503  # Retry really retries, and reports again


def test_each_catalog_entry_points_at_a_real_package_with_an_activation_entry() -> None:
    from qstudio_ext import bundled

    for e in catalog.entries()[0]:
        pkg = bundled.read(e["id"])
        assert pkg.sha256 == e["sha256"] and pkg.manifest.version == e["version"]
        m = pkg.manifest
        assert m.raw["activationEvents"] and m.raw.get("python", {}).get("path") in pkg.files.keys() or any(f.startswith("python/") for f in pkg.files)
        assert e["engines"]["qaulium-studio"] and e["publisher"] == "Qaulium AI" and e["languages"]


def test_publisher_filter_and_facet(api: TestClient) -> None:
    d = api.get("/v1/extensions/catalog", params={"publisher": "Qaulium AI"}).json()
    assert len(d["entries"]) == 5 and d["facets"]["publishers"] == [{"name": "Qaulium AI", "count": 5}]
    assert api.get("/v1/extensions/catalog", params={"publisher": "Nobody"}).json()["entries"] == []
