"""Phase 1.5 M6: Batteries (acceptance criterion 7).

The ledger records every drain and recharge; levels derive from it; perks
and entitlements are enforced by the API; caps block runs; the live drain
and the cached "0 drained" match the ledger.
"""

from __future__ import annotations

import json
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import ROOT
from hwkit import approve
from qstudio_api import batteries as bat
from qstudio_api.main import app, batteries, store

client = TestClient(app)
GRAPHS = ROOT / "tests" / "fixtures" / "graphs"
CONFIG = ROOT / "config"


def graph(name: str) -> dict[str, Any]:
    return json.loads((GRAPHS / f"{name}.json").read_text())


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """Dev auth with Batteries on; returns a helper to edit the YAML config for this test."""
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    files = {"batteries": yaml.safe_load((CONFIG / "batteries.yaml").read_text()), "plans": yaml.safe_load((CONFIG / "plans.yaml").read_text())}

    def configure(edit: Any = None) -> dict[str, Any]:
        if edit:
            edit(files)
        for name, data in files.items():
            path = tmp_path / f"{name}.yaml"
            path.write_text(yaml.safe_dump(data))
            monkeypatch.setenv(f"QSTUDIO_{name.upper()}_CONFIG", str(path))
        bat.config.cache_clear()
        return files

    configure()
    yield configure
    bat.config.cache_clear()


def login(email: str | None = None) -> tuple[dict[str, str], dict[str, Any]]:
    email = email or f"u-{uuid.uuid4().hex[:8]}@example.com"
    body = client.post("/auth/dev/login", json={"email": email}).json()
    headers = {"Authorization": f"Bearer {body['token']}"}
    return headers, client.get("/me", headers=headers).json()


def wait(run_id: str, h: dict[str, str]) -> dict[str, Any]:
    for _ in range(1200):
        rec = client.get(f"/runs/{run_id}", headers=h).json()
        if rec["status"] in ("succeeded", "failed", "cancelled"):
            return rec
        time.sleep(0.05)
    raise AssertionError("run did not finish")


def ledger_sum(org_id: str, **where: Any) -> int:
    sql, args = "SELECT COALESCE(SUM(delta), 0) AS s, COUNT(*) AS n FROM battery_ledger WHERE org_id = ?", [org_id]
    for k, v in where.items():
        sql += f" AND {k} = ?"
        args.append(v)
    row = store.query(sql, tuple(args))[0]
    return int(row["s"])


# -- ledger, recharge, levels -------------------------------------------------------------------


def test_new_org_is_recharged_and_level_is_the_ledger_sum(on: Any) -> None:
    h, me = login()
    st = client.get("/batteries", headers=h).json()
    assert st["enabled"] and st["plan"]["key"] == "free"
    assert st["level"] == 10.0 and st["level_micro"] == ledger_sum(me["org_id"])
    rows = client.get("/batteries/ledger", headers=h).json()
    assert [r["reason"] for r in rows] == ["recharge"] and rows[0]["delta"] == 10_000_000
    client.get("/batteries", headers=h)  # idempotent: reading again recharges nothing
    assert len(client.get("/batteries/ledger", headers=h).json()) == 1
    assert st["period"]["end"] > time.time() > st["period"]["start"] - 1


def test_ledger_is_append_only_in_code() -> None:
    src = (ROOT / "backend" / "qstudio_api" / "qstudio_api").rglob("*.py")
    for path in src:
        text = path.read_text().upper()
        assert "UPDATE BATTERY_LEDGER" not in text and "DELETE FROM BATTERY_LEDGER" not in text, path


def test_monthly_recharge_rollover_cap_and_storage(on: Any) -> None:
    _, me = login()
    org = me["org_id"]
    batteries.ensure_recharged(org)
    start, end = batteries.period(org)
    # Use 3 batteries, then store 2.5 GB of results (free quota: 1 GB).
    batteries.write(org, -3_000_000, "drain", run_id=None)
    store.create({"id": f"big-{uuid.uuid4().hex}", "created": time.time(), "status": "succeeded", "ir_hash": "h", "org_id": org, "result_bytes": 2_500_000_000})
    batteries.ensure_recharged(org, end + 60)
    batteries.ensure_recharged(org, end + 120)  # same period: nothing more
    reasons = [r["reason"] for r in batteries.ledger(org)]
    assert reasons.count("recharge") == 2 and reasons.count("storage") == 1
    storage = next(r for r in batteries.ledger(org) if r["reason"] == "storage")
    assert storage["delta"] == -750_000  # 1.5 GB over × 0.5
    # 7 − 0.75 = 6.25 left (under the 10 cap), + 10 recharged.
    assert batteries.level(org) == 16_250_000
    # A month later with 16.25 left: capped to 10 before the recharge.
    _, end2 = batteries.period(org, end + 60)
    batteries.ensure_recharged(org, end2 + 60)
    cap = next(r for r in batteries.ledger(org) if r["reason"] == "rollover_cap")
    assert cap["delta"] == 10_000_000 - (16_250_000 - 750_000)
    assert batteries.level(org) == 20_000_000


def test_switching_plans_never_mints_batteries(on: Any) -> None:
    """A plan change caps the charge held to the new plan's rollover cap before its recharge: switching
    plans back and forth used to add a full recharge each time (team 500 + pro 100 + free 10 + ...)."""
    _, me = login()
    org = me["org_id"]
    batteries.ensure_recharged(org)
    for plan in ("team", "pro", "free", "pro", "free", "pro"):
        batteries.set_plan(org, plan, "test")
    pro = bat.config().plan("pro")
    assert batteries.level(org) <= bat.micro(float(pro["rollover_cap"]) + float(pro["recharge"]))
    capped = [r for r in batteries.ledger(org) if r["reason"] == "rollover_cap"]
    assert capped and all("plan changed" in r["meta"]["basis"] for r in capped)
    assert not [r for r in batteries.ledger(org) if r["reason"] == "storage"]  # month ends only


def test_add_months_clamps_to_month_end() -> None:
    from datetime import UTC, datetime

    jan31 = datetime(2026, 1, 31, 12, tzinfo=UTC).timestamp()
    assert datetime.fromtimestamp(bat.add_months(jan31, 1), UTC).day == 28
    assert datetime.fromtimestamp(bat.add_months(jan31, 2), UTC).day == 31


# -- drains match the ledger --------------------------------------------------------------------


def test_live_drain_and_cache_zero_match_the_ledger(on: Any) -> None:
    h, me = login()
    g = graph("two_stage_bridge")
    run_id = client.post("/runs", json={"graph": g, "backends": ["aer_shots"]}, headers=h).json()["run_id"]
    with client.websocket_connect(f"/runs/{run_id}/log?token={h['Authorization'][7:]}") as ws:
        events = []
        while (e := ws.receive_json())["type"] != "status":
            events.append(e)
    drains = [e for e in events if e["type"] == "drain"]
    assert [d["stage"] for d in drains] == ["s0", "s1"]
    rec = wait(run_id, h)
    assert sum(d["micro"] for d in drains) == -ledger_sum(me["org_id"], run_id=run_id) == rec["drained_micro"] > 0
    assert drains[-1]["total_micro"] == rec["drained_micro"]
    # Same work again: served from cache, 0 drained, and the ledger says so.
    body = client.post("/runs", json={"graph": g, "backends": ["aer_shots"]}, headers=h)
    assert body.headers["X-Cache"] == "hit"
    hit = wait(body.json()["run_id"], h)
    assert hit["drained_micro"] == 0 and hit["events"][0]["drained"] == 0
    row = store.query("SELECT delta, reason FROM battery_ledger WHERE run_id = ?", (hit["id"],))
    assert row == [{"delta": 0, "reason": "cache_hit"}]
    listed = {r["id"]: r for r in client.get("/runs", headers=h).json()}
    assert listed[run_id]["drained_micro"] == rec["drained_micro"] and listed[hit["id"]]["drained_micro"] == 0
    st = client.get("/batteries", headers=h).json()
    assert st["level_micro"] == 10_000_000 - rec["drained_micro"] == ledger_sum(me["org_id"])


def test_preview_shows_cost_from_history_and_zero_when_cached(on: Any) -> None:
    h, _ = login()
    g = graph("grover_builtin")
    before = client.post("/graphs/preview", json={"graph": g, "backends": ["aer_shots"]}, headers=h).json()
    assert before["cost"]["complete"] is False and before["stages"][0]["cost"]["batteries"] is None
    wait(client.post("/runs", json={"graph": g, "backends": ["aer_shots"], "conditions": {"aer_shots": {"seed": None}}}, headers=h).json()["run_id"], h)
    after = client.post("/graphs/preview", json={"graph": g, "backends": ["aer_shots"], "conditions": {"aer_shots": {"seed": None}}}, headers=h).json()
    assert after["cost"]["estimate"] is True and after["stages"][0]["cost"]["batteries"] > 0
    wait(client.post("/runs", json={"graph": g, "backends": ["aer_shots"]}, headers=h).json()["run_id"], h)
    cached = client.post("/graphs/preview", json={"graph": g, "backends": ["aer_shots"]}, headers=h).json()
    assert {k: v for k, v in cached["cost"].items() if k != "billing"} == {"total": 0.0, "estimate": False, "cached": True, "complete": True, "note": "An identical run is cached: this run drains 0."}
    assert cached["cost"]["billing"]["beta"] is True  # decision 1: prices are beta


# -- caps and budgets block runs ------------------------------------------------------------------


def test_empty_battery_blocks_but_cache_hits_pass(on: Any) -> None:
    h, me = login()
    g = graph("qft_roundtrip")
    wait(client.post("/runs", json={"graph": g, "backends": ["aer_shots"]}, headers=h).json()["run_id"], h)
    batteries.write(me["org_id"], -batteries.level(me["org_id"]), "drain")
    r = client.post("/runs", json={"graph": graph("grover_builtin"), "backends": ["aer_shots"]}, headers=h)
    assert r.status_code == 402 and r.json()["detail"]["code"] == "battery_empty"
    assert client.post("/runs", json={"graph": g, "backends": ["aer_shots"]}, headers=h).headers["X-Cache"] == "hit"


def test_budgets_block_and_alerts_fire(on: Any) -> None:
    h, me = login()
    client.put("/batteries/budgets", json={"monthly_cap": 0.0001}, headers=h)
    run_id = client.post("/runs", json={"graph": graph("grover_builtin"), "backends": ["aer_shots"], "no_cache": True}, headers=h).json()["run_id"]
    wait(run_id, h)
    st = client.get("/batteries", headers=h).json()
    assert st["budgets"] == {"org": 0.0001}
    assert [a["threshold"] for a in st["alerts"]] == [50, 80, 100]
    r = client.post("/runs", json={"graph": graph("grover_builtin"), "backends": ["aer_shots"], "no_cache": True}, headers=h)
    assert r.status_code == 402 and r.json()["detail"]["code"] == "budget_reached"
    client.put("/batteries/budgets", json={"monthly_cap": None}, headers=h)
    assert client.post("/runs", json={"graph": graph("grover_builtin"), "backends": ["aer_shots"], "no_cache": True}, headers=h).status_code == 200


# -- perks enforced by the API --------------------------------------------------------------------


def test_qpu_access_is_a_perk(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    h, _ = login()
    r = client.post("/runs", json={"graph": graph("grover_builtin"), "backends": ["ibm_runtime"]}, headers=h)
    assert r.status_code == 402
    d = r.json()["detail"]
    assert d["code"] == "plan_limit" and d["perk"] == "qpu" and d["unlocked_by"] == "pro" and "Pro unlocks it" in d["message"]


def test_simulator_qubits_are_capped_before_and_during_the_run(on: Any) -> None:
    def small(f: dict[str, Any]) -> None:
        f["plans"]["plans"]["free"]["perks"]["sim_qubits"] = 1

    on(small)
    h, _ = login()
    r = client.post("/runs", json={"graph": graph("grover_builtin"), "backends": ["aer_shots"]}, headers=h)
    assert r.status_code == 402 and r.json()["detail"]["perk"] == "sim_qubits" and r.json()["detail"]["needed"] == 3
    # A hybrid stage's width is known only when it compiles: refused then.
    rec = wait(client.post("/runs", json={"graph": graph("vqe_demo"), "backends": ["aer_statevector"]}, headers=h).json()["run_id"], h)
    assert rec["status"] == "failed" and "your plan simulates up to 1" in rec["error"]


def test_concurrent_runs_are_limited(on: Any) -> None:
    h, me = login()
    for i in range(2):
        store.create({"id": f"busy-{uuid.uuid4().hex}", "created": time.time(), "status": "running", "ir_hash": "h", "org_id": me["org_id"]})
    r = client.post("/runs", json={"graph": graph("grover_builtin"), "backends": ["aer_shots"], "no_cache": True}, headers=h)
    assert r.status_code == 429 and r.json()["detail"]["code"] == "concurrency"
    assert "Wait for one to finish" in r.json()["detail"]["message"]


def test_a_compare_over_the_limit_says_waiting_will_not_help(on: Any) -> None:
    h, _ = login()
    r = client.post("/compare", json={"graph": graph("grover_builtin"), "backends": ["aer_shots", "aer_statevector", "aer_noisy"]}, headers=h)
    detail = r.json()["detail"]
    assert r.status_code == 429 and detail["code"] == "concurrency" and detail["limit"] == 2
    assert "needs 3 runs at once" in detail["message"] and "Wait" not in detail["message"]


def test_history_length_is_a_perk(on: Any) -> None:
    h, me = login()
    old = f"old-{uuid.uuid4().hex}"
    store.create({"id": old, "created": time.time() - 30 * 86400, "status": "succeeded", "ir_hash": "h", "org_id": me["org_id"]})
    assert old not in [r["id"] for r in client.get("/runs", headers=h).json()]
    r = client.get(f"/runs/{old}", headers=h)
    assert r.status_code == 402 and r.json()["detail"]["perk"] == "history_days"


def test_private_library_and_seats_are_perks(on: Any) -> None:
    h, me = login()
    item = {"name": "T", "node": {"type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "t", "q": [0]}]}}}
    r = client.post("/library", json={**item, "visibility": "private"}, headers=h)
    assert r.status_code == 402 and r.json()["detail"]["unlocked_by"] == "pro"
    assert client.post("/library", json={**item, "visibility": "org"}, headers=h).status_code == 200
    _, other = login()
    org = client.post("/orgs", json={"name": "Lab"}, headers=h).json()
    r = client.post(f"/orgs/{org['id']}/members", json={"email": other["user"]["email"]}, headers=h)
    assert r.status_code == 402 and r.json()["detail"]["perk"] == "seats"


# -- admin-assigned plans, cosmetics --------------------------------------------------------------


def test_admin_assigns_plans_and_cosmetics_follow(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    admin_email = f"admin-{uuid.uuid4().hex[:6]}@example.com"
    monkeypatch.setenv("QSTUDIO_ADMINS", admin_email)
    ha, _ = login(admin_email)
    h, me = login()
    assert client.get("/batteries", headers=h).json()["level"] == 10.0
    assert client.put("/me/profile", json={"badge": True}, headers=h).status_code == 402
    assert client.put(f"/admin/orgs/{me['org_id']}/plan", json={"plan": "pro"}, headers=h).status_code == 403
    assert client.put(f"/admin/orgs/{me['org_id']}/plan", json={"plan": "pro"}, headers=ha).json()["plan"] == "pro"
    st = client.get("/batteries", headers=h).json()
    assert st["plan"]["key"] == "pro" and st["level"] == 110.0  # 10 (free) + 100 (pro, new period)
    prof = client.put("/me/profile", json={"badge": True, "canvas_theme": "aurora", "share_accent": "#7b5cfa"}, headers=h).json()
    assert prof["badge"] and prof["canvas_theme"] == "aurora" and "share_accent" in prof["allowed"]
    assert client.get("/me", headers=h).json()["profile"]["badge"] is True
    doc = {"format": "qstudio-workflow/v1", "name": "G", "description": "", "savedAt": "2026-10-22T00:00:00Z", "graph": graph("grover_builtin"), "layout": {}}
    token = client.post("/shares", json={"doc": doc}, headers=h).json()["token"]
    assert client.get(f"/shares/{token}").json()["accent"] == "#7b5cfa"
    # Back to free: the stored settings are kept but no longer applied.
    client.put(f"/admin/orgs/{me['org_id']}/plan", json={"plan": "free"}, headers=ha)
    assert client.get("/me", headers=h).json()["profile"]["badge"] is False
    assert client.get(f"/shares/{token}").json()["accent"] is None
    grant = client.post(f"/admin/orgs/{me['org_id']}/grant", json={"amount": 5, "note": "workshop"}, headers=ha).json()
    assert grant["level"] == batteries.level(me["org_id"]) / 1e6


# -- gifts and boosts are ledger transfers --------------------------------------------------------


def test_gift_moves_batteries_and_is_announced_once(on: Any) -> None:
    ha, ada = login()
    hb, bob = login()
    r = client.post("/batteries/gifts", json={"to_email": bob["user"]["email"], "amount": 2.5, "note": "for the workshop"}, headers=ha)
    assert r.status_code == 200, r.text
    assert ledger_sum(ada["org_id"]) == 7_500_000
    gifts = client.get("/batteries", headers=hb).json()["gifts"]
    assert len(gifts) == 1 and gifts[0]["batteries"] == 2.5 and gifts[0]["note"] == "for the workshop" and gifts[0]["from"] == ada["user"]["email"]
    assert client.get("/batteries", headers=hb).json()["level"] == 12.5
    client.post(f"/batteries/gifts/{gifts[0]['id']}/seen", headers=hb)
    assert client.get("/batteries", headers=hb).json()["gifts"] == []
    too_much = client.post("/batteries/gifts", json={"to_email": bob["user"]["email"], "amount": 100}, headers=ha)
    assert too_much.status_code == 402


def test_boost_raises_a_team_workspace_level_and_perks(on: Any) -> None:
    ha, ada = login()
    team = client.post("/orgs", json={"name": f"Team {uuid.uuid4().hex[:4]}"}, headers=ha).json()
    before = client.get("/batteries", headers={**ha, "X-Qstudio-Org": team["id"]}).json()
    assert before["boost"]["level"] == 0 and before["perks"]["concurrent_runs"] == 2
    r = client.post("/batteries/boosts", json={"to_org": team["id"], "amount": 10}, headers=ha).json()
    assert r["level"] == 1 and r["contributors"][0]["email"] == ada["user"]["email"]
    after = client.get("/batteries", headers={**ha, "X-Qstudio-Org": team["id"]}).json()
    assert after["perks"]["concurrent_runs"] == 4 and after["perks"]["history_days"] == 44
    assert after["level"] == 20.0  # its own 10 + 10 boosted in
    assert ledger_sum(ada["org_id"]) == 0
    assert client.post("/batteries/boosts", json={"to_org": ada["org_id"], "amount": 1}, headers=ha).status_code == 422


# -- QPU drains: vendor price, confirmation ---------------------------------------------------------


def test_qpu_run_needs_a_price_then_exact_confirmation(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_exec.ibm import IBMRuntime

    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    monkeypatch.setattr(IBMRuntime, "billable", lambda self: True)  # treat the fake device as hardware
    ha, _ = login(f"admin-{uuid.uuid4().hex[:6]}@example.com")
    monkeypatch.setenv("QSTUDIO_ADMINS", client.get("/me", headers=ha).json()["user"]["email"])
    client.put(f"/admin/orgs/{client.get('/me', headers=ha).json()['org_id']}/plan", json={"plan": "pro"}, headers=ha)
    body = {"graph": graph("grover_builtin"), "backends": ["ibm_runtime"], "conditions": {"ibm_runtime": {"shots": 1000}}}

    def unpriced(f: dict[str, Any]) -> None:
        f["batteries"]["qpu"]["usd_per_battery"] = None
        f["batteries"]["qpu"]["vendors"]["ibm_runtime"] = {"price_per_second_usd": None, "price_per_shot_usd": None, "price_per_task_usd": None, "source": ""}

    on(unpriced)
    r = client.post("/runs", json=body, headers=ha)
    assert r.status_code == 402 and r.json()["detail"]["code"] == "qpu_unpriced"

    def price(f: dict[str, Any]) -> None:
        f["batteries"]["qpu"]["usd_per_battery"] = 0.10
        f["batteries"]["qpu"]["vendors"]["ibm_runtime"]["price_per_shot_usd"] = 0.0005
        f["batteries"]["qpu"]["vendors"]["ibm_runtime"]["price_per_task_usd"] = 0.30

    on(price)
    r = client.post("/runs", json=body, headers=ha)
    assert r.status_code == 409
    drain = r.json()["detail"]["drain"]
    # (0.30 + 1000 × 0.0005) × 1.2 / 0.10 = 9.6 batteries, exact.
    assert drain["micro"] == 9_600_000 and drain["exact"] is True
    assert client.post("/runs", json={**body, "confirm_drain": 1}, headers=ha).status_code == 409
    # The confirmed figure alone no longer starts real hardware: a person's recorded approval does (Phase 2.5 M3).
    assert client.post("/runs", json={**body, "confirm_drain": drain["micro"]}, headers=ha).json()["detail"]["approval_required"] is True
    approval = approve(client, body, ha, drain["micro"])
    run_id = client.post("/runs", json={**body, "confirm_drain": drain["micro"], "approval_id": approval}, headers=ha).json()["run_id"]
    rec = wait(run_id, ha)
    assert rec["status"] == "succeeded", rec.get("error")
    assert rec["drained_micro"] == drain["micro"]
    row = store.query("SELECT backend, meta FROM battery_ledger WHERE run_id = ? AND reason = 'drain'", (run_id,))[0]
    assert row["backend"] == "ibm_runtime" and "1000 shots" in json.loads(row["meta"])["basis"]


def test_a_per_second_qpu_price_is_estimated_and_always_confirmed(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """IBM bills QPU seconds, which are known only after the run. With only a per-second price the pre-run
    estimate used to be 0 batteries, below the confirmation threshold, so a real-QPU run started unconfirmed.
    Now the seconds are estimated with IBM's published quick formula (2 + 0.00035 × executions per job,
    quantum.cloud.ibm.com/docs/en/guides/estimate-job-run-time), labelled an estimate, and an estimate that is
    not exact always needs the person's confirmation of that figure."""
    from qstudio_exec.ibm import IBMRuntime

    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    monkeypatch.setattr(IBMRuntime, "billable", lambda self: True)
    ha, _ = login(f"admin-{uuid.uuid4().hex[:6]}@example.com")
    monkeypatch.setenv("QSTUDIO_ADMINS", client.get("/me", headers=ha).json()["user"]["email"])
    client.put(f"/admin/orgs/{client.get('/me', headers=ha).json()['org_id']}/plan", json={"plan": "pro"}, headers=ha)

    def per_second(f: dict[str, Any]) -> None:
        f["batteries"]["qpu"]["usd_per_battery"] = 0.10
        f["batteries"]["qpu"]["vendors"]["ibm_runtime"].update({"price_per_second_usd": 1.60, "price_per_shot_usd": None, "price_per_task_usd": None})
        f["batteries"]["spend"]["confirm_qpu_above"] = 1000.0  # far above this run: the estimate alone must still ask

    on(per_second)
    body = {"graph": graph("grover_builtin"), "backends": ["ibm_runtime"], "conditions": {"ibm_runtime": {"shots": 1000}}}
    r = client.post("/runs", json=body, headers=ha)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "confirm_drain"
    drain = r.json()["detail"]["drain"]
    # (2 + 0.00035 × 1000) s × $1.60 × 1.2 / $0.10 = 45.12 batteries, an estimate.
    assert drain["micro"] == 45_120_000 and drain["exact"] is False
    assert "estimated" in drain["basis"] and "2 + 0.00035" in drain["basis"]
    approval = approve(client, body, ha, drain["micro"])
    run_id = client.post("/runs", json={**body, "confirm_drain": drain["micro"], "approval_id": approval}, headers=ha).json()["run_id"]
    assert wait(run_id, ha)["status"] == "succeeded"


def test_preview_shows_the_per_second_estimate(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The run bar's cost chip gets the same estimate (config/batteries.yaml's estimate_seconds), marked "~".
    Without a formula for a vendor, a per-second stage stays "known after the run"."""
    from qstudio_exec.ibm import IBMRuntime

    monkeypatch.setenv("QSTUDIO_IBM_FAKE_BACKEND", "FakeManilaV2")
    monkeypatch.setattr(IBMRuntime, "billable", lambda self: True)
    def per_second(f: dict[str, Any]) -> None:
        f["batteries"]["qpu"]["usd_per_battery"] = 0.10
        f["batteries"]["qpu"]["vendors"]["ibm_runtime"].update({"price_per_second_usd": 1.60, "price_per_shot_usd": None, "price_per_task_usd": None})

    on(per_second)
    out = bat.preview_cost([{"backend": "ibm_runtime", "engine": "quantum", "shots": 1000}], cached=False)
    assert out["total"] == 45.12 and out["estimate"] is True

    on(lambda f: f["batteries"]["qpu"]["vendors"]["ibm_runtime"].pop("estimate_seconds"))
    out = bat.preview_cost([{"backend": "ibm_runtime", "engine": "quantum", "shots": 1000}], cached=False)
    assert out["complete"] is False


# -- usage page data ---------------------------------------------------------------------------------


def test_usage_breakdowns_and_hints(on: Any) -> None:
    h, _ = login()
    wf = {"id": f"wf-{uuid.uuid4().hex[:6]}", "name": "Grover"}
    for _ in range(2):
        wait(client.post("/runs", json={"graph": graph("grover_builtin"), "backends": ["aer_shots"], "conditions": {"aer_shots": {"seed": None}}, "workflow": wf}, headers=h).json()["run_id"], h)
    u = client.get("/batteries/usage", headers=h).json()
    day = u["daily"][-1]
    assert day["recharged"] == 10.0 and day["drained"] > 0
    assert list(u["by_backend"]) == ["aer_shots"] and "quantum" in u["by_engine"]
    top = u["top_workflows"][0]
    assert top["name"] == "Grover" and top["runs"] == 2 and top["cache_hits"] == 0
    assert any("no seed" in hint for hint in top["hints"])
    cfg = client.get("/batteries/config", headers=h).json()
    assert cfg["batteries"]["rates"]["simulator_second"] == 0.01 and list(cfg["plans"]["plans"]) == ["free", "pro", "team"]


def test_on_by_default_and_local_user_starts_on_local_plan(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from qstudio_api.store import SqliteStore

    monkeypatch.delenv("QSTUDIO_BATTERIES", raising=False)
    monkeypatch.setenv("QSTUDIO_AUTH", "off")
    assert bat.enabled() is True
    local = bat.Batteries(SqliteStore(str(tmp_path / "local.db")))
    assert local.plan_of("local")[0] == "team" and local.plan_of("someone-else")[0] == "free"
    me = client.get("/me").json()
    assert me["batteries"] is True and me["platform_admin"] is True
    monkeypatch.setenv("QSTUDIO_BATTERIES", "off")
    assert client.get("/batteries").json() == {"enabled": False}


def test_the_cost_check_asks_simulator_runs_only_over_the_users_own_threshold(on: Any) -> None:
    """confirm_qpu_above is for QPU runs; a user's confirm_above (Batteries page) applies to every run."""
    on(lambda f: f["batteries"]["spend"].__setitem__("confirm_qpu_above", 0.0))
    h, _ = login()
    g = graph("grover_builtin")

    def checked() -> dict[str, Any]:
        r = client.post("/runs", json={"graph": g, "backends": ["aer_shots"], "checks": True, "no_cache": True}, headers=h)
        assert r.status_code == 200, r.text
        for _ in range(1200):  # a held run ends "blocked", which wait() does not stop at
            rec = client.get(f"/runs/{r.json()['run_id']}", headers=h).json()
            if rec["status"] in ("succeeded", "failed", "cancelled", "blocked"):
                return rec
            time.sleep(0.05)
        raise AssertionError("run did not finish")

    checked()  # a first run, so later ones have an estimate
    assert checked()["status"] == "succeeded"
    assert client.put("/v1/me/settings/confirm_above", json={"value": 0.0}, headers=h).status_code == 200
    held = checked()
    assert held["status"] == "blocked" and held["checks"]["blocked"]["reason"] == "confirm_cost"
    assert "your confirmation threshold" in held["checks"]["blocked"]["message"]


def test_a_qpu_job_reported_at_zero_seconds_is_charged_at_the_estimate() -> None:
    """IBM's job.usage() said 0 QPU s for a finished 4000-shot job (seen 2026-11-06): it was metered at $0."""
    stage = {"backend": "ibm_runtime", "elapsed_ms": 9000}
    for seconds in (0, 0.0, None):
        amount, basis = bat.stage_cost(stage, "qpu", {"tasks": 1, "shots": 4000, "seconds": seconds, "billable": True})
        price = bat.qpu_price("ibm_runtime")
        est, _ = bat.estimated_seconds(price, 1, 4000)
        assert amount == bat.qpu_cost(price, 1, 4000, round(est, 3))[0] > 0, basis
        assert "estimated" in basis and "vendor reported" in basis
    reported, _ = bat.stage_cost(stage, "qpu", {"tasks": 1, "shots": 4000, "seconds": 3.0, "billable": True})
    assert reported == bat.qpu_cost(bat.qpu_price("ibm_runtime"), 1, 4000, 3.0)[0]  # a reported time is used as is


def test_the_in_studio_admin_routes_are_closed_in_production(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Phase 2.5 (answer Q4): Qaulium Admin is the only admin interface in production; Studio's /admin/orgs
    routes answer 404 there, even to a platform admin, and change nothing."""
    admin_email = f"boss-{uuid.uuid4().hex[:6]}@example.com"
    monkeypatch.setenv("QSTUDIO_ADMINS", admin_email)
    ha, me = login(admin_email)
    before = client.get("/batteries", headers=ha).json()
    assert before["level"] == 10.0
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    for method, path, body in (
        ("GET", "/admin/orgs", None),
        ("PUT", f"/admin/orgs/{me['org_id']}/plan", {"plan": "team"}),
        ("POST", f"/admin/orgs/{me['org_id']}/grant", {"amount": 500, "note": "x"}),
    ):
        r = client.request(method, path, json=body, headers=ha)
        assert r.status_code == 404 and r.json()["detail"]["code"] == "not_in_this_release", (path, r.text)
    monkeypatch.setenv("QSTUDIO_ENV", "development")
    after = client.get("/batteries", headers=ha).json()
    assert (after["plan"], after["level"]) == (before["plan"], before["level"])
