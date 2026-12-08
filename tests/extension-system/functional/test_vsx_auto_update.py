"""Auto Update: flagged extensions update on a pass, pinned ones do not, and an update can never exceed the permissions
the person already granted. Runs against the local Open VSX-shaped registry (no network)."""

from __future__ import annotations

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from qstudio_api import vsx_api
from vsxkit import JS_OK, build_vsix, make_manifest

NEEDS_PROCESS = "const cp = require('child_process');\nexports.activate = () => {};\n"


def publish(reg, name, version, js=JS_OK):
    return reg.add(build_vsix(make_manifest(name, "acme", version), js=js))


@pytest.fixture
def api(cfg, client):
    app = FastAPI()
    app.include_router(vsx_api.make_router(cfg, None, client=client, auto_update_interval=None), prefix="/v1/vsx")
    return TestClient(app)


def install(api, ext_id, *, auto=False, granted=()):
    r = api.post("/v1/vsx/install", json={"id": ext_id, "granted": list(granted)})
    assert r.status_code == 200, r.text
    if auto:
        assert api.put(f"/v1/vsx/extensions/{ext_id}/auto-update", json={"enabled": True}).status_code == 200


def installed_version(api, ext_id):
    return {e["id"]: e["installedVersion"] for e in api.get("/v1/vsx/installed").json()["extensions"]}.get(ext_id)


def test_a_flagged_extension_is_updated_and_an_unflagged_one_is_not(api, registry):
    publish(registry, "flagged", "1.0.0")
    publish(registry, "plain", "1.0.0")
    install(api, "acme.flagged", auto=True)
    install(api, "acme.plain")
    publish(registry, "flagged", "2.0.0")
    publish(registry, "plain", "2.0.0")
    out = api.post("/v1/vsx/auto-update/run").json()
    assert out["checked"] == 1 and out["updated"] == 1
    assert out["results"][0] == {"id": "acme.flagged", "updated": True, "from": "1.0.0", "to": "2.0.0"}
    assert installed_version(api, "acme.flagged") == "2.0.0"
    assert installed_version(api, "acme.plain") == "1.0.0"  # never touched without the flag


def test_a_pinned_extension_is_never_auto_updated(api, registry):
    publish(registry, "pinned", "1.0.0")
    publish(registry, "pinned", "2.0.0")
    install(api, "acme.pinned", auto=True)
    assert api.post("/v1/vsx/extensions/acme.pinned/install-version", json={"version": "1.0.0"}).status_code == 200  # pins it
    out = api.post("/v1/vsx/auto-update/run").json()
    assert out["checked"] == 0
    assert installed_version(api, "acme.pinned") == "1.0.0"


def test_nothing_newer_means_no_change(api, registry):
    publish(registry, "current", "3.0.0")
    install(api, "acme.current", auto=True)
    out = api.post("/v1/vsx/auto-update/run").json()
    assert out["results"] == [{"id": "acme.current", "updated": False, "from": "3.0.0", "to": "3.0.0"}]


def test_an_update_that_needs_more_permissions_than_were_granted_is_not_installed(api, registry):
    """Auto-update must never widen what the person consented to."""
    publish(registry, "grows", "1.0.0")
    install(api, "acme.grows", auto=True, granted=[])  # 1.0.0 is the latest at this point and needs nothing
    publish(registry, "grows", "2.0.0", js=NEEDS_PROCESS)  # a later release that now runs child processes
    out = api.post("/v1/vsx/auto-update/run").json()
    r = out["results"][0]
    assert r["updated"] is False and r["error"]["code"] == "permission_required", out
    assert installed_version(api, "acme.grows") == "1.0.0"  # the working version stays
    # Once the person grants it explicitly, the same update goes through:
    ok = api.post("/v1/vsx/extensions/acme.grows/update", json={"granted": ["process"]})
    assert ok.status_code == 200 and ok.json()["updated"] is True
    assert installed_version(api, "acme.grows") == "2.0.0"


def test_the_background_loop_updates_on_its_own_and_stops_cleanly(cfg, client, registry):
    publish(registry, "loop", "1.0.0")
    app = FastAPI()
    app.include_router(vsx_api.make_router(cfg, None, client=client, auto_update_interval=0.2), prefix="/v1/vsx")
    with TestClient(app) as tc:  # entering the context runs the startup handlers
        install(tc, "acme.loop", auto=True)
        publish(registry, "loop", "2.0.0")
        deadline = time.time() + 15
        while time.time() < deadline and installed_version(tc, "acme.loop") != "2.0.0":
            time.sleep(0.2)
        assert installed_version(tc, "acme.loop") == "2.0.0", "the background pass never updated the extension"
    # leaving the context ran the shutdown handler: the loop is told to stop (it is a daemon thread either way)
