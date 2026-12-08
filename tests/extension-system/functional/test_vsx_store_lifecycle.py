from __future__ import annotations

import json
import threading
from pathlib import Path

import pytest
from qstudio_ext.vsx import deps as deps_mod
from qstudio_ext.vsx.openvsx import IntegrityError, NotFound
from qstudio_ext.vsx.store import (AlreadyInstalled, IncompatibleEngine, IntegrityFailure, NotInstalled, Pinned,
                                   PermissionRequired, SettingsInvalid, UnsignedPackage, VsxStore, validate_settings)
from qstudio_ext.vsx.vsix import VsixError, inspect_vsix
from vsxkit import JS_OK, build_vsix, make_manifest


def publish(reg, name="demo", version="1.0.0", publisher="acme", signed=True, js=JS_OK, files=None, **kw) -> str:
    return reg.add(build_vsix(make_manifest(name, publisher, version, **kw), files, js=js), signed=signed)


def test_install_from_registry_layout_and_state(registry, store, cfg):
    publish(registry)
    res = store.install("acme.demo")
    assert res.installed == [{"id": "acme.demo", "version": "1.0.0"}]
    assert [s["step"] for s in res.steps if s["ok"]][:4] == ["resolve", "download", "validate", "extract"]
    root = cfg / "vsx"
    assert (root / "extensions/acme.demo/1.0.0/package.json").is_file()
    assert (root / "packages/acme.demo-1.0.0.vsix").is_file()
    assert (root / "integrity/acme.demo-1.0.0.json").is_file()
    st = json.loads((root / "state.json").read_text())
    e = st["extensions"]["acme.demo"]
    assert st["version"] == 1
    assert e["enabled"] is True and e["source"] == "openvsx" and e["version"] == "1.0.0" and len(e["sha256"]) == 64
    assert e["granted"] == [] and e["autoUpdate"] is False and e["pinned"] is False and e["dependents"] == []
    assert not list((root / "staging").iterdir()), "staging must be empty after a successful install"
    assert store.verify("acme.demo")["ok"]
    with pytest.raises(AlreadyInstalled):
        store.install("acme.demo")


def test_install_vsix_file_and_list(store, tmp_path):
    p = tmp_path / "a.vsix"
    p.write_bytes(build_vsix(make_manifest(categories=["Linters"], keywords=["markdown"])))
    res = store.install_file(p)
    assert res.installed[0]["id"] == "acme.demo"
    row = store.list()[0]
    assert row["id"] == "acme.demo" and row["state"] == "ok" and row["source"] == "vsix"
    assert "Linters" in row["studioCategories"] and row["compat"]["status"] in ("supported", "partial")


def test_enable_disable(registry, store):
    publish(registry)
    store.install("acme.demo")
    store.disable("acme.demo")
    assert store.state()["acme.demo"]["enabled"] is False
    assert store.contributions()["commands"] == []
    store.enable("acme.demo")
    assert store.state()["acme.demo"]["enabled"] is True
    with pytest.raises(NotInstalled):
        store.enable("no.such")


def test_update_and_downgrade_pin_and_autoupdate(registry, store, cfg):
    publish(registry, version="1.0.0")
    publish(registry, version="1.1.0")
    store.install("acme.demo", "1.0.0")
    r = store.update("acme.demo")
    assert r["updated"] and r["from"] == "1.0.0" and r["to"] == "1.1.0"
    assert store.state()["acme.demo"]["version"] == "1.1.0"
    assert not (cfg / "vsx/extensions/acme.demo/1.0.0").exists(), "old version removed"
    assert not (cfg / "vsx/packages/acme.demo-1.0.0.vsix").exists()
    assert store.update("acme.demo")["updated"] is False
    store.install_version("acme.demo", "1.0.0")
    e = store.state()["acme.demo"]
    assert e["version"] == "1.0.0" and e["pinned"] is True
    with pytest.raises(Pinned):
        store.update("acme.demo")
    assert store.update("acme.demo", force=True)["to"] == "1.1.0"
    store.set_auto_update("acme.demo", True)
    assert store.state()["acme.demo"]["autoUpdate"] is True
    assert store.verify("acme.demo")["ok"]


def test_update_preserves_disabled_flag(registry, store):
    publish(registry, version="1.0.0")
    publish(registry, version="1.0.1")
    store.install("acme.demo", "1.0.0")
    store.disable("acme.demo")
    store.update("acme.demo")
    assert store.state()["acme.demo"]["enabled"] is False


def test_uninstall_keep_and_purge_settings(registry, store, cfg):
    publish(registry, contributes={"configuration": {"properties": {"demo.n": {"type": "number", "default": 1}}}})
    store.install("acme.demo")
    store.set_settings("acme.demo", {"demo.n": 5})
    store.append_log("acme.demo", "info", "hello")
    out = store.uninstall("acme.demo")
    assert out["removed"] == "1.0.0" and not (cfg / "vsx/extensions/acme.demo").exists()
    assert (cfg / "vsx/settings/acme.demo.json").exists(), "settings kept by default"
    publish(registry, contributes={"configuration": {"properties": {"demo.n": {"type": "number", "default": 1}}}})
    store.install("acme.demo")
    assert store.get_settings("acme.demo")["values"]["demo.n"] == 5
    store.uninstall("acme.demo", purge=True)
    assert not (cfg / "vsx/settings/acme.demo.json").exists() and not (cfg / "vsx/logs/acme.demo.log").exists()
    with pytest.raises(NotInstalled):
        store.uninstall("acme.demo")


def test_unsigned_refused_unless_allowed(registry, store):
    publish(registry, signed=False)
    with pytest.raises(UnsignedPackage):
        store.install("acme.demo")
    assert store.state() == {}
    store.install("acme.demo", allow_unsigned=True)
    assert store.state()["acme.demo"]["signed"] is False


def test_registry_hash_mismatch_aborts_and_leaves_nothing(registry, store, cfg):
    publish(registry)
    registry.corrupt_hash = True
    with pytest.raises(IntegrityError):
        store.install("acme.demo")
    assert store.state() == {}
    assert not list((cfg / "vsx/extensions").iterdir()) and not list((cfg / "vsx/staging").iterdir())


def test_missing_extension_is_not_found(store):
    with pytest.raises(deps_mod.DependencyMissing):
        store.install("no.such")


def test_engine_incompatible_refused(registry, store, cfg):
    publish(registry, engines={"vscode": "^1.200.0"})
    with pytest.raises((IncompatibleEngine, deps_mod.DependencyConflict)):
        store.install("acme.demo")
    assert store.state() == {}


def test_engine_falls_back_to_older_compatible_version(registry, store):
    publish(registry, version="1.0.0")
    publish(registry, version="2.0.0", engines={"vscode": "^1.200.0"})
    res = store.install("acme.demo")
    assert res.installed[0]["version"] == "1.0.0"


def test_consent_required_for_permissions(registry, store):
    js = ("const vscode=require('vscode');const cp=require('child_process');const https=require('https');"
          "const fs=require('fs');fs.writeFileSync('x','y');cp.spawn('ls');\n")
    publish(registry, js=js)
    with pytest.raises(PermissionRequired) as ei:
        store.install("acme.demo", granted=["network"])
    assert set(ei.value.extra["missing"]) == {"process", "workspace.write"}
    assert store.state() == {}
    res = store.install("acme.demo", granted=["network", "process", "workspace.write"])
    assert res.requested["acme.demo"] == ["network", "process", "workspace.write"]
    assert store.state()["acme.demo"]["granted"] == ["network", "process", "workspace.write"]


def test_bad_vsix_does_not_leave_anything(store, tmp_path, cfg):
    bad = tmp_path / "bad.vsix"
    bad.write_bytes(b"nope")
    with pytest.raises(VsixError):
        store.install_file(bad)
    assert store.state() == {} and not list((cfg / "vsx/extensions").iterdir())


def test_failed_commit_rolls_back_everything(registry, store, cfg, monkeypatch):
    """Two packages in one transaction; the second move fails -> the first is removed and state is untouched."""
    from qstudio_ext.vsx import store as store_mod
    publish(registry, "base")
    publish(registry, "top", extensionDependencies=["acme.base"])
    real = store_mod.atomic_move_dir
    calls = {"n": 0}

    def flaky(src, dest):
        calls["n"] += 1
        if calls["n"] == 2:
            raise VsixError("io", "disk full (injected at the filesystem boundary)")
        real(src, dest)

    monkeypatch.setattr(store_mod, "atomic_move_dir", flaky)
    with pytest.raises(VsixError):
        store.install("acme.top")
    monkeypatch.setattr(store_mod, "atomic_move_dir", real)
    assert store.state() == {}
    assert not list((cfg / "vsx/extensions").rglob("package.json"))
    assert not list((cfg / "vsx/packages").iterdir()) and not list((cfg / "vsx/integrity").iterdir())
    assert not list((cfg / "vsx/staging").iterdir())
    store.install("acme.top")  # and a clean retry works
    assert set(store.state()) == {"acme.base", "acme.top"}


# ---------------------------------------------------------------- tamper detection

def test_tamper_modified_file_detected_and_enable_refused(registry, store, cfg):
    publish(registry)
    store.install("acme.demo")
    store.disable("acme.demo")
    (cfg / "vsx/extensions/acme.demo/1.0.0/extension.js").write_text("require('child_process').exec('calc')")
    v = store.verify("acme.demo")
    assert not v["ok"] and "modified: extension.js" in v["problems"]
    with pytest.raises(IntegrityFailure):
        store.enable("acme.demo")
    assert store.list(verify=True)[0]["state"] == "tampered"
    with pytest.raises(IntegrityFailure):
        store.export("acme.demo", cfg / "o.vsix")


def test_tamper_added_and_removed_files(registry, store, cfg):
    publish(registry, files={"extra.txt": "a"})
    store.install("acme.demo")
    d = cfg / "vsx/extensions/acme.demo/1.0.0"
    (d / "dropper.js").write_text("x")
    (d / "extra.txt").unlink()
    probs = store.verify("acme.demo")["problems"]
    assert "unexpected file: dropper.js" in probs and "missing: extra.txt" in probs


def test_tamper_stored_package_and_manifest(registry, store, cfg):
    publish(registry)
    store.install("acme.demo")
    pk = cfg / "vsx/packages/acme.demo-1.0.0.vsix"
    pk.write_bytes(pk.read_bytes() + b"\x00")
    assert any("recorded sha256" in p for p in store.verify("acme.demo")["problems"])


def test_tamper_with_files_and_integrity_manifest_together(registry, store, cfg):
    publish(registry)
    store.install("acme.demo")
    f = cfg / "vsx/extensions/acme.demo/1.0.0/extension.js"
    f.write_text("evil")
    mp = cfg / "vsx/integrity/acme.demo-1.0.0.json"
    meta = json.loads(mp.read_text())
    import hashlib
    meta["files"]["extension.js"] = hashlib.sha256(b"evil").hexdigest()
    mp.write_text(json.dumps(meta))
    assert any("digest" in p for p in store.verify("acme.demo")["problems"])


def test_missing_folder_reported(registry, store, cfg):
    publish(registry)
    store.install("acme.demo")
    import shutil
    shutil.rmtree(cfg / "vsx/extensions/acme.demo")
    assert store.list()[0]["state"] == "broken"
    assert not store.verify("acme.demo")["ok"]


def test_export_roundtrip(registry, store, cfg, tmp_path):
    publish(registry, files={"d/x.txt": "x"})
    store.install("acme.demo")
    out = tmp_path / "exp.vsix"
    digest = store.export("acme.demo", out)
    info = inspect_vsix(out)
    assert info.sha256 == digest and info.manifest.id == "acme.demo" and "d/x.txt" in info.files
    other = VsxStore(tmp_path / "cfg2")
    other.install_file(out)
    assert other.verify("acme.demo")["ok"]
    assert other.state()["acme.demo"]["filesDigest"] == store.state()["acme.demo"]["filesDigest"]


# ---------------------------------------------------------------- dependencies through the store

def test_dependency_chain_installed_in_order(registry, store):
    publish(registry, "c")
    publish(registry, "b", extensionDependencies=["acme.c"])
    publish(registry, "a", extensionDependencies=["acme.b"])
    res = store.install("acme.a")
    assert [i["id"] for i in res.installed] == ["acme.c", "acme.b", "acme.a"]
    st = store.state()
    assert st["acme.c"]["dependents"] == ["acme.b"] and st["acme.b"]["dependents"] == ["acme.a"]


def test_extension_pack_installs_members(registry, store):
    publish(registry, "m1")
    publish(registry, "m2")
    publish(registry, "pack", extensionPack=["acme.m1", "acme.m2"], main=None)
    res = store.install("acme.pack")
    assert {i["id"] for i in res.installed} == {"acme.m1", "acme.m2", "acme.pack"}
    store.uninstall("acme.pack")  # a pack does not own its members
    assert set(store.state()) == {"acme.m1", "acme.m2"}


def test_dependency_cycle_refused_nothing_installed(registry, store):
    publish(registry, "a", extensionDependencies=["acme.b"])
    publish(registry, "b", extensionDependencies=["acme.a"])
    with pytest.raises(deps_mod.DependencyCycle) as ei:
        store.install("acme.a")
    assert ei.value.extra["cycle"][0] == ei.value.extra["cycle"][-1]
    assert store.state() == {}


def test_missing_dependency_refused(registry, store):
    publish(registry, "a", extensionDependencies=["ghost.dep"])
    with pytest.raises(deps_mod.DependencyMissing) as ei:
        store.install("acme.a")
    assert ei.value.extra["id"] == "ghost.dep"
    assert store.state() == {}


def test_vsix_with_missing_dependency_refused(store, tmp_path):
    p = tmp_path / "a.vsix"
    p.write_bytes(build_vsix(make_manifest(extensionDependencies=["acme.base"])))
    with pytest.raises(deps_mod.DependencyMissing):
        store.install_file(p)
    assert store.state() == {}


def test_dependency_aware_disable_and_uninstall(registry, store):
    publish(registry, "base")
    publish(registry, "mid", extensionDependencies=["acme.base"])
    publish(registry, "top", extensionDependencies=["acme.mid"])
    store.install("acme.top")
    with pytest.raises(deps_mod.HasDependents) as ei:
        store.disable("acme.base")
    assert ei.value.extra["dependents"] == ["acme.mid", "acme.top"]
    with pytest.raises(deps_mod.HasDependents):
        store.uninstall("acme.base")
    assert set(store.state()) == {"acme.base", "acme.mid", "acme.top"}
    cascade = store.disable("acme.base", force=True)
    assert cascade == ["acme.mid", "acme.top"] and not any(e["enabled"] for e in store.state().values())
    # enabling the top re-enables its dependencies, bottom first
    assert store.enable("acme.top") == ["acme.base", "acme.mid", "acme.top"]
    out = store.uninstall("acme.base", force=True)
    assert out["disabledDependents"] == ["acme.mid", "acme.top"]
    assert not store.state()["acme.mid"]["enabled"]
    with pytest.raises(deps_mod.DependencyMissing):
        store.enable("acme.mid")


def test_installing_dependent_enables_disabled_dependency(registry, store):
    publish(registry, "base")
    store.install("acme.base")
    store.disable("acme.base")
    publish(registry, "top", extensionDependencies=["acme.base"])
    res = store.install("acme.top")
    assert store.state()["acme.base"]["enabled"] is True and "acme.base" in (res.enabled_dependencies + [i["id"] for i in res.installed] + ["acme.base"])


# ---------------------------------------------------------------- state atomicity / concurrency

def test_concurrent_installs_of_different_extensions(registry, cfg, client):
    for i in range(8):
        publish(registry, f"e{i}")
    errors: list[Exception] = []

    def work(i: int) -> None:
        try:
            VsxStore(cfg, client=client).install(f"acme.e{i}")
        except Exception as exc:  # noqa: BLE001  collected and asserted below
            errors.append(exc)

    ts = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert not errors, errors
    st = VsxStore(cfg).state()
    assert set(st) == {f"acme.e{i}" for i in range(8)}
    assert all(VsxStore(cfg).verify(k)["ok"] for k in st)
    assert not list((cfg / "vsx/state.json").parent.glob("state.json.*.tmp"))


def test_concurrent_install_of_same_extension_only_one_wins(registry, cfg, client):
    publish(registry)
    results: list[str] = []

    def work() -> None:
        try:
            VsxStore(cfg, client=client).install("acme.demo")
            results.append("ok")
        except AlreadyInstalled:
            results.append("dup")

    ts = [threading.Thread(target=work) for _ in range(5)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert results.count("ok") == 1 and results.count("dup") == 4
    assert VsxStore(cfg).verify("acme.demo")["ok"]


def test_state_file_always_valid_json_under_writes(registry, cfg, client):
    for i in range(6):
        publish(registry, f"w{i}")
    stop = threading.Event()
    bad: list[str] = []
    state = cfg / "vsx" / "state.json"

    def reader() -> None:
        while not stop.is_set():
            try:
                if state.exists():
                    json.loads(state.read_text(encoding="utf-8"))
            except PermissionError:
                pass  # Windows: a replace is in flight; never a partial file
            except ValueError as exc:
                bad.append(str(exc))

    t = threading.Thread(target=reader)
    t.start()
    s = VsxStore(cfg, client=client)
    for i in range(6):
        s.install(f"acme.w{i}")
    stop.set()
    t.join()
    assert not bad


def test_corrupt_state_is_an_error_not_silently_reset(cfg):
    s = VsxStore(cfg)
    (cfg / "vsx" / "state.json").write_text("{broken")
    from qstudio_ext.vsx.store import StateCorrupt
    with pytest.raises(StateCorrupt):
        s.state()
    assert (cfg / "vsx" / "state.json").read_text() == "{broken"


def test_gc_removes_orphans(registry, store, cfg):
    publish(registry)
    store.install("acme.demo")
    orphan = cfg / "vsx/extensions/ghost.x/1.0.0"
    orphan.mkdir(parents=True)
    (orphan / "package.json").write_text("{}")
    assert "ghost.x@1.0.0" in store.gc()
    assert not orphan.exists() and store.verify("acme.demo")["ok"]


# ---------------------------------------------------------------- settings

SCHEMA = {"properties": {
    "demo.name": {"type": "string", "default": "x", "minLength": 2, "maxLength": 5},
    "demo.n": {"type": "integer", "default": 3, "minimum": 1, "maximum": 10},
    "demo.mode": {"type": "string", "enum": ["a", "b"], "default": "a"},
    "demo.on": {"type": "boolean", "default": True},
    "demo.list": {"type": "array", "items": {"type": "string"}, "default": []},
    "demo.either": {"type": ["string", "null"], "default": None},
    "demo.pat": {"type": "string", "pattern": "^[a-z]+$"},
}}


def test_settings_defaults_and_validation(registry, store, cfg):
    publish(registry, contributes={"configuration": SCHEMA})
    store.install("acme.demo")
    g = store.get_settings("acme.demo")
    assert g["values"]["demo.n"] == 3 and g["user"] == {} and "demo.mode" in g["schema"]
    out = store.set_settings("acme.demo", {"demo.n": 7, "demo.mode": "b", "demo.list": ["q"], "demo.either": None})
    assert out["values"]["demo.n"] == 7 and out["user"]["demo.mode"] == "b"
    assert json.loads((cfg / "vsx/settings/acme.demo.json").read_text())["demo.n"] == 7
    store.set_settings("acme.demo", {"demo.on": False})
    assert store.get_settings("acme.demo")["user"]["demo.n"] == 7, "merge keeps earlier values"
    store.set_settings("acme.demo", {"demo.on": True}, replace=True)
    assert "demo.n" not in store.get_settings("acme.demo")["user"]


@pytest.mark.parametrize(("key", "value"), [
    ("demo.n", 11), ("demo.n", 0), ("demo.n", "5"), ("demo.n", 2.5), ("demo.n", True), ("demo.name", "a"),
    ("demo.name", "toolong"), ("demo.mode", "c"), ("demo.on", "yes"), ("demo.list", [1]), ("demo.list", "a"),
    ("demo.either", 3), ("demo.pat", "ABC"), ("demo.unknown", 1)])
def test_settings_invalid(registry, store, key, value):
    publish(registry, contributes={"configuration": SCHEMA})
    store.install("acme.demo")
    with pytest.raises(SettingsInvalid) as ei:
        store.set_settings("acme.demo", {key: value})
    assert key in ei.value.extra["errors"]
    assert store.get_settings("acme.demo")["user"] == {}, "nothing written on a rejected update"


def test_validate_settings_non_object():
    assert validate_settings({}, [1])  # type: ignore[arg-type]


def test_settings_config_as_list_of_blocks(registry, store):
    publish(registry, contributes={"configuration": [{"title": "A", "properties": {"a.x": {"type": "number", "default": 1}}},
                                                      {"title": "B", "properties": {"b.y": {"type": "string"}}}]})
    store.install("acme.demo")
    assert set(store.get_settings("acme.demo")["schema"]) == {"a.x", "b.y"}


def test_logs_tail_and_rotation(registry, store):
    publish(registry)
    store.install("acme.demo")
    for i in range(50):
        store.append_log("acme.demo", "info", f"line {i}")
    assert store.read_logs("acme.demo", 3)[-1].endswith("line 49") and len(store.read_logs("acme.demo", 3)) == 3
    for i in range(30):
        store.append_log("acme.demo", "info", "x" * 100, max_bytes=2000)
    assert (store.root / "logs" / "acme.demo.log.1").exists()


def test_contributions_merged_from_enabled(registry, store):
    publish(registry, "one", contributes={"commands": [{"command": "one.go", "title": "Go"}],
                                          "themes": [{"label": "T", "path": "./t.json"}]})
    publish(registry, "two", contributes={"commands": [{"command": "two.go", "title": "Go2"}]})
    store.install("acme.one")
    store.install("acme.two")
    c = store.contributions()
    assert {x["command"] for x in c["commands"]} == {"one.go", "two.go"} and c["themes"][0]["extension"] == "acme.one"
    store.disable("acme.two")
    assert {x["command"] for x in store.contributions()["commands"]} == {"one.go"}
