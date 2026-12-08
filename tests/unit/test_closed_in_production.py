"""Phase 2.5 "Close" (owner rule S3): no entry point of a closed feature is reachable in production.

Closed in production (docs/release/FEATURE_DISPOSITION.md): the code-import sandbox and Amazon Braket.
Their routes answer a typed 404 ``{code, message, hint}``. The code stays: development keeps every route.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from conftest import ROOT

@pytest.fixture
def prod(monkeypatch: pytest.MonkeyPatch) -> Any:
    """The API in the production profile, with a signed-in user (dev sign-in is used only to get a token)."""
    from qstudio_api.main import app

    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.delenv("QSTUDIO_INSTANCES", raising=False)
    client = TestClient(app)
    token = client.post("/auth/dev/login", json={"email": f"closed-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
    client.headers["Authorization"] = f"Bearer {token}"
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    yield app, client
    monkeypatch.setenv("QSTUDIO_ENV", "development")


def test_the_code_sandbox_is_closed(prod: Any) -> None:
    _, client = prod
    r = client.get("/sandbox")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_in_this_release"
    r = client.post("/circuits/import", json={"language": "qiskit", "source": "qc = 1", "sandbox": True})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_in_this_release"
    # A Qiskit source the parser rejects never offers the sandbox.
    r = client.post("/circuits/import", json={"language": "qiskit", "source": "import os\nos.system('x')"})
    assert r.status_code == 422 and r.json()["detail"].get("sandbox_available") is False


def test_braket_is_listed_nowhere_and_refused_by_name(prod: Any) -> None:
    from qstudio_exec import backend_names, get_backend

    _, client = prod
    assert "braket" not in backend_names()
    assert get_backend("braket").target().available is False  # the code stays
    assert "braket" not in {b["name"] for b in client.get("/backends").json()}
    avail = client.get("/v1/backends/available").json()
    assert "braket" not in {b["name"] for b in avail["backends"] + avail["not_configured"]}
    graph = (ROOT / "tests" / "fixtures" / "graphs" / "grover_builtin.json").read_text()
    import json

    r = client.post("/graphs/preview", json={"graph": json.loads(graph), "backends": ["braket"]})
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_in_this_release", r.text
