"""The security gate (Phase 1.6 M9): auth on every route, tenant isolation, key scoping, secrets.

Routes are taken from the application itself, so a route added later is
covered, or this file fails until someone decides what it is.
"""

from __future__ import annotations

import json
import logging
import re
import time
import uuid
from collections.abc import Iterator
from typing import Any

import jwt
import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from qstudio_api.main import app, current

client = TestClient(app)

#: Routes anyone may call, and why. Every other route needs a signed-in principal.
PUBLIC = {
    ("GET", "/health"): "liveness probe; no data",
    ("GET", "/healthz"): "liveness probe (cloud mode); the role only",
    ("GET", "/readyz"): "readiness probe (cloud mode): which dependency is not ready, credentials redacted; no org data",
    ("GET", "/nodes"): "the node catalogue (public product information)",
    ("GET", "/ports/compat"): "the port compatibility table (public product information)",
    ("GET", "/backends"): "which backends exist and their limits; no org data",
    ("GET", "/compilers"): "which compilers exist; no org data",
    ("GET", "/auth/config"): "how to sign in",
    ("POST", "/auth/dev/login"): "dev sign-in; answers 404 unless QSTUDIO_AUTH=dev",
    ("GET", "/auth/github/login"): "starts Sign in with GitHub (a redirect with a signed state); answers 404 unless GitHub sign-in is configured",
    ("GET", "/auth/github/callback"): "GitHub's return trip: needs the signed state AND this browser's nonce cookie, else it only redirects with an error code",
    ("GET", "/shares/{token}"): "a share link is a capability: whoever holds the token may read that snapshot",
    ("GET", "/v1/blobs/{token}"): "a signed download URL is a capability: HMAC over org, key, expiry and filename; 404 when invalid or expired",
}


def _routes(rs: Any, guarded: bool = False) -> Iterator[tuple[Any, bool]]:
    """Every route, and whether an ``include_router(..., dependencies=[Depends(current)])`` guards it."""
    for r in rs:
        if type(r).__name__ == "_IncludedRouter":
            deps = getattr(r.include_context, "dependencies", None) or []
            yield from _routes(r.original_router.routes, guarded or any(d.dependency is current for d in deps))
        else:
            yield r, guarded


def _needs_principal(dep: Any) -> bool:
    return any(d.call is current or _needs_principal(d) for d in dep.dependencies)


def http_routes() -> list[tuple[str, str, bool]]:
    """(method, path, needs a principal) for every HTTP route of the API."""
    out = []
    for r, guarded in _routes(app.routes):
        if isinstance(r, APIRoute):
            for m in sorted(r.methods - {"HEAD", "OPTIONS"}):
                out.append((m, r.path, guarded or _needs_principal(r.dependant)))
    return out


def fill(path: str, values: dict[str, str] | None = None) -> str:
    return re.sub(r"{(\w+)}", lambda m: (values or {}).get(m.group(1), "x"), path)


@pytest.fixture
def dev(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")

    def login(name: str) -> dict[str, str]:
        token = client.post("/auth/dev/login", json={"email": f"{name}-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    return login


# -- auth on every route -------------------------------------------------------------------------


def test_every_route_needs_a_principal_or_is_public_on_purpose() -> None:
    open_routes = {(m, p) for m, p, needs in http_routes() if not needs}
    assert open_routes == set(PUBLIC), f"decide whether these are public: {sorted(open_routes ^ set(PUBLIC))}"


@pytest.mark.parametrize(("method", "path"), [(m, p) for m, p, needs in http_routes() if needs])
def test_no_route_answers_without_a_valid_token(dev: Any, method: str, path: str) -> None:
    url = fill(path)
    forged = jwt.encode({"sub": "u-someone", "exp": int(time.time()) + 600}, "not-the-server-secret", algorithm="HS256")
    expired = jwt.encode({"sub": "u-someone", "exp": int(time.time()) - 10}, "x" * 32, algorithm="HS256")
    for headers in ({}, {"Authorization": "Bearer garbage"}, {"Authorization": f"Bearer {forged}"}, {"Authorization": f"Bearer {expired}"}):
        r = client.request(method, url, headers=headers, json={})
        assert r.status_code == 401, f"{method} {url} with {list(headers.values()) or 'no token'}: {r.status_code} {r.text[:200]}"


def test_internal_routes_need_the_instance_token(dev: Any) -> None:
    for (method, path), why in PUBLIC.items():
        if path.startswith("/internal/"):
            for headers in ({}, {"X-Qstudio-Instance-Token": "forged"}):
                r = client.request(method, fill(path), headers=headers, json={})
                assert r.status_code in (403, 404), f"{method} {path}: {r.status_code}"


@pytest.mark.parametrize("path", ["/runs/x/log", "/workflows/x/watch"])
def test_websockets_send_nothing_without_a_valid_token(dev: Any, path: str) -> None:
    """The socket closes; at most an error message is sent first, never data."""
    for query in ("", "?token=garbage"):
        got: list[dict[str, Any]] = []
        with client.websocket_connect(path + query) as ws:
            with pytest.raises(WebSocketDisconnect):
                for _ in range(3):
                    got.append(ws.receive_json())
        assert all(m.get("type") == "error" for m in got), got
        assert len(got) <= 1


# -- tenant isolation ------------------------------------------------------------------------------

GROVER = {
    "schema": "qstudio-graph/v0.3",
    "name": "isolation",
    "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["11"]}}, {"id": "m", "type": "measure"}],
    "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}],
}


@pytest.fixture
def owned(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """User A (env's user) and everything A owns; user B, a stranger."""
    import base64
    import os

    from qstudio_api.main import runs

    monkeypatch.setenv("QSTUDIO_SECRET_KEY", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    a_token = client.post("/auth/dev/login", json={"email": f"a-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
    a = {"Authorization": f"Bearer {a_token}"}
    run_id = client.post("/runs", json={"graph": GROVER}, headers=a).json()["run_id"]
    runs.wait(run_id, 60)
    run2 = client.post("/runs", json={"graph": GROVER, "no_cache": True}, headers=a).json()["run_id"]
    runs.wait(run2, 60)
    wf = client.post("/workflows", json={"doc": {"format": "qstudio-workflow/v1", "name": "A's", "graph": GROVER}}, headers=a).json()["id"]
    item = client.post("/library", json={"name": "A's block", "visibility": "private", "node": {"type": "grover", "params": {"n": 2}}}, headers=a)
    share = client.post("/shares", json={"doc": {"format": "qstudio-workflow/v1", "name": "A's", "graph": GROVER}}, headers=a).json()["token"]
    compare_id = client.post("/compare", json={"graph": GROVER, "backends": ["menos", "aer_shots"]}, headers=a).json()["compare_id"]
    assert client.put("/secrets/A_SECRET", json={"value": "a-only"}, headers=a).status_code == 200
    me = client.get("/me", headers=a).json()
    project_id = client.post("/v1/projects", json={"name": "A's project"}, headers=a).json()["id"]
    pwf = client.post(f"/v1/projects/{project_id}/workflows", json={"doc": {"name": "A's", "graph": GROVER}}, headers=a).json()["id"]
    folder_id = client.post(f"/v1/projects/{project_id}/folders", json={"name": "A's folder"}, headers=a).json()["id"]
    token = client.post("/auth/dev/login", json={"email": f"b-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
    return {
        "a": a,
        "b": {"Authorization": f"Bearer {token}"},
        "ids": {
            "run_id": run_id,
            "a": run_id,
            "b": run2,
            "wf_id": wf,
            "item_id": item.json()["id"] if item.status_code == 200 else "x",
            "token": share,
            "compare_id": compare_id,
            "org_id": me["org_id"],
            "gift_id": "x",
            "fmt": "csv",
            "environment": "development",
            "name": "A_SECRET",
            "project_id": project_id,
            "workflow_id": pwf,
            "folder_id": folder_id,
            "key": "theme",
        },
    }


#: Capabilities that work for whoever holds them, by design.
CAPABILITIES = {("POST", "/shares/{token}/fork"): "a share link may be forked by anyone who has it"}
#: Names that live inside each org: B writing "A_SECRET" makes B's own, never touches A's.
ORG_SCOPED_NAMES = {"/v1/me/settings/{key}", "/secrets/{name}", "/v1/environments/{environment}/variables", "/v1/environments/{environment}/variables/{name}"}
#: A body every handler accepts, so each reaches its ownership check (and none of A's ids in it).
BODY = {
    "value": "from-b",
    "graph": GROVER,
    "doc": {"format": "qstudio-workflow/v1", "name": "B's", "graph": GROVER},
    "base_version": 1,
    "on": False,
    "acknowledge": True,
    "deployment_id": "dep-x",
    "environment": "staging",
    "amount": 1,
    "plan": "pro",
    "email": "someone@example.com",
    "role": "member",
    "name": "x",
    "spec": {},
    "revision_id": "rev-x",
    "version": "1.0.0",  # /v1/vsx/extensions/{id}/install-version
    "enabled": False,  # /v1/vsx/extensions/{id}/auto-update
}


def test_one_org_cannot_reach_anothers_resources(owned: dict[str, Any]) -> None:
    """Every protected route with a resource in its path, called by B with A's ids."""
    a, b, ids = owned["a"], owned["b"], owned["ids"]
    leaks = []
    for method, path, needs in http_routes():
        if not needs or "{" not in path or (method, path) in CAPABILITIES:
            continue
        url = fill(path, {**ids, "name": "A_VAR" if "variables" in path else "A_SECRET"})
        r = client.request(method, url, headers=b, json=BODY, params={"a": 1, "b": 2})
        if path in ORG_SCOPED_NAMES:
            continue  # checked below: B's write lands in B's org
        named = [v for v in (ids["run_id"], ids["b"], ids["wf_id"], ids["project_id"], ids["workflow_id"]) if v in r.text and v not in url]
        if r.status_code < 400 or r.status_code == 422 or named:
            leaks.append(f"{method} {url} → {r.status_code} {r.text[:120]}")
    assert not leaks, "B reached A's resources:\n" + "\n".join(leaks)
    # A's things are all still there, unchanged by B.
    assert client.get(f"/runs/{ids['run_id']}", headers=a).status_code == 200
    assert client.get(f"/workflows/{ids['wf_id']}", headers=a).status_code == 200
    assert client.get(f"/v1/projects/{ids['project_id']}/workflows/{ids['workflow_id']}", headers=a).json()["revision"] == 1
    from qstudio_api.main import runs

    assert runs.vault.values(ids["org_id"])["A_SECRET"] == "a-only"  # B's PUT made B's own secret
    # Listing never shows another org's rows.
    for path in ("/v1/projects", "/runs", "/workflows", "/library", "/secrets"):
        text = client.get(path, headers=b).text
        assert ids["run_id"] not in text and ids["wf_id"] not in text, path


def test_a_share_link_is_a_capability_and_only_its_owner_revokes_it(owned: dict[str, Any]) -> None:
    a, b, ids = owned["a"], owned["b"], owned["ids"]
    assert client.post(f"/shares/{ids['token']}/fork", headers=b).status_code == 200
    assert client.delete(f"/shares/{ids['token']}", headers=b).status_code in (403, 404)
    assert client.get(f"/shares/{ids['token']}").status_code == 200
    assert client.delete(f"/shares/{ids['token']}", headers=a).status_code == 200
    assert client.get(f"/shares/{ids['token']}").status_code == 404


# -- instance keys ---------------------------------------------------------------------------------






def owned_replica(owned: dict[str, Any]) -> Any:
    from qstudio_api.main import instances

    return instances.driver.replicas[owned["ids"]["inst_id"]][0][1]


# -- secrets never in logs or responses ------------------------------------------------------------

CANARY = "CANARY-" + uuid.uuid4().hex


def test_secrets_never_appear_in_logs_or_responses(owned: dict[str, Any], caplog: pytest.LogCaptureFixture) -> None:
    a, ids = owned["a"], owned["ids"]
    caplog.set_level(logging.DEBUG)
    seen: list[str] = []

    def call(method: str, url: str, **kw: Any) -> Any:
        r = client.request(method, url, headers=a, **kw)
        seen.append(r.text)
        return r

    call("PUT", "/secrets/QISKIT_IBM_TOKEN", json={"value": CANARY})
    call("GET", "/secrets")
    # A run receives the org's secrets as credentials; its record, log and result must not hold them.
    rid = call("POST", "/runs", json={"graph": GROVER, "no_cache": True}).json()["run_id"]
    from qstudio_api.main import runs

    runs.wait(rid, 60)
    call("GET", f"/runs/{rid}")
    call("GET", "/runs")
    stored = runs.store.get(rid)
    for text in [*seen, caplog.text, json.dumps(stored, default=str)]:
        assert CANARY not in text
