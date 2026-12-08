"""Phase 2.2 B1: the account-deletion purge (request_account_deletion → Studio's worker; PLAN §2.4).

After the grace period, nothing of the account remains but the battery ledger (append-only; its opaque user id then resolves to nobody) and
the audit trails; a team org the account shared keeps its own content and loses only the membership. Uses
the in-process API (SQLite) and its real object store.
"""

from __future__ import annotations

import time
import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio_api import account_enforcer
from qstudio_api.main import accounts, app, instances, runs, store

client = TestClient(app)


@pytest.fixture
def dev(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_AUTH_STATUS_TTL", "0")

    def login(email: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {client.post('/auth/dev/login', json={'email': email}).json()['token']}"}

    return login


def test_the_purge_removes_the_account_and_keeps_only_ledger_and_audit(dev: Any) -> None:
    tag = uuid.uuid4().hex[:8]
    gone, stays = dev(f"gone-{tag}@example.com"), dev(f"stays-{tag}@example.com")
    me = client.get("/me", headers=gone).json()
    uid, personal = me["user"]["id"], me["org_id"]
    # Content in the personal org: a project, a run with a stored result, a ledger entry, a personal token.
    proj = client.post("/v1/projects", json={"name": f"p-{tag}"}, headers=gone)
    assert proj.status_code in (200, 201), proj.text
    runs.objects.put(f"results/{personal}/r-{tag}.json", b"{}")
    runs.objects.put(f"blobs/{personal}/{'a' * 64}", b"data")
    store.execute(
        "INSERT INTO battery_ledger (id, org_id, user_id, delta, reason, ts, meta) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (f"l-{tag}", personal, uid, 5_000_000, "grant", time.time(), "{}"),
    )
    client.post("/cli/tokens", headers=gone, json={"name": "x"})  # dev mode has no session distinction: allowed
    # A team org shared with someone else: its content stays.
    team = client.post("/orgs", json={"name": f"Lab {tag}"}, headers=stays).json()
    client.post(f"/orgs/{team['id']}/members", json={"email": f"gone-{tag}@example.com"}, headers=stays)
    team_proj = client.post("/v1/projects", json={"name": f"team-{tag}"}, headers={**gone, "X-Qstudio-Org": team["id"]})
    assert team_proj.status_code in (200, 201), team_proj.text

    accounts.set_status(uid, "deletion_scheduled", reason="test", by="test", purge_after=time.time() + 3600)
    assert account_enforcer.due_deletions(store) == [] or uid not in account_enforcer.due_deletions(store)  # grace period
    store.execute("UPDATE account_status SET purge_after = ? WHERE user_id = ?", (time.time() - 1, uid))
    assert uid in account_enforcer.due_deletions(store)
    out = account_enforcer.purge_due(store, instances=instances, objects=runs.objects)
    assert out[uid] == "purged"

    assert store.query("SELECT id FROM users WHERE id = ?", (uid,)) == []
    assert store.query("SELECT id FROM orgs WHERE id = ?", (personal,)) == []
    for table in ("projects", "memberships", "personal_tokens", "org_plans"):
        assert store.query(f"SELECT * FROM {table} WHERE org_id = ?", (personal,)) == [], table
    assert list(runs.objects.keys(f"blobs/{personal}/")) == [] and list(runs.objects.keys(f"results/{personal}/")) == []
    ledger = store.query("SELECT user_id, org_id FROM battery_ledger WHERE id = ?", (f"l-{tag}",))
    assert ledger == [{"user_id": uid, "org_id": personal}]  # the financial record stays (append-only); uid resolves to nobody
    assert store.query("SELECT auth_subject FROM purged_accounts WHERE user_id = ?", (uid,)) == [{"auth_subject": f"dev:gone-{tag}@example.com"}]
    # The shared org keeps its content and its other member; only the membership went.
    assert store.query("SELECT user_id FROM memberships WHERE org_id = ?", (team["id"],)) != []
    assert uid not in {m["user_id"] for m in store.query("SELECT user_id FROM memberships WHERE org_id = ?", (team["id"],))}
    assert store.query("SELECT id FROM projects WHERE org_id = ? AND name = ?", (team["id"], f"team-{tag}")) != []
    # The deleted account's token no longer signs anything in.
    assert client.get("/me", headers=gone).status_code == 401
    assert client.get("/me", headers=stays).status_code == 200


def test_the_purge_removes_the_persons_chat_messages_in_a_shared_org(dev: Any) -> None:
    """Regression (Phase 2.5, DAT-13): in an org shared with others, the purge deleted the person's Aiden chats but
    left the messages in them (assistant_messages is keyed by chat, not by user)."""
    tag = uuid.uuid4().hex[:8]
    gone, stays = dev(f"chat-gone-{tag}@example.com"), dev(f"chat-stays-{tag}@example.com")
    uid = client.get("/me", headers=gone).json()["user"]["id"]
    other = client.get("/me", headers=stays).json()["user"]["id"]
    team = client.post("/orgs", json={"name": f"Chat lab {tag}"}, headers=stays).json()
    client.post(f"/orgs/{team['id']}/members", json={"email": f"chat-gone-{tag}@example.com"}, headers=stays)
    now = time.time()
    for who, chat in ((uid, f"c-gone-{tag}"), (other, f"c-stays-{tag}")):
        store.execute("INSERT INTO assistant_chats (id, org_id, user_id, title, created, updated) VALUES (?, ?, ?, ?, ?, ?)", (chat, team["id"], who, "t", now, now))
        store.execute("INSERT INTO assistant_messages (id, chat_id, role, content, created) VALUES (?, ?, ?, ?, ?)", (f"m-{chat}", chat, "user", "private words", now))
    accounts.set_status(uid, "deletion_scheduled", reason="test", by="test", purge_after=time.time() - 1)
    assert account_enforcer.purge_due(store, instances=instances, objects=runs.objects)[uid] == "purged"
    assert store.query("SELECT id FROM assistant_messages WHERE chat_id = ?", (f"c-gone-{tag}",)) == []
    assert store.query("SELECT id FROM assistant_messages WHERE chat_id = ?", (f"c-stays-{tag}",)) != []  # the other member's stay


# -- Phase 2.5 M6: verified against the data-safety review -----------------------------------------------------


def _purge_now(uid: str) -> dict[str, str]:
    accounts.set_status(uid, "deletion_scheduled", reason="test", by="test", purge_after=time.time() - 1)
    return account_enforcer.purge_due(store, instances=instances, objects=runs.objects)


def test_the_purge_removes_the_persons_upload_chunks(dev: Any) -> None:
    """Regression (M6): unfinished dataset uploads (``uploads/<org>/…``) of a sole-member org were left in the bucket."""
    tag = uuid.uuid4().hex[:8]
    gone = dev(f"upl-{tag}@example.com")
    me = client.get("/me", headers=gone).json()
    uid, personal = me["user"]["id"], me["org_id"]
    runs.objects.put(f"uploads/{personal}/u-{tag}/000000", b"chunk", "application/octet-stream")
    assert _purge_now(uid)[uid] == "purged"
    assert list(runs.objects.keys(f"uploads/{personal}/")) == []


def test_the_purge_writes_an_audit_entry(dev: Any) -> None:
    """Regression (M6): a purge removed an account without any audit row saying so (only a log line)."""
    from qstudio_api import audit

    audit.ensure(store)
    tag = uuid.uuid4().hex[:8]
    gone = dev(f"aud-{tag}@example.com")
    me = client.get("/me", headers=gone).json()
    uid, personal = me["user"]["id"], me["org_id"]
    assert _purge_now(uid)[uid] == "purged"
    rows = store.query("SELECT actor, action, resource_id, detail FROM platform_audit WHERE action = 'account.purge' AND resource_id = ?", (uid,))
    assert len(rows) == 1 and rows[0]["actor"] == "scheduler:account-purge"
    assert personal in rows[0]["detail"]


def test_the_purge_keeps_the_ledger_checkpoints(dev: Any) -> None:
    """The ledger stays after a purge, so its reconciliation checkpoints (M6) must stay too."""
    from qstudio_api import ledger_check

    tag = uuid.uuid4().hex[:8]
    gone = dev(f"cp-{tag}@example.com")
    me = client.get("/me", headers=gone).json()
    uid, personal = me["user"]["id"], me["org_id"]
    store.execute("INSERT INTO battery_ledger (id, org_id, user_id, delta, reason, ts, meta) VALUES (?, ?, ?, ?, ?, ?, ?)", (f"l-cp-{tag}", personal, uid, 1, "grant", time.time() - 3600, "{}"))
    ledger_check.reconcile(store)
    assert store.query("SELECT 1 FROM ledger_checkpoints WHERE org_id = ?", (personal,))
    assert _purge_now(uid)[uid] == "purged"
    assert store.query("SELECT 1 FROM ledger_checkpoints WHERE org_id = ?", (personal,))
