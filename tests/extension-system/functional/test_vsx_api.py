"""REST contract tests through FastAPI's TestClient against make_router(tmp_config) and the local registry server."""

from __future__ import annotations

import io
import shutil
import zipfile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from qstudio_api import vsx_api
from qstudio_ext.vsx.supervisor import HostSupervisor, default_host_js
from vsxkit import JS_OK, build_vsix, make_manifest


def pub(reg, name="demo", version="1.0.0", signed=True, js=JS_OK, **kw):
    return reg.add(build_vsix(make_manifest(name, "acme", version, **kw), js=js), signed=signed)


@pytest.fixture
def api(cfg, client):
    app = FastAPI()
    router = vsx_api.make_router(cfg, None, client=client)
    app.include_router(router, prefix="/v1/vsx")
    tc = TestClient(app)
    tc.router = router  # type: ignore[attr-defined]
    return tc


def err(r, status, code):
    assert r.status_code == status, r.text
    assert r.json()["detail"]["code"] == code, r.text
    assert r.json()["detail"]["message"]


def test_search_and_details(api, registry):
    pub(registry, "mdlint", categories=["Linters"], keywords=["markdown"], contributes={"commands": [{"command": "a", "title": "A"}]})
    r = api.get("/v1/vsx/search", params={"q": "mdlint", "sort": "downloads"})
    assert r.status_code == 200
    body = r.json()
    assert body["total"] == 1 and body["offset"] == 0
    it = body["items"][0]
    assert it["id"] == "acme.mdlint" and it["installed"] is False and it["enabled"] is False and it["builtin"] is False
    assert it["compat"]["status"] == "unknown" and "Linters" in it["studioCategories"]
    d = api.get("/v1/vsx/extensions/Acme.MdLint").json()
    assert d["readme"].startswith("# readme.md") and d["changelog"] and d["versions"][0]["version"] == "1.0.0"
    assert d["versions"][0]["engines"] == {"vscode": "^1.80.0"}
    assert d["activationEvents"] and d["contributes"] == ["commands"] and d["compat"]["status"] in ("supported", "partial", "unknown")
    assert d["dependencies"] == [] and d["extensionPack"] == [] and d["repository"]
    err(api.get("/v1/vsx/extensions/acme.ghost"), 404, "not_found")
    err(api.get("/v1/vsx/extensions/not-an-id"), 400, "bad_id")
    err(api.get("/v1/vsx/extensions/acme.mdlint", params={"version": "../x"}), 400, "bad_version")
    assert api.get("/v1/vsx/search", params={"size": 0}).status_code == 422
    assert api.get("/v1/vsx/search", params={"sort": "nope"}).status_code == 422


def test_search_studio_category(api, registry):
    pub(registry, "mdlint")
    r = api.get("/v1/vsx/search", params={"q": "", "category": "Container Development"})
    assert r.status_code == 200


def test_search_registry_down_is_502(cfg):
    from qstudio_ext.vsx.openvsx import OpenVsxClient
    c = OpenVsxClient("http://127.0.0.1:9/api", allow_insecure_loopback=True, retries=0, timeout=1)
    app = FastAPI()
    app.include_router(vsx_api.make_router(cfg, None, client=c), prefix="/v1/vsx")
    err(TestClient(app).get("/v1/vsx/search", params={"q": "x"}), 502, "network_error")


def test_install_lifecycle_over_rest(api, registry):
    pub(registry, "base")
    pub(registry, "app", extensionDependencies=["acme.base"])
    r = api.post("/v1/vsx/install", json={"id": "acme.app", "granted": []})
    assert r.status_code == 200, r.text
    j = r.json()
    assert [i["id"] for i in j["installed"]] == ["acme.base", "acme.app"]
    assert {"step", "ok", "detail"} <= set(j["steps"][0]) and j["requested"] == {"acme.base": [], "acme.app": []}
    inst = api.get("/v1/vsx/installed").json()["extensions"]
    assert {e["id"] for e in inst} == {"acme.base", "acme.app"}
    base = next(e for e in inst if e["id"] == "acme.base")
    assert base["dependents"] == ["acme.app"] and base["enabled"] and base["state"] == "ok" and base["builtin"] is False
    err(api.post("/v1/vsx/install", json={"id": "acme.app"}), 409, "already_installed")
    # dependency-aware
    r = api.post("/v1/vsx/extensions/acme.base/disable")
    err(r, 409, "dependents")
    assert r.json()["detail"]["dependents"] == ["acme.app"]
    err(api.post("/v1/vsx/extensions/acme.base/uninstall"), 409, "dependents")
    assert api.post("/v1/vsx/extensions/acme.base/disable", json={"force": True}).json()["alsoDisabled"] == ["acme.app"]
    r = api.post("/v1/vsx/extensions/acme.app/enable")
    assert r.status_code == 200 and r.json()["alsoEnabled"] == ["acme.base"]
    r = api.post("/v1/vsx/extensions/acme.base/uninstall", json={"force": True})
    assert r.status_code == 200 and r.json()["disabledDependents"] == ["acme.app"]
    assert api.post("/v1/vsx/extensions/acme.app/uninstall", json={"purge": True}).json()["purged"] is True
    err(api.post("/v1/vsx/extensions/acme.app/uninstall"), 404, "not_installed")
    err(api.post("/v1/vsx/extensions/acme.app/enable"), 404, "not_installed")


def test_install_validation_errors(api, registry):
    err(api.post("/v1/vsx/install", json={"id": "bad"}), 400, "bad_id")
    err(api.post("/v1/vsx/install", json={"id": "acme.demo", "version": "1;2"}), 400, "bad_version")
    err(api.post("/v1/vsx/install", json={"id": "acme.demo", "granted": ["root"]}), 422, "bad_permission")
    assert api.post("/v1/vsx/install", json={"granted": []}).status_code == 422
    err(api.post("/v1/vsx/install", json={"id": "acme.ghost"}), 404, "dependency_missing")
    pub(registry, "uns", signed=False)
    err(api.post("/v1/vsx/install", json={"id": "acme.uns"}), 403, "unsigned")
    assert api.post("/v1/vsx/install", json={"id": "acme.uns", "allowUnsigned": True}).status_code == 200
    pub(registry, "cyc1", extensionDependencies=["acme.cyc2"])
    pub(registry, "cyc2", extensionDependencies=["acme.cyc1"])
    err(api.post("/v1/vsx/install", json={"id": "acme.cyc1"}), 422, "dependency_cycle")
    registry.corrupt_hash = True
    pub(registry, "hh")
    err(api.post("/v1/vsx/install", json={"id": "acme.hh"}), 502, "hash_mismatch")
    assert "acme.hh" not in {e["id"] for e in api.get("/v1/vsx/installed").json()["extensions"]}


def test_consent_gate(api, registry):
    js = "const vscode=require('vscode');require('https').get('x');require('child_process').spawn('a');\n"
    pub(registry, "needy", js=js)
    r = api.post("/v1/vsx/install", json={"id": "acme.needy", "granted": ["network"]})
    err(r, 403, "permission_required")
    d = r.json()["detail"]
    assert d["missing"] == ["process"] and d["requested"]["acme.needy"] == ["network", "process"]
    r = api.post("/v1/vsx/install", json={"id": "acme.needy", "granted": ["network", "process"]})
    assert r.status_code == 200 and r.json()["requested"]["acme.needy"] == ["network", "process"]
    assert api.get("/v1/vsx/installed").json()["extensions"][0]["granted"] == ["network", "process"]


def test_install_vsix_upload(api):
    data = build_vsix(make_manifest("up"))
    r = api.post("/v1/vsx/install-vsix", files={"file": ("up.vsix", data, "application/octet-stream")}, data={"granted": "[]"})
    assert r.status_code == 200, r.text
    assert r.json()["installed"] == [{"id": "acme.up", "version": "1.0.0"}]
    e = api.get("/v1/vsx/installed").json()["extensions"][0]
    assert e["source"] == "vsix"
    err(api.post("/v1/vsx/install-vsix", files={"file": ("up.vsix", data)}), 409, "already_installed")


def test_install_vsix_consent_and_granted_formats(api):
    js = "const vscode=require('vscode');require('child_process').spawn('a');\n"
    data = build_vsix(make_manifest("p"), js=js)
    r = api.post("/v1/vsx/install-vsix", files={"file": ("p.vsix", data)}, data={"granted": ""})
    err(r, 403, "permission_required")
    r = api.post("/v1/vsx/install-vsix", files={"file": ("p.vsix", data)}, data={"granted": "process,network"})
    assert r.status_code == 200


@pytest.mark.parametrize(("payload", "status", "code"), [
    (b"definitely not a zip", 422, "vsix_bad_zip"),
    (b"", 400, "missing_file"),
])
def test_install_vsix_bad_files(api, payload, status, code):
    err(api.post("/v1/vsx/install-vsix", files={"file": ("x.vsix", payload)}), status, code)


def test_install_vsix_other_failures(api):
    err(api.post("/v1/vsx/install-vsix", json={"a": 1}), 415, "unsupported_media_type")
    err(api.post("/v1/vsx/install-vsix", data={"granted": "[]"}, files={"other": ("x", b"y")}), 400, "missing_file")
    err(api.post("/v1/vsx/install-vsix", files={"file": ("x.vsix", build_vsix(make_manifest()))}, data={"granted": "[bad"}), 400, "bad_granted")
    err(api.post("/v1/vsx/install-vsix", files={"file": ("x.vsix", build_vsix(make_manifest()))}, data={"granted": "root"}), 422, "bad_permission")
    bad_manifest = build_vsix(make_manifest(version="nope"))
    r = api.post("/v1/vsx/install-vsix", files={"file": ("x.vsix", bad_manifest)})
    err(r, 422, "invalid_manifest")
    assert r.json()["detail"]["field"] == "version"
    traversal = io.BytesIO()
    with zipfile.ZipFile(traversal, "w") as zf:
        zf.writestr("extension.vsixmanifest", "<x/>")
        zf.writestr("extension/package.json", "{}")
        zf.writestr("../../evil.txt", "x")
    err(api.post("/v1/vsx/install-vsix", files={"file": ("x.vsix", traversal.getvalue())}), 422, "vsix_bad_name")
    assert api.get("/v1/vsx/installed").json()["extensions"] == []


def test_upload_size_cap(api, monkeypatch):
    monkeypatch.setattr(vsx_api, "MAX_UPLOAD_BYTES", 2000)
    big = build_vsix(make_manifest("big"), {"pad.bin": __import__("os").urandom(5000)})
    err(api.post("/v1/vsx/install-vsix", files={"file": ("b.vsix", big)}), 413, "too_large")
    assert api.get("/v1/vsx/installed").json()["extensions"] == []


def test_update_install_version_auto_update(api, registry):
    pub(registry, version="1.0.0")
    pub(registry, version="1.2.0")
    assert api.post("/v1/vsx/install", json={"id": "acme.demo", "version": "1.0.0"}).status_code == 200
    r = api.post("/v1/vsx/extensions/acme.demo/update")
    assert r.status_code == 200 and r.json()["updated"] and r.json()["to"] == "1.2.0"
    assert api.post("/v1/vsx/extensions/acme.demo/update").json()["updated"] is False
    r = api.post("/v1/vsx/extensions/acme.demo/install-version", json={"version": "1.0.0"})
    assert r.status_code == 200 and r.json()["installed"][0]["version"] == "1.0.0"
    err(api.post("/v1/vsx/extensions/acme.demo/install-version", json={"version": "1.0.0"}), 409, "already_installed")
    err(api.post("/v1/vsx/extensions/acme.demo/install-version", json={"version": "9.9.9"}), 404, "dependency_missing")
    err(api.post("/v1/vsx/extensions/acme.demo/update"), 409, "pinned")
    assert api.post("/v1/vsx/extensions/acme.demo/update", json={"force": True}).json()["to"] == "1.2.0"
    assert api.put("/v1/vsx/extensions/acme.demo/auto-update", json={"enabled": True}).json() == {"id": "acme.demo", "autoUpdate": True}
    assert api.get("/v1/vsx/installed").json()["extensions"][0]["autoUpdate"] is True
    assert api.put("/v1/vsx/extensions/acme.demo/auto-update", json={"enabled": "maybe"}).status_code == 422
    err(api.put("/v1/vsx/extensions/acme.nope/auto-update", json={"enabled": True}), 404, "not_installed")


def test_update_needing_new_permission_is_refused(api, registry):
    pub(registry, version="1.0.0")
    api.post("/v1/vsx/install", json={"id": "acme.demo"})
    pub(registry, version="2.0.0", js="const vscode=require('vscode');require('child_process').spawn('x');\n")
    err(api.post("/v1/vsx/extensions/acme.demo/update"), 403, "permission_required")
    assert api.get("/v1/vsx/installed").json()["extensions"][0]["installedVersion"] == "1.0.0"
    assert api.post("/v1/vsx/extensions/acme.demo/update", json={"granted": ["process"]}).json()["to"] == "2.0.0"


def test_settings_logs_export_verify(api, registry, cfg):
    pub(registry, contributes={"configuration": {"properties": {"demo.n": {"type": "integer", "default": 2, "minimum": 1}}}})
    api.post("/v1/vsx/install", json={"id": "acme.demo"})
    g = api.get("/v1/vsx/extensions/acme.demo/settings").json()
    assert g["values"] == {"demo.n": 2} and "demo.n" in g["schema"]
    assert api.put("/v1/vsx/extensions/acme.demo/settings", json={"demo.n": 5}).json()["values"] == {"demo.n": 5}
    assert api.put("/v1/vsx/extensions/acme.demo/settings", json={"values": {"demo.n": 6}}).json()["user"] == {"demo.n": 6}
    r = api.put("/v1/vsx/extensions/acme.demo/settings", json={"demo.n": 0})
    err(r, 422, "settings_invalid")
    assert "demo.n" in r.json()["detail"]["errors"]
    err(api.put("/v1/vsx/extensions/acme.demo/settings", json={"nope": 1}), 422, "settings_invalid")
    assert api.get("/v1/vsx/extensions/acme.demo/settings").json()["user"] == {"demo.n": 6}
    assert api.get("/v1/vsx/extensions/acme.demo/logs").json() == {"id": "acme.demo", "lines": []}
    api.router.vsx_store.append_log("acme.demo", "info", "hi")
    assert api.get("/v1/vsx/extensions/acme.demo/logs", params={"tail": 5}).json()["lines"][0].endswith("hi")
    assert api.get("/v1/vsx/extensions/acme.demo/logs", params={"tail": 0}).status_code == 422
    err(api.get("/v1/vsx/extensions/acme.zzz/logs"), 404, "not_installed")
    assert api.get("/v1/vsx/extensions/acme.demo/verify").json()["ok"] is True
    r = api.post("/v1/vsx/extensions/acme.demo/export")
    assert r.status_code == 200 and r.headers["content-type"] == "application/octet-stream"
    assert zipfile.ZipFile(io.BytesIO(r.content)).namelist().count("extension/package.json") == 1
    import hashlib
    assert r.headers["x-content-sha256"] == hashlib.sha256(r.content).hexdigest()
    # tamper -> verify fails, export refused, enable refused
    (cfg / "vsx/extensions/acme.demo/1.0.0/extension.js").write_text("evil")
    assert api.get("/v1/vsx/extensions/acme.demo/verify").json()["ok"] is False
    err(api.post("/v1/vsx/extensions/acme.demo/export"), 409, "integrity_failed")
    api.post("/v1/vsx/extensions/acme.demo/disable")
    err(api.post("/v1/vsx/extensions/acme.demo/enable"), 409, "integrity_failed")
    assert api.get("/v1/vsx/installed", params={"verify": True}).json()["extensions"][0]["state"] == "tampered"


def test_contributions_categories_host_without_host(api, registry, monkeypatch):
    pub(registry, "c1", categories=["Linters"], contributes={"commands": [{"command": "c1.go", "title": "G"}]})
    api.post("/v1/vsx/install", json={"id": "acme.c1"})
    c = api.get("/v1/vsx/contributions").json()
    assert set(c) >= {"commands", "menus", "keybindings", "languages", "grammars", "themes", "iconThemes", "snippets",
                      "configuration", "views", "viewContainers", "statusBar", "debuggers", "taskDefinitions", "problemMatchers"}
    assert c["commands"][0]["command"] == "c1.go"
    cats = api.get("/v1/vsx/categories").json()["categories"]
    assert len(cats) == 20
    # `installed` is what this machine has; `count` is the registry total (see test_vsx_recommended.py)
    assert next(x for x in cats if x["name"] == "Linters")["installed"] == 1
    assert next(x for x in cats if x["name"] == "Themes")["installed"] == 0


def test_host_unavailable_paths(cfg, client):
    def no_host(store):
        from qstudio_ext.vsx.supervisor import HostError
        raise HostError("NODE_MISSING", "node was not found")
    app = FastAPI()
    app.include_router(vsx_api.make_router(cfg, no_host, client=client), prefix="/v1/vsx")
    tc = TestClient(app)
    h = tc.get("/v1/vsx/host").json()
    assert h["state"] == "stopped" and h["pid"] is None and "node was not found" in h["error"]
    err(tc.post("/v1/vsx/commands/a.b/run", json={"args": []}), 503, "host_unavailable")
    err(tc.post("/v1/vsx/language/diagnostics", json={"uri": "file:///a.py", "text": "x"}), 503, "host_unavailable")
    err(tc.post("/v1/vsx/commands/bad cmd/run", json={}), 400, "bad_command")
    err(tc.post("/v1/vsx/commands/a.b/run", json={"args": "x"}), 400, "bad_args")
    err(tc.post("/v1/vsx/language/diagnostics", json={"text": "x"}), 400, "bad_request")
    err(tc.post("/v1/vsx/host/explode"), 404, "not_found")


HOST = default_host_js()


@pytest.mark.skipif(not HOST.is_file() or shutil.which("node") is None, reason="vscode-host/host.js or node missing")
def test_rest_with_real_host(cfg, client, registry, tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    made: list[HostSupervisor] = []

    def factory(store):
        s = HostSupervisor(host_js=HOST, workspace_root=ws, storage_path=store.root / "storage",
                           extension_roots=[store.root / "extensions"], start_timeout=30, request_timeout=30)
        made.append(s)
        return s

    app = FastAPI()
    app.include_router(vsx_api.make_router(cfg, factory, client=client), prefix="/v1/vsx")
    tc = TestClient(app)
    js = ("const vscode = require('vscode');\nexports.activate = () => { vscode.commands.registerCommand('demo.mul', (a, b) => a * b); };\n")
    pub(registry, "mul", js=js, contributes={"commands": [{"command": "demo.mul", "title": "Mul"}]})
    try:
        assert tc.get("/v1/vsx/host").json()["state"] == "stopped"
        r = tc.post("/v1/vsx/host/start")
        assert r.status_code == 200 and r.json()["state"] == "running" and r.json()["pid"]
        r = tc.post("/v1/vsx/install", json={"id": "acme.mul"})
        assert r.status_code == 200 and any(s["step"] == "host" and s["ok"] for s in r.json()["steps"]), r.text
        assert tc.get("/v1/vsx/host").json()["loaded"] == ["acme.mul"]
        tc.post("/v1/vsx/extensions/acme.mul/enable")
        r = tc.post("/v1/vsx/commands/demo.mul/run", json={"args": [6, 7]})
        assert r.status_code == 200 and r.json() == {"value": 42}, r.text
        r = tc.post("/v1/vsx/language/diagnostics", json={"uri": "file:///w/a.txt", "languageId": "plaintext", "text": "hello"})
        assert r.status_code == 200 and "diagnostics" in r.json()
        r = tc.post("/v1/vsx/language/diagnostics", json={"uri": "file:///w/a.txt", "languageId": "plaintext", "text": "hello2"})
        assert r.status_code == 200
        tc.post("/v1/vsx/extensions/acme.mul/disable")
        assert tc.get("/v1/vsx/host").json()["loaded"] == []
        assert tc.post("/v1/vsx/host/restart").json()["state"] == "running"
        assert tc.post("/v1/vsx/host/stop").json()["state"] == "stopped"
    finally:
        for s in made:
            s.stop()
