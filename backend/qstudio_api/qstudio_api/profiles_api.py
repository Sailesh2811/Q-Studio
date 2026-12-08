"""Device Profiles on the server (docs/middleware/PLAN.md §6; the library is ``qstudio_middleware.profiles``).

    GET  /device-profiles                      every backend with a recorded snapshot (or one it can record)
    GET  /device-profiles/{backend}            the latest snapshot, its noise-model summary and what it omits
    GET  /device-profiles/{backend}/history    every snapshot, oldest first (only real snapshots, never interpolated)
    GET  /device-profiles/{backend}/drift      the change between two snapshots (default: the last two)
    POST /device-profiles/{backend}/record     record a snapshot now from the backend's calibration source

Sources: ``aer_calibrated`` records the calibration snapshot IBM ships with
the SDK (labelled "snapshot shipped with the SDK, not live"). Live calibration
needs an IBM account and the user's one-time approval (PLAN.md §15 Q4); this
server never reads it on its own. A new snapshot that drifts past the policy's
``drift_flag_rel`` leaves a stale mark (cause ``profile_drift``) on the
backend's compile and check caches, whose keys include the snapshot hash.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException

from qstudio_middleware.profiles import NOISE_MODEL_OMISSIONS, DeviceProfile, diff, from_backend

from .auth import Principal
from .stale import StaleMarks

RECORDABLE = ("aer_calibrated",)


class SqlProfileStore:
    """``qstudio_middleware.profiles.ProfileStore`` over the database."""

    def __init__(self, store: Any) -> None:
        self.store = store

    def put(self, snapshot: DeviceProfile, backend: str | None = None) -> None:
        """Filed under ``backend`` (the Studio backend), or the snapshot's own device name."""
        d = snapshot.to_dict()
        name = backend or d["backend"]
        if self.store.query("SELECT 1 AS x FROM device_profiles WHERE backend = ? AND content_hash = ?", (name, d["content_hash"])):
            return  # the same calibration again: nothing new
        self.store.execute(
            "INSERT INTO device_profiles (backend, content_hash, snapshot, source, calibration_date, created) VALUES (?, ?, ?, ?, ?, ?)",
            (name, d["content_hash"], json.dumps(d), d["source"], d.get("calibration_date"), time.time()),
        )

    def history(self, backend: str) -> list[DeviceProfile]:
        rows = self.store.query("SELECT snapshot FROM device_profiles WHERE backend = ? ORDER BY created", (backend,))
        return [DeviceProfile.from_dict(json.loads(r["snapshot"])) for r in rows]

    def latest(self, backend: str) -> DeviceProfile | None:
        rows = self.store.query("SELECT snapshot FROM device_profiles WHERE backend = ? ORDER BY created DESC LIMIT 1", (backend,))
        return DeviceProfile.from_dict(json.loads(rows[0]["snapshot"])) if rows else None


def summary(p: DeviceProfile) -> dict[str, Any]:
    d = p.to_dict()
    ro = [q.readout_error for q in p.qubits if q.readout_error is not None]
    twoq = [g.error for g in p.gates if len(g.qubits) == 2 and g.error is not None]
    return {
        "backend": p.backend, "source": p.source, "source_detail": p.source_detail, "calibration_date": p.calibration_date,
        "fetched_at": p.fetched_at, "num_qubits": p.num_qubits, "content_hash": d["content_hash"], "basis_gates": list(p.basis_gates or []),
        "unavailable": len(p.unavailable),
        "median_readout_error": sorted(ro)[len(ro) // 2] if ro else None,
        "median_two_qubit_error": sorted(twoq)[len(twoq) // 2] if twoq else None,
    }


def record(backend: str) -> DeviceProfile:
    if backend not in RECORDABLE:
        raise HTTPException(409, f"{backend}: no calibration source this server may read on its own (live IBM calibration needs your account and a one-time approval)")
    from qstudio_exec import get_backend

    dev, _ = get_backend(backend)._device()
    return from_backend(dev)  # the device's own name stays in the snapshot; it is filed under ``backend``


def make_router(profiles: SqlProfileStore, store: Any, current: Callable[..., Principal], drift_rel: Callable[[], float]) -> APIRouter:
    r = APIRouter()

    def latest_or_404(backend: str) -> DeviceProfile:
        p = profiles.latest(backend)
        if p is None:
            raise HTTPException(404, f"no snapshot recorded for {backend} yet" + (" (record one)" if backend in RECORDABLE else ""))
        return p

    @r.get("/device-profiles")
    def index(who: Principal = Depends(current)) -> dict[str, Any]:
        rows = store.query("SELECT DISTINCT backend FROM device_profiles ORDER BY backend", ())
        have = [summary(p) for p in (profiles.latest(x["backend"]) for x in rows) if p]
        return {"profiles": have, "recordable": [b for b in RECORDABLE if b not in {h["backend"] for h in have}], "comparisons": "no comparison data yet: predictions are compared with real results only once real runs exist"}

    @r.get("/device-profiles/{backend}")
    def latest(backend: str, who: Principal = Depends(current)) -> dict[str, Any]:
        p = latest_or_404(backend)
        return {"summary": summary(p), "snapshot": p.to_dict(), "noise_model": {"from": "depolarizing + thermal relaxation per gate, delay relaxation, single-qubit readout", "omits": list(NOISE_MODEL_OMISSIONS)}}

    @r.get("/device-profiles/{backend}/history")
    def history(backend: str, who: Principal = Depends(current)) -> list[dict[str, Any]]:
        latest_or_404(backend)
        return [summary(p) for p in profiles.history(backend)]

    @r.get("/device-profiles/{backend}/drift")
    def drift(backend: str, a: str | None = None, b: str | None = None, who: Principal = Depends(current)) -> dict[str, Any]:
        latest_or_404(backend)
        hist = profiles.history(backend)
        by = {p.content_hash: p for p in hist}
        if a and b:
            if a not in by or b not in by:
                raise HTTPException(404, "no such snapshot")
            old, new = by[a], by[b]
        elif len(hist) >= 2:
            old, new = hist[-2], hist[-1]
        else:
            return {"drift": None, "reason": "one snapshot only: there is nothing to compare yet"}
        return {"drift": diff(old, new, drift_rel()).to_dict()}

    @r.post("/device-profiles/{backend}/record")
    def record_now(backend: str, who: Principal = Depends(current)) -> dict[str, Any]:
        prev = profiles.latest(backend)
        snap = record(backend)
        profiles.put(snap, backend)
        out: dict[str, Any] = {"summary": summary(snap), "new": prev is None or prev.content_hash != snap.content_hash}
        if prev is not None and prev.content_hash != snap.content_hash:
            rep = diff(prev, snap, drift_rel())
            out["drift"] = {"flagged": list(rep.flagged), "drifted": rep.drifted}
            if rep.drifted:
                StaleMarks(store).mark(who.org_id, "compile", backend, "profile_drift", f"{backend}'s calibration drifted past {drift_rel():.0%} in {len(rep.flagged)} field(s)", detail={"old": prev.content_hash, "new": snap.content_hash, "flagged": list(rep.flagged)[:50]})
        return out

    return r
