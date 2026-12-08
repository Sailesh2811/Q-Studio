"""Phase 2.5 M3: the real-hardware path, safety first. Every test is offline.

The provider is IBM Runtime on recorded jobs (``hwkit.fake_ibm``: FakeManilaV2 for transpiling, a fake Sampler
whose jobs finish, wait, fail or report seconds on cue) or the hardware control on its own. Nothing here holds
a real key or reaches IBM.

Covered (docs/release/RISK_REGISTER.md): bring-your-own key and env-token refusal in production (MON-1),
caps per job, run, user, org and platform (MON-2), the hardware flag and kill switches, global and tenant,
before and during a loop (MON-8), job ids at submit, idempotent submission, crash then reconcile (MON-5),
cancel at the provider (MON-6), result timeout and polling (AV-2), partial charging (BT-02), approvals on
the server tied to the exact estimate and their bypasses (MON-10), provider failure messages, retries.
"""

from __future__ import annotations

import base64
import json
import logging
import secrets
import time
import uuid
from pathlib import Path
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient

from conftest import ROOT
from hwkit import FakeJob, approve, fake_ibm  # noqa: F401  (fake_ibm is a fixture)
from qstudio_api import batteries as bat
from qstudio_api import hardware as hw
from qstudio_api.main import app, batteries, runs
from qstudio_api.settings import ERROR, validate
from qstudio_build import IRDocument, get_build_factory
from qstudio_exec import RunConfig
from qstudio_exec.hardware import Caps, HardwareControl, HardwareRefused, ProviderError, classify

client = TestClient(app)
CONFIG = ROOT / "config"
GRAPHS = ROOT / "tests" / "fixtures" / "graphs"
GROVER = json.loads((GRAPHS / "grover_builtin.json").read_text())
LOOP = {"nodes": [{"id": "v", "type": "vqe", "params": {"n": 2, "hamiltonian": [[1.0, "ZZ"]], "max_iters": 50}}], "edges": []}


# -- fixtures --------------------------------------------------------------------------------------------------


@pytest.fixture
def on(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """Dev auth, Batteries on, IBM priced per second (its published price); returns a config editor."""
    monkeypatch.setenv("QSTUDIO_AUTH", "dev")
    monkeypatch.setenv("QSTUDIO_BATTERIES", "on")
    files = {"batteries": yaml.safe_load((CONFIG / "batteries.yaml").read_text()), "plans": yaml.safe_load((CONFIG / "plans.yaml").read_text())}
    files["batteries"]["qpu"]["vendors"]["ibm_runtime"].update({"price_per_second_usd": 1.60, "price_per_shot_usd": None, "price_per_task_usd": None})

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


@pytest.fixture
def caps(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Any:
    """config/hardware.yaml with some values changed for one test."""
    base = yaml.safe_load((CONFIG / "hardware.yaml").read_text())

    def set_caps(**changes: Any) -> dict[str, Any]:
        for dotted, value in changes.items():
            section, key = dotted.split("__")
            base[section][key] = value
        path = tmp_path / "hardware.yaml"
        path.write_text(yaml.safe_dump(base))
        monkeypatch.setenv("QSTUDIO_HARDWARE_CONFIG", str(path))
        hw.config.cache_clear()
        return base

    yield set_caps
    hw.config.cache_clear()


@pytest.fixture
def switches_off() -> Any:
    """Whatever a test does to the platform kill switch, it is off again afterwards (the database is shared)."""
    yield
    runs.hardware.set_global_kill(False, "test")


def pro_admin(monkeypatch: pytest.MonkeyPatch, email: str | None = None) -> tuple[dict[str, str], dict[str, Any]]:
    """A signed-in platform admin on the pro plan (QPU access) with plenty of batteries."""
    email = email or f"admin-{uuid.uuid4().hex[:6]}@example.com"
    body = client.post("/auth/dev/login", json={"email": email}).json()
    h = {"Authorization": f"Bearer {body['token']}"}
    me = client.get("/me", headers=h).json()
    monkeypatch.setenv("QSTUDIO_ADMINS", email)
    assert client.put(f"/admin/orgs/{me['org_id']}/plan", json={"plan": "pro"}, headers=h).status_code == 200
    batteries.grant(me["org_id"], 100_000, "hardware tests", "test")
    return h, me


def body_for(graph: dict[str, Any], shots: int = 100) -> dict[str, Any]:
    return {"graph": graph, "backends": ["ibm_runtime"], "conditions": {"ibm_runtime": {"shots": shots}}}


def start_approved(h: dict[str, str], body: dict[str, Any]) -> str:
    """The UI's flow: the run is refused with its estimate, the person confirms (an approval), the run starts."""
    r = client.post("/runs", json=body, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "confirm_drain", r.text
    drain = r.json()["detail"]["drain"]["micro"]
    approval = approve(client, body, h, drain)
    r = client.post("/runs", json={**body, "confirm_drain": drain, "approval_id": approval}, headers=h)
    assert r.status_code == 200, r.text
    return str(r.json()["run_id"])


def wait(run_id: str, timeout: float = 120) -> dict[str, Any]:
    rec = runs.wait(run_id, timeout)
    assert rec is not None and rec["status"] in ("succeeded", "failed", "cancelled", "blocked", "paused"), rec
    return rec


def ledger(run_id: str) -> list[dict[str, Any]]:
    rows = runs.store.query("SELECT delta, reason, meta FROM battery_ledger WHERE run_id = ? ORDER BY ts", (run_id,))
    return [{**r, "meta": json.loads(r["meta"] or "{}")} for r in rows]


def jobs_of(run_id: str) -> list[dict[str, Any]]:
    return runs.store.query("SELECT * FROM hardware_jobs WHERE run_id = ? ORDER BY created", (run_id,))


# -- MON-1: bring your own key; no platform key in production -----------------------------------------------------


@pytest.fixture
def prod(tmp_path: Path) -> dict[str, str]:
    """A complete, valid production environment (generated values, as in test_cloud_settings.py)."""
    return {
        "QSTUDIO_ENV": "production",
        "QSTUDIO_DATABASE_URL": f"postgresql://qstudio:{secrets.token_urlsafe(24)}@postgres.railway.internal:5432/railway",
        "QSTUDIO_REDIS_URL": f"redis://default:{secrets.token_urlsafe(24)}@redis.railway.internal:6379",
        "QSTUDIO_S3_ENDPOINT": "https://t3.storageapi.dev",
        "QSTUDIO_S3_BUCKET": "studio-objects-x1",
        "QSTUDIO_S3_ACCESS_KEY": "tid_" + secrets.token_hex(8),
        "QSTUDIO_S3_SECRET_KEY": "tsec_" + secrets.token_urlsafe(30),
        "QSTUDIO_SECRET_KEY": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
        "QSTUDIO_WORKLOAD_SECRET": secrets.token_urlsafe(48),
        # The same valid production set as test_cloud_settings.py: Supabase sign-in (generic OIDC and alarm
        # email are closed in production), and the contact addresses.
        "QSTUDIO_AUTH": "supabase",
        "QSTUDIO_SUPABASE_URL": "https://abcdefghijklmnop.supabase.co",
        "QSTUDIO_SUPABASE_PUBLISHABLE_KEY": "sb_publishable_" + secrets.token_urlsafe(16),
        "QSTUDIO_SIGNUP_ENABLED": "off",
        "QSTUDIO_PUBLIC_URL": "https://studio.qauliumai.test",
        "QSTUDIO_CORS_ORIGINS": "https://studio.qauliumai.test",
        "QSTUDIO_SUPPORT_EMAIL": "support@qauliumai.test",
        "QSTUDIO_SECURITY_CONTACT_EMAIL": "security@qauliumai.test",
        "QSTUDIO_INSTANCES_DRIVER": "none",
        "QSTUDIO_SANDBOX": "off",
    }


@pytest.mark.parametrize("name", ["QISKIT_IBM_TOKEN", "IBM_QUANTUM_API", "IBM_QUANTUM_TOKEN", "AWS_BRAKET_ACCESS_KEY", "AWS_BRAKET_SECRET_KEY", "IONQ_API_KEY", "RIGETTI_API_KEY"])
def test_production_refuses_to_start_with_a_platform_hardware_key(prod: dict[str, str], name: str) -> None:
    assert validate(prod) == []
    problems = [p for p in validate({**prod, name: "a-real-looking-key-" + secrets.token_hex(8)}) if p.severity == ERROR]
    assert [p.name for p in problems] == [name]
    assert "each organization stores its own key" in problems[0].fix


def test_production_refuses_the_live_smoke_switches_and_a_bad_caps_file(prod: dict[str, str], tmp_path: Path) -> None:
    assert {p.name for p in validate({**prod, "QSTUDIO_LIVE_SMOKE_APPROVED": "yes"})} == {"QSTUDIO_LIVE_SMOKE_APPROVED"}
    bad = tmp_path / "hardware.yaml"
    bad.write_text(yaml.safe_dump({**yaml.safe_load((CONFIG / "hardware.yaml").read_text()), "caps": {"max_shots_per_job": "lots"}}))
    problems = validate({**prod, "QSTUDIO_HARDWARE_CONFIG": str(bad)})
    assert {p.name for p in problems} == {"QSTUDIO_HARDWARE_CONFIG"} and any("max_shots_per_job" in p.message for p in problems)


def test_the_caps_file_is_validated() -> None:
    good = yaml.safe_load((CONFIG / "hardware.yaml").read_text())
    assert hw.validate(good) == []
    broken = {**good, "caps": {**good["caps"], "max_jobs_per_run": 0, "max_shots_per_job": True}, "jobs": {**good["jobs"], "submit_retries": 99}}
    problems = hw.validate(broken)
    assert any("max_jobs_per_run" in p for p in problems) and any("max_shots_per_job" in p for p in problems) and any("submit_retries" in p for p in problems)
    assert hw.validate({k: v for k, v in good.items() if k != "approvals"}) == ["approvals: missing"]


def test_in_production_the_adapter_never_reads_the_environment_token(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_exec.ibm import IBMRuntime

    monkeypatch.delenv("QSTUDIO_IBM_FAKE_BACKEND", raising=False)
    monkeypatch.setenv("QISKIT_IBM_TOKEN", "platform-key")
    monkeypatch.setenv("IBM_QUANTUM_API", "platform-key-2")
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    monkeypatch.setenv("QSTUDIO_HARDWARE_ENABLED", "on")
    b = IBMRuntime()
    assert b.token() is None and not b.configured()
    t = b.target()
    assert not t.available and "organization's own API key" in (t.unavailable_reason or "")
    b.configure({"QISKIT_IBM_TOKEN": "org-sealed-key"})
    assert b.token() == "org-sealed-key"
    monkeypatch.setenv("QSTUDIO_ENV", "development")  # the owner's laptop keeps the fallback
    assert IBMRuntime().token() == "platform-key"


def test_in_production_a_run_without_the_orgs_own_key_is_refused(fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    monkeypatch.setenv("QSTUDIO_HARDWARE_ENABLED", "on")
    monkeypatch.setenv("QISKIT_IBM_TOKEN", "platform-key")  # present, and ignored
    config = RunConfig(backends=["ibm_runtime"])
    with pytest.raises(hw.HardwareError) as exc:
        runs.hardware.check_open("org-x", "user-x", config, {})
    assert exc.value.detail["code"] == "byok_required"
    runs.hardware.check_open("org-x", "user-x", config, {"QISKIT_IBM_TOKEN": "org-key"})  # its own key: fine
    rec = {"id": "r-byok", "org_id": "org-x", "user_id": "user-x", "config": {"backends": ["ibm_runtime"]}}
    with pytest.raises(Exception, match="own API key"):
        runs.hardware.check_execution(rec, {})  # the worker checks again


def test_what_counts_as_hardware_follows_the_orgs_own_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    """In production the API decides with the org's secrets: its own key makes IBM hardware (gated, priced, approved);
    no key means nothing can be sent (refused as unavailable); a fake device named in a secret is a simulator."""
    for var in ("QISKIT_IBM_TOKEN", "IBM_QUANTUM_API", "QSTUDIO_IBM_FAKE_BACKEND"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    monkeypatch.setenv("QSTUDIO_HARDWARE_ENABLED", "on")
    monkeypatch.setenv("QISKIT_IBM_TOKEN", "platform-key")  # never counts in production
    config = RunConfig(backends=["ibm_runtime"])
    assert hw.hardware_backends(config, {}) == []
    assert hw.hardware_backends(config, {"QISKIT_IBM_TOKEN": "org-key"}) == ["ibm_runtime"]
    assert hw.hardware_backends(config, {"QSTUDIO_IBM_FAKE_BACKEND": "FakeManilaV2"}) == []
    work = hw.plan(get_build_factory().build(GROVER).data, config, hardware=["ibm_runtime"])
    assert work["jobs"] == 1 and list(work["backends"]) == ["ibm_runtime"]


# -- MON-8: the hardware flag and the kill switches ------------------------------------------------------------------


def test_hardware_is_off_by_default_in_production_and_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    from qstudio_exec.hardware import hardware_enabled
    from qstudio_exec.ibm import IBMRuntime

    monkeypatch.delenv("QSTUDIO_HARDWARE_ENABLED", raising=False)
    monkeypatch.delenv("QSTUDIO_IBM_FAKE_BACKEND", raising=False)
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    assert hardware_enabled() is False
    monkeypatch.setenv("QSTUDIO_ENV", "development")
    assert hardware_enabled() is True
    monkeypatch.setenv("QSTUDIO_HARDWARE_ENABLED", "off")
    b = IBMRuntime()
    b.configure({"QISKIT_IBM_TOKEN": "org-key"})
    t = b.target()
    assert not t.available and "QSTUDIO_HARDWARE_ENABLED" in (t.unavailable_reason or "")


def test_with_hardware_off_every_submission_is_refused(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    h, _ = pro_admin(monkeypatch)
    monkeypatch.setenv("QSTUDIO_HARDWARE_ENABLED", "off")
    r = client.post("/runs", json=body_for(GROVER), headers=h)
    assert r.status_code == 503 and r.json()["detail"]["code"] == "hardware_disabled"
    r = client.post("/hardware/approvals", json={**body_for(GROVER), "confirm_drain": 1}, headers={**h, hw.USER_ACTION_HEADER: hw.USER_ACTION})
    assert r.status_code == 503
    assert fake_ibm.jobs == []


@pytest.mark.parametrize("how", ["env", "database", "tenant"])
def test_a_kill_switch_refuses_new_hardware_runs(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch, switches_off: Any, how: str) -> None:
    h, me = pro_admin(monkeypatch)
    if how == "env":
        monkeypatch.setenv("QSTUDIO_HARDWARE_KILL", "on")
    elif how == "database":
        assert client.put("/admin/hardware/kill-switch", json={"on": True}, headers=h).json()["kill"] is True
    else:
        assert client.put(f"/admin/orgs/{me['org_id']}/hardware/kill-switch", json={"on": True, "reason": "test"}, headers=h).json()["kill"] is True
    r = client.post("/runs", json=body_for(GROVER), headers=h)
    assert r.status_code == 503, r.text
    assert r.json()["detail"]["code"] == ("kill_switch_org" if how == "tenant" else "kill_switch")
    if how == "tenant":
        client.put(f"/admin/orgs/{me['org_id']}/hardware/kill-switch", json={"on": False}, headers=h)
        assert client.post("/runs", json=body_for(GROVER), headers=h).status_code == 409  # back to asking for approval


def test_only_platform_admins_set_kill_switches(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    body = client.post("/auth/dev/login", json={"email": f"u-{uuid.uuid4().hex[:6]}@example.com"}).json()
    h = {"Authorization": f"Bearer {body['token']}"}
    monkeypatch.setenv("QSTUDIO_ADMINS", "someone-else@example.com")
    assert client.put("/admin/hardware/kill-switch", json={"on": True}, headers=h).status_code == 403
    assert client.put("/admin/orgs/whatever/hardware/kill-switch", json={"on": True}, headers=h).status_code == 403


@pytest.mark.parametrize("scope", ["global", "tenant"])
def test_a_kill_switch_stops_a_running_loop_at_the_next_job(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch, switches_off: Any, scope: str) -> None:
    h, me = pro_admin(monkeypatch)

    def flip(job: FakeJob) -> None:
        if len(fake_ibm.jobs) == 3:
            if scope == "global":
                runs.hardware.set_global_kill(True, "test")
            else:
                runs.hardware.set_org_kill(me["org_id"], True, "test", "test")

    fake_ibm.behaviour["on_submit"] = flip
    run_id = start_approved(h, body_for(LOOP))
    rec = wait(run_id)
    if scope == "tenant":
        runs.hardware.set_org_kill(me["org_id"], False, "test", "test")
    assert rec["status"] == "failed", rec
    assert ("kill switch" if scope == "global" else "switched off for this organization") in (rec["error"] or ""), rec["error"]
    assert len(fake_ibm.jobs) == 3, "no job was submitted after the switch"
    drains = [r for r in ledger(run_id) if r["reason"] == "drain"]
    assert drains and drains[0]["meta"].get("partial") and drains[0]["delta"] < 0  # the three jobs are charged


def test_a_kill_switch_cancels_the_job_in_flight(fake_ibm: Any) -> None:
    killed = {"on": False}
    fake_ibm.behaviour.update(done=False, on_submit=lambda job: killed.update(on=True))
    ctl = HardwareControl(caps=Caps(poll_interval_s=0.01), kill=lambda: ("kill_switch", "Stopped by the platform's kill switch.") if killed["on"] else None)
    config = RunConfig(backends=["ibm_runtime"])
    config.hardware = ctl
    from qstudio_exec import RunError, Runner

    with pytest.raises(RunError, match="kill switch"):
        Runner(get_build_factory().build(GROVER), config).run()
    assert fake_ibm.jobs[0].cancel_calls == 1


# -- MON-2: caps (per job, per run, per day) -------------------------------------------------------------------------


def test_shots_over_the_cap_are_refused_before_the_run(on: Any, fake_ibm: Any, caps: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    caps(caps__max_shots_per_job=500)
    h, _ = pro_admin(monkeypatch)
    r = client.post("/runs", json=body_for(GROVER, shots=1000), headers=h)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "cap_shots_per_job", r.text


def test_a_loop_is_stopped_at_the_jobs_per_run_cap_and_its_jobs_are_charged(on: Any, fake_ibm: Any, caps: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    caps(caps__max_jobs_per_run=5)
    h, _ = pro_admin(monkeypatch)
    r = client.post("/runs", json=body_for(LOOP), headers=h)
    drain = r.json()["detail"]["drain"]
    assert drain["jobs"] == 5 and "capped" in drain["basis"] and drain["micro"] > 0  # the approved estimate is the cap
    run_id = start_approved(h, body_for(LOOP))
    rec = wait(run_id)
    assert rec["status"] == "failed" and "cap of 5 QPU jobs" in rec["error"], rec["error"]
    assert len(fake_ibm.jobs) == 5 and len(jobs_of(run_id)) == 5
    drains = [r for r in ledger(run_id) if r["reason"] == "drain"]
    # 5 jobs × 2.5 s × $1.60 × 1.2 / $0.10 = 240 batteries, charged although the stage failed.
    assert [d["delta"] for d in drains] == [-240_000_000] and drains[0]["meta"]["outcome"] == "failed"
    events = [e for e in (runs.get(run_id) or {})["events"] if e.get("type") == "hardware"]
    assert events and events[0]["actual_jobs"] == 5 and events[0]["estimated_jobs"] == 5


def test_a_loop_is_stopped_at_the_qpu_seconds_per_run_cap(fake_ibm: Any) -> None:
    from qstudio_exec import RunError, Runner

    ctl = HardwareControl(caps=Caps(max_qpu_seconds_per_run=8), job_seconds=lambda circuits, shots: 2.0)
    config = RunConfig(backends=["ibm_runtime"], conditions={"ibm_runtime": {"shots": 100}})
    config.hardware = ctl
    with pytest.raises(RunError, match="cap of 8 QPU seconds per run"):
        Runner(get_build_factory().build(LOOP), config).run()
    assert len(fake_ibm.jobs) == 3  # 3 × 2.5 s reported = 7.5 s; the 4th (~2 s) would cross 8 s


def test_daily_caps_per_user_org_and_platform(caps: Any) -> None:
    caps(caps__qpu_seconds_per_user_per_day=100, caps__qpu_seconds_per_org_per_day=150, caps__qpu_seconds_global_per_day=1_000_000)
    org, user = f"org-{uuid.uuid4().hex[:8]}", f"user-{uuid.uuid4().hex[:8]}"
    rec = hw.Recorder(runs.store, org, user)
    for i, seconds in enumerate((60.0, 30.0)):
        rec.begin(f"k-{org}-{i}", {"run_id": "r", "backend": "ibm_runtime", "circuits": 1, "shots": 100, "est_seconds": 2.0})
        rec.finished(f"k-{org}-{i}", "done", seconds, None)
    gate = runs.hardware
    assert gate.used_today(org_id=org, user_id=user) == 90.0
    assert gate.daily_over(org, user, 5.0) is None
    assert gate.daily_over(org, user, 20.0)[0] == "cap_user_daily"  # type: ignore[index]
    other = hw.Recorder(runs.store, org, "another-user")
    other.begin(f"k-{org}-x", {"run_id": "r", "backend": "ibm_runtime", "circuits": 1, "shots": 100, "est_seconds": 50.0})  # in flight: counted at its estimate
    assert gate.daily_over(org, "a-third-user", 20.0)[0] == "cap_org_daily"  # type: ignore[index]
    caps(caps__qpu_seconds_per_user_per_day=10_000, caps__qpu_seconds_per_org_per_day=10_000, caps__qpu_seconds_global_per_day=gate.used_today() + 1)
    over = gate.daily_over(f"org-{uuid.uuid4().hex[:8]}", "nobody", 5.0)
    assert over is not None and over[0] == "cap_global_daily" and "platform" in over[1]


def test_a_daily_cap_stops_a_running_loop() -> None:
    left = {"jobs": 2}

    def daily(need: float) -> tuple[str, str] | None:
        left["jobs"] -= 1
        return ("cap_org_daily", "This organization's QPU time today is used up.") if left["jobs"] < 0 else None

    ctl = HardwareControl(daily=daily)
    ctl.admit("ibm_runtime", 1, 100)
    ctl.admit("ibm_runtime", 1, 100)
    with pytest.raises(HardwareRefused) as exc:
        ctl.admit("ibm_runtime", 1, 100)
    assert exc.value.code == "cap_org_daily"


def test_caps_count_a_resumed_runs_earlier_jobs() -> None:
    ctl = HardwareControl(caps=Caps(max_jobs_per_run=10), prior_jobs=10)
    with pytest.raises(HardwareRefused) as exc:
        ctl.admit("ibm_runtime", 1, 100)
    assert exc.value.code == "cap_jobs_per_run"


# -- estimates (BT-01, BT-11) ------------------------------------------------------------------------------------------


def test_a_loop_estimate_is_iterations_times_evaluations_times_observables(caps: Any, fake_ibm: Any) -> None:
    caps(caps__max_jobs_per_run=100_000, caps__max_qpu_seconds_per_run=10_000_000)
    g = {"nodes": [{"id": "v", "type": "vqe", "params": {"n": 2, "hamiltonian": [[1.0, "ZZ"], [0.5, "XI"], [0.2, "II"]], "max_iters": 40, "optimizer": "spsa"}}], "edges": []}
    work = hw.plan(get_build_factory().build(g).data, RunConfig(backends=["ibm_runtime"], conditions={"ibm_runtime": {"shots": 1000}}))
    # 40 iterations × 3 evaluations (SPSA) × 2 observables (II is free) + 1 = 241 jobs; 241 × (2 + 0.00035 × 1000) s.
    assert work["jobs"] == 241 and work["seconds"] == pytest.approx(241 * 2.35) and not work["capped"]


# -- MON-5: job ids at submit, idempotency, crash and reconcile -------------------------------------------------------


def test_the_provider_job_id_is_recorded_before_the_result_is_awaited(fake_ibm: Any) -> None:
    from qiskit_ibm_runtime.executor_sampler import Sampler

    run_id = f"r-{uuid.uuid4().hex[:10]}"
    ctl = HardwareControl(recorder=hw.Recorder(runs.store, "org-a", "user-a"), run_id=run_id)
    ctl.stage = "s0"
    fake_ibm.behaviour.update(done=False)
    ticket = ctl.admit("ibm_runtime", 1, 100)
    job = ctl.submit(ticket, lambda: Sampler(mode=None).run(["c"], shots=100))
    rows = jobs_of(run_id)
    assert rows[0]["provider_job_id"] == job.job_id() and rows[0]["status"] == "submitted" and job.result_calls == 0
    assert rows[0]["key"] == f"{run_id}:1:s0:1"


def test_a_job_key_is_never_submitted_twice() -> None:
    sent: list[int] = []
    recorded: dict[str, str] = {}

    class Rec:
        def begin(self, key: str, info: dict[str, Any]) -> str | None:
            return recorded.get(key)

        def submitted(self, key: str, provider_job_id: str) -> None:
            recorded[key] = provider_job_id

        def finished(self, key: str, status: str, seconds: float | None, error: str | None) -> None:
            pass

    def send() -> FakeJob:
        sent.append(1)
        return FakeJob([], 100)

    adopted: list[str] = []
    for _ in range(2):  # the same run, attempt, stage and sequence: a redelivered or retried execution
        ctl = HardwareControl(recorder=Rec(), run_id="r-1")
        ctl.stage = "s0"
        ticket = ctl.admit("ibm_runtime", 1, 100)
        ctl.submit(ticket, send, retrieve=lambda job_id: adopted.append(job_id) or FakeJob([], 100))
    assert len(sent) == 1 and adopted == [next(iter(recorded.values()))]
    ctl = HardwareControl(recorder=Rec(), run_id="r-1")
    ctl.stage = "s0"
    with pytest.raises(HardwareRefused) as exc:  # without a way to fetch it, a duplicate is refused, never resent
        ctl.submit(ctl.admit("ibm_runtime", 1, 100), send)
    assert exc.value.code == "duplicate_submission" and len(sent) == 1


def test_a_run_start_with_an_idempotency_key_starts_one_run() -> None:
    body = {"graph": GROVER, "backends": ["aer_shots"]}
    key = {"Idempotency-Key": f"k-{uuid.uuid4().hex}"}
    a = client.post("/runs", json=body, headers=key)
    b = client.post("/runs", json=body, headers=key)
    assert a.status_code == b.status_code == 200
    assert a.json()["run_id"] == b.json()["run_id"] and b.headers.get("X-Idempotent-Replay") == "true"
    assert client.post("/runs", json={**body, "backends": ["aer_statevector"]}, headers=key).status_code == 422
    assert runs.wait(a.json()["run_id"], 60)["status"] == "succeeded"  # type: ignore[index]


def test_a_double_click_on_confirm_submits_one_hardware_run(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    h, _ = pro_admin(monkeypatch)
    body = body_for(GROVER)
    drain = client.post("/runs", json=body, headers=h).json()["detail"]["drain"]["micro"]
    first, second = approve(client, body, h, drain), approve(client, body, h, drain)
    assert first == second  # two clicks, one approval
    a = client.post("/runs", json={**body, "confirm_drain": drain, "approval_id": first}, headers=h).json()
    b = client.post("/runs", json={**body, "confirm_drain": drain, "approval_id": first}, headers=h).json()
    assert a["run_id"] == b["run_id"] and b.get("idempotent_replay") is True
    assert wait(a["run_id"])["status"] == "succeeded"
    assert len(fake_ibm.jobs) == 1


def test_a_crash_mid_job_is_reconciled_charged_and_cleaned_up(on: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A worker died after submitting (its run was reaped as failed): the reaper finds its jobs, charges the one
    the provider finished, cancels the one still queued, and marks the one never acknowledged as unknown."""
    _, me = pro_admin(monkeypatch)
    run_id = f"r-{uuid.uuid4().hex[:10]}"
    runs.store.create({"id": run_id, "created": time.time(), "status": "failed", "ir_hash": "", "backends": ["ibm_runtime"], "org_id": me["org_id"], "user_id": me["user"]["id"], "events": []})
    rec = hw.Recorder(runs.store, me["org_id"], me["user"]["id"])
    for n, job_id in ((1, "job-done"), (2, "job-queued"), (3, None)):
        rec.begin(f"{run_id}:1:s0:{n}", {"run_id": run_id, "stage": "s0", "backend": "ibm_runtime", "circuits": 1, "shots": 100, "est_seconds": 2.035})
        if job_id:
            rec.submitted(f"{run_id}:1:s0:{n}", job_id)
    provider = {"job-done": FakeJob([], 100, seconds=4.0), "job-queued": FakeJob([], 100, done=False)}
    out = runs.hardware.reconcile(lambda row: provider[row["provider_job_id"]], hw.ledger_charge(batteries), now=time.time() + 10_000)
    mine = {k: [x for x in v if x.startswith(run_id)] for k, v in out.items()}
    assert mine == {"unknown": [f"{run_id}:1:s0:3"], "finished": [f"{run_id}:1:s0:1"], "cancelled": [f"{run_id}:1:s0:2"], "unreachable": []}
    assert provider["job-queued"].cancel_calls == 1
    drains = [r for r in ledger(run_id) if r["reason"] == "drain"]
    # 4.0 s × $1.60 × 1.2 / $0.10 = 76.8 batteries, an appended row marked as found by the reconciler.
    assert [d["delta"] for d in drains] == [-76_800_000] and drains[0]["meta"]["outcome"] == "reconciled"
    assert {r["status"] for r in jobs_of(run_id)} == {"done", "cancelled", "unknown"}
    again = runs.hardware.reconcile(lambda row: provider[row["provider_job_id"]], hw.ledger_charge(batteries), now=time.time() + 10_000)
    assert not any(k.startswith(run_id) for v in again.values() for k in v)  # nothing twice


def test_the_reaper_looks_jobs_up_only_with_the_orgs_own_key(monkeypatch: pytest.MonkeyPatch) -> None:
    """Never the platform's environment key, not even on a laptop: an org without its own key is skipped."""
    monkeypatch.setenv("QISKIT_IBM_TOKEN", "platform-key-must-not-be-used")
    monkeypatch.delenv("QSTUDIO_IBM_FAKE_BACKEND", raising=False)
    from qstudio_exec.ibm import IBMRuntime

    monkeypatch.setattr(IBMRuntime, "job", lambda self, job_id: pytest.fail("the provider was called"))
    fetch = hw.provider_fetch(runs.store)
    assert fetch({"org_id": f"org-{uuid.uuid4().hex[:8]}", "backend": "ibm_runtime", "provider_job_id": "job-1"}) is None


def test_reconcile_leaves_live_runs_alone(monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = f"r-{uuid.uuid4().hex[:10]}"
    runs.store.create({"id": run_id, "created": time.time(), "status": "running", "ir_hash": "", "backends": ["ibm_runtime"], "org_id": "o", "user_id": "u", "events": []})
    rec = hw.Recorder(runs.store, "o", "u")
    rec.begin(f"{run_id}:1:s0:1", {"run_id": run_id, "backend": "ibm_runtime", "circuits": 1, "shots": 1, "est_seconds": 1.0})
    rec.submitted(f"{run_id}:1:s0:1", "job-live")
    fetched: list[str] = []
    runs.hardware.reconcile(lambda row: fetched.append(row["key"]))
    assert f"{run_id}:1:s0:1" not in fetched


# -- MON-6, AV-2: cancel at the provider, polling, partial charging (BT-02, BT-03) -------------------------------------


def test_cancelling_a_hardware_run_cancels_its_job_and_charges_the_finished_ones(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    h, _ = pro_admin(monkeypatch)
    fake_ibm.behaviour["hold_after"] = 3  # three jobs finish, the fourth waits in IBM's queue
    run_id = start_approved(h, body_for(LOOP))
    for _ in range(600):
        if len(fake_ibm.jobs) >= 4:
            break
        time.sleep(0.05)
    assert client.post(f"/runs/{run_id}/cancel", headers=h).status_code == 200
    rec = wait(run_id)
    assert rec["status"] == "cancelled"
    assert fake_ibm.jobs[3].cancel_calls == 1 and all(j.cancel_calls == 0 for j in fake_ibm.jobs[:3])
    drains = [r for r in ledger(run_id) if r["reason"] == "drain"]
    # 3 finished jobs × 2.5 s × $1.60 × 1.2 / $0.10 = 144 batteries; the cancelled queued job is not billed.
    assert [d["delta"] for d in drains] == [-144_000_000] and drains[0]["meta"]["outcome"] == "cancelled"
    assert [r["status"] for r in jobs_of(run_id)] == ["done", "done", "done", "cancelled"]


def test_a_failed_job_is_reported_with_a_clear_message(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    h, _ = pro_admin(monkeypatch)
    fake_ibm.behaviour["error"] = "Error 1517: backend is not operational: maintenance"
    run_id = start_approved(h, body_for(GROVER))
    rec = wait(run_id)
    assert rec["status"] == "failed" and "not operational" in rec["error"], rec["error"]


# -- MON-10: approvals recorded on the server, tied to the exact estimate ---------------------------------------------


def test_hardware_needs_a_recorded_approval_and_every_bypass_is_refused(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    h, me = pro_admin(monkeypatch)
    body = body_for(GROVER)
    r = client.post("/runs", json=body, headers=h)
    detail = r.json()["detail"]
    assert r.status_code == 409 and detail["code"] == "confirm_drain"
    drain = detail["drain"]["micro"]
    # The confirmed number alone is not an approval.
    r = client.post("/runs", json={**body, "confirm_drain": drain}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["approval_required"] is True
    # A made-up approval id.
    r = client.post("/runs", json={**body, "confirm_drain": drain, "approval_id": "ha-made-up"}, headers=h)
    assert r.status_code == 403 and r.json()["detail"]["code"] == "approval_invalid"
    # An approval request without the person's action (a script, an injected fetch without the header).
    r = client.post("/hardware/approvals", json={**body, "confirm_drain": drain}, headers=h)
    assert r.status_code == 403
    # An approval of a figure that is not the server's estimate.
    r = client.post("/hardware/approvals", json={**body, "confirm_drain": drain - 1}, headers={**h, hw.USER_ACTION_HEADER: hw.USER_ACTION})
    assert r.status_code == 409 and r.json()["detail"]["mismatch"] is True
    approval = approve(client, body, h, drain)
    # An approval for a different request (more shots): refused.
    more = body_for(GROVER, shots=200)
    r = client.post("/runs", json={**more, "confirm_drain": drain, "approval_id": approval}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "approval_mismatch"
    # Someone else's approval: refused.
    other = {"Authorization": "Bearer " + client.post("/auth/dev/login", json={"email": f"o-{uuid.uuid4().hex[:6]}@example.com"}).json()["token"]}
    r = client.post("/runs", json={**body, "confirm_drain": drain, "approval_id": approval}, headers=other)
    assert r.status_code in (402, 403)
    # The estimate changed after it was approved (a new price): refused.
    on(lambda f: f["batteries"]["qpu"]["vendors"]["ibm_runtime"].update({"price_per_second_usd": 3.20}))
    r = client.post("/runs", json={**body, "confirm_drain": drain, "approval_id": approval}, headers=h)
    assert r.status_code == 409, r.text
    on(lambda f: f["batteries"]["qpu"]["vendors"]["ibm_runtime"].update({"price_per_second_usd": 1.60}))
    # An expired approval: refused.
    runs.store.execute("UPDATE hardware_approvals SET expires = ? WHERE id = ?", (time.time() - 1, approval))
    r = client.post("/runs", json={**body, "confirm_drain": drain, "approval_id": approval}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "approval_expired"
    assert fake_ibm.jobs == []
    # A fresh approval works, and its record says who approved what, when, until when.
    run_id = start_approved(h, body)
    row = runs.store.query("SELECT * FROM hardware_approvals WHERE run_id = ?", (run_id,))[0]
    assert row["user_id"] == me["user"]["id"] and row["via"] == "user" and row["expires"] > row["created"] and json.loads(row["estimate"])["micro"] == drain
    assert wait(run_id)["status"] == "succeeded" and len(fake_ibm.jobs) == 1




def test_the_worker_refuses_a_hardware_run_that_has_no_approval(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """Any path that queues hardware without the API's approval check (a scheduled job, a group, a bug) fails at the
    worker before anything is sent."""
    _, me = pro_admin(monkeypatch)
    ir = get_build_factory().build(GROVER)
    run_id = runs.start(ir, RunConfig(backends=["ibm_runtime"]), org_id=me["org_id"], user_id=me["user"]["id"], use_cache=False)
    rec = wait(run_id)
    assert rec["status"] == "failed" and "no recorded approval" in rec["error"]
    assert fake_ibm.jobs == []


def test_one_approval_starts_one_execution(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    h, _ = pro_admin(monkeypatch)
    run_id = start_approved(h, body_for(GROVER))
    assert wait(run_id)["status"] == "succeeded"
    assert runs.hardware.claim_execution(run_id) is None  # already executed: a redelivery starts nothing


def test_resume_needs_its_own_approval(on: Any, fake_ibm: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    h, me = pro_admin(monkeypatch)
    ir: IRDocument = get_build_factory().build(LOOP)
    run_id = f"r-{uuid.uuid4().hex[:10]}"
    runs.store.create({
        "id": run_id, "created": time.time(), "status": "paused", "ir_hash": ir.content_hash, "backends": ["ibm_runtime"], "graph": LOOP, "ir": ir.data,
        "config": {"backends": ["ibm_runtime"], "conditions": {"ibm_runtime": {"shots": 100}}, "stage_backends": {}},
        "org_id": me["org_id"], "user_id": me["user"]["id"], "checkpoint": {"s0": {"x": [0.1] * 8, "i": 1}}, "events": [],
    })
    drain = client.post(f"/runs/{run_id}/resume", headers=h).json()["detail"]["drain"]["micro"]
    assert client.post(f"/runs/{run_id}/resume", json={"confirm_drain": drain}, headers=h).status_code == 409
    new_run = approve(client, body_for(LOOP), h, client.post("/runs", json=body_for(LOOP), headers=h).json()["detail"]["drain"]["micro"])
    r = client.post(f"/runs/{run_id}/resume", json={"confirm_drain": drain, "approval_id": new_run}, headers=h)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "approval_mismatch"  # an approval for a new run does not resume this one
    resume = client.post("/hardware/approvals", json={"run_id": run_id, "confirm_drain": drain}, headers={**h, hw.USER_ACTION_HEADER: hw.USER_ACTION}).json()["approval_id"]
    r = client.post(f"/runs/{run_id}/resume", json={"confirm_drain": drain, "approval_id": resume}, headers=h)
    assert r.status_code == 200 and r.json()["status"] == "queued"
    client.post(f"/runs/{run_id}/cancel", headers=h)
    wait(run_id)
    r = client.post(f"/runs/{run_id}/resume", json={"confirm_drain": drain, "approval_id": resume}, headers=h)
    assert r.status_code == 409  # used once already


# -- provider failures, retries -------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("error", "code"),
    [
        ("401 Client Error: Unauthorized for url", "auth_expired"),
        ("IBMNotAuthorizedError: invalid token", "auth_expired"),
        ("429 Too Many Requests", "rate_limited"),
        ("Backend ibm_kyiv is not operational", "maintenance"),
        ("503 Service Unavailable", "provider_outage"),
        ("the circuit is too deep for the device", "job_failed"),
    ],
)
def test_provider_errors_are_typed_with_a_message_people_can_act_on(error: str, code: str) -> None:
    got, message = classify(RuntimeError(error))
    assert got == code and message
    assert classify(ConnectionError("reset by peer"))[0] == "provider_outage"


def test_only_a_rate_limited_submission_is_retried_with_backoff_and_jitter() -> None:
    sleeps: list[float] = []
    attempts: list[int] = []

    def send() -> FakeJob:
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError("429 Too Many Requests")
        return FakeJob([], 100)

    ctl = HardwareControl(caps=Caps(submit_retries=3, backoff_base_s=2.0, backoff_max_s=60.0), sleep=sleeps.append)
    ctl.submit(ctl.admit("ibm_runtime", 1, 100), send)
    assert len(attempts) == 3 and len(sleeps) == 2
    assert 1.0 <= sleeps[0] <= 2.0 and 2.0 <= sleeps[1] <= 4.0  # exponential, with jitter in [50 %, 100 %]

    attempts.clear()

    def always_limited() -> FakeJob:
        attempts.append(1)
        raise RuntimeError("429 Too Many Requests")

    with pytest.raises(ProviderError) as exc:
        ctl.submit(ctl.admit("ibm_runtime", 1, 100), always_limited)
    assert exc.value.code == "rate_limited" and len(attempts) == 4  # bounded: 1 + 3 retries

    attempts.clear()

    def outage() -> FakeJob:
        attempts.append(1)
        raise RuntimeError("503 Service Unavailable")

    with pytest.raises(ProviderError) as exc:
        ctl.submit(ctl.admit("ibm_runtime", 1, 100), outage)
    assert exc.value.code == "provider_outage" and len(attempts) == 1  # never retried: a job may exist


def test_partial_results_and_auth_expiry_fail_with_clear_messages() -> None:
    class Broken(FakeJob):
        def result(self, timeout: float | None = None) -> Any:
            raise RuntimeError("could not decode result payload")

    ctl = HardwareControl()
    ticket = ctl.admit("ibm_runtime", 1, 100)
    job = ctl.submit(ticket, lambda: Broken([], 100))
    with pytest.raises(ProviderError) as exc:
        ctl.wait(ticket, job)
    assert exc.value.code == "partial_results" and "results could not be read" in str(exc.value)
    assert ctl.billed(ticket)  # the provider ran it: it is charged

    with pytest.raises(ProviderError) as exc:
        ctl.submit(ctl.admit("ibm_runtime", 1, 100), lambda: (_ for _ in ()).throw(RuntimeError("401 Unauthorized: token expired")))
    assert exc.value.code == "auth_expired" and "org secret QISKIT_IBM_TOKEN" in str(exc.value)


def test_a_device_in_maintenance_is_refused_before_any_job(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    from qstudio_exec.ibm import IBMRuntime

    monkeypatch.delenv("QSTUDIO_IBM_FAKE_BACKEND", raising=False)
    b = IBMRuntime()
    b.configure({"QISKIT_IBM_TOKEN": "org-key"})
    b._device = SimpleNamespace(name="ibm_test", status=lambda: SimpleNamespace(operational=False, status_msg="maintenance"))
    with pytest.raises(ProviderError) as exc:
        b._check_operational()
    assert exc.value.code == "maintenance" and "maintenance" in str(exc.value)


def test_an_estimate_far_below_the_actual_logs_a_structured_warning(caplog: pytest.LogCaptureFixture) -> None:
    run_id = f"r-{uuid.uuid4().hex[:10]}"
    runs.store.execute(
        "INSERT INTO hardware_approvals (id, org_id, user_id, fingerprint, target, estimate, created, expires, via, run_id, consumed) VALUES (?, 'o', 'u', 'f', '{}', ?, ?, ?, 'user', ?, ?)",
        (f"ha-{run_id}", json.dumps({"micro": 1, "jobs": 1, "seconds": 2.0, "backends": ["ibm_runtime"], "capped": False}), time.time(), time.time() + 60, run_id, time.time()),
    )
    rec = hw.Recorder(runs.store, "o", "u")
    rec.begin(f"{run_id}:1:s0:1", {"run_id": run_id, "backend": "ibm_runtime", "circuits": 1, "shots": 1, "est_seconds": 2.0})
    rec.finished(f"{run_id}:1:s0:1", "done", 9.0, None)
    with caplog.at_level(logging.WARNING, logger="qstudio.hardware"):
        out = runs.hardware.reconcile_run(run_id)
    assert out is not None and out["mismatch"] and out["estimated_seconds"] == 2.0 and out["actual_seconds"] == 9.0
    assert any(r.getMessage() == "hardware.estimate_mismatch" for r in caplog.records)
