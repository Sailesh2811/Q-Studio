"""Provenance bundles per run (docs/middleware/PLAN.md §5; the format is ``qstudio_middleware.provenance``).

    GET  /runs/{id}/provenance            the manifest, built once the run has ended, and its verification
    GET  /runs/{id}/provenance.qsbundle   the bundle as one archive
    POST /provenance/verify               verify an uploaded archive (hashes, then the signature)
    POST /provenance/rerun                re-run an uploaded archive's run exactly (same IR and configuration)

A bundle is built from the finished run record, the first time it is asked for
(so everything the run wrote is in it), and never changes after: its entries
are stored by content hash and checked on every read; a mismatch is reported
as tampering, never repaired. It is signed with Ed25519 when
``QSTUDIO_PROVENANCE_SIGNING_KEY`` is set; otherwise it says "unsigned".
Bundles never hold secrets: the build refuses anything secret-shaped.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, Response

from qstudio_middleware import provenance as pv

from .auth import Principal

ENDED = ("succeeded", "failed", "cancelled", "blocked")


def _result(rec: dict[str, Any], objects: Any) -> Any:
    if rec.get("result_ref"):
        return json.loads(objects.get(rec["result_ref"]))
    return rec.get("result")


def _meta(rec: dict[str, Any]) -> dict[str, Any]:
    mw = rec.get("middleware") or {}
    post = rec.get("middleware_post") or {}
    stages = {s["id"]: s for s in mw.get("stages") or []}
    gates = stages.get("s1_gates") or {}
    checks_off = mw.get("kind") != "checked" or gates.get("status") == "skipped"
    spec = None
    for s in mw.get("stages") or []:
        if s["id"] == "s0_spec":
            spec = s.get("summary")
    return {
        "status": rec.get("status"),
        "ir_hash": rec.get("ir_hash"),
        "graph_hash": rec.get("graph_hash"),
        "backends": rec.get("backends"),
        "kind": mw.get("kind"),
        "hardware": mw.get("hardware"),
        "policy_hash": mw.get("policy"),
        "checks_off": checks_off,
        "verified_by_checks": (not checks_off) and gates.get("status") in ("passed", "warned") and post.get("status") != "failed",
        "spec": spec,
        "rerun_of": rec.get("rerun_of"),
        "workflow_id": rec.get("workflow_id"),
        "versions": rec.get("versions"),
        "seeds": {b: (c or {}).get("seed") for b, c in ((rec.get("config") or {}).get("conditions") or {}).items()},
        "stage_report": "absent: the run predates the stage report, or ran with QSTUDIO_PIPELINE=legacy" if not mw else "present",
    }


class ProvenanceService:
    def __init__(self, store: Any, objects: Any) -> None:
        self.store = store
        self.objects = objects

    def _key(self, org_id: str, sha: str) -> str:
        return f"provenance/{org_id}/{sha}"

    def build(self, rec: dict[str, Any]) -> dict[str, Any]:
        entries: dict[str, Any] = {
            "ir.json": rec.get("ir"),
            "graph.json": rec.get("graph"),
            "config.json": rec.get("config"),
            "checks.json": rec.get("checks"),
            "stages.json": rec.get("middleware"),
            "post.json": rec.get("middleware_post"),
            "result.json": _result(rec, self.objects),
            "events.json": [e for e in rec.get("events") or [] if e.get("type") in ("pipeline", "status", "middleware")],
        }
        manifest = pv.sign(pv.build_manifest(entries, _meta(rec), run_id=rec["id"]))
        for name, value in entries.items():
            data = pv.entry_bytes(value)
            self.objects.put(self._key(rec["org_id"], manifest["entries"][name]["sha256"]), data, manifest["entries"][name]["media_type"])
        self.store.execute(
            "INSERT INTO provenance (run_id, org_id, manifest, manifest_hash, signed, created) VALUES (?, ?, ?, ?, ?, ?)",
            (rec["id"], rec["org_id"], json.dumps(manifest), manifest["manifest_hash"], 1 if manifest.get("signature") else 0, time.time()),
        )
        return manifest

    def get(self, rec: dict[str, Any]) -> tuple[dict[str, Any], dict[str, bytes]]:
        rows = self.store.query("SELECT manifest FROM provenance WHERE org_id = ? AND run_id = ?", (rec["org_id"], rec["id"]))
        manifest = json.loads(rows[0]["manifest"]) if rows else self.build(rec)
        entries: dict[str, bytes] = {}
        for name, info in manifest["entries"].items():
            try:
                entries[name] = self.objects.get(self._key(rec["org_id"], info["sha256"]))
            except Exception:  # noqa: BLE001 - a missing object is reported by verification
                entries[name] = b""
        return manifest, entries


def make_router(svc: ProvenanceService, current: Callable[..., Principal], own_run: Callable[[str, Principal], dict[str, Any]], rerun: Callable[[dict[str, Any], dict[str, bytes], Principal], dict[str, Any]]) -> APIRouter:
    r = APIRouter()

    def ended(run_id: str, who: Principal) -> dict[str, Any]:
        rec = own_run(run_id, who)
        if rec.get("status") not in ENDED:
            raise HTTPException(409, f"the run is {rec.get('status')}: its provenance bundle is made once it has ended")
        return rec

    @r.get("/runs/{run_id}/provenance")
    def get_bundle(run_id: str, who: Principal = Depends(current)) -> dict[str, Any]:
        try:
            manifest, entries = svc.get(ended(run_id, who))
        except pv.SecretFound as exc:
            raise HTTPException(409, f"no bundle: {exc} (a bundle never holds secrets)") from exc
        v = pv.verify(manifest, entries)
        return {"manifest": manifest, "verification": {"status": v.status, "reason": v.reason, "key_id": v.key_id}}

    @r.get("/runs/{run_id}/provenance.qsbundle")
    def export(run_id: str, who: Principal = Depends(current)) -> Response:
        manifest, entries = svc.get(ended(run_id, who))
        problem = pv.check_entries(manifest, entries)
        if problem:
            raise HTTPException(409, f"the stored bundle fails its hashes ({problem}); it is not exported")
        return Response(pv.export_bundle(manifest, entries), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="run-{run_id}.qsbundle"'})

    async def upload(request: Request) -> tuple[dict[str, Any], dict[str, bytes]]:
        data = await request.body()
        try:
            return pv.import_bundle(data, max_bytes=256 << 20)
        except pv.ProvenanceError as exc:
            raise HTTPException(422, f"not a valid bundle: {exc}") from exc

    @r.post("/provenance/verify")
    async def verify(request: Request, who: Principal = Depends(current)) -> dict[str, Any]:
        manifest, entries = await upload(request)
        v = pv.verify(manifest, entries)
        return {"run_id": manifest.get("run_id"), "status": v.status, "reason": v.reason, "key_id": v.key_id, "manifest_hash": v.manifest_hash}

    @r.post("/provenance/rerun")
    async def rerun_bundle(request: Request, who: Principal = Depends(current)) -> dict[str, Any]:
        manifest, entries = await upload(request)
        v = pv.verify(manifest, entries)
        if v.status == "failed":
            raise HTTPException(422, f"refused: the bundle does not verify ({v.reason})")
        return {**rerun(manifest, entries, who), "bundle": {"status": v.status, "manifest_hash": v.manifest_hash}}

    return r
