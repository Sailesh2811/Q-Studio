"""Dataset Marketplace (Phase 1.9 M5): the curated catalog, browsing, publishing, reports."""

from __future__ import annotations

import hashlib
import json
import statistics
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from qstudio_api.main import app, datasets, marketplace, store
from qstudio_api.marketplace import pii
from qstudio_api.marketplace.service import CURATED_PUBLISHER, seeds_dir
from qstudio_nodes import default_registry
from qstudio_nodes.base import ClassicalContext

client = TestClient(app)
CARDS = {p.parent.name: json.loads(p.read_text(encoding="utf-8")) for p in (seeds_dir() or Path("templates/datasets")).glob("*/card.json")}
#: Hosted seeds (their data ships); link-out cards are tested in test_marketplace_datasets.py.
SEEDS = sorted(k for k, c in CARDS.items() if c.get("kind", "hosted") == "hosted")


@pytest.fixture
def users(monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")

    def login(email: str | None = None) -> dict[str, str]:
        token = client.post("/auth/dev/login", json={"email": email or f"m-{uuid.uuid4().hex[:8]}@example.com"}).json()["token"]
        return {"Authorization": f"Bearer {token}"}

    return login


@pytest.fixture(scope="module", autouse=True)
def catalog() -> dict[str, Any]:
    return marketplace.sync_seeds()


def ok(r: Any, code: int = 200) -> Any:
    assert r.status_code == code, r.text
    return r.json()


def card(seed: str) -> dict[str, Any]:
    return json.loads((seeds_dir() / seed / "card.json").read_text(encoding="utf-8"))  # type: ignore[operator]


def listing_for(seed: str, h: dict[str, str]) -> dict[str, Any]:
    items = ok(client.get("/v1/marketplace", params={"q": card(seed)["title"], "limit": 200}, headers=h))["items"]
    return next(i for i in items if i["curated"] and i["title"] == card(seed)["title"])


def test_the_catalog_syncs_once_and_every_seed_is_listed(catalog: dict[str, Any], users: Any) -> None:
    assert len(SEEDS) >= 8 and catalog["skipped"] == []
    assert marketplace.sync_seeds()["synced"] == 0  # idempotent
    h = users()
    for seed in SEEDS:
        item = listing_for(seed, h)
        assert item["publisher"] == CURATED_PUBLISHER and item["visibility"] == "public" and item["verified"]
        assert item["license_spdx"] == card(seed)["license_spdx"]
        assert item["downloads"] >= 0 and item["spark"]["values"]  # a real distribution for the card


@pytest.mark.parametrize("seed", SEEDS)
def test_each_seed_downloads_with_its_checksum_and_loads_in_a_dataset_node(seed: str, users: Any) -> None:
    h = users()
    c = card(seed)
    item = listing_for(seed, h)
    dl = ok(client.post(f"/v1/marketplace/{item['id']}/download", json={}, headers=h))
    assert dl["sha256"] == c["sha256"] and dl["license"] == c["license_spdx"]
    body = client.get(dl["url"]).content
    assert hashlib.sha256(body).hexdigest() == c["sha256"]
    # "Use in workflow": a copy in the caller's workspace, which a Dataset node reads.
    added = ok(client.post(f"/v1/marketplace/{item['id']}/add", json={"use": True}, headers=h))
    assert added["copied"]
    org = client.get("/me", headers=h).json()["org_id"]
    ds = added["dataset"]["id"]
    g = {"schema": "qstudio-graph/v0.3", "name": "m", "nodes": [{"id": "d", "type": "dataset", "params": {"dataset_id": ds, "version": added["version"], "label": c.get("label")}}], "edges": []}
    params = datasets.resolve_graph(org, g)["nodes"][0]["params"]
    assert "error" not in params["resolved"] and params["resolved"]["sha256"] == c["sha256"]
    out = default_registry().get("dataset").run_classical(ClassicalContext(node_id="d", params=params, inputs={}, load_table=lambda sha: datasets.table_by_sha(org, sha)))
    assert out["info"]["rows"] == params["resolved"]["rows"] > 0
    after = ok(client.get(f"/v1/marketplace/{item['id']}", headers=h))
    assert after["downloads"] == item["downloads"] + 1 and after["uses"] == item["uses"] + 1


def test_detail_has_cached_statistics_card_and_compatibility(users: Any) -> None:
    h = users()
    item = listing_for("iris", h)
    d = ok(client.get(f"/v1/marketplace/{item['id']}", headers=h))
    s = d["stats"]
    assert s["rows"] == 150 and {b["value"] for b in s["class_balance"]} == {"setosa", "versicolor", "virginica"}
    assert s["correlations"]["columns"][:2] == ["sepal_length_cm", "sepal_width_cm"]
    assert s["compatibility"]["features"] == 4 and s["compatibility"]["angle_qubits"] == 4
    assert d["versions"][0]["sha256"] == card("iris")["sha256"]
    md = client.get(f"/v1/marketplace/{item['id']}/card.md", headers=h).text
    assert md.startswith("# Iris") and "CC-BY-4.0" in md and "## Schema" in md
    rows = ok(client.get(f"/v1/marketplace/{item['id']}/rows", params={"limit": 5}, headers=h))
    assert len(rows["rows"]) == 5


def test_fits_qubits_uses_the_real_feature_count(users: Any) -> None:
    h = users()
    fits4 = {i["title"] for i in ok(client.get("/v1/marketplace", params={"fits_qubits": 4, "limit": 200}, headers=h))["items"] if i["curated"]}
    assert {"Iris", card("banknote-authentication")["title"]} <= fits4
    assert card("sonar")["title"] not in fits4
    with_pca = {i["title"] for i in ok(client.get("/v1/marketplace", params={"fits_qubits": 4, "with_pca": True, "limit": 200}, headers=h))["items"]}
    assert card("sonar")["title"] in with_pca


def make_csv(tmp: Path, emails: bool = False) -> Path:
    p = tmp / f"d-{uuid.uuid4().hex[:6]}.csv"
    lines = ["a,b,c,label" + (",contact" if emails else "")]
    for i in range(40):
        lines.append(f"{i},{i * 0.5},{(i * 7) % 11},{'x' if i % 2 else 'y'}" + (f",person{i}@mail.example.org" if emails else ""))
    p.write_text("\n".join(lines) + "\n")
    return p


CARD = {"title": "Toy", "summary": "A toy table.", "intended_use": "Tests.", "limitations": "Synthetic.", "provenance": "Generated by a test.", "license_spdx": "CC-BY-4.0", "task": "classification"}


def own_dataset(h: dict[str, str], tmp: Path, emails: bool = False) -> tuple[str, str]:
    me = client.get("/me", headers=h).json()
    res = datasets.ingest(me["org_id"], me["user"]["id"], make_csv(tmp, emails), "toy.csv", name=f"toy-{uuid.uuid4().hex[:6]}")
    return me["org_id"], res["dataset"]["id"]


def test_publishing_enforces_the_card_licence_and_personal_data_review(users: Any, tmp_path: Path) -> None:
    h = users()
    _, ds = own_dataset(h, tmp_path, emails=True)
    missing = client.post("/v1/marketplace", json={"dataset_id": ds, "version": 1, "title": "Toy"}, headers=h)
    assert missing.status_code == 422 and "intended_use" in missing.json()["detail"]["missing"]
    proprietary = client.post("/v1/marketplace", json={**CARD, "license_spdx": "LicenseRef-Proprietary", "visibility": "public", "dataset_id": ds, "version": 1}, headers=h)
    assert proprietary.status_code == 422 and proprietary.json()["detail"]["reason"] == "licence"
    checks = ok(client.post("/v1/marketplace/checks", json={"dataset_id": ds, "version": 1}, headers=h))
    assert {i["check"] for i in checks["items"]} == {"format", "size", "schema", "personal_data", "malware_and_archive_scan"}
    assert any(f["column"] == "contact" and f["kind"] == "email address" for f in checks["pii"])
    assert all("@" not in e for f in checks["pii"] for e in f.get("examples", []))  # examples are masked
    unreviewed = client.post("/v1/marketplace", json={**CARD, "dataset_id": ds, "version": 1}, headers=h)
    assert unreviewed.status_code == 409 and unreviewed.json()["detail"]["reason"] == "pii"
    pub = ok(client.post("/v1/marketplace", json={**CARD, "dataset_id": ds, "version": 1, "pii_reviewed": True}, headers=h), 201)
    assert pub["visibility"] == "private" and pub["downloads"] == pub["uses"] == pub["adds"] == 0 and pub["version"] == 1


def test_visibility_private_org_public(users: Any, tmp_path: Path) -> None:
    owner, other = users(), users()
    _, ds = own_dataset(owner, tmp_path)
    lid = ok(client.post("/v1/marketplace", json={**CARD, "title": "Vis test", "dataset_id": ds, "version": 1}, headers=owner), 201)["id"]
    assert client.get(f"/v1/marketplace/{lid}", headers=other).status_code == 404
    assert lid not in {i["id"] for i in ok(client.get("/v1/marketplace", params={"q": "vis test"}, headers=other))["items"]}
    ok(client.patch(f"/v1/marketplace/{lid}", json={"visibility": "public"}, headers=owner))
    assert ok(client.get(f"/v1/marketplace/{lid}", headers=other))["mine"] is False
    assert client.patch(f"/v1/marketplace/{lid}", json={"visibility": "private"}, headers=other).status_code == 404
    # A new version appends; the listing keeps its id and its counts.
    v2 = ok(client.post("/v1/marketplace", json={**CARD, "title": "Vis test", "dataset_id": ds, "version": 1, "listing_id": lid, "visibility": "public", "changelog": "Same bytes, new card."}, headers=owner), 201)
    assert [v["version"] for v in v2["versions"]] == [2, 1]


def test_reports_go_to_the_admin_queue_and_takedown_suspends(users: Any, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    owner, reporter = users(), users()
    admin_email = f"admin-{uuid.uuid4().hex[:6]}@example.com"
    admin = users(admin_email)
    monkeypatch.setenv("QSTUDIO_ADMINS", admin_email)
    _, ds = own_dataset(owner, tmp_path)
    lid = ok(client.post("/v1/marketplace", json={**CARD, "title": "Reported", "visibility": "public", "dataset_id": ds, "version": 1}, headers=owner), 201)["id"]
    assert client.post(f"/v1/marketplace/{lid}/report", json={"reason": "bad"}, headers=reporter).status_code == 422
    rep = ok(client.post(f"/v1/marketplace/{lid}/report", json={"reason": "This contains copied data."}, headers=reporter), 201)
    assert client.get("/v1/marketplace/admin/reports", headers=reporter).status_code == 403
    queue = ok(client.get("/v1/marketplace/admin/reports", headers=admin))
    assert rep["id"] in {r["id"] for r in queue}
    ok(client.post(f"/v1/marketplace/admin/reports/{rep['id']}", json={"action": "takedown", "notes": "confirmed"}, headers=admin))
    assert client.get(f"/v1/marketplace/{lid}", headers=reporter).status_code == 404
    assert ok(client.get(f"/v1/marketplace/{lid}", headers=admin))["status"] == "suspended"


def test_pii_heuristics() -> None:
    import pyarrow as pa

    t = pa.table({"notes": ["card 4111 1111 1111 1111", "4012888888881881", "x"], "first_name": ["a", "b", "c"]})
    kinds = {(f["column"], f["kind"]) for f in pii.scan(t)}
    assert ("notes", "payment card number") in kinds and ("first_name", "column name") in kinds
    assert not pii.luhn("4111111111111112")


def test_search_latency_with_2000_listings(users: Any) -> None:
    """First results under 300 ms (p95 over 100 queries) with the catalog plus 2,000 test listings."""
    h = users()
    org = client.get("/me", headers=h).json()["org_id"]
    now = time.time()
    rows = []
    for i in range(2000):
        title = f"Synthetic table {i} {'sensor' if i % 3 else 'finance'}"
        rows.append((
            f"lst-perf-{uuid.uuid4().hex}", org, "perf", "ds-perf", "perf", "org", "published", title, "s", "u", "l", "p", "CC0-1.0",
            "classification" if i % 2 else "regression", "test", 1000 + i, 4 + i % 40, f"{title.lower()} s cc0-1.0", 0, i % 7, 0, 0, 0, now - i, now,
        ))  # fmt: skip
    store.execute_many([
        ("INSERT INTO listings (id, org_id, created_by, dataset_id, publisher, visibility, status, title, summary, intended_use, provenance, limitations, license_spdx, task, domain, n_rows, features, search_text, verified, downloads, uses, adds, curated, created, updated) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", r)
        for r in rows
    ])  # fmt: skip
    try:
        queries = [{}, {"q": "sensor"}, {"task": "regression"}, {"fits_qubits": 8}, {"sort": "downloads"}, {"q": "table 19", "sort": "newest"}]
        times = []
        for i in range(100):
            t0 = time.perf_counter()
            ok(client.get("/v1/marketplace", params=queries[i % len(queries)], headers=h))
            times.append((time.perf_counter() - t0) * 1000)
        p50, p95 = statistics.median(times), sorted(times)[94]
        print(f"marketplace search: p50 {p50:.1f} ms, p95 {p95:.1f} ms over 100 queries, {2000 + len(SEEDS)} listings")
        assert p95 < 300
    finally:
        store.execute("DELETE FROM listings WHERE created_by = 'perf'")


def test_featured_collections_follow_the_config_with_real_sparks(users: Any) -> None:
    meta = ok(client.get("/v1/marketplace/meta", headers=users()))
    first = meta["featured"][0]
    assert [i["title"] for i in first["items"]] == [card(s)["title"] for s in ("iris", "banknote-authentication")]
    assert all(i["spark"]["values"] for c in meta["featured"] for i in c["items"])


def test_a_private_listing_is_its_creators_alone_even_in_the_same_org(users: Any, tmp_path: Path) -> None:
    from qstudio_api.auth import Principal
    from qstudio_api.marketplace.service import MarketError

    owner = users()
    org, ds = own_dataset(owner, tmp_path)
    lid = ok(client.post("/v1/marketplace", json={**CARD, "title": "Mine only", "dataset_id": ds, "version": 1}, headers=owner), 201)["id"]
    colleague = Principal(user_id="someone-else", email=None, name=None, org_id=org)
    with pytest.raises(MarketError):
        marketplace.get(colleague, lid)
    with pytest.raises(MarketError):
        marketplace.set_visibility(colleague, lid, "public")
    # Shared with the org, the colleague sees it but still cannot change it.
    ok(client.patch(f"/v1/marketplace/{lid}", json={"visibility": "org"}, headers=owner))
    assert marketplace.get(colleague, lid)["mine"] is False
    with pytest.raises(MarketError):
        marketplace.set_visibility(colleague, lid, "private")


def test_verified_means_checked_against_the_source(users: Any, tmp_path: Path) -> None:
    h = users()
    _, ds = own_dataset(h, tmp_path)
    pub = ok(client.post("/v1/marketplace", json={**CARD, "dataset_id": ds, "version": 1}, headers=h), 201)
    assert pub["verified"] is False
    assert listing_for("iris", h)["verified"] is True


def test_deleting_a_published_dataset_withdraws_its_listings_first(users: Any, tmp_path: Path) -> None:
    """Regression (Phase 2.5): deleting a dataset checked only workflows, so a publisher could delete the dataset
    behind a public listing; the listing stayed up and every later Add or Download failed (its bytes were gone).
    Now the delete names the listings first (409), and the confirmed delete withdraws them with it; copies
    already added to other workspaces are their own and keep working."""
    owner, other = users(), users()
    _, ds = own_dataset(owner, tmp_path)
    lid = ok(client.post("/v1/marketplace", json={**CARD, "title": "Kept", "visibility": "public", "dataset_id": ds, "version": 1}, headers=owner), 201)["id"]
    copy = ok(client.post(f"/v1/marketplace/{lid}/add", json={}, headers=other))["dataset"]["id"]
    asked = client.delete(f"/v1/datasets/{ds}", headers=owner)
    assert asked.status_code == 409, asked.text
    detail = asked.json()["detail"]
    assert detail["reason"] == "published" and [x["id"] for x in detail["listings"]] == [lid]
    gone = ok(client.delete(f"/v1/datasets/{ds}", params={"confirm": True}, headers=owner))
    assert gone["withdrawn_listings"] == [lid]
    assert client.get(f"/v1/marketplace/{lid}", headers=other).status_code == 404
    assert client.post(f"/v1/marketplace/{lid}/add", json={}, headers=other).status_code == 404
    assert ok(client.get(f"/v1/datasets/{copy}", headers=other))["id"] == copy


def test_a_listing_never_shows_its_publishers_email_by_default(users: Any, tmp_path: Path) -> None:
    """Regression (Phase 2.5, LEG-7): with no publisher given, a listing named the person by their email address,
    shown to everyone who can see it (and in its card)."""
    email = f"private-{uuid.uuid4().hex[:6]}@example.com"
    owner = users(email)
    _, ds = own_dataset(owner, tmp_path)
    pub = ok(client.post("/v1/marketplace", json={**CARD, "title": "No email", "visibility": "public", "dataset_id": ds, "version": 1}, headers=owner), 201)
    seen = json.dumps(ok(client.get(f"/v1/marketplace/{pub['id']}", headers=users())))
    assert email not in seen and pub["publisher"] and "@" not in pub["publisher"]
