"""Overhead of the automated checks before a run (Phase 1.9 M3), on three templates.

    uv run python bench/checks/overhead.py            # writes bench/checks/results.json
    uv run python bench/checks/overhead.py --check    # CI: fails on a regression against results.json

For each template, three ways, each repeated: no checks (`checks: false`),
checks cold (the checks cache emptied first) and checks cached (the same
request again). "Checks" is the time from submitting the run to the start of
execution (the pipeline's own timestamps); "total" is the run record's
created → finished (the server's clock, not this script's polling). Runs use MENOS with a fixed seed, in a throwaway database.

``--check`` measures again without writing and fails when a template's median checks time
(cold or cached) exceeds ``max(FLOOR_MS, FACTOR × recorded)``. That is a regression gate,
not a budget: the factor and the floor leave room for a slower CI runner and for noise,
and still catch an order-of-magnitude regression (Phase 1.12 M1).
"""

from __future__ import annotations

import json
import os
import statistics
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
tmp = Path(tempfile.mkdtemp(prefix="qstudio-bench-checks-"))
os.environ.update(QSTUDIO_DB=str(tmp / "runs.db"), QSTUDIO_OBJECTS_DIR=str(tmp / "objects"), QSTUDIO_SEED_CATALOG="off", QSTUDIO_BATTERIES="off")

from fastapi.testclient import TestClient  # noqa: E402

from qstudio_api.main import app, runs, store  # noqa: E402

TEMPLATES = ["grover-search", "qml-vqc-iris", "qaoa-maxcut"]
REPEATS = int(os.environ.get("REPEATS", "5"))
#: Regression gate (--check): fail above max(FLOOR_MS, FACTOR × the recorded median).
FACTOR = 4.0
FLOOR_MS = 25.0
RESULTS = ROOT / "bench" / "checks" / "results.json"
client = TestClient(app)


def run(graph: dict, checks: bool) -> tuple[float, float | None]:
    body = {"graph": graph, "backends": ["menos"], "conditions": {"menos": {"seed": 11}}, "checks": checks}
    r = client.post("/runs", json=body)
    r.raise_for_status()
    rec = runs.wait(r.json()["run_id"], 600)
    assert rec and rec["status"] == "succeeded", (rec or {}).get("error") or (rec or {}).get("status")
    total = (float(rec["finished"]) - float(rec["created"])) * 1000
    if not checks:
        return total, None
    pipe = [e for e in rec["events"] if e["type"] == "pipeline"]
    # The checks end where execution starts (or at the last check, when execution is not reported as a stage).
    start = next((e["t"] for e in pipe if e["stage"] == "execute"), max(e["t"] for e in pipe))
    return total, start * 1000


def measure() -> dict[str, dict[str, dict[str, float]]]:
    out = {}
    for name in TEMPLATES:
        graph = json.loads((ROOT / "templates" / "workflows" / f"{name}.qstudio.json").read_text())["graph"]
        run(graph, False)  # warm-up: imports, sample dataset import, stage cache
        rows: dict[str, dict[str, list[float]]] = {"none": {"total": []}, "cold": {"total": [], "checks": []}, "cached": {"total": [], "checks": []}}
        for _ in range(REPEATS):
            t, _c = run(graph, False)
            rows["none"]["total"].append(t)
            store.execute("DELETE FROM check_results", ())
            t, c = run(graph, True)
            rows["cold"]["total"].append(t)
            rows["cold"]["checks"].append(c or 0)
            t, c = run(graph, True)
            rows["cached"]["total"].append(t)
            rows["cached"]["checks"].append(c or 0)
        out[name] = {mode: {k: round(statistics.median(v), 1) for k, v in m.items()} for mode, m in rows.items()}
        print(name, json.dumps(out[name]))
    return out


def check(now: dict[str, dict[str, dict[str, float]]], recorded: dict[str, dict[str, dict[str, float]]]) -> list[str]:
    """Each template's checks medians against max(FLOOR_MS, FACTOR × recorded)."""
    bad = []
    for name, modes in now.items():
        for mode in ("cold", "cached"):
            was = recorded.get(name, {}).get(mode, {}).get("checks")
            got = modes[mode]["checks"]
            if was is None:
                bad.append(f"{name} {mode}: no recorded figure in {RESULTS.name}")
                continue
            limit = max(FLOOR_MS, FACTOR * was)
            verdict = "ok" if got <= limit else "REGRESSION"
            print(f"{name:14} {mode:6} checks {got:7.1f} ms (recorded {was} ms, limit {limit:.1f} ms) {verdict}")
            if got > limit:
                bad.append(f"{name} {mode}: checks {got} ms > {limit:.1f} ms")
    return bad


def main(argv: list[str]) -> int:
    gate = "--check" in argv
    out = measure()
    if gate:
        bad = check(out, json.loads(RESULTS.read_text())["median_ms"])
        for line in bad:
            print("FAIL", line)
        return 1 if bad else 0
    RESULTS.write_text(json.dumps({"repeats": REPEATS, "backend": "menos", "median_ms": out}, indent=2) + "\n")
    print("wrote", RESULTS.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
