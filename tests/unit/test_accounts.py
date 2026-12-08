"""Phase 1.5 M4: accounts and tenancy, the library, share links and forks
(acceptance criterion 6: share + fork across two accounts)."""

from __future__ import annotations

import json
import sqlite3
import time
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient

from conftest import ROOT
from qstudio_api.main import app
from qstudio_api.store import SqliteStore

client = TestClient(app)

T_BLOCK = {"type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "t", "q": [0]}]}}
MEASURING = {"type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "measure", "q": [0], "c": "m"}]}}


@pytest.fixture
def dev(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")

    def login(email: str) -> dict[str, str]:
        body = client.post("/auth/dev/login", json={"email": email}).json()
        return {"Authorization": f"Bearer {body['token']}"}

    return login


def doc(name: str = "Grover") -> dict[str, Any]:
    graph = json.loads((ROOT / "tests" / "fixtures" / "graphs" / "grover_builtin.json").read_text())
    return {"format": "qstudio-workflow/v1", "name": name, "description": "", "savedAt": "2026-10-22T00:00:00Z", "graph": graph, "layout": {}}


def wait(run_id: str, headers: dict[str, str]) -> dict[str, Any]:
    for _ in range(600):
        rec = client.get(f"/runs/{run_id}", headers=headers).json()
        if rec["status"] in ("succeeded", "failed"):
            return rec
        time.sleep(0.05)
    raise AssertionError("run did not finish")


# -- auth ---------------------------------------------------------------------------------------


def test_auth_off_is_a_single_local_user() -> None:
    me = client.get("/me").json()
    assert me["auth"] == "off" and me["user"]["id"] == "local" and me["org_id"] == "local"


def test_dev_mode_requires_a_token(dev: Any) -> None:
    assert client.get("/runs").status_code == 401
    assert client.get("/runs", headers={"Authorization": "Bearer nonsense"}).status_code == 401
    headers = dev("ada@example.com")
    me = client.get("/me", headers=headers).json()
    assert me["user"]["email"] == "ada@example.com" and me["orgs"][0]["personal"]
    assert client.get("/health").status_code == 200  # public
    assert client.get("/nodes").status_code == 200


def test_dev_mode_can_continue_as_the_local_user(dev: Any) -> None:
    """The projects made with sign-in off stay reachable once the sign-in screen is on."""
    body = client.post("/auth/dev/login", json={"local": True}).json()
    me = client.get("/me", headers={"Authorization": f"Bearer {body['token']}"}).json()
    assert me["user"]["id"] == "local" and me["org_id"] == "local"
    assert client.post("/auth/dev/login", json={}).status_code == 422  # neither an email nor local


def test_dev_login_only_in_dev_mode() -> None:
    assert client.post("/auth/dev/login", json={"email": "x@example.com"}).status_code == 404




# -- tenancy ------------------------------------------------------------------------------------


def test_runs_are_private_to_their_org(dev: Any) -> None:
    ada, bob = dev("ada@example.com"), dev("bob@example.com")
    run_id = client.post("/runs", json={"graph": doc()["graph"], "backends": ["aer_shots"]}, headers=ada).json()["run_id"]
    wait(run_id, ada)
    assert client.get(f"/runs/{run_id}", headers=bob).status_code == 404
    assert run_id not in [r["id"] for r in client.get("/runs", headers=bob).json()]
    assert run_id in [r["id"] for r in client.get("/runs", headers=ada).json()]
    assert client.post(f"/runs/{run_id}/rerun", headers=bob).status_code == 404
    with client.websocket_connect(f"/runs/{run_id}/log?token={bob['Authorization'][7:]}") as ws:
        assert ws.receive_json()["message"] == "unknown run"


def test_team_org_membership(dev: Any) -> None:
    ada, bob = dev("ada@example.com"), dev("bob@example.com")
    org = client.post("/orgs", json={"name": "Lab"}, headers=ada).json()
    assert client.post(f"/orgs/{org['id']}/members", json={"email": "bob@example.com"}, headers=bob).status_code == 403
    members = client.post(f"/orgs/{org['id']}/members", json={"email": "bob@example.com"}, headers=ada).json()
    assert {m["email"] for m in members} == {"ada@example.com", "bob@example.com"}
    # Bob can act in the team org; a stranger cannot.
    assert client.get("/me", headers={**bob, "X-Qstudio-Org": org["id"]}).json()["org_id"] == org["id"]
    eve = dev("eve@example.com")
    assert client.get("/me", headers={**eve, "X-Qstudio-Org": org["id"]}).status_code == 403


def test_store_migrates_a_v1_database(tmp_path) -> None:
    path = tmp_path / "old.db"
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE runs (id TEXT PRIMARY KEY, created REAL NOT NULL, started REAL, finished REAL, status TEXT NOT NULL, ir_hash TEXT NOT NULL, graph_hash TEXT, workflow_id TEXT, workflow_name TEXT, project_id TEXT, backends TEXT, graph TEXT, ir TEXT, config TEXT, versions TEXT, result TEXT, error TEXT, events TEXT, rerun_of TEXT, compare_id TEXT)")
    db.execute("INSERT INTO runs (id, created, status, ir_hash) VALUES ('old', 1, 'succeeded', 'h')")
    db.execute("PRAGMA user_version = 1")
    db.commit()
    db.close()
    store = SqliteStore(str(path))
    assert store.get("old")["org_id"] == "local"
    assert store.query("SELECT COUNT(*) AS n FROM library")[0]["n"] == 0


# -- library ------------------------------------------------------------------------------------


def test_library_save_list_and_visibility(dev: Any) -> None:
    ada, bob = dev("ada@example.com"), dev("bob@example.com")
    item = client.post("/library", json={"name": "T gate", "version": "1.0.0", "tags": ["phase"], "node": T_BLOCK}, headers=ada).json()
    assert item["node_type"] == "circuit_block" and item["is_unitary"] is True and item["visibility"] == "private"
    assert client.get(f"/library/{item['id']}", headers=bob).status_code == 404
    client.patch(f"/library/{item['id']}", json={"visibility": "public"}, headers=ada)
    assert client.get(f"/library/{item['id']}", headers=bob).json()["name"] == "T gate"
    assert client.patch(f"/library/{item['id']}", json={"visibility": "private"}, headers=bob).status_code == 403
    found = client.get("/library", params={"q": "phase"}, headers=bob).json()
    assert [i["id"] for i in found] == [item["id"]]


def test_library_versions_are_immutable_and_semantic(dev: Any) -> None:
    ada = dev("ada@example.com")
    body = {"name": "Phase kick", "version": "1.0.0", "node": T_BLOCK}
    assert client.post("/library", json=body, headers=ada).status_code == 200
    assert client.post("/library", json=body, headers=ada).status_code == 409
    assert client.post("/library", json={**body, "version": "1.1.0"}, headers=ada).status_code == 200
    assert client.post("/library", json={**body, "version": "v2"}, headers=ada).status_code == 422


def test_library_validates_and_classifies(dev: Any) -> None:
    ada = dev("ada@example.com")
    item = client.post("/library", json={"name": "Measure it", "node": MEASURING}, headers=ada).json()
    assert item["is_unitary"] is False
    broken = {"type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "cx", "q": [0, 3]}]}}
    res = client.post("/library", json={"name": "Broken", "node": broken}, headers=ada)
    assert res.status_code == 422 and "does not build" in res.json()["detail"]
    composite = {
        "type": "composite",
        "params": {"graph": {"nodes": [{"id": "f", "type": "qft", "params": {"n": 3}}], "edges": [], "outputs": [{"name": "u", "kind": "Unitary", "from": ["f", "unitary"]}]}},
    }
    item = client.post("/library", json={"name": "QFT3", "node": composite}, headers=ada).json()
    assert item["node_type"] == "subroutine" and item["is_unitary"] is True
    assert client.post("/library", json={"name": "Grover", "node": {"type": "grover", "params": {}}}, headers=ada).status_code == 422


# -- share and fork (criterion 6) ----------------------------------------------------------------


def test_share_and_fork_across_two_accounts(dev: Any) -> None:
    ada, bob = dev("ada@example.com"), dev("bob@example.com")
    run_id = client.post("/runs", json={"graph": doc()["graph"], "backends": ["aer_shots"]}, headers=ada).json()["run_id"]
    wait(run_id, ada)
    share = client.post("/shares", json={"doc": doc("Ada's Grover"), "run_id": run_id}, headers=ada).json()
    # Anyone with the link sees the graph and the run's results...
    seen = client.get(f"/shares/{share['token']}").json()
    assert seen["name"] == "Ada's Grover" and seen["shared_by"] == "ada"
    assert seen["doc"]["graph"]["nodes"] and seen["run"]["status"] == "succeeded"
    assert seen["run"]["result"]["results"][0]["value"]
    # ...Bob forks it into his own account...
    fork = client.post(f"/shares/{share['token']}/fork", headers=bob).json()
    assert fork["doc"]["name"] == "Ada's Grover (fork)" and fork["doc"]["graph"] == seen["doc"]["graph"]
    assert client.get(f"/shares/{share['token']}").json()["forks"] == 1
    # ...and can run it in his org.
    bob_run = client.post("/runs", json={"graph": fork["doc"]["graph"], "backends": ["aer_shots"]}, headers=bob).json()["run_id"]
    assert wait(bob_run, bob)["status"] == "succeeded"
    # Bob cannot revoke Ada's link; Ada can.
    assert client.delete(f"/shares/{share['token']}", headers=bob).status_code == 403
    assert client.delete(f"/shares/{share['token']}", headers=ada).status_code == 200
    assert client.get(f"/shares/{share['token']}").status_code == 404


def test_share_needs_a_workflow_document_and_own_run(dev: Any) -> None:
    ada, bob = dev("ada@example.com"), dev("bob@example.com")
    assert client.post("/shares", json={"doc": {"nodes": []}}, headers=ada).status_code == 422
    run_id = client.post("/runs", json={"graph": doc()["graph"], "backends": ["aer_shots"]}, headers=ada).json()["run_id"]
    wait(run_id, ada)
    assert client.post("/shares", json={"doc": doc(), "run_id": run_id}, headers=bob).status_code == 404


def test_dev_secret_is_agreed_under_concurrent_first_logins(tmp_path: Any) -> None:
    """A fresh database and simultaneous first sign-ins: every token must verify."""
    import threading

    from qstudio_api.auth import Accounts

    store = SqliteStore(str(tmp_path / "race.db"))
    accounts = [Accounts(store) for _ in range(8)]
    secrets_seen: list[str] = []
    threads = [threading.Thread(target=lambda a=a: secrets_seen.append(a.dev_secret())) for a in accounts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(set(secrets_seen)) == 1 and store.meta("dev_auth_secret") == secrets_seen[0]
