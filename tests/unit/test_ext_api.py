"""The extension routes end to end: receive, consent, install, hot-load, update, run, serve, Safe Mode, bisect."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from extkit import folder, qext, signing  # noqa: F401
from fastapi import FastAPI
from fastapi.testclient import TestClient

import qstudio_config
from qstudio_api.extensions_api import Extensions, make_router
from qstudio_config import app_settings
from qstudio_ext import runtime
from qstudio_ext.store import Store


@pytest.fixture
def api(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setattr(qstudio_config, "settings_path", lambda: tmp_path / "settings.toml")
    ext = Extensions(Store(tmp_path / "exts"))
    app = FastAPI()
    app.include_router(make_router(ext, lambda: None))
    client = TestClient(app)
    client.ext = ext  # type: ignore[attr-defined]
    yield client
    ext.supervisor.stop_all()
    for i in list(ext.store.installed()):
        app_settings.unregister(i)
    runtime.safe_mode = False


def put(api: TestClient, data: bytes, granted: list[str] | None = None, **kw: Any) -> dict[str, Any]:
    r = api.post("/v1/extensions/packages", content=data, headers={"content-type": "application/octet-stream"})
    assert r.status_code == 200, r.text
    got = r.json()
    body = {"granted": granted if granted is not None else got["plan"]["permissions"], **kw}
    return api.post(f"/v1/extensions/packages/{got['handle']}/install", json=body).json()


def ui(contrib: dict[str, Any]) -> list[tuple[str, str]]:
    """What the interface shows, as (kind, id-or-command) pairs, for snapshot comparison."""
    return sorted((c["kind"], c.get("id") or c.get("command") or c.get("key") or "") for c in contrib["items"])


def test_receive_shows_the_plan_and_installs_only_with_consent(api: TestClient, tmp_path: Path, signing: bytes) -> None:
    data = qext(tmp_path / "1", signing, permissions=["workflow.read", "engine.run"])
    r = api.post("/v1/extensions/packages", content=data).json()
    assert r["plan"] == {**r["plan"], "action": "install", "blockers": [], "new_permissions": ["workflow.read", "engine.run"]}
    assert r["package"]["signed_by"] and "Version 1.0.0" in r["readme"]
    assert {p["name"] for p in r["package"]["permissions"]} == {"workflow.read", "engine.run"}
    refused = api.post(f"/v1/extensions/packages/{r['handle']}/install", json={"granted": ["workflow.read"]})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "consent"
    assert api.post(f"/v1/extensions/packages/{r['handle']}/install", json={"granted": ["workflow.read", "engine.run"]}).json()["state"]["version"] == "1.0.0"


def test_contributions_load_update_in_place_and_go_away(api: TestClient, tmp_path: Path, signing: bytes) -> None:
    empty = api.get("/v1/extensions/contributions").json()
    assert empty["items"] == []
    put(api, qext(tmp_path / "1", signing, version="1.0.0"))
    c1 = api.get("/v1/extensions/contributions").json()
    assert ui(c1) == [("commands", "acme.tools.hello"), ("commands", "acme.tools.open"), ("menus", "acme.tools.hello"), ("menus", "acme.tools.open"), ("settings", "acme.tools.depth"), ("views", "acme.tools.main")]
    assert "acme.tools.depth" in {f.key for f in app_settings.fields()}
    assert api.get("/v1/extensions/contributions", params={"since": c1["revision"]}).json() == {"revision": c1["revision"], "unchanged": True}
    # An update that renames one command, drops another and adds a menu entry: no stale and no duplicate entries.
    cmds = [{"id": "acme.tools.hello", "title": "Greet", "run": {"kind": "service", "function": "acme_svc.main:hello"}},
            {"id": "acme.tools.report", "title": "Report", "run": {"kind": "openView", "view": "acme.tools.main"}}]
    contributes = {"commands": cmds, "views": [{"id": "acme.tools.main", "title": "Acme", "entry": "ui/index.html"}],
                   "menus": {"view": [{"command": "acme.tools.report"}], "sendTo": [{"command": "acme.tools.hello"}], "commandPalette": [{"command": "acme.tools.report"}]}}
    put(api, qext(tmp_path / "2", signing, version="1.1.0", contributes=contributes))
    c2 = api.get("/v1/extensions/contributions").json()
    assert c2["revision"] != c1["revision"]
    assert ui(c2) == [("commands", "acme.tools.hello"), ("commands", "acme.tools.report"), ("menus", "acme.tools.hello"), ("menus", "acme.tools.report"), ("menus", "acme.tools.report"), ("views", "acme.tools.main")]
    assert [c["title"] for c in c2["items"] if c["kind"] == "commands"] == ["Greet", "Report"]
    assert len({(c["kind"], c.get("place"), c.get("id") or c.get("command")) for c in c2["items"]}) == len(c2["items"])  # no duplicate
    assert "acme.tools.depth" not in {f.key for f in app_settings.fields()}  # the dropped setting is gone
    # Disabled: everything goes; for one project only: gone there, still elsewhere.
    api.post("/v1/extensions/acme.tools/disable", json={"project": "p1"})
    assert api.get("/v1/extensions/contributions", params={"project": "p1"}).json()["items"] == []
    assert api.get("/v1/extensions/contributions", params={"project": "p2"}).json()["items"]
    api.post("/v1/extensions/acme.tools/disable", json={})
    assert api.get("/v1/extensions/contributions").json()["items"] == []
    api.post("/v1/extensions/acme.tools/enable", json={})
    api.delete("/v1/extensions/acme.tools")
    assert api.get("/v1/extensions/contributions").json()["items"] == []


def test_keybinding_conflicts_are_reported_not_doubled(api: TestClient, tmp_path: Path, signing: bytes) -> None:
    for name in ("acme.one", "acme.two"):
        cmds = [{"id": f"{name}.go", "title": "Go", "run": {"kind": "openView", "view": f"{name}.v"}}]
        put(api, qext(tmp_path / name, signing, ext_id=name, python=False, contributes={"commands": cmds, "keybindings": [{"command": f"{name}.go", "key": "Mod+Shift+G"}]}))
    c = api.get("/v1/extensions/contributions").json()
    assert [k["extension"] for k in c["items"] if k["kind"] == "keybindings"] == ["acme.one"]
    assert c["conflicts"] == ["Mod+Shift+G: acme.two asks for it, acme.one has it; acme.two's binding is not used"]


def test_service_commands_run_in_the_extensions_process(api: TestClient, tmp_path: Path, signing: bytes) -> None:
    put(api, qext(tmp_path / "1", signing))
    r = api.post("/v1/extensions/acme.tools/commands/acme.tools.hello", json={"payload": {"a": 1}}).json()
    assert r["value"]["echo"] == {"a": 1} and r["logs"][0]["text"] == "hello from acme.tools" and r["showIn"] == "output"
    assert api.post("/v1/extensions/acme.tools/commands/acme.tools.open", json={}).status_code == 404  # a view command, not a service one
    assert api.get("/v1/extensions").json()["extensions"][0]["running"] is True


def test_a_workflow_command_needs_workflow_read(api: TestClient, tmp_path: Path, signing: bytes) -> None:
    cmds = [{"id": "acme.tools.hello", "title": "Hello", "input": "workflow", "run": {"kind": "service", "function": "acme_svc.main:hello"}}]
    put(api, qext(tmp_path / "1", signing, permissions=[], commands=cmds, contributes={"commands": cmds}))
    r = api.post("/v1/extensions/acme.tools/commands/acme.tools.hello", json={"payload": {"graph": {}}})
    assert r.status_code == 403 and "workflow.read" in r.json()["detail"]["message"]


def test_view_files_are_served_under_their_own_policy(api: TestClient, tmp_path: Path, signing: bytes) -> None:
    put(api, qext(tmp_path / "1", signing))
    r = api.get("/v1/extensions/acme.tools/files/ui/index.html")
    assert r.status_code == 200 and "Acme view" in r.text
    csp = r.headers["content-security-policy"]
    assert "connect-src 'none'" in csp and "/v1/extensions/acme.tools/files/" in csp and "frame-ancestors 'self'" in csp
    for path in ("python/acme_svc/main.py", "extension.json", "ui/../extension.json", "ui/%2e%2e/extension.json"):
        assert api.get(f"/v1/extensions/acme.tools/files/{path}").status_code == 404, path


def test_safe_mode_starts_nothing(api: TestClient, tmp_path: Path, signing: bytes) -> None:
    put(api, qext(tmp_path / "1", signing))
    runtime.safe_mode = True
    c = api.get("/v1/extensions/contributions").json()
    assert c["safe_mode"] is True and c["items"] == []
    r = api.post("/v1/extensions/acme.tools/commands/acme.tools.hello", json={})
    assert r.status_code == 409 and "Safe Mode" in r.json()["detail"]["message"]
    assert api.get("/v1/extensions").json()["extensions"][0]["state"]["enabled"] is True  # nothing changed on disk


def test_bisect_finds_the_extension_behind_a_problem(api: TestClient, tmp_path: Path, signing: bytes) -> None:
    names = [f"acme.e{i}" for i in range(5)]
    for n in names:
        put(api, qext(tmp_path / n, signing, ext_id=n, python=False, contributes={}))
    culprit = "acme.e3"
    status = api.post("/v1/extensions/bisect/start").json()
    steps = 0
    while not status["done"]:
        off = set(status["off"])
        assert set(api.get("/v1/extensions/contributions").json()["active"]) == set(names) - off
        status = api.post("/v1/extensions/bisect/answer", json={"good": culprit in off}).json()
        steps += 1
    assert status["culprit"] == culprit and steps <= 3
    assert set(api.get("/v1/extensions/contributions").json()["active"]) == set(names)  # everything back on


def test_unpacked_extensions_need_developer_mode_and_reload_live(api: TestClient, tmp_path: Path) -> None:
    d = folder(tmp_path / "dev", ext_id="acme.dev", python=False, contributes={"commands": [{"id": "acme.dev.a", "title": "A", "run": {"kind": "openView", "view": "acme.dev.v"}}]})
    r = api.post("/v1/extensions/dev/load", json={"path": str(d), "granted": ["workflow.read"]})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "developer_mode_off"
    app_settings.set_values({"extensions.developer_mode": True})
    assert api.post("/v1/extensions/dev/load", json={"path": str(d), "granted": ["workflow.read"]}).status_code == 200
    c1 = api.get("/v1/extensions/contributions").json()
    assert [c["title"] for c in c1["items"]] == ["A"] and c1["unsigned"] == ["acme.dev"]
    import json
    import time

    time.sleep(0.01)
    m = json.loads((d / "extension.json").read_text())
    m["contributes"]["commands"][0]["title"] = "A, edited"
    (d / "extension.json").write_text(json.dumps(m))
    c2 = api.get("/v1/extensions/contributions", params={"since": c1["revision"]}).json()
    assert [c["title"] for c in c2["items"]] == ["A, edited"]
    app_settings.set_values({"extensions.developer_mode": False})
    assert api.get("/v1/extensions/contributions").json()["items"] == []  # unpacked ones run only in developer mode


def test_errors_say_what_went_wrong(api: TestClient, tmp_path: Path, signing: bytes) -> None:
    r = api.post("/v1/extensions/packages", content=b"not a zip")
    assert r.status_code == 422 and r.json()["detail"]["code"] == "package_format"
    assert api.post("/v1/extensions/packages/" + "0" * 64 + "/install", json={}).status_code == 404
    assert api.post("/v1/extensions/nobody.x/rollback").status_code == 404


#: The extension host's share of start-up (docs/DECISIONS.md D16): recover the store and compute every
#: contribution of 20 installed extensions, cold. Nothing is started: service processes start on first use.
STARTUP_BUDGET_S = 0.5


def test_startup_cost_with_twenty_extensions_is_within_budget(tmp_path: Path, signing: bytes) -> None:
    import time

    store = Store(tmp_path / "exts")
    for i in range(20):
        name = f"acme.e{i:02d}"
        cmds = [{"id": f"{name}.c{j}", "title": f"C{j}", "run": {"kind": "openView", "view": f"{name}.v"}} for j in range(5)]
        data = qext(tmp_path / name, signing, ext_id=name, python=False, contributes={"commands": cmds, "views": [{"id": f"{name}.v", "title": "V", "entry": "ui/index.html"}], "menus": {"view": [{"command": f"{name}.c0"}]}})
        handle, pkg = store.receive(data)
        store.install(store.incoming(handle), granted=pkg.manifest.permissions)
    t = time.perf_counter()
    ext = Extensions(Store(tmp_path / "exts"))
    got = ext.contributions(None)
    took = time.perf_counter() - t
    assert len(got["items"]) == 20 * 7 and ext.supervisor.running() == {}
    assert took < STARTUP_BUDGET_S, f"{took:.3f} s"
    print(f"extension host start with 20 extensions: {took * 1000:.1f} ms")
    for i in list(ext.store.installed()):
        app_settings.unregister(i)
