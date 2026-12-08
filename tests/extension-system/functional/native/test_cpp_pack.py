"""qaulium.cpp-pack: the manifest, the host's dependency enforcement, and every command through the real Supervisor
against a real store with the real component extensions installed."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import pytest
from conftest import EXTENSIONS, validate_manifest

from qstudio_ext.store import StoreError

PACK = EXTENSIONS / "qaulium-cpp-pack"
ID = "qaulium.cpp-pack"
sys.path.insert(0, str(PACK / "python"))

import cpp_pack.main as pack  # noqa: E402

RAW = json.loads((PACK / "extension.json").read_text(encoding="utf-8"))
COMPONENTS = ["qaulium.cpp-tools", "qaulium.themes", "qaulium.editor-tools", "qaulium.git"]
FOLDERS = {"qaulium.cpp-tools": "qaulium-cpp-tools", "qaulium.themes": "qaulium-themes", "qaulium.editor-tools": "qaulium-editor-tools", "qaulium.git": "qaulium-git"}


def test_manifest_clean_and_named_honestly() -> None:
    m, files = validate_manifest("qaulium-cpp-pack")
    assert m.rejected == [] and m.warnings == []
    assert m.display_name == "Qaulium C/C++ Pack"
    assert set(RAW["dependencies"]["extensions"]) == set(COMPONENTS)
    assert {"README.md", "CHANGELOG.md"} <= files
    readme = (PACK / "README.md").read_text(encoding="utf-8")
    assert "not the Microsoft C/C++ Extension Pack" in readme and "cannot install anything itself" in readme


def test_component_manifests_exist_and_versions_satisfy_the_pack_ranges() -> None:
    for cid, folder in FOLDERS.items():
        raw = json.loads((EXTENSIONS / folder / "extension.json").read_text(encoding="utf-8"))
        assert raw["id"] == cid
        assert pack.satisfies(raw["version"], RAW["dependencies"]["extensions"][cid]), cid


@pytest.mark.parametrize("version,rng,ok", [("1.2.3", "^1.0.0", True), ("2.0.0", "^1.0.0", False), ("0.3.1", "^0.3.0", True), ("0.4.0", "^0.3.0", False), ("1.2.9", "~1.2.0", True), ("1.3.0", "~1.2.0", False),
                                            ("1.5.0", ">=1.2 <2", True), ("2.0.0", ">=1.2 <2", False), ("1.0.0", "1.x", True), ("2.0.0", "1.x", False), ("9.9.9", "*", True), ("1.0.0-beta.1", "^1.0.0", False),
                                            ("1.0.0", "1.0.0", True), ("1.0.1", "1.0.0", False), ("3.0.0", "^1.0.0 || ^3.0.0", True), ("junk", "^1.0.0", False)])
def test_range_checker(version: str, rng: str, ok: bool) -> None:
    assert pack.satisfies(version, rng) is ok


@pytest.fixture
def empty_host(make_host):
    import uuid

    return make_host("pack-" + uuid.uuid4().hex[:8])


@pytest.fixture
def host(empty_host):
    for cid in COMPONENTS:
        empty_host.install(FOLDERS[cid])
    empty_host.install("qaulium-cpp-pack")
    return empty_host


def test_host_refuses_the_pack_until_components_are_installed(empty_host) -> None:
    with pytest.raises(StoreError) as e:
        empty_host.install("qaulium-cpp-pack")
    assert "qaulium.cpp-tools" in str(e.value) and "install it first" in str(e.value)


def test_status_when_complete(host) -> None:
    comps = host.call(ID, "cpp_pack.main:components")
    assert comps["complete"] is True and comps["warning"] is None
    assert [c["id"] for c in comps["components"]] == COMPONENTS
    assert all(c["ok"] and c["installed"] and c["enabled"] and c["version"] == "1.0.0" and c["fix"] is None for c in comps["components"])
    st = host.call(ID, "cpp_pack.main:status")
    assert st["components"]["complete"] is True
    assert isinstance(st["toolchain"]["roles"], list) and st["ready"] == (st["toolchain"]["ready"])
    plan = host.call(ID, "cpp_pack.main:install_plan")
    assert [s for s in plan["steps"] if s["kind"] == "extension"] == []


def test_a_crashed_or_disabled_component_is_reported_with_the_fix(host) -> None:
    host.store.set_status("qaulium.editor-tools", "crashed", "boom")
    try:
        comps = host.call(ID, "cpp_pack.main:components")
        row = next(c for c in comps["components"] if c["id"] == "qaulium.editor-tools")
        assert comps["complete"] is False and row["ok"] is False and "crashed: boom" in row["state"] and row["fix"]
    finally:
        host.store.set_status("qaulium.editor-tools", "ok", None)
    try:
        host.store.set_enabled("qaulium.themes", False)
    except StoreError:
        pytest.skip("the store refuses to disable a component the pack needs (dependency enforcement)")
    try:
        row = next(c for c in host.call(ID, "cpp_pack.main:components")["components"] if c["id"] == "qaulium.themes")
        assert row["ok"] is False and row["enabled"] is False and row["fix"] == "Enable qaulium.themes on the Extensions page"
        steps = host.call(ID, "cpp_pack.main:install_plan")["steps"]
        assert any(s["target"] == "qaulium.themes" and s["kind"] == "extension" for s in steps)
    finally:
        host.store.set_enabled("qaulium.themes", True)


def test_a_missing_store_file_is_reported_not_guessed(tmp_path: Path) -> None:
    class Ctx:
        folder = PACK
        data = tmp_path / "data" / ID

    out = pack.components(Ctx())
    assert out["complete"] is False and "was not found" in out["warning"]
    assert all(c["known"] is False and c["fix"] for c in out["components"])


def test_missing_components_in_a_real_empty_store(tmp_path: Path) -> None:
    from qstudio_ext.store import Store

    store = Store(tmp_path / "s")

    class Ctx:
        folder = PACK
        data = store.data_folder(ID)

    out = pack.components(Ctx())
    assert [c["state"] for c in out["components"]] == ["missing"] * 4
    assert all("POST /v1/extensions/bundled/" + c["id"] + "/install" in c["fix"] for c in out["components"])
    plan = pack.install_plan(Ctx())
    assert [s["target"] for s in plan["steps"] if s["kind"] == "extension"] == COMPONENTS


def test_a_component_with_the_wrong_version_is_flagged(tmp_path: Path) -> None:
    root = tmp_path / "s"
    (root / "data" / ID).mkdir(parents=True)
    (root / "state.json").write_text(json.dumps({"version": 1, "extensions": {c: {"version": "2.0.0", "enabled": True, "status": "ok"} for c in COMPONENTS}}), encoding="utf-8")

    class Ctx:
        folder = PACK
        data = root / "data" / ID

    rows = pack.components(Ctx())["components"]
    assert all(not r["ok"] and "does not satisfy ^1.0.0" in r["state"] and r["fix"].startswith("Update") for r in rows)
    (root / "state.json").write_text("{not json", encoding="utf-8")
    assert "cannot read" in pack.components(Ctx())["warning"]


def test_toolchain_is_real_and_reports_fixes(host) -> None:
    tc = host.call(ID, "cpp_pack.main:toolchain")
    by = {r["role"]: r for r in tc["roles"]}
    assert by["cpp-compiler"]["ok"] == (any(shutil.which(t) for t in ("g++", "clang++", "cl")))
    assert by["debugger"]["ok"] == (any(shutil.which(t) for t in ("gdb", "lldb")))
    assert by["formatter"]["ok"] == (shutil.which("clang-format") is not None)
    for r in tc["roles"]:
        assert (r["fix"] is None) == r["ok"]
        for f in r["found"]:
            assert Path(f["path"]).is_file()
    assert {m["role"] for m in tc["missing"]} == {r["role"] for r in tc["roles"] if not r["ok"]}


def test_toolchain_with_nothing_on_path(monkeypatch) -> None:
    monkeypatch.setenv("PATH", "")
    tc = pack.toolchain()
    assert tc["ready"] is False and len(tc["missing"]) == len(pack.ROLES) and all(m["fix"] for m in tc["missing"])
    assert [m["required"] for m in tc["missing"]] == [True, True, True, False, False, False]


def test_a_disabled_component_in_the_store_state(tmp_path: Path) -> None:
    root = tmp_path / "s"
    (root / "data" / ID).mkdir(parents=True)
    ext = {c: {"version": "1.0.0", "enabled": True, "status": "ok"} for c in COMPONENTS}
    ext["qaulium.git"]["enabled"] = False
    (root / "state.json").write_text(json.dumps({"version": 1, "extensions": ext}), encoding="utf-8")

    class Ctx:
        folder = PACK
        data = root / "data" / ID

    rows = {r["id"]: r for r in pack.components(Ctx())["components"]}
    assert rows["qaulium.git"]["ok"] is False and rows["qaulium.git"]["fix"] == "Enable qaulium.git on the Extensions page"
    assert rows["qaulium.themes"]["ok"] is True
    assert [s["target"] for s in pack.install_plan(Ctx())["steps"] if s["kind"] == "extension"] == ["qaulium.git"]
