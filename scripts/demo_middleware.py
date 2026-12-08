"""Phase 2.3 demo, M2–M10: specs, gates, error control, bounds, provenance, profiles.

    uv run python scripts/demo_middleware.py

A throwaway database and the local simulators only (no network, no
credentials, no hardware). See scripts/demo_m1.py for the run paths.
"""

from __future__ import annotations

import copy
import json
import os
import tempfile
import time
from pathlib import Path
from typing import Any

tmp = tempfile.mkdtemp(prefix="qstudio-demo-mw-")
os.environ.update(QSTUDIO_DB=os.path.join(tmp, "runs.db"), QSTUDIO_OBJECTS_DIR=os.path.join(tmp, "objects"), QSTUDIO_AUTH="off", QSTUDIO_BATTERIES="off", QSTUDIO_SEED_CATALOG="off", QSTUDIO_PLATFORM_LOOPS="off", QSTUDIO_RATE_LIMITS="off")

from fastapi.testclient import TestClient  # noqa: E402

from qstudio_api.main import app, runs  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
client = TestClient(app)
UCCSD = json.loads((ROOT / "templates" / "workflows" / "vqe-h2-uccsd.qstudio.json").read_text())["graph"]
GROVER = json.loads((ROOT / "templates" / "workflows" / "grover-search.qstudio.json").read_text())["graph"]


def run(body: dict[str, Any]) -> dict[str, Any]:
    rec = runs.wait(client.post("/runs", json=body).json()["run_id"], 600) or {}
    for _ in range(50):  # S8 is written when the run ends
        if (runs.store.get(rec["id"]) or {}).get("middleware_post", {}) is not None:
            break
        time.sleep(0.1)
    return runs.store.get(rec["id"]) or rec


def stage(rec: dict[str, Any], sid: str) -> dict[str, Any]:
    return next(s for s in rec["middleware"]["stages"] if s["id"] == sid)


def main() -> None:
    w = "demo-h2"
    print("== M2: a spec derived from the workflow, saved and locked")
    draft = client.post(f"/workflows/{w}/spec/draft", json={"graph": UCCSD}).json()["draft"]
    draft["tolerances"] = {"energy_abs": 0.5}
    v1 = client.post(f"/workflows/{w}/spec", json={"doc": draft}).json()
    print(f"   version {v1['version']}, locked: {v1['doc']['locked']}")
    bad = copy.deepcopy(draft)
    bad["system"]["electrons"] = 4
    print(f"   changing a locked field without approval: HTTP {client.post(f'/workflows/{w}/spec', json={'doc': bad}).status_code}")

    print("\n== M2/M3: a checked run; S0 locks, S1 tiers, S8 tier 4 against the exact reference")
    rec = run({"graph": UCCSD, "backends": ["menos"], "workflow": {"id": w}, "checks": True, "no_cache": True})
    print(f"   S0: {stage(rec, 's0_spec')['summary']}")
    for i in stage(rec, "s1_gates")["items"]:
        if i.get("tier"):
            print(f"   tier {i['tier']} {i['check']}: {i['status']}: {i['message'][:100]}")
    for i in (rec.get("middleware_post") or {}).get("items") or []:
        print(f"   tier 4 {i['check']}: {i['status']}: {i['message'][:110]}")
    flipped = copy.deepcopy(UCCSD)
    vqe = next(n for n in flipped["nodes"] if n["id"] == "vqe")
    vqe["params"]["hamiltonian"][1][0] *= -1
    bad_run = run({"graph": flipped, "backends": ["menos"], "workflow": {"id": w}, "checks": True, "no_cache": True})
    s0 = stage(bad_run, "s0_spec")
    print(f"   a sign flipped in the Hamiltonian: S0 {s0['status']} ({s0['mode']}, not blocking): {s0['reason'][:110]}")

    print("\n== M5/M6/M7: the calibrated device: profile, recipe, predicted fidelity, mitigated copy")
    prof = client.post("/device-profiles/aer_calibrated/record").json()["summary"]
    print(f"   profile {prof['backend']}: {prof['num_qubits']} qubits, calibrated {prof['calibration_date']} ({prof['source']})")
    cal = run({"graph": GROVER, "backends": ["aer_calibrated"], "conditions": {"aer_calibrated": {"seed": 3}}, "checks": True, "no_cache": True})
    print(f"   S5: {stage(cal, 's5_suppress')['summary']}")
    for i in stage(cal, "s6_bounds")["items"]:
        if i["check"] == "predicted_fidelity":
            print(f"   S6: {i['message'][:150]}")
    for i in (cal.get("middleware_post") or {}).get("items") or []:
        if i["check"] == "readout_mitigation":
            top = max(i["raw"], key=i["raw"].get)
            print(f"   S8: P({top}) raw {i['raw'][top]:.4f} → mitigated {i['mitigated'].get(top, 0):.4f} (the raw counts stay the result)")

    print("\n== M4: provenance bundle, export, verify, exact re-run")
    body = client.get(f"/runs/{rec['id']}/provenance").json()
    print(f"   {body['verification']['status']}: manifest {body['manifest']['manifest_hash'][:16]}…, {len(body['manifest']['entries'])} entries")
    archive = client.get(f"/runs/{cal['id']}/provenance.qsbundle").content
    print(f"   exported {len(archive)} bytes; verify: {client.post('/provenance/verify', content=archive).json()['status']}")
    again = runs.wait(client.post("/provenance/rerun", content=archive).json()["run_id"], 300) or {}
    same = [t["value"] for t in again["result"]["results"]] == [t["value"] for t in cal["result"]["results"]]
    print(f"   re-run from the bundle: identical results: {same}")

    print(f"\ndatabase {tmp}")


if __name__ == "__main__":
    main()
