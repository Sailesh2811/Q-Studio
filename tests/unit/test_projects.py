"""Phase 1.9 M0: projects and their workflows on the platform, with folders,
favorites, a Trash (restorable for 30 days), optimistic saves and per-user settings."""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio_api.main import app, projects

client = TestClient(app)

GRAPH = {"schema": "qstudio-graph/v0.3", "name": "g", "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["11"]}}], "edges": []}


def doc(name: str = "Search") -> dict[str, Any]:
    return {"format": "qstudio.workflow", "name": name, "graph": GRAPH, "layout": {}}


@pytest.fixture
def users(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")

    def login() -> dict[str, str]:
        token = client.post("/auth/dev/login", json={"email": f"p-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    return login


def ok(r: Any, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


def test_a_new_project_is_empty_and_names_are_checked(users: Any) -> None:
    h = users()
    assert ok(client.get("/v1/projects", headers=h)) == []
    p = ok(client.post("/v1/projects", json={"name": "  Search experiments "}, headers=h), 201)
    assert p["name"] == "Search experiments"
    assert ok(client.get(f"/v1/projects/{p['id']}/workflows", headers=h)) == []
    # Names: the exact reason, never a guess.
    assert ok(client.get("/v1/projects", params={"name": "search EXPERIMENTS"}, headers=h)) == {
        "ok": False, "reason": "a project named “search EXPERIMENTS” already exists", "duplicate": True}
    assert ok(client.get("/v1/projects", params={"name": " "}, headers=h))["reason"] == "the project name is empty"
    assert "longer than 120" in ok(client.get("/v1/projects", params={"name": "x" * 121}, headers=h))["reason"]
    assert ok(client.get("/v1/projects", params={"name": "Fresh"}, headers=h)) == {"ok": True, "name": "Fresh"}
    assert client.post("/v1/projects", json={"name": "Search experiments"}, headers=h).status_code == 409
    renamed = ok(client.patch(f"/v1/projects/{p['id']}", json={"name": "Renamed"}, headers=h))
    assert renamed["name"] == "Renamed"


def test_workflows_save_with_revisions_and_refuse_stale_saves(users: Any) -> None:
    h = users()
    pid = ok(client.post("/v1/projects", json={"name": "P"}, headers=h), 201)["id"]
    wf = ok(client.post(f"/v1/projects/{pid}/workflows", json={"doc": doc()}, headers=h), 201)
    assert wf["name"] == "Search" and wf["revision"] == 1 and wf["doc"]["graph"] == GRAPH and wf["template"] is None
    saved = ok(client.put(f"/v1/projects/{pid}/workflows/{wf['id']}", json={"doc": doc("Search v2"), "base_revision": 1, "name": "Search v2"}, headers=h))
    assert saved["revision"] == 2 and saved["name"] == "Search v2"
    stale = client.put(f"/v1/projects/{pid}/workflows/{wf['id']}", json={"doc": doc("old"), "base_revision": 1}, headers=h)
    assert stale.status_code == 409 and stale.json()["detail"]["current"]["revision"] == 2
    # Rename / favorite don't bump the document revision.
    patched = ok(client.patch(f"/v1/projects/{pid}/workflows/{wf['id']}", json={"favorite": True, "name": "Fav"}, headers=h))
    assert patched["favorite"] and patched["name"] == "Fav" and patched["revision"] == 2
    bad = client.post(f"/v1/projects/{pid}/workflows", json={"doc": {"graph": {}}}, headers=h)
    assert bad.status_code == 422 and "graph with nodes" in bad.text


def test_template_provenance_and_duplicate(users: Any) -> None:
    h = users()
    pid = ok(client.post("/v1/projects", json={"name": "P"}, headers=h), 201)["id"]
    wf = ok(client.post(f"/v1/projects/{pid}/workflows", json={"doc": doc(), "template": {"id": "grover-search", "version": "1.2.0", "title": "Grover Search"}}, headers=h), 201)
    assert wf["template"] == {"id": "grover-search", "version": "1.2.0", "title": "Grover Search"}
    copy = ok(client.post(f"/v1/projects/{pid}/workflows/{wf['id']}/duplicate", json={}, headers=h), 201)
    assert copy["name"] == "Copy of Search" and copy["id"] != wf["id"] and copy["doc"]["graph"] == GRAPH
    assert copy["template"] is None  # a copy is the user's own workflow


def test_soft_delete_goes_to_the_trash_and_restores(users: Any) -> None:
    h = users()
    pid = ok(client.post("/v1/projects", json={"name": "P"}, headers=h), 201)["id"]
    wid = ok(client.post(f"/v1/projects/{pid}/workflows", json={"doc": doc()}, headers=h), 201)["id"]
    gone = ok(client.delete(f"/v1/projects/{pid}/workflows/{wid}", headers=h))
    assert gone == {"deleted": wid, "permanent": False, "restorable_days": 30}
    assert ok(client.get(f"/v1/projects/{pid}/workflows", headers=h)) == []
    assert [w["id"] for w in ok(client.get(f"/v1/projects/{pid}/workflows", params={"trash": 1}, headers=h))] == [wid]
    assert client.get(f"/v1/projects/{pid}/workflows/{wid}", headers=h).status_code == 404
    ok(client.post(f"/v1/projects/{pid}/workflows/{wid}/restore", headers=h))
    assert [w["id"] for w in ok(client.get(f"/v1/projects/{pid}/workflows", headers=h))] == [wid]
    # Permanent deletion needs confirming.
    assert client.delete(f"/v1/projects/{pid}/workflows/{wid}", params={"permanent": 1}, headers=h).status_code == 409
    ok(client.delete(f"/v1/projects/{pid}/workflows/{wid}", params={"permanent": 1, "confirm": 1}, headers=h))
    assert ok(client.get(f"/v1/projects/{pid}/workflows", params={"trash": 1}, headers=h)) == []
    # Projects too.
    ok(client.delete(f"/v1/projects/{pid}", headers=h))
    assert ok(client.get("/v1/projects", headers=h)) == []
    assert [p["id"] for p in ok(client.get("/v1/projects", params={"trash": 1}, headers=h))] == [pid]
    ok(client.post(f"/v1/projects/{pid}/restore", headers=h))
    assert [p["id"] for p in ok(client.get("/v1/projects", headers=h))] == [pid]


def test_the_sweeper_purges_only_what_expired(users: Any) -> None:
    h = users()
    pid = ok(client.post("/v1/projects", json={"name": "P"}, headers=h), 201)["id"]
    old = ok(client.post(f"/v1/projects/{pid}/workflows", json={"doc": doc("old")}, headers=h), 201)["id"]
    recent = ok(client.post(f"/v1/projects/{pid}/workflows", json={"doc": doc("recent")}, headers=h), 201)["id"]
    kept = ok(client.post(f"/v1/projects/{pid}/workflows", json={"doc": doc("kept")}, headers=h), 201)["id"]
    for w in (old, recent):
        ok(client.delete(f"/v1/projects/{pid}/workflows/{w}", headers=h))
    projects.store.execute("UPDATE project_workflows SET deleted_at = ? WHERE id = ?", (time.time() - 31 * 86400, old))
    projects.purge_expired()
    assert [w["id"] for w in ok(client.get(f"/v1/projects/{pid}/workflows", params={"trash": 1}, headers=h))] == [recent]
    assert [w["id"] for w in ok(client.get(f"/v1/projects/{pid}/workflows", headers=h))] == [kept]


def test_folders_move_workflows_and_deleting_one_keeps_them(users: Any) -> None:
    h = users()
    pid = ok(client.post("/v1/projects", json={"name": "P"}, headers=h), 201)["id"]
    f = ok(client.post(f"/v1/projects/{pid}/folders", json={"name": "Search"}, headers=h), 201)
    wid = ok(client.post(f"/v1/projects/{pid}/workflows", json={"doc": doc()}, headers=h), 201)["id"]
    assert ok(client.patch(f"/v1/projects/{pid}/workflows/{wid}", json={"folder": f["id"]}, headers=h))["folder"] == f["id"]
    assert client.patch(f"/v1/projects/{pid}/workflows/{wid}", json={"folder": "f-nope"}, headers=h).status_code == 404
    assert ok(client.patch(f"/v1/projects/{pid}/folders/{f['id']}", json={"name": "Grover"}, headers=h))["name"] == "Grover"
    assert ok(client.delete(f"/v1/projects/{pid}/folders/{f['id']}", headers=h))["moved_to_top"] == 1
    assert ok(client.get(f"/v1/projects/{pid}/workflows", headers=h))[0]["folder"] is None


def test_the_last_run_status_comes_from_real_runs(users: Any) -> None:
    from qstudio_api.main import runs

    h = users()
    pid = ok(client.post("/v1/projects", json={"name": "P"}, headers=h), 201)["id"]
    wid = ok(client.post(f"/v1/projects/{pid}/workflows", json={"doc": doc()}, headers=h), 201)["id"]
    assert ok(client.get(f"/v1/projects/{pid}/workflows", headers=h))[0]["last_run"] is None
    graph = {**GRAPH, "nodes": [*GRAPH["nodes"], {"id": "m", "type": "measure"}], "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}]}
    run_id = ok(client.post("/runs", json={"graph": graph, "workflow": {"id": wid, "name": "Search", "project_id": pid}, "no_cache": True}, headers=h))["run_id"]
    runs.wait(run_id, 60)
    last = ok(client.get(f"/v1/projects/{pid}/workflows", headers=h))[0]["last_run"]
    assert last["status"] == "succeeded"


def test_settings_are_per_user(users: Any) -> None:
    a, b = users(), users()
    assert ok(client.get("/v1/me/settings/theme", headers=a))["value"] is None
    ok(client.put("/v1/me/settings/theme", json={"value": "light"}, headers=a))
    assert ok(client.get("/v1/me/settings/theme", headers=a))["value"] == "light"
    assert ok(client.get("/v1/me/settings/theme", headers=b))["value"] is None
    assert client.put("/v1/me/settings/Bad Key", json={"value": 1}, headers=a).status_code == 422
    assert client.put("/v1/me/settings/big", json={"value": "x" * 70_000}, headers=a).status_code == 422


def test_another_org_never_sees_a_project(users: Any) -> None:
    a, b = users(), users()
    pid = ok(client.post("/v1/projects", json={"name": "A's"}, headers=a), 201)["id"]
    wid = ok(client.post(f"/v1/projects/{pid}/workflows", json={"doc": doc()}, headers=a), 201)["id"]
    assert ok(client.get("/v1/projects", headers=b)) == []
    for method, path in (("GET", f"/v1/projects/{pid}/workflows"), ("GET", f"/v1/projects/{pid}/workflows/{wid}"),
                         ("PUT", f"/v1/projects/{pid}/workflows/{wid}"), ("DELETE", f"/v1/projects/{pid}"),
                         ("POST", f"/v1/projects/{pid}/workflows")):
        r = client.request(method, path, headers=b, json={"doc": doc(), "base_revision": 1})
        assert r.status_code == 404, (method, path, r.text)
    # The same name is free in another org.
    ok(client.post("/v1/projects", json={"name": "A's"}, headers=b), 201)


def test_a_graph_exports_as_qgraph_yaml_and_reads_back() -> None:
    from qstudio.qgraph import loads

    r = client.post("/graphs/export", json={"graph": GRAPH, "format": "qgraph", "name": "My search", "layout": {"g": {"x": 10, "y": 20}}})
    assert r.status_code == 200, r.text
    f = r.json()["files"][0]
    assert f["filename"] == "my-search.qgraph.yaml" and f["media_type"] == "application/yaml"
    back = loads(f["content"])
    assert [n["id"] for n in back["graph"]["nodes"]] == ["g"] and back["layout"]["g"] == {"x": 10, "y": 20}
