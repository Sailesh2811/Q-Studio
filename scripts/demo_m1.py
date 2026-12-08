"""Phase 2.3 M1 demo: every run path through the Studio Middleware's ten stages.

    uv run python scripts/demo_m1.py

On a throwaway database and the local simulators (no network, no credentials):

1. a run with checks: all ten stages, the five not available yet say so;
2. the same run again: the checks are reused (cached);
3. checks turned off: the checks say "skipped by user setting";
4. a re-run: the stored IR exactly, checks "not repeated";
5. a run that a gate stops: the node responsible, and the stale mark for it and everything downstream;
6. ``QSTUDIO_PIPELINE=legacy``: the old code path (no stage report).
"""

from __future__ import annotations

import os
import tempfile
import time
from typing import Any

tmp = tempfile.mkdtemp(prefix="qstudio-demo-m1-")
os.environ.update(QSTUDIO_DB=os.path.join(tmp, "runs.db"), QSTUDIO_OBJECTS_DIR=os.path.join(tmp, "objects"), QSTUDIO_AUTH="off", QSTUDIO_BATTERIES="off", QSTUDIO_SEED_CATALOG="off", QSTUDIO_PLATFORM_LOOPS="off", QSTUDIO_RATE_LIMITS="off")

from fastapi.testclient import TestClient  # noqa: E402

from qstudio_api.main import app, runs  # noqa: E402

client = TestClient(app)
GROVER = {
    "schema": "qstudio-graph/v0.3",
    "name": "demo-grover",
    "nodes": [{"id": "g", "type": "grover", "params": {"n": 2, "marked": ["11"]}}, {"id": "m", "type": "measure"}],
    "edges": [{"id": "e", "source": "g", "sourcePort": "out", "target": "m", "targetPort": "in"}],
}
UNBOUND = {
    "schema": "qstudio-graph/v0.3",
    "name": "demo-unbound",
    "nodes": [
        {"id": "c", "type": "circuit_block", "params": {"num_qubits": 1, "ops": [{"op": "ry", "q": [0], "p": [{"sym": "theta", "i": 0}]}], "symbols": {"theta": 1}}},
        {"id": "m", "type": "measure"},
    ],
    "edges": [{"id": "e", "source": "c", "sourcePort": "out", "target": "m", "targetPort": "in"}],
}


def show(title: str, run_id: str) -> dict[str, Any]:
    rec = runs.wait(run_id, 300) or {}
    print(f"\n== {title}: run {run_id} {rec.get('status')}")
    report = rec.get("middleware")
    if not report:
        print("   (no stage report: the legacy code path ran)")
        return rec
    print(f"   kind {report['kind']}, policy {report['policy'][:12]}…, {report.get('total_ms', 0):.0f} ms")
    for s in report["stages"]:
        extra = (" cached" if s["cached"] else "") + (" BLOCKING" if s["blocking"] else "")
        why = f"  — {s['reason']}" if s["status"] != "passed" and s.get("reason") else ""
        print(f"   {s['id']:14} {s['status']:8} {s['mode']:8} {s['ms']:7.1f} ms{extra}{why}")
    return rec


def main() -> None:
    t0 = time.time()
    show("1. checks on", client.post("/runs", json={"graph": GROVER, "backends": ["aer_shots"], "checks": True, "no_cache": True}).json()["run_id"])
    show("2. same request again", client.post("/runs", json={"graph": GROVER, "backends": ["aer_shots"], "checks": True}).json()["run_id"])
    off = show("3. checks off", client.post("/runs", json={"graph": GROVER, "backends": ["aer_shots"]}).json()["run_id"])
    show("4. re-run", client.post(f"/runs/{off['id']}/rerun").json()["run_id"])
    blocked = show("5. stopped by a gate", client.post("/runs", json={"graph": UNBOUND, "backends": ["aer_shots"], "checks": True}).json()["run_id"])
    print(f"   route: {blocked['middleware']['route']}")
    for m in client.get(f"/runs/{blocked['id']}/stale").json():
        print(f"   stale mark: cause {m['cause']}, node {m['node']}, downstream {m['detail']['downstream']}: {m['reason']}")
    os.environ["QSTUDIO_PIPELINE"] = "legacy"
    show("6. QSTUDIO_PIPELINE=legacy", client.post("/runs", json={"graph": GROVER, "backends": ["aer_shots"], "checks": True, "no_cache": True}).json()["run_id"])
    print(f"\ndone in {time.time() - t0:.1f} s (database {tmp})")


if __name__ == "__main__":
    main()
