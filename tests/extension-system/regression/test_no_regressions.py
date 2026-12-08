"""Installing, activating, crashing, disabling and removing VS Code extensions must not change anything else.

What is checked here (the brief's regression list), and how:

* existing API routes and the Qaulium `.qext` extension store: same answers before and after VS Code extensions come and go
* Studio's own settings file: never written by the VS Code extension system
* the quantum build path (Build Factory IR for every fixture graph): byte-identical before and after
* a crashing extension host: the API, projects and settings keep working; the host recovers
* terminal, debugger, file explorer: Studio has no terminal or DAP client, so the contract is that the corresponding VS Code APIs
  are *refused loudly* and never crash anything (see the host's own tests); the project/file routes keep answering.

The frontend's existing 600+ vitest tests and the shell Playwright specs are the editor/UI regression; they are run and
recorded in docs/extension-system/IMPLEMENTATION_REPORT.md.
"""

from __future__ import annotations

import hashlib
import json
import os
import signal
import time
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from vsxkit import build_vsix, make_manifest

REPO = Path(__file__).resolve().parents[3]
GRAPHS = REPO / "tests" / "fixtures" / "graphs"


@pytest.fixture(scope="module")
def api() -> TestClient:
    from qstudio_api.main import app

    return TestClient(app)


def digest(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()


def install_demo(api: TestClient, name: str = "regress", granted: list[str] | None = None) -> dict[str, Any]:
    js = "const vscode = require('vscode');\nexports.activate = (ctx) => { ctx.subscriptions.push(vscode.commands.registerCommand('regress.ping', () => 'pong')); };\n"
    vsix = build_vsix(make_manifest(name=name, publisher="acme", main="extension/extension.js", activationEvents=["onStartupFinished"]), js=js)
    r = api.post("/v1/vsx/install-vsix", files={"file": (f"{name}.vsix", vsix, "application/octet-stream")}, data={"granted": json.dumps(granted or [])})
    assert r.status_code == 200, r.text[:300]
    return r.json()


def snapshot(api: TestClient) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for path in ("/health", "/auth/config", "/nodes", "/backends", "/compilers", "/v1/extensions", "/v1/projects"):
        r = api.get(path)
        assert r.status_code == 200, (path, r.status_code)
        body = r.json()
        if path == "/v1/extensions":
            body = {k: v for k, v in body.items() if k != "recovered"}
        if path == "/health":
            body = {k: body.get(k) for k in ("ok", "auth", "environment", "store")}
        out[path] = digest(body)
    return out


def test_existing_routes_and_the_qext_store_are_unchanged_by_the_whole_vsx_lifecycle(api: TestClient) -> None:
    before = snapshot(api)
    install_demo(api)
    assert api.post("/v1/vsx/host/start").json()["state"] == "running"
    assert api.post("/v1/vsx/commands/regress.ping/run", json={"args": []}).json()["value"] == "pong"
    assert snapshot(api) == before, "an installed and running VS Code extension changed an existing route's answer"
    api.post("/v1/vsx/extensions/acme.regress/disable")
    api.post("/v1/vsx/extensions/acme.regress/enable")
    api.post("/v1/vsx/extensions/acme.regress/uninstall")
    api.post("/v1/vsx/host/stop")
    assert snapshot(api) == before, "uninstalling left a trace in an existing route's answer"


def test_the_vscode_extension_system_never_writes_studios_settings_file(api: TestClient) -> None:
    import qstudio_config

    path = Path(qstudio_config.settings_path())
    before = (path.exists(), path.read_bytes() if path.exists() else None)
    install_demo(api, "settings-probe")
    api.post("/v1/vsx/extensions/acme.settings-probe/uninstall")
    assert (path.exists(), path.read_bytes() if path.exists() else None) == before


def test_vsx_data_lives_in_its_own_folder_next_to_the_qext_store(api: TestClient) -> None:
    install_demo(api, "layout-probe")
    try:
        db = os.environ["QSTUDIO_DB"]
        base = Path(db).parent
        assert (base / "vsx" / "extensions").is_dir() and (base / "vsx" / "state.json").is_file()
        assert not (base / "extensions" / "acme.layout-probe").exists(), "the VS Code extension leaked into the .qext store"
    finally:
        api.post("/v1/vsx/extensions/acme.layout-probe/uninstall")


@pytest.mark.parametrize("graph", sorted(p.name for p in GRAPHS.glob("*.json")))
def test_the_quantum_build_path_is_byte_identical_with_the_extension_host_running(api: TestClient, graph: str) -> None:
    from qstudio_build import BuildError, get_build_factory

    def build() -> str:
        g = json.loads((GRAPHS / graph).read_text())
        try:
            return get_build_factory("python").build(g).to_json()
        except BuildError as exc:
            return json.dumps([d.to_json() for d in exc.diagnostics], sort_keys=True)

    alone = build()
    install_demo(api, "quantum-probe")
    api.post("/v1/vsx/host/start")
    try:
        assert build() == alone
    finally:
        api.post("/v1/vsx/extensions/acme.quantum-probe/uninstall")
        api.post("/v1/vsx/host/stop")


def test_a_crashing_host_does_not_take_the_api_down_and_recovers(api: TestClient) -> None:
    install_demo(api, "crash-probe")
    try:
        st = api.post("/v1/vsx/host/start").json()
        assert st["state"] == "running" and st["pid"]
        os.kill(int(st["pid"]), signal.SIGTERM)  # the host dies abruptly
        time.sleep(1.0)
        # Everything else keeps answering while the host is dead...
        for path in ("/health", "/v1/projects", "/v1/extensions", "/v1/vsx/installed"):
            assert api.get(path).status_code == 200, path
        # ...and the host comes back on the next use, with the extension loaded again.
        r = api.post("/v1/vsx/commands/regress.ping/run", json={"args": []})
        assert r.status_code == 200 and r.json()["value"] == "pong", r.text[:300]
        after = api.get("/v1/vsx/host").json()
        assert after["state"] == "running" and after["pid"] != st["pid"] and after["restarts"] >= 1, after
    finally:
        api.post("/v1/vsx/extensions/acme.crash-probe/uninstall")
        api.post("/v1/vsx/host/stop")


def test_uninstalling_removes_every_registered_contribution(api: TestClient) -> None:
    install_demo(api, "contrib-probe")
    api.post("/v1/vsx/host/start")
    assert api.post("/v1/vsx/commands/regress.ping/run", json={"args": []}).json()["value"] == "pong"  # it really is registered
    api.post("/v1/vsx/extensions/acme.contrib-probe/uninstall")
    contributions = api.get("/v1/vsx/contributions").json()
    assert "acme.contrib-probe" not in json.dumps(contributions).lower()
    assert api.get("/v1/vsx/host").json()["loaded"].count("acme.contrib-probe") == 0
    api.post("/v1/vsx/host/stop")


def test_unsupported_vscode_apis_are_refused_loudly_not_silently(api: TestClient) -> None:
    """Terminal, debugger and tasks: Studio has none of these, so an extension that tries them fails visibly and the host lives."""
    js = ("const vscode = require('vscode');\n"
          "exports.activate = (ctx) => { ctx.subscriptions.push(vscode.commands.registerCommand('regress.debug', async () => {\n"
          "  try { await vscode.debug.startDebugging(undefined, {type:'x', request:'launch', name:'n'}); return 'started'; }\n"
          "  catch (e) { return 'refused: ' + e.message; } })); };\n")
    vsix = build_vsix(make_manifest(name="loud", publisher="acme", main="extension/extension.js", activationEvents=["onStartupFinished"]), js=js)
    assert api.post("/v1/vsx/install-vsix", files={"file": ("loud.vsix", vsix, "application/octet-stream")}, data={"granted": "[]"}).status_code == 200
    try:
        api.post("/v1/vsx/host/start")
        value = api.post("/v1/vsx/commands/regress.debug/run", json={"args": []}).json()["value"]
        assert value.startswith("refused:") and "startDebugging" in value, value
        assert api.get("/v1/vsx/host").json()["state"] == "running"
    finally:
        api.post("/v1/vsx/extensions/acme.loud/uninstall")
        api.post("/v1/vsx/host/stop")
