"""Real hardware (QPU) on the server: switches, caps, estimates, approvals, job records, reconciliation.

Phase 2.5 M3 (docs/guide/backends.md "Real hardware"; docs/release/RISK_REGISTER.md MON-1, MON-2, MON-5,
MON-6, MON-8, MON-10, AV-2). Hardware runs cost real money and cannot be undone, so every rule here is
enforced by the server, at admission (the API) **and** again where the work happens (the worker and the
adapter, per provider job):

* **Switches.** ``QSTUDIO_HARDWARE_ENABLED`` (default off outside development) turns real hardware off;
  the platform kill switch (``QSTUDIO_HARDWARE_KILL=on``, or ``hardware_kill`` in ``platform_settings``
  set with ``PUT /admin/hardware/kill-switch``) and the tenant kill switch (an entitlement grant
  ``qpu: false`` for the org, the admin contract's ``set_entitlement_grant``) refuse new runs and stop
  running ones at the next job boundary (the job in flight is cancelled at the provider).
* **Bring your own key.** In production an organization runs on its own sealed provider key only; the
  adapter never reads the platform's environment (``qstudio_exec.hardware.platform_keys_allowed``) and
  a run without the org's key is refused here with the fix.
* **Caps** (``config/hardware.yaml``, validated at start): shots per job, jobs and QPU seconds per run,
  and QPU seconds per user, org and platform per UTC day. Checked before the run and before every job.
* **Estimates.** Every hardware stage of a run is estimated, on every hardware backend: a quantum stage
  is one job (one per sweep point); a variational loop is max_iters x evaluations x observables jobs,
  capped at the per-run caps (BT-01, BT-11).
* **Approvals.** A hardware run starts only with a server-recorded approval: who, when, which request
  (a fingerprint of the graph and its settings, or of a stored run for a resume), the exact estimate
  approved, and an expiry. Only a person's explicit action creates one (``POST /hardware/approvals`` with
  the ``X-QStudio-User-Action: approve-hardware`` header); never automation. One approval starts one execution.
* **Jobs.** ``hardware_jobs`` records each provider job by its idempotency key before it is sent, and its
  provider id as soon as it is accepted. ``reconcile`` finds jobs that a crashed worker left behind, asks
  the provider, charges what was billed (append-only ledger rows) and cancels jobs whose run is gone.
"""

from __future__ import annotations

import hashlib
import json
import logging
import qstudio_config
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from qstudio_exec import RunConfig, get_backend
from qstudio_exec.hardware import Caps, HardwareControl, disabled_reason, env_kill_switch, hardware_enabled

from .batteries import BatteryError
from .store import SqlStore, uuid7

log = logging.getLogger("qstudio.hardware")

NAMESPACE = "hardware"
STEPS: list[list[str]] = [
    [
        # One row per provider job, written before it is sent (key) and when it is accepted (provider_job_id).
        """CREATE TABLE IF NOT EXISTS hardware_jobs (
            key TEXT PRIMARY KEY, run_id TEXT, org_id TEXT, user_id TEXT, stage TEXT, backend TEXT NOT NULL,
            provider_job_id TEXT, status TEXT NOT NULL, circuits INTEGER NOT NULL, shots INTEGER NOT NULL,
            est_seconds {FLOAT} NOT NULL, seconds {FLOAT}, error TEXT, created {FLOAT} NOT NULL,
            submitted {FLOAT}, finished {FLOAT}, charged INTEGER NOT NULL DEFAULT 0)""",
        "CREATE INDEX IF NOT EXISTS hardware_jobs_run ON hardware_jobs (run_id)",
        "CREATE INDEX IF NOT EXISTS hardware_jobs_day ON hardware_jobs (created, org_id, user_id)",
        "CREATE INDEX IF NOT EXISTS hardware_jobs_status ON hardware_jobs (status)",
        # A person's approval of one hardware run's estimate; consumed by exactly one run start, executed once.
        """CREATE TABLE IF NOT EXISTS hardware_approvals (
            id TEXT PRIMARY KEY, org_id TEXT NOT NULL, user_id TEXT NOT NULL, fingerprint TEXT NOT NULL,
            target TEXT NOT NULL, estimate TEXT NOT NULL, created {FLOAT} NOT NULL, expires {FLOAT} NOT NULL,
            via TEXT NOT NULL, run_id TEXT, consumed {FLOAT}, executed {FLOAT})""",
        "CREATE INDEX IF NOT EXISTS hardware_approvals_run ON hardware_approvals (run_id)",
        "CREATE INDEX IF NOT EXISTS hardware_approvals_user ON hardware_approvals (org_id, user_id, fingerprint)",
        # POST /runs with an Idempotency-Key: the run the first request made; a repeat returns it.
        """CREATE TABLE IF NOT EXISTS run_requests (
            org_id TEXT NOT NULL, user_id TEXT NOT NULL, key TEXT NOT NULL, request_hash TEXT NOT NULL,
            run_id TEXT NOT NULL, created {FLOAT} NOT NULL, PRIMARY KEY (org_id, user_id, key))""",
    ],
]

#: The header a hardware approval request must carry: set by the confirm button's code, never by automation.
USER_ACTION_HEADER = "X-QStudio-User-Action"
USER_ACTION = "approve-hardware"
#: Provider key names per hardware backend (the org's sealed secrets), for the bring-your-own-key rule.
PROVIDER_KEYS: dict[str, tuple[str, ...]] = {"ibm_runtime": ("QISKIT_IBM_TOKEN", "IBM_QUANTUM_API")}
#: Provider keys refused in a production environment (settings.py): the platform holds none.
PLATFORM_KEY_NAMES = ("QISKIT_IBM_TOKEN", "IBM_QUANTUM_API", "IBM_QUANTUM_TOKEN", "AWS_BRAKET_ACCESS_KEY", "AWS_BRAKET_SECRET_KEY", "IONQ_API_KEY", "RIGETTI_API_KEY")


class HardwareError(BatteryError):
    """A refusal with a typed code the UI can act on; answered like any BatteryError (``{"detail": {code, message, …}}``)."""


# -- config ------------------------------------------------------------------------------------------------


def _path() -> Path:
    if qstudio_config.environ.get("QSTUDIO_HARDWARE_CONFIG"):
        return Path(qstudio_config.environ["QSTUDIO_HARDWARE_CONFIG"])
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        candidate = base / "config" / "hardware.yaml"
        if candidate.exists():
            return candidate
    raise RuntimeError("config/hardware.yaml not found; set QSTUDIO_HARDWARE_CONFIG")


_SCHEMA: dict[str, dict[str, tuple[type, float, float]]] = {
    "caps": {
        "max_shots_per_job": (int, 1, 10_000_000),
        "max_jobs_per_run": (int, 1, 1_000_000),
        "max_qpu_seconds_per_run": (float, 1, 10_000_000),
        "qpu_seconds_per_user_per_day": (float, 0, 100_000_000),
        "qpu_seconds_per_org_per_day": (float, 0, 100_000_000),
        "qpu_seconds_global_per_day": (float, 0, 100_000_000),
    },
    "jobs": {
        "result_timeout_seconds": (float, 1, 7 * 86400),
        "poll_interval_seconds": (float, 0.01, 600),
        "submit_retries": (int, 0, 10),
        "backoff_base_seconds": (float, 0, 600),
        "backoff_max_seconds": (float, 0, 3600),
    },
    "estimate": {"seconds_per_job": (float, 0, 3600), "seconds_per_execution": (float, 0, 60)},
    "approvals": {"ttl_seconds": (float, 10, 86400)},
    "reconcile": {"mismatch_warn_ratio": (float, 0, 100), "stale_job_seconds": (float, 1, 7 * 86400)},
}


def validate(data: Any) -> list[str]:
    """Every problem with a hardware.yaml (empty when it is valid)."""
    if not isinstance(data, dict):
        return ["the file is not a mapping"]
    out: list[str] = []
    for section, keys in _SCHEMA.items():
        sec = data.get(section)
        if not isinstance(sec, dict):
            out.append(f"{section}: missing")
            continue
        for key, (kind, lo, hi) in keys.items():
            v = sec.get(key)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or (kind is int and not float(v).is_integer()):
                out.append(f"{section}.{key}: {v!r} is not a {'whole number' if kind is int else 'number'}")
            elif not lo <= float(v) <= hi:
                out.append(f"{section}.{key}: {v} is not between {lo:g} and {hi:g}")
    evals = (data.get("estimate") or {}).get("evaluations_per_iteration")
    if not isinstance(evals, dict) or "default" not in evals or any(isinstance(v, bool) or not isinstance(v, int) or v < 1 for v in evals.values()):
        out.append("estimate.evaluations_per_iteration: a mapping of optimizer -> whole number >= 1, with a default")
    return out


@lru_cache(maxsize=1)
def config() -> dict[str, Any]:
    """config/hardware.yaml, validated; a bad file raises (the API, scheduler and workers refuse to start)."""
    path = _path()
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    problems = validate(data)
    if problems:
        raise RuntimeError(f"{path}: " + "; ".join(problems))
    return dict(data)


def caps() -> Caps:
    c, j = config()["caps"], config()["jobs"]
    return Caps(
        max_shots_per_job=int(c["max_shots_per_job"]), max_jobs_per_run=int(c["max_jobs_per_run"]), max_qpu_seconds_per_run=float(c["max_qpu_seconds_per_run"]),
        result_timeout_s=float(j["result_timeout_seconds"]), poll_interval_s=float(j["poll_interval_seconds"]),
        submit_retries=int(j["submit_retries"]), backoff_base_s=float(j["backoff_base_seconds"]), backoff_max_s=float(j["backoff_max_seconds"]),
    )


# -- which backends are hardware -------------------------------------------------------------------------


def is_hardware(name: str, credentials: dict[str, str] | None = None) -> bool:
    """A real QPU a vendor bills, configured with ``credentials`` (the org's, and the project's, secrets): kind
    ``qpu``, not a local fake device, and able to send a job at all. A backend that can send nothing (no key
    anywhere, or an adapter that is always unavailable) is not gated here: its run is refused as unavailable and nothing reaches a provider.
    Fails safe: the worker decides again with the exact credentials of the run, and refuses an unapproved one."""
    try:
        b = get_backend(name)
    except LookupError:
        return False
    if b.kind != "qpu":
        return False
    configure = getattr(b, "configure", None)
    if credentials and configure is not None:
        configure(credentials)
    billable = getattr(b, "billable", None)
    if billable is not None and billable():
        return True
    fake = getattr(b, "fake_name", None)
    if fake is not None and fake():
        return False
    configured = getattr(b, "configured", None)
    if configured is not None:
        return bool(configured())
    return bool(b.target().available)


def hardware_backends(config: RunConfig, credentials: dict[str, str] | None = None) -> list[str]:
    return [n for n in dict.fromkeys([*config.backends, *config.stage_backends.values()]) if is_hardware(n, credentials)]


# -- estimates -----------------------------------------------------------------------------------------------


def seconds_formula(backend: str) -> tuple[float, float]:
    """(per job, per execution) QPU seconds: the vendor's published formula (batteries.yaml), else hardware.yaml's."""
    from .batteries import config as battery_config

    vendor = ((battery_config().batteries.get("qpu") or {}).get("vendors") or {}).get(backend) or {}
    est = vendor.get("estimate_seconds") or {}
    if est.get("per_job") is not None and est.get("per_execution") is not None:
        return float(est["per_job"]), float(est["per_execution"])
    e = config()["estimate"]
    return float(e["seconds_per_job"]), float(e["seconds_per_execution"])


def _observables(params: dict[str, Any]) -> int:
    """Jobs one evaluation submits: one per non-identity Pauli term (the adapter measures each basis as its own job)."""
    h = params.get("hamiltonian")
    if isinstance(h, list) and h:
        labels = [t[1] if isinstance(t, (list, tuple)) and len(t) >= 2 else t for t in h]
        n = sum(1 for lab in labels if isinstance(lab, str) and set(lab.upper()) - {"I"})
        return max(1, n)
    if isinstance(h, str) and h.strip():
        return max(1, h.count("+") + h.count("-") + 1)
    edges = params.get("edges")
    if isinstance(edges, list) and edges:
        return len(edges)
    return 1


def loop_jobs(params: dict[str, Any]) -> tuple[int, str]:
    """A variational loop's worst-case provider jobs, and how that was worked out."""
    evals_cfg = config()["estimate"]["evaluations_per_iteration"]
    iters = int(params.get("max_iters", 150))
    optimizer = str(params.get("optimizer", "cobyla")).lower()
    evals = int(evals_cfg.get(optimizer, evals_cfg["default"]))
    obs = _observables(params)
    jobs = iters * evals * obs + 1
    return jobs, f"{iters} iterations × {evals} evaluation(s) ({optimizer}) × {obs} observable(s) + 1 = {jobs} jobs"


def route(stage: dict[str, Any], config: RunConfig, hardware: set[str]) -> str | None:
    """Where a stage is estimated to run: its forced backend, else the first backend if it is hardware, else
    the first hardware backend listed (an estimate must never assume the cheaper route)."""
    forced = config.stage_backends.get(stage["id"])
    if forced:
        return forced
    if not config.backends:
        return None
    if config.backends[0] in hardware:
        return config.backends[0]
    return next((b for b in config.backends if b in hardware), config.backends[0])


def plan(ir_data: dict[str, Any], config: RunConfig, points: int = 1, hardware: list[str] | None = None) -> dict[str, Any]:
    """The hardware work of a run before it starts, per hardware backend, capped at the per-run caps:
    ``{"backends": {name: {jobs, shots, seconds, stages, exact}}, "jobs", "seconds", "capped", "basis"}``.
    ``hardware``: the run's hardware backends (``hardware_backends`` with the org's credentials)."""
    hw = set(hardware if hardware is not None else hardware_backends(config))
    out: dict[str, dict[str, Any]] = {}
    notes: list[str] = []
    nodes = ir_data.get("nodes") or {}
    for stage in ir_data.get("stages") or []:
        if stage.get("engine") not in ("quantum", "hybrid"):
            continue
        name = route(stage, config, hw)
        if not name or name not in hw:
            continue
        shots = int(config.conditions.get(name, {}).get("shots", get_backend(name).requirements().shots))
        per_job, per_exec = seconds_formula(name)
        if stage["engine"] == "quantum":
            # One job (a sweep sends its points as the circuits of one batched job).
            jobs, circuits, exact, why = 1, points, True, f"{stage['id']}: 1 job" + (f" of {points} circuits" if points > 1 else "")
        else:
            params = dict((nodes.get(stage["nodes"][0]) or {}).get("params") or {})
            jobs, why = loop_jobs(params)
            circuits, exact, why = 1, False, f"{stage['id']}: {why}"
        b = out.setdefault(name, {"jobs": 0, "shots": 0, "seconds": 0.0, "stages": [], "exact": True, "formula": (per_job, per_exec)})
        b["jobs"] += jobs
        # Executions: shots summed over every circuit of every job.
        b["shots"] += jobs * circuits * shots
        b["seconds"] = b["jobs"] * per_job + b["shots"] * per_exec
        b["stages"].append(stage["id"])
        b["exact"] = b["exact"] and exact
        notes.append(why)
    total_jobs = sum(b["jobs"] for b in out.values())
    total_seconds = sum(b["seconds"] for b in out.values())
    cap = caps()
    scale = 1.0
    if total_jobs > (cap.max_jobs_per_run or total_jobs):
        scale = min(scale, cap.max_jobs_per_run / total_jobs)  # type: ignore[operator]
    if total_seconds > (cap.max_qpu_seconds_per_run or total_seconds):
        scale = min(scale, cap.max_qpu_seconds_per_run / total_seconds)  # type: ignore[operator]
    capped = scale < 1.0
    if capped:
        for b in out.values():
            b["jobs"] = max(1, int(b["jobs"] * scale))
            b["shots"] = int(b["shots"] * scale)
            b["seconds"] = b["jobs"] * b["formula"][0] + b["shots"] * b["formula"][1]
            b["exact"] = False
        notes.append(f"capped at the server's {cap.max_jobs_per_run} jobs and {cap.max_qpu_seconds_per_run:g} QPU s per run: the run is stopped there")
    for b in out.values():
        b["seconds"] = round(b["seconds"], 3)
        b.pop("formula", None)
    return {
        "backends": out,
        "jobs": sum(b["jobs"] for b in out.values()),
        "seconds": round(sum(b["seconds"] for b in out.values()), 3),
        "capped": capped,
        "basis": "; ".join(notes),
    }


# -- fingerprints -------------------------------------------------------------------------------------------


def _hash(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


def request_fingerprint(graph: dict[str, Any], backends: list[str], conditions: dict[str, Any], stage_backends: dict[str, str], sweep: Any, stop_after: Any) -> str:
    """What a person approves for a new run: the graph and every setting that changes the hardware work."""
    return _hash({"graph": graph, "backends": list(backends), "conditions": conditions or {}, "stage_backends": stage_backends or {}, "sweep": sweep or None, "stop_after": stop_after or None})


def run_fingerprint(rec: dict[str, Any]) -> str:
    """What a person approves to resume a stored run: its IR and stored settings, and the run itself."""
    return _hash({"run": rec["id"], "ir_hash": rec.get("ir_hash"), "config": rec.get("config") or {}})


def claim_request(store: SqlStore, org_id: str, user_id: str, key: str, request_hash: str, run_id: str) -> str | None:
    """Claim an ``Idempotency-Key`` for a new run: None when this request is the first (it starts ``run_id``), else
    the run the first request with this key started. The same key with a different request is refused (422)."""
    from fastapi import HTTPException

    if not key or len(key) > 200:
        raise HTTPException(422, "Idempotency-Key must be 1 to 200 characters")
    try:
        store.execute("INSERT INTO run_requests (org_id, user_id, key, request_hash, run_id, created) VALUES (?, ?, ?, ?, ?, ?)", (org_id, user_id, key, request_hash, run_id, time.time()))
        return None
    except Exception:  # noqa: BLE001 - the key is taken (primary key): a repeat, answered below
        rows = store.query("SELECT request_hash, run_id FROM run_requests WHERE org_id = ? AND user_id = ? AND key = ?", (org_id, user_id, key))
        if not rows:
            raise
        if rows[0]["request_hash"] != request_hash:
            raise HTTPException(422, {"code": "idempotency_key_reused", "message": "This Idempotency-Key was used for a different request."}) from None
        return str(rows[0]["run_id"])


def release_request(store: SqlStore, org_id: str, user_id: str, key: str, run_id: str) -> None:
    """A start that failed gives its key back, so a retry with it can start the run."""
    store.execute("DELETE FROM run_requests WHERE org_id = ? AND user_id = ? AND key = ? AND run_id = ?", (org_id, user_id, key, run_id))


def _day_start(now: float | None = None) -> float:
    d = datetime.fromtimestamp(now if now is not None else time.time(), UTC)
    return d.replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


# -- the gate ----------------------------------------------------------------------------------------------


@dataclass
class Recorder:
    """``qstudio_exec.hardware.JobRecorder`` on the ``hardware_jobs`` table: one write per call."""

    store: SqlStore
    org_id: str | None
    user_id: str | None

    def begin(self, key: str, info: dict[str, Any]) -> str | None:
        rows = self.store.query("SELECT provider_job_id, status FROM hardware_jobs WHERE key = ?", (key,))
        if rows:
            if rows[0]["provider_job_id"]:
                return str(rows[0]["provider_job_id"])
            # Recorded, never accepted (a crash between the two writes, or a failed send): sent again under the same key.
            self.store.execute("UPDATE hardware_jobs SET status = 'submitting', error = NULL WHERE key = ?", (key,))
            return None
        self.store.execute(
            "INSERT INTO hardware_jobs (key, run_id, org_id, user_id, stage, backend, status, circuits, shots, est_seconds, created) VALUES (?, ?, ?, ?, ?, ?, 'submitting', ?, ?, ?, ?)",
            (key, info.get("run_id"), self.org_id, self.user_id, info.get("stage"), info.get("backend") or "", int(info.get("circuits") or 0), int(info.get("shots") or 0), float(info.get("est_seconds") or 0), time.time()),
        )
        return None

    def submitted(self, key: str, provider_job_id: str) -> None:
        self.store.execute("UPDATE hardware_jobs SET provider_job_id = ?, status = 'submitted', submitted = ? WHERE key = ?", (provider_job_id, time.time(), key))
        # One line per provider call: the JSON log adds the request and run ids (correlation, Phase 2.5 M7).
        log.info("hardware.job_submitted", extra={"event": "hardware.job_submitted", "key": key, "provider_job_id": provider_job_id})
        from .telemetry import hardware_jobs

        hardware_jobs.add(1, {"status": "submitted"})

    def finished(self, key: str, status: str, seconds: float | None, error: str | None) -> None:
        self.store.execute("UPDATE hardware_jobs SET status = ?, seconds = ?, error = ?, finished = ? WHERE key = ?", (status, seconds, error, time.time(), key))
        log.info("hardware.job_finished", extra={"event": "hardware.job_finished", "key": key, "status": status, "seconds": seconds})
        from .telemetry import hardware_jobs, qpu_seconds

        hardware_jobs.add(1, {"status": status})
        if seconds:
            rows = self.store.query("SELECT backend FROM hardware_jobs WHERE key = ?", (key,))
            qpu_seconds.add(float(seconds), {"backend": str(rows[0]["backend"]) if rows else "unknown"})


class HardwareGate:
    def __init__(self, store: SqlStore) -> None:
        self.store = store
        from .migrations_ns import migrate

        migrate(store, NAMESPACE, STEPS)

    # -- switches -------------------------------------------------------------------------------------------
    def global_kill(self) -> bool:
        if env_kill_switch():
            return True
        rows = self.store.query("SELECT value FROM platform_settings WHERE key = 'hardware_kill'")
        return bool(rows) and str(rows[0]["value"]).lower() == "on"

    def org_killed(self, org_id: str) -> bool:
        """The tenant kill switch: an entitlement grant ``qpu: false`` (the admin contract's set_entitlement_grant)."""
        from .admin_contract import active_grants

        return active_grants(self.store, org_id).get("qpu") is False

    def kill_reason(self, org_id: str | None) -> tuple[str, str] | None:
        if not hardware_enabled():
            return "hardware_disabled", "Real-hardware runs were turned off on this server (QSTUDIO_HARDWARE_ENABLED)."
        if self.global_kill():
            return "kill_switch", "Real-hardware runs were stopped by the platform's kill switch."
        if org_id and self.org_killed(org_id):
            return "kill_switch_org", "Real-hardware runs were switched off for this organization by the platform."
        return None

    def set_global_kill(self, on: bool, by: str) -> dict[str, Any]:
        self.store.execute(
            "INSERT INTO platform_settings (key, value, updated, updated_by) VALUES ('hardware_kill', ?, ?, ?) "
            "ON CONFLICT (key) DO UPDATE SET value = excluded.value, updated = excluded.updated, updated_by = excluded.updated_by",
            ("on" if on else "off", time.time(), by),
        )
        log.warning("hardware.kill_switch", extra={"scope": "global", "on": on, "by": by})
        return self.switches()

    def set_org_kill(self, org_id: str, on: bool, by: str, reason: str) -> dict[str, Any]:
        """The tenant switch, stored as the admin contract stores it: revoke the org's active ``qpu`` grants,
        then (switching off) grant ``qpu: false``. Rows are never deleted."""
        now = time.time()
        stmts: list[tuple[str, tuple[Any, ...]]] = [("UPDATE entitlement_grants SET revoked = ?, revoked_by = ? WHERE org_id = ? AND perk = 'qpu' AND revoked IS NULL", (now, by, org_id))]
        if on:
            stmts.append(("INSERT INTO entitlement_grants (id, org_id, perk, value, expires, granted_by, reason, created) VALUES (?, ?, 'qpu', 'false', NULL, ?, ?, ?)", (f"g-{uuid7()}", org_id, by, reason or "hardware kill switch", now)))
        self.store.execute_many(stmts)
        log.warning("hardware.kill_switch", extra={"scope": "org", "org": org_id, "on": on, "by": by})
        return {"org_id": org_id, "kill": self.org_killed(org_id)}

    def switches(self) -> dict[str, Any]:
        return {"enabled": hardware_enabled(), "kill": self.global_kill(), "kill_env": env_kill_switch(), "disabled_reason": disabled_reason()}

    # -- daily totals -----------------------------------------------------------------------------------------
    def used_today(self, *, org_id: str | None = None, user_id: str | None = None) -> float:
        """QPU seconds today (UTC): reported seconds of finished jobs, the estimate of in-flight ones and of
        finished ones reported at zero."""
        sql = (
            "SELECT COALESCE(SUM(CASE WHEN seconds IS NOT NULL AND seconds > 0 THEN seconds "
            "WHEN status IN ('submitting', 'submitted', 'done') THEN est_seconds ELSE 0 END), 0) AS s FROM hardware_jobs WHERE created >= ?"
        )
        args: list[Any] = [_day_start()]
        if org_id is not None:
            sql += " AND org_id = ?"
            args.append(org_id)
        if user_id is not None:
            sql += " AND user_id = ?"
            args.append(user_id)
        return float(self.store.query(sql, tuple(args))[0]["s"])

    def daily_over(self, org_id: str, user_id: str | None, need: float) -> tuple[str, str] | None:
        c = config()["caps"]
        checks = [
            ("cap_user_daily", float(c["qpu_seconds_per_user_per_day"]), self.used_today(org_id=org_id, user_id=user_id), "your"),
            ("cap_org_daily", float(c["qpu_seconds_per_org_per_day"]), self.used_today(org_id=org_id), "this organization's"),
            ("cap_global_daily", float(c["qpu_seconds_global_per_day"]), self.used_today(), "the platform's"),
        ]
        for code, cap, used, whose in checks:
            if used + need > cap:
                return code, f"This would take {whose} QPU time today past its cap of {cap:g} s ({used:.1f} s used, ~{need:.1f} s needed). It resets at 00:00 UTC."
        return None

    # -- admission (the API) ------------------------------------------------------------------------------------
    def check_open(self, org_id: str, user_id: str | None, config: RunConfig, credentials: dict[str, str]) -> None:
        """Everything that refuses a hardware run before any estimate: the org's own key (production), switches,
        shots, today's caps. ``credentials``: the org's (and project's) secrets."""
        from qstudio_exec.hardware import platform_keys_allowed

        if not platform_keys_allowed():
            for name in dict.fromkeys([*config.backends, *config.stage_backends.values()]):
                names = PROVIDER_KEYS.get(name, ())
                if names and not any(credentials.get(k) for k in names):
                    raise HardwareError(409, "byok_required", f"{name} needs this organization's own API key: an org admin stores it as the org secret {names[0]}. The platform does not provide a shared hardware key.", backend=name)
        hw = hardware_backends(config, credentials)
        if not hw:
            return
        stop = self.kill_reason(org_id)
        if stop is not None:
            raise HardwareError(503, stop[0], stop[1] + " Use a simulator.", backends=hw)
        cap = caps()
        for name in hw:
            shots = int(config.conditions.get(name, {}).get("shots", get_backend(name).requirements().shots))
            if cap.max_shots_per_job is not None and shots > cap.max_shots_per_job:
                raise HardwareError(422, "cap_shots_per_job", f"{shots} shots is over the server's cap of {cap.max_shots_per_job} shots per QPU job. Lower the shots.", cap=cap.max_shots_per_job, needed=shots)
        per_job, per_exec = seconds_formula(hw[0])
        over = self.daily_over(org_id, user_id, per_job + per_exec)
        if over is not None:
            raise HardwareError(429, over[0], over[1])

    def estimate(self, ir_data: dict[str, Any], config: RunConfig, points: int = 1, hardware: list[str] | None = None) -> dict[str, Any]:
        """What an approval binds: the hardware work (jobs, seconds) and its drain in batteries (None when unpriced)."""
        from .batteries import BatteryError, Batteries

        work = plan(ir_data, config, points, hardware)
        try:
            drain = Batteries.price_plan(work)
        except BatteryError:
            drain = None
        return {"micro": drain["micro"] if drain else None, "jobs": work["jobs"], "seconds": work["seconds"], "backends": sorted(work["backends"]), "capped": work["capped"]}

    def approval_required(self, estimate: dict[str, Any], drain: dict[str, Any] | None = None) -> HardwareError:
        """The 409 that asks for a person's approval (the UI's confirm flow answers ``confirm_drain`` refusals)."""
        shown = drain or {"micro": estimate.get("micro") or 0, "batteries": (estimate.get("micro") or 0) / 1_000_000, "exact": False, "backend": ", ".join(estimate["backends"]), "basis": f"{estimate['jobs']} QPU job(s), ~{estimate['seconds']:g} QPU s"}
        return HardwareError(409, "confirm_drain", "This real-hardware run needs your approval of its estimate. Confirm to run it.", drain=shown, approval_required=True, hardware=estimate)

    # -- approvals ---------------------------------------------------------------------------------------------
    def create_approval(self, org_id: str, user_id: str, fingerprint: str, target: dict[str, Any], estimate: dict[str, Any], *, via: str) -> dict[str, Any]:
        """Record a person's approval. Refused for anything but an explicit user action.
        The same person approving the same request and estimate again before it is used gets the same approval."""
        if via != "user":
            raise HardwareError(403, "approval_not_user", "A hardware approval can only be given by a person, with the confirm button.")
        est = json.dumps(estimate, sort_keys=True, separators=(",", ":"))
        now = time.time()
        rows = self.store.query(
            "SELECT * FROM hardware_approvals WHERE org_id = ? AND user_id = ? AND fingerprint = ? AND estimate = ? AND consumed IS NULL AND expires > ? ORDER BY created DESC LIMIT 1",
            (org_id, user_id, fingerprint, est, now),
        )
        if rows:
            return self._row(rows[0])
        row = {"id": f"ha-{uuid7()}", "org_id": org_id, "user_id": user_id, "fingerprint": fingerprint, "target": json.dumps(target, sort_keys=True), "estimate": est, "created": now, "expires": now + float(config()["approvals"]["ttl_seconds"]), "via": via}
        self.store.execute(f"INSERT INTO hardware_approvals ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
        log.info("hardware.approval_created", extra={"approval": row["id"], "org": org_id, "user": user_id, "estimate": estimate})
        from .telemetry import approvals

        approvals.add(1, {"kind": "hardware", "action": "created"})
        return self._row(row)

    def _ask(self, estimate: dict[str, Any]) -> dict[str, Any]:
        """The approval request's fields (drain, estimate) to send along with another refusal."""
        return {k: v for k, v in self.approval_required(estimate).detail.items() if k not in ("code", "message")}

    @staticmethod
    def _row(r: dict[str, Any]) -> dict[str, Any]:
        return {**r, "estimate": json.loads(r["estimate"]), "target": json.loads(r["target"])}

    def check_approval(self, approval_id: str | None, org_id: str, user_id: str, fingerprint: str, estimate: dict[str, Any]) -> dict[str, Any]:
        """The approval this start may use, or a refusal saying exactly why (it is never bypassed)."""
        if not approval_id:
            raise self.approval_required(estimate)
        rows = self.store.query("SELECT * FROM hardware_approvals WHERE id = ?", (approval_id,))
        if not rows or rows[0]["org_id"] != org_id or rows[0]["user_id"] != user_id:
            raise HardwareError(403, "approval_invalid", "This hardware approval does not exist or is not yours.")
        a = self._row(rows[0])
        if a["fingerprint"] != fingerprint:
            raise HardwareError(409, "approval_mismatch", "This approval was given for a different graph or settings. Confirm the current run again.", **self._ask(estimate))
        if a["estimate"] != estimate:
            raise HardwareError(409, "approval_mismatch", "The estimate changed since it was approved (prices, caps or settings). Confirm the new estimate.", **self._ask(estimate))
        if a["consumed"] is None and a["expires"] <= time.time():
            raise HardwareError(409, "approval_expired", "This approval expired. Confirm the run again.", **self._ask(estimate))
        return a

    def consume(self, approval_id: str, run_id: str) -> str:
        """Bind the approval to the run it starts; returns that run's id (an earlier one if this approval was
        already used: a double click or a refresh starts nothing twice)."""
        if self.store.count("UPDATE hardware_approvals SET run_id = ?, consumed = ? WHERE id = ? AND consumed IS NULL AND expires > ?", (run_id, time.time(), approval_id, time.time())) == 1:
            from .telemetry import approvals

            approvals.add(1, {"kind": "hardware", "action": "used"})
            return run_id
        rows = self.store.query("SELECT run_id FROM hardware_approvals WHERE id = ?", (approval_id,))
        if rows and rows[0]["run_id"]:
            return str(rows[0]["run_id"])
        raise HardwareError(409, "approval_expired", "This approval expired. Confirm the run again.")

    def bind_resume(self, approval_id: str, run_id: str) -> bool:
        """Bind a resume approval to its run (each resume needs its own approval); False if already used."""
        return self.store.count("UPDATE hardware_approvals SET run_id = ?, consumed = ? WHERE id = ? AND consumed IS NULL AND expires > ?", (run_id, time.time(), approval_id, time.time())) == 1

    # -- execution (the worker) -----------------------------------------------------------------------------------
    def claim_execution(self, run_id: str) -> dict[str, Any] | None:
        """The approval this execution uses (marked executed, so it starts nothing else), or None."""
        rows = self.store.query("SELECT * FROM hardware_approvals WHERE run_id = ? AND executed IS NULL ORDER BY consumed DESC LIMIT 1", (run_id,))
        if not rows:
            return None
        if self.store.count("UPDATE hardware_approvals SET executed = ? WHERE id = ? AND executed IS NULL", (time.time(), rows[0]["id"])) != 1:
            return None
        return self._row(rows[0])

    def run_totals(self, run_id: str) -> tuple[int, float, int]:
        """(jobs, QPU seconds, attempts) recorded for a run so far."""
        rows = self.store.query(
            "SELECT key, status, seconds, est_seconds FROM hardware_jobs WHERE run_id = ?", (run_id,)
        )
        jobs = sum(1 for r in rows if r["status"] not in ("submit_failed",))
        seconds = sum(float(r["seconds"]) if r["seconds"] else (float(r["est_seconds"]) if r["status"] in ("done", "submitted", "submitting") else 0.0) for r in rows)
        attempts = max((int(str(r["key"]).split(":")[1]) for r in rows if str(r["key"]).count(":") >= 3), default=0)
        return jobs, seconds, attempts

    def control(self, rec: dict[str, Any], credentials: dict[str, str] | None = None) -> HardwareControl:
        """The run's ``HardwareControl``: config caps, the switches and daily caps read before each job,
        the job recorder, and the run's earlier attempts counted against its caps."""
        org, user, run_id = rec.get("org_id"), rec.get("user_id"), rec["id"]
        jobs, seconds, attempts = self.run_totals(run_id)
        names = hardware_backends(RunConfig(**{k: v for k, v in (rec.get("config") or {}).items() if k in ("backends", "stage_backends")}), credentials)
        per_job, per_exec = seconds_formula(names[0]) if names else (0.0, 0.0)
        return HardwareControl(
            caps=caps(),
            recorder=Recorder(self.store, org, user),
            run_id=run_id,
            attempt=attempts + 1,
            kill=lambda: self.kill_reason(org),
            daily=(lambda need: self.daily_over(org, user, need)) if org else None,
            job_seconds=lambda circuits, shots: per_job + per_exec * circuits * shots,
            prior_jobs=jobs,
            prior_seconds=seconds,
        )

    def check_execution(self, rec: dict[str, Any], credentials: dict[str, str]) -> HardwareControl:
        """At the worker, before any job: the switches, the org's own key, and a recorded approval for this
        execution. Raises ``RunError`` with the reason (the run fails, nothing is sent)."""
        from qstudio_exec import RunError
        from qstudio_exec.hardware import platform_keys_allowed

        cfg = RunConfig(**{k: v for k, v in (rec.get("config") or {}).items() if k in ("backends", "stage_backends")})
        hw = hardware_backends(cfg, credentials)
        stop = self.kill_reason(rec.get("org_id"))
        if stop is not None:
            raise RunError(stop[1] + " Nothing was sent to the provider.")
        if not platform_keys_allowed():
            for name in hw:
                names = PROVIDER_KEYS.get(name, ())
                if names and not any(credentials.get(k) for k in names):
                    raise RunError(f"{name} needs this organization's own API key (org secret {names[0]}); the platform provides none. Nothing was sent.")
        if self.claim_execution(rec["id"]) is None:
            log.warning("hardware.unapproved_execution", extra={"run": rec["id"], "org": rec.get("org_id")})
            raise RunError("This real-hardware run has no recorded approval for this execution (each start and resume needs a person's confirmation). Nothing was sent.")
        return self.control(rec, credentials)

    # -- after the run --------------------------------------------------------------------------------------------
    def reconcile_run(self, run_id: str) -> dict[str, Any] | None:
        """Estimated vs actual QPU seconds of a run (the approval's estimate and the job records); a mismatch
        beyond the configured ratio logs a structured warning. Returns both, or None for a non-hardware run."""
        rows = self.store.query("SELECT estimate FROM hardware_approvals WHERE run_id = ? ORDER BY consumed DESC LIMIT 1", (run_id,))
        if not rows:
            return None
        est = json.loads(rows[0]["estimate"])
        jobs, seconds, _ = self.run_totals(run_id)
        out = {"run_id": run_id, "estimated_seconds": est.get("seconds"), "actual_seconds": round(seconds, 3), "estimated_jobs": est.get("jobs"), "actual_jobs": jobs}
        ratio = float(config()["reconcile"]["mismatch_warn_ratio"])
        expected = float(est.get("seconds") or 0)
        if expected > 0 and abs(seconds - expected) / expected > ratio and seconds > expected:
            log.warning("hardware.estimate_mismatch", extra=out)
            out["mismatch"] = True
        return out

    def reconcile(self, fetch: Callable[[dict[str, Any]], Any] | None, charge: Callable[[dict[str, Any], float | None], None] | None = None, now: float | None = None) -> dict[str, list[str]]:
        """The orphan reaper: provider jobs a run lost track of (a worker crash between submit and result).

        * ``submitting`` (recorded, no provider id) for a run that is not running: the provider may or may not
          have made the job; it cannot be looked up without its id, so it is marked ``unknown`` and logged.
        * ``submitted`` (id known, never finished) for a run that is not running, or older than the stale age:
          looked up at the provider with ``fetch(row)`` (a job handle). Finished jobs are recorded and charged
          with ``charge(row, seconds)`` (an append-only ledger row); unfinished ones are cancelled at the provider.

        Runs on worker start, at API start, and from the scheduler. Returns the keys touched, by outcome."""
        from qstudio_exec.hardware import FINAL, job_seconds, job_state

        now = now if now is not None else time.time()
        stale = float(config()["reconcile"]["stale_job_seconds"])
        out: dict[str, list[str]] = {"unknown": [], "finished": [], "cancelled": [], "unreachable": []}
        rows = self.store.query(
            "SELECT j.*, r.status AS run_status FROM hardware_jobs j LEFT JOIN runs r ON r.id = j.run_id WHERE j.status IN ('submitting', 'submitted')"
        )
        for row in rows:
            live = row.get("run_status") == "running" and now - float(row["created"]) < stale
            if live:
                continue
            if row["status"] == "submitting":
                if now - float(row["created"]) < 60 and row.get("run_status") == "running":
                    continue
                self.store.execute("UPDATE hardware_jobs SET status = 'unknown', error = ?, finished = ? WHERE key = ? AND status = 'submitting'", ("never acknowledged by the provider; it may or may not exist", now, row["key"]))
                log.warning("hardware.job_unknown", extra={"key": row["key"], "run": row["run_id"], "org": row["org_id"]})
                out["unknown"].append(row["key"])
                continue
            try:
                job = fetch(row) if fetch is not None else None
            except Exception as exc:  # noqa: BLE001 - the provider is unreachable now: try again next time
                log.warning("hardware.reconcile_unreachable", extra={"key": row["key"], "error": str(exc)[:200]})
                out["unreachable"].append(row["key"])
                continue
            if job is None:
                out["unreachable"].append(row["key"])
                continue
            state = FINAL.get(job_state(job))
            seconds = job_seconds(job)
            if state is None:
                try:
                    job.cancel()
                except Exception as exc:  # noqa: BLE001 - it may have just finished; recorded as cancelled either way
                    log.warning("hardware.reconcile_cancel_failed", extra={"key": row["key"], "error": str(exc)[:200]})
                seconds = job_seconds(job)
                self.store.execute("UPDATE hardware_jobs SET status = 'cancelled', seconds = ?, error = ?, finished = ? WHERE key = ?", (seconds or None, "orphan: its run is no longer running; cancelled at the provider", now, row["key"]))
                out["cancelled"].append(row["key"])
                if seconds and charge is not None:
                    charge(row, seconds)
                continue
            self.store.execute("UPDATE hardware_jobs SET status = ?, seconds = ?, finished = ? WHERE key = ?", (state.lower(), seconds or None, now, row["key"]))
            out["finished"].append(row["key"])
            if charge is not None and (state == "DONE" or seconds):
                charge(row, seconds)
        if any(out.values()):
            log.warning("hardware.reconciled", extra={k: len(v) for k, v in out.items()})
        return out


def provider_fetch(store: SqlStore) -> Callable[[dict[str, Any]], Any]:
    """``fetch`` for ``reconcile`` on real providers: the job by its id, with the org's own key (sealed secrets)."""
    from .vault import Vault

    vault = Vault(store)

    def fetch(row: dict[str, Any]) -> Any:
        if disabled_reason() or not row.get("org_id"):
            return None
        creds = vault.values(str(row["org_id"]))
        names = PROVIDER_KEYS.get(str(row["backend"]), ())
        if names and not any(creds.get(k) for k in names):
            return None  # only ever the org's own key: never the platform's environment, even in development
        backend = get_backend(str(row["backend"]))
        configure = getattr(backend, "configure", None)
        if configure is not None:
            configure(creds)
        job = getattr(backend, "job", None)
        return job(str(row["provider_job_id"])) if job is not None else None

    return fetch


def ledger_charge(batteries: Any) -> Callable[[dict[str, Any], float | None], None]:
    """``charge`` for ``reconcile``: an append-only drain row for work the run never metered (marked reconciled)."""

    def charge(row: dict[str, Any], seconds: float | None) -> None:
        if not row.get("org_id"):
            return
        usage = {"tasks": 1, "shots": int(row["shots"]) * max(1, int(row["circuits"])), "seconds": seconds, "billable": True}
        stage = {"id": row.get("stage"), "engine": "quantum", "backend": row["backend"], "partial": True, "outcome": "reconciled", "reconciled": True}
        batteries.meter(row["org_id"], row.get("user_id"), row.get("run_id") or "", stage, "qpu", usage)
        batteries.store.execute("UPDATE hardware_jobs SET charged = 1 WHERE key = ?", (row["key"],))

    return charge
