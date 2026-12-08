#!/usr/bin/env python3
"""The owner's live IBM Quantum smoke test (Phase 2.5 M3): one Bell circuit, 100 shots, on real hardware.

    QSTUDIO_LIVE_SMOKE_APPROVED=yes \\
    QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS=1 QSTUDIO_LIVE_SMOKE_MAX_SHOTS=100 QSTUDIO_LIVE_SMOKE_MAX_SECONDS=60 \\
    QISKIT_IBM_TOKEN=<your own key> uv run python scripts/live_smoke_ibm.py

**For the owner only, run by hand on a laptop; never in CI, never on a service** (production refuses its
variables). Instructions: docs/release/LIVE_SMOKE_IBM.md. It refuses to start unless
``QSTUDIO_LIVE_SMOKE_APPROVED=yes`` and all three caps are set and no larger than 1 circuit, 100 shots and 60
QPU seconds. It uses a throwaway local database (deleted afterwards) and the IBM key of the person running it,
read from their environment and stored only as that throwaway org's sealed secret (the run takes the
bring-your-own-key path); the key is never printed.

What it checks, through the real API in-process (the same code a deployment runs):

1. the kill switch: with it on, the hardware run is refused (nothing sent);
2. the cost confirmation: without a person's approval the run is refused, with it the run starts;
3. one Bell circuit at 100 shots runs on the device and gives mostly 00 and 11;
4. the caps: a second submission over the shot cap, and one over the (exhausted) daily cap, are refused.

It prints a pass/fail line per check and exits 0 only if all pass (2 when it refused to start).
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
#: The caps the owner approved (PLAN_2_5.md §7 question 6): each variable must be set, and at most this.
LIMITS = {"QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS": 1, "QSTUDIO_LIVE_SMOKE_MAX_SHOTS": 100, "QSTUDIO_LIVE_SMOKE_MAX_SECONDS": 60}
TOKEN_NAMES = ("QISKIT_IBM_TOKEN", "IBM_QUANTUM_API")
#: A Bell pair (GHZ on two qubits), measured.
BELL = {
    "schema": "qstudio-graph/v0.1",
    "name": "Live smoke: Bell pair",
    "nodes": [{"id": "bell", "type": "ghz", "params": {"n": 2}}, {"id": "m", "type": "measure"}],
    "edges": [{"source": "bell", "sourcePort": "out", "target": "m", "targetPort": "in"}],
}
#: Settings that would point the test at a shared database, queue or bucket: it runs only on its own throwaway store.
SHARED_STORES = ("QSTUDIO_DATABASE_URL", "DATABASE_URL", "QSTUDIO_REDIS_URL", "REDIS_URL", "QSTUDIO_S3_ENDPOINT")


def preflight(env: Mapping[str, str]) -> tuple[list[str], dict[str, int]]:
    """(why it must not run, the caps): it runs only when the first is empty."""
    problems: list[str] = []
    if env.get("QSTUDIO_LIVE_SMOKE_APPROVED") != "yes":
        problems.append("QSTUDIO_LIVE_SMOKE_APPROVED is not 'yes': this spends real QPU time and needs the owner's approval")
    caps: dict[str, int] = {}
    for name, most in LIMITS.items():
        raw = (env.get(name) or "").strip()
        if not raw:
            problems.append(f"{name} is not set (it must be at most {most})")
        elif not raw.isdigit():
            problems.append(f"{name}={raw!r} is not a whole number")
        elif not 1 <= int(raw) <= most:
            problems.append(f"{name}={raw} is over the approved cap of {most}")
        else:
            caps[name] = int(raw)
    if (env.get("QSTUDIO_ENV") or "development").strip().lower() != "development":
        problems.append(f"QSTUDIO_ENV={env.get('QSTUDIO_ENV')!r}: run it on a laptop in development, never against a deployment")
    if not any(env.get(n) for n in TOKEN_NAMES):
        problems.append("no IBM key: set QISKIT_IBM_TOKEN (or IBM_QUANTUM_API) to your own key in this shell")
    if env.get("QSTUDIO_IBM_FAKE_BACKEND"):
        problems.append("QSTUDIO_IBM_FAKE_BACKEND is set: unset it (this test is for real hardware)")
    for name in SHARED_STORES:
        if env.get(name):
            problems.append(f"{name} is set: the smoke test uses only its own throwaway local database; unset it")
    return problems, caps


class Redacted:
    """Prints with every occurrence of the key replaced, so no line can ever show it."""

    def __init__(self, token: str, out: Callable[[str], None] = print) -> None:
        self.token, self.out = token, out

    def __call__(self, text: str) -> None:
        self.out(text.replace(self.token, "[redacted]") if self.token else text)


def _caps_file(path: Path, caps: dict[str, int], timeout_s: int) -> None:
    import yaml

    data = yaml.safe_load((ROOT / "config" / "hardware.yaml").read_text())
    data["caps"].update(
        max_shots_per_job=caps["QSTUDIO_LIVE_SMOKE_MAX_SHOTS"],
        max_jobs_per_run=caps["QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS"],
        max_qpu_seconds_per_run=caps["QSTUDIO_LIVE_SMOKE_MAX_SECONDS"],
        qpu_seconds_per_user_per_day=caps["QSTUDIO_LIVE_SMOKE_MAX_SECONDS"],
        qpu_seconds_per_org_per_day=caps["QSTUDIO_LIVE_SMOKE_MAX_SECONDS"],
        qpu_seconds_global_per_day=caps["QSTUDIO_LIVE_SMOKE_MAX_SECONDS"],
    )
    data["jobs"].update(result_timeout_seconds=timeout_s, poll_interval_seconds=5, submit_retries=1)
    path.write_text(yaml.safe_dump(data))


def run(caps: dict[str, int], token: str, say: Callable[[str], None], timeout_s: int, workdir: Path) -> list[tuple[str, bool, str]]:
    """The checks, in a throwaway store; returns (check, passed, detail) per check."""
    _caps_file(workdir / "hardware.yaml", caps, timeout_s)
    email = "owner@live-smoke.local"
    os.environ.update(
        QSTUDIO_ENV="development", QSTUDIO_DB=str(workdir / "runs.db"), QSTUDIO_OBJECTS_DIR=str(workdir / "objects"), QSTUDIO_HOME=str(workdir / "home"),
        QSTUDIO_AUTH="dev", QSTUDIO_ADMINS=email, QSTUDIO_BATTERIES="on", QSTUDIO_BATTERIES_CHARGE="off", QSTUDIO_HARDWARE_ENABLED="on",
        QSTUDIO_HARDWARE_KILL="off", QSTUDIO_HARDWARE_CONFIG=str(workdir / "hardware.yaml"), QSTUDIO_SEED_CATALOG="off", QSTUDIO_PLATFORM_LOOPS="off",
        QSTUDIO_RATE_LIMITS="off", QSTUDIO_REAP_ORPHANS="off", QSTUDIO_COMPUTE_DRIVER="none", QSTUDIO_DATABASE_DRIVER="none", QSTUDIO_FUNCTIONS_DRIVER="none",
        QSTUDIO_SECRET_KEY=__import__("base64").urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    )
    for name in TOKEN_NAMES:  # the key goes in as the org's sealed secret only (bring your own key), not the environment
        os.environ.pop(name, None)
    import dotenv

    # The checkout's .env (the laptop stack's database, queue and keys) must not leak in: this store is throwaway.
    dotenv.load_dotenv = lambda *args, **kwargs: False  # type: ignore[assignment]
    from fastapi.testclient import TestClient

    from qstudio_api import hardware as hardware_config
    from qstudio_api.main import app, batteries, runs

    hardware_config.config.cache_clear()  # the caps file written above
    client = TestClient(app)
    login = client.post("/auth/dev/login", json={"email": email}).json()
    h = {"Authorization": f"Bearer {login['token']}"}
    me = client.get("/me", headers=h).json()
    client.put(f"/admin/orgs/{me['org_id']}/plan", json={"plan": "pro"}, headers=h)
    batteries.grant(me["org_id"], 100_000, "live smoke test (metering only)", "live-smoke")
    stored = client.put("/secrets/QISKIT_IBM_TOKEN", json={"value": token}, headers=h)
    if stored.status_code != 200:
        return [("store the key as the org's secret", False, f"HTTP {stored.status_code}")]
    shots = caps["QSTUDIO_LIVE_SMOKE_MAX_SHOTS"]
    body = {"graph": BELL, "backends": ["ibm_runtime"], "conditions": {"ibm_runtime": {"shots": shots}}}
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str) -> bool:
        results.append((name, ok, detail))
        say(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")
        return ok

    # 1. The kill switch refuses the run before anything is sent.
    client.put("/admin/hardware/kill-switch", json={"on": True}, headers=h)
    r = client.post("/runs", json=body, headers=h)
    client.put("/admin/hardware/kill-switch", json={"on": False}, headers=h)
    check("kill switch on: run refused", r.status_code == 503, f"HTTP {r.status_code} {r.json().get('detail', {}).get('code') if r.headers.get('content-type', '').startswith('application/json') else ''}")
    # 2. Without a person's approval: refused, with the estimate to confirm.
    r = client.post("/runs", json=body, headers=h)
    detail = r.json().get("detail") if r.status_code == 409 else {}
    if not check("no approval: run refused with its estimate", r.status_code == 409 and isinstance(detail, dict) and detail.get("code") == "confirm_drain", f"HTTP {r.status_code}"):
        return results
    drain = int(detail["drain"]["micro"])
    say(f"      estimate: {detail['drain'].get('basis')}")
    r = client.post("/runs", json={**body, "confirm_drain": drain}, headers=h)
    check("a confirmed figure alone is not an approval", r.status_code == 409, f"HTTP {r.status_code}")
    # 3. With the approval: one Bell circuit on the device.
    a = client.post("/hardware/approvals", json={**body, "confirm_drain": drain}, headers={**h, "X-QStudio-User-Action": "approve-hardware"})
    if not check("approval recorded", a.status_code == 200 and bool(a.json().get("approval_id")), f"HTTP {a.status_code}"):
        return results
    r = client.post("/runs", json={**body, "confirm_drain": drain, "approval_id": a.json()["approval_id"]}, headers=h)
    if not check("approved run accepted", r.status_code == 200, f"HTTP {r.status_code}"):
        return results
    run_id = r.json()["run_id"]
    say(f"      run {run_id} queued; waiting up to {timeout_s} s for IBM (the queue can be long)")
    rec = runs.wait(run_id, timeout_s + 120) or {}
    counts: dict[str, int] = {}
    for term in ((rec.get("result") or {}).get("results") or []):
        if isinstance(term.get("value"), dict):
            counts = {str(k): int(v) for k, v in term["value"].items() if isinstance(v, (int, float))}
    total = sum(counts.values())
    bell = (counts.get("00", 0) + counts.get("11", 0)) / total if total else 0.0
    check("Bell circuit ran on the device", rec.get("status") == "succeeded" and total == shots, f"status {rec.get('status')}, {total} shots, error {rec.get('error')!r}")
    check("mostly 00 and 11", bell >= 0.7, f"{bell:.0%} of shots in 00/11: {json.dumps(counts, sort_keys=True)}")
    jobs = runs.store.query("SELECT provider_job_id, status, seconds FROM hardware_jobs WHERE run_id = ?", (run_id,))
    check("one provider job, its id recorded", len(jobs) == 1 and bool(jobs[0]["provider_job_id"]), json.dumps(jobs))
    rows = runs.store.query("SELECT meta FROM battery_ledger WHERE run_id = ? AND reason = 'drain'", (run_id,))
    check("usage metered in the ledger", len(rows) == 1, (json.loads(rows[0]["meta"]).get("basis") if rows else "no row") or "")
    # 4. The caps: a second submission over a cap is refused before anything is sent.
    over = {**body, "conditions": {"ibm_runtime": {"shots": shots + 1}}}
    r = client.post("/runs", json=over, headers=h)
    check(f"second submission over the shot cap ({shots + 1} > {shots}) refused", r.status_code == 422, f"HTTP {r.status_code}")
    used = runs.hardware.used_today(org_id=me["org_id"], user_id=me["user"]["id"])
    _caps_file(workdir / "hardware.yaml", {**caps, "QSTUDIO_LIVE_SMOKE_MAX_SECONDS": max(1, int(used))}, timeout_s)
    hardware_config.config.cache_clear()
    r = client.post("/runs", json=body, headers=h)
    check("second submission over the (used-up) daily cap refused", r.status_code == 429, f"HTTP {r.status_code}, {used:.1f} QPU s used today")
    sent = runs.store.query("SELECT COUNT(*) AS n FROM hardware_jobs WHERE org_id = ?", (me["org_id"],))[0]["n"]
    check("exactly one job was ever sent", int(sent) == 1, f"{sent} job(s) recorded")
    return results


def main(argv: list[str] | None = None, env: Mapping[str, str] | None = None, out: Callable[[str], None] = print) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--timeout", type=int, default=1800, help="seconds to wait for the job, IBM's queue included (default 1800); it is cancelled at IBM after that")
    parser.add_argument("--keep", action="store_true", help="keep the throwaway directory (its database) for inspection")
    args = parser.parse_args(argv)
    env = dict(os.environ if env is None else env)
    problems, caps = preflight(env)
    token = next((env[n] for n in TOKEN_NAMES if env.get(n)), "")
    say = Redacted(token, out)
    if problems:
        say("live_smoke_ibm: REFUSED, nothing was sent:")
        for p in problems:
            say(f"  - {p}")
        return 2
    workdir = Path(tempfile.mkdtemp(prefix="qstudio-live-smoke-"))
    say(f"live_smoke_ibm: caps {caps}; throwaway store {workdir}")
    started = time.time()
    try:
        results = run(caps, token, say, args.timeout, workdir)
    except Exception as exc:  # noqa: BLE001 - reported, redacted, as a failure
        say(f"FAIL  the smoke test stopped: {type(exc).__name__}: {exc}")
        results = [("completed", False, str(exc))]
    finally:
        if not args.keep:
            shutil.rmtree(workdir, ignore_errors=True)
    passed = sum(1 for _, ok, _ in results if ok)
    say(f"live_smoke_ibm: {passed}/{len(results)} checks passed in {time.time() - started:.0f} s: {'PASS' if passed == len(results) and results else 'FAIL'}")
    return 0 if results and passed == len(results) else 1


if __name__ == "__main__":
    sys.exit(main())
