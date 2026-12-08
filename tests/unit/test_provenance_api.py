"""Phase 2.3 M4: provenance bundles per run through the API (PLAN.md §5, §15 Q11)."""

from __future__ import annotations

import base64
import json
import time
from typing import Any

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from qstudio_api.main import app, provenance, runs

client = TestClient(app)


def grover(name: str) -> dict[str, Any]:
    return {
        "schema": "qstudio-graph/v0.3",
        "name": name,
        "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["11"]}}, {"id": "m", "type": "measure"}],
        "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}],
    }


def finished(body: dict[str, Any]) -> dict[str, Any]:
    r = client.post("/runs", json={"backends": ["aer_shots"], "conditions": {"aer_shots": {"seed": 7, "shots": 512}}, **body})
    assert r.status_code == 200, r.text
    rec = runs.wait(r.json()["run_id"], 120)
    assert rec and rec["status"] == "succeeded", rec and rec.get("error")
    return rec


def keypair() -> tuple[str, str]:
    k = Ed25519PrivateKey.generate()
    raw = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode(), base64.b64encode(pub).decode()


def test_an_unsigned_bundle_says_so_and_records_what_ran() -> None:
    rec = finished({"graph": grover(f"pv-{time.time_ns()}"), "checks": True, "no_cache": True})
    body = client.get(f"/runs/{rec['id']}/provenance").json()
    assert body["verification"]["status"] == "unsigned"
    m = body["manifest"]
    assert set(m["entries"]) == {"ir.json", "graph.json", "config.json", "checks.json", "stages.json", "post.json", "result.json", "events.json"}
    assert m["meta"]["kind"] == "checked" and m["meta"]["checks_off"] is False and m["meta"]["ir_hash"] == rec["ir_hash"]
    again = client.get(f"/runs/{rec['id']}/provenance").json()["manifest"]
    assert again == m  # built once, never rebuilt


def test_a_checks_off_run_is_never_verified_by_checks() -> None:
    rec = finished({"graph": grover(f"pv-off-{time.time_ns()}")})
    meta = client.get(f"/runs/{rec['id']}/provenance").json()["manifest"]["meta"]
    assert meta["checks_off"] is True and meta["verified_by_checks"] is False


def test_signed_bundles_verify_and_tampering_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    priv, pub = keypair()
    monkeypatch.setenv("QSTUDIO_PROVENANCE_SIGNING_KEY", priv)
    monkeypatch.setenv("QSTUDIO_PROVENANCE_SIGNING_KEY_ID", "k1")
    monkeypatch.setenv("QSTUDIO_PROVENANCE_VERIFY_KEYS", json.dumps({"k1": pub}))
    rec = finished({"graph": grover(f"pv-sig-{time.time_ns()}"), "checks": True})
    body = client.get(f"/runs/{rec['id']}/provenance").json()
    assert body["verification"] == {"status": "verified", "reason": body["verification"]["reason"], "key_id": "k1"}
    archive = client.get(f"/runs/{rec['id']}/provenance.qsbundle").content
    assert client.post("/provenance/verify", content=archive).json()["status"] == "verified"
    # One stored object changed: the stored bundle fails, and is no longer exported.
    sha = body["manifest"]["entries"]["result.json"]["sha256"]
    runs.objects.put(f"provenance/{rec['org_id']}/{sha}", b'{"tampered": true}')
    assert client.get(f"/runs/{rec['id']}/provenance").json()["verification"]["status"] == "failed"
    assert client.get(f"/runs/{rec['id']}/provenance.qsbundle").status_code == 409
    # An unknown key id fails closed.
    monkeypatch.setenv("QSTUDIO_PROVENANCE_VERIFY_KEYS", json.dumps({"other": pub}))
    assert client.post("/provenance/verify", content=archive).json()["status"] == "failed"


def test_a_bundle_reruns_exactly_on_a_seeded_simulator() -> None:
    rec = finished({"graph": grover(f"pv-re-{time.time_ns()}"), "checks": True, "no_cache": True})
    archive = client.get(f"/runs/{rec['id']}/provenance.qsbundle").content
    r = client.post("/provenance/rerun", content=archive)
    assert r.status_code == 200, r.text
    again = runs.wait(r.json()["run_id"], 120)
    assert again and again["status"] == "succeeded" and again["rerun_of"] == rec["id"]
    counts = lambda x: [t["value"] for t in x["result"]["results"]]  # noqa: E731
    assert counts(again) == counts(rec)  # bit for bit
    assert client.post("/provenance/rerun", content=archive[:-10]).status_code == 422


def test_no_bundle_for_a_run_that_has_not_ended_or_holds_a_secret() -> None:
    rec = finished({"graph": grover(f"pv-sec-{time.time_ns()}")})
    runs.store.update(rec["id"], graph={**rec["graph"], "notes": {"api_key": "sk-" + "x" * 40}})
    assert client.get(f"/runs/{rec['id']}/provenance").status_code == 409
    rid = rec["id"]
    runs.store.update(rid, status="running")
    try:
        assert client.get(f"/runs/{rid}/provenance").status_code == 409
    finally:
        runs.store.update(rid, status="succeeded")
    assert provenance is not None
