"""Phase 2.2 A3: WebSocket tickets, so a browser never puts its token in a socket URL (PLAN §2.5).

A ticket works once, for one path, for 30 seconds. ``?token=`` still works for one release (deprecated).
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from qstudio_api.main import app, store

client = TestClient(app)


@pytest.fixture
def dev(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    token = client.post("/auth/dev/login", json={"email": f"ws-{uuid.uuid4().hex[:6]}@example.com"}).json()["token"]
    return {"Authorization": f"Bearer {token}"}


def frames(url: str) -> list[dict[str, Any]]:
    got: list[dict[str, Any]] = []
    with client.websocket_connect(url) as ws:
        try:
            for _ in range(3):
                got.append(ws.receive_json())
        except WebSocketDisconnect:
            pass
    return got


def ticket(headers: dict[str, str], path: str) -> str:
    r = client.post("/auth/ws-ticket", json={"path": path}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()["ticket"]


def test_a_ticket_opens_its_socket_once(dev: dict[str, str]) -> None:
    t = ticket(dev, "/runs/nope/log")
    first = frames(f"/runs/nope/log?ticket={t}")
    assert first and first[0]["message"] == "unknown run"  # signed in: the run simply does not exist
    again = frames(f"/runs/nope/log?ticket={t}")
    assert "ticket" in again[0]["message"]  # used up


def test_a_ticket_is_bound_to_its_path_and_expires(dev: dict[str, str]) -> None:
    t = ticket(dev, "/runs/a/log")
    assert "ticket" in frames(f"/runs/b/log?ticket={t}")[0]["message"]
    t2 = ticket(dev, "/runs/a/log")
    store.execute("UPDATE ws_tickets SET expires = ? WHERE path = '/runs/a/log'", (time.time() - 1,))
    assert "ticket" in frames(f"/runs/a/log?ticket={t2}")[0]["message"]


def test_tickets_only_for_studio_sockets_and_only_signed_in(dev: dict[str, str]) -> None:
    for bad in ("/auth/dev/login", "/runs/../admin", "https://evil.test/runs/x/log"):
        assert client.post("/auth/ws-ticket", json={"path": bad}, headers=dev).status_code == 422
    assert client.post("/auth/ws-ticket", json={"path": "/runs/x/log"}).status_code == 401
    assert client.post("/auth/ws-ticket", json={"path": "/api/runs/x/log"}, headers=dev).json()["path"] == "/runs/x/log"


def test_the_token_in_the_url_still_works_for_now(dev: dict[str, str]) -> None:
    token = dev["Authorization"][7:]
    assert frames(f"/runs/nope/log?token={token}")[0]["message"] == "unknown run"
    assert "ticket" in frames("/runs/nope/log?ticket=forged")[0]["message"]
