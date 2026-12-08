"""Time added before a run starts, over the whole template suite (Phase 2.3; PLAN.md §15 Q3).

    uv run python bench/middleware/overhead.py           # measure; write results.json and docs/middleware/BENCHMARKS.md
    uv run python bench/middleware/overhead.py --check   # CI: measure again; fail on a regression

For every template (its first backend, a fixed seed, a throwaway database) and
each host (``QSTUDIO_PIPELINE=legacy`` and ``middleware``), **in a fresh Python
process** (a first run pays one-time warm-up that no cache flag removes), a
checked run is submitted twice: **cold** (``no_cache``, the process's first run)
and **cached** (the same request again). The added time is the pipeline's own timestamp of the
"execute" event: from the start of the checks to the hand-off to the runner.
Nothing is skipped to save time; a template whose checks stop the run is
listed with why, not dropped silently.

Budget (simulator runs, on the development laptop): p95 ≤ 1500 ms cold and
≤ 200 ms cached. ``--check`` fails when the middleware's p95 exceeds
``max(FLOOR_MS, FACTOR × recorded)`` (a regression gate that allows for a
slower CI machine). The difference from the legacy host is reported: it
includes the new tier checks, so it is not the engine's cost alone.
"""

from __future__ import annotations

import json
import os
import platform
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
tmp = Path(tempfile.mkdtemp(prefix="qstudio-bench-middleware-"))
os.environ.update(QSTUDIO_DB=str(tmp / "runs.db"), QSTUDIO_OBJECTS_DIR=str(tmp / "objects"), QSTUDIO_SEED_CATALOG="off", QSTUDIO_BATTERIES="off", QSTUDIO_PLATFORM_LOOPS="off", QSTUDIO_RATE_LIMITS="off", QSTUDIO_AUTH="off")

from fastapi.testclient import TestClient  # noqa: E402

from qstudio_api.main import app, runs  # noqa: E402

RESULTS = ROOT / "bench" / "middleware" / "results.json"
DOC = ROOT / "docs" / "middleware" / "BENCHMARKS.md"
BUDGET = {"cold": 1500.0, "cached": 200.0}
FACTOR = 2.0
FLOOR_MS = 50.0
client = TestClient(app)


def p95(xs: list[float]) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, round(0.95 * (len(xs) - 1)))]


def one(graph: dict[str, Any], backend: str, no_cache: bool) -> tuple[str, float | None, str | None]:
    if no_cache:  # cold: the in-process compile and transpile-check caches emptied too
        from qstudio_compile.compilers import clear_cache
        from qstudio_exec import runner

        clear_cache()
        runner._CHECKED.clear()
    body = {"graph": graph, "backends": [backend], "conditions": {backend: {"seed": 11}}, "checks": True, "no_cache": no_cache}
    r = client.post("/runs", json=body)
    r.raise_for_status()
    rec = runs.wait(r.json()["run_id"], 900)
    assert rec is not None
    pipe = [e for e in rec["events"] if e["type"] == "pipeline"]
    start = next((e["t"] for e in pipe if e["stage"] == "execute"), None)
    if start is None:
        return rec["status"], None, (rec.get("error") or rec["status"])[:120]
    return rec["status"], start * 1000, None


def _in_fresh_process(name: str, host: str) -> dict[str, Any]:
    """Cold and cached for one template and host, in a new Python process: nothing warm from other runs."""
    import subprocess

    env = {**os.environ, "QSTUDIO_PIPELINE": host}
    out = subprocess.run([sys.executable, __file__, "--one", name], capture_output=True, text=True, env=env, cwd=ROOT, check=False)
    line = next((x for x in out.stdout.splitlines() if x.startswith("{")), None)
    if line is None:
        return {"cold_ms": None, "cached_ms": None, "stopped": f"the measuring process failed: {out.stderr.strip().splitlines()[-1:] or out.returncode}"}
    return json.loads(line)


def _one_template(name: str) -> None:
    doc = json.loads((ROOT / "templates" / "workflows" / f"{name}.qstudio.json").read_text())
    backend = (doc.get("backends") or ["menos"])[0]
    graph = {**doc["graph"], "name": f"bench-{name}"}
    _, cold, why = one(graph, backend, True)
    _, cached, why2 = one(graph, backend, False)
    print(json.dumps({"cold_ms": cold, "cached_ms": cached, "stopped": why or why2}))


def measure() -> dict[str, Any]:
    # Physics templates (mp-*) are classical solvers that run for minutes; the budget is for circuit runs on
    # simulators (Q3), so they are listed on the page as not timed rather than dropped silently.
    templates = sorted(p for p in (ROOT / "templates" / "workflows").glob("*.qstudio.json") if not p.name.startswith("mp-"))
    rows: dict[str, Any] = {}
    for path in templates:
        name = path.name.removesuffix(".qstudio.json")
        backend = (json.loads(path.read_text()).get("backends") or ["menos"])[0]
        rows[name] = {"backend": backend}
        for host in ("legacy", "middleware"):
            rows[name][host] = r = _in_fresh_process(name, host)
            print(f"{host:10} {name:40} cold {r['cold_ms'] if r['cold_ms'] is None else round(r['cold_ms'])} ms, cached {r['cached_ms'] if r['cached_ms'] is None else round(r['cached_ms'])} ms" + (f"  ({r['stopped']})" if r["stopped"] else ""), flush=True)
    summary: dict[str, Any] = {}
    for host in ("legacy", "middleware"):
        for kind in ("cold", "cached"):
            xs = [r[host][f"{kind}_ms"] for r in rows.values() if r[host][f"{kind}_ms"] is not None]
            summary[f"{host}.{kind}"] = {"n": len(xs), "p50": round(statistics.median(xs), 1), "p95": round(p95(xs), 1), "max": round(max(xs), 1)}
    return {"measured": time.strftime("%Y-%m-%d"), "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs, Python {platform.python_version()}", "summary": summary, "templates": rows}


def write_doc(res: dict[str, Any]) -> None:
    s = res["summary"]
    mw = lambda k: s[f"middleware.{k}"]  # noqa: E731
    lines = [
        "# Middleware benchmarks",
        "",
        f"Measured {res['measured']} on {res['machine']} by `bench/middleware/overhead.py` (generated; do not edit).",
        "",
        "**What is measured:** the time a checked run spends before it is handed to the runner (the pipeline's own",
        "timestamp of the execute event), on every bundled template, with its first backend and a fixed seed.",
        "Cold: the first run of the template in a fresh process (nothing reused, nothing warm). Cached: the same request again.",
        "Each template and host is measured in its own process. Nothing is skipped to save time.",
        "",
        "## Against the budget (PLAN.md §15 Q3, simulator runs)",
        "",
        "| | budget (p95) | middleware p50 | middleware p95 | max | within budget |",
        "|---|---|---|---|---|---|",
    ]
    for kind in ("cold", "cached"):
        m = mw(kind)
        lines.append(f"| {kind} | {BUDGET[kind]:.0f} ms | {m['p50']} ms | {m['p95']} ms | {m['max']} ms | {'yes' if m['p95'] <= BUDGET[kind] else '**no**'} |")
    lines += [
        "",
        "## Middleware vs legacy host (the middleware also runs the tier 1–3 gates, S2–S6)",
        "",
        "| | legacy p50 | legacy p95 | middleware p50 | middleware p95 |",
        "|---|---|---|---|---|",
    ]
    for kind in ("cold", "cached"):
        lg, m = s[f"legacy.{kind}"], mw(kind)
        lines.append(f"| {kind} | {lg['p50']} ms | {lg['p95']} ms | {m['p50']} ms | {m['p95']} ms |")
    over = sorted(((n, r["middleware"]["cold_ms"]) for n, r in res["templates"].items() if r["middleware"]["cold_ms"] is not None and r["middleware"]["cold_ms"] > BUDGET["cold"]), key=lambda x: -x[1])
    stopped = [(n, r["middleware"]["stopped"]) for n, r in res["templates"].items() if r["middleware"]["stopped"]]
    lines += ["", "## Templates over the cold budget", ""]
    lines += [f"- `{n}`: {ms:.0f} ms" for n, ms in over] or ["None."]
    lines += ["", "## Not timed", "", "- The physics templates (`mp-*`): classical solvers that run for minutes; the budget covers circuit runs on simulators."]
    lines += ["", "## Templates whose checks stop the run (not timed)", ""]
    lines += [f"- `{n}`: {why}" for n, why in stopped] or ["None."]
    lines += ["", "## Per template (ms)", "", "| template | backend | legacy cold | middleware cold | legacy cached | middleware cached |", "|---|---|---|---|---|---|"]
    f = lambda v: "–" if v is None else f"{v:.0f}"  # noqa: E731
    for n, r in sorted(res["templates"].items()):
        lines.append(f"| {n} | {r['backend']} | {f(r['legacy']['cold_ms'])} | {f(r['middleware']['cold_ms'])} | {f(r['legacy']['cached_ms'])} | {f(r['middleware']['cached_ms'])} |")
    lines += predictor_section() + compile_cache_section()
    DOC.write_text("\n".join(lines) + "\n")


def predictor_section() -> list[str]:
    """The predictor's calibration (bench/middleware/predictor.py), as recorded."""
    path = ROOT / "backend" / "qstudio_middleware" / "qstudio_middleware" / "data" / "predictor_calibration.json"
    if not path.exists():
        return []
    c = json.loads(path.read_text())
    out = [
        "", "## Predicted fidelity: the predictor's measured error (S6)", "",
        f"P̂ against the exact success probability (⟨ψ|ρ|ψ⟩ × readout terms) under the noise model of {c['device']}, on {c['n']}",
        "corpus circuits (`bench/middleware/predictor.py`). Residual = exact − P̂. P̂ is conservative (it counts every error",
        f"event as a failure): mean residual {c['residual_mean']:+.3f}; the band S6 reports is the 5–95 % residuals",
        f"[{c['residual_q05']:+.3f}, {c['residual_q95']:+.3f}]. Correlated and non-Markovian errors are not in this model.", "",
        "| circuit | 2q gates | depth | P̂ | exact | residual | Hellinger (reference only) |", "|---|---|---|---|---|---|---|",
    ]
    out += [f"| {r['circuit']} | {r['two_qubit']} | {r['depth']} | {r['p_hat']:.4f} | {r['exact']:.4f} | {r['residual']:+.4f} | {r['hellinger']:.4f} |" for r in c["rows"]]
    return out


def compile_cache_section() -> list[str]:
    path = ROOT / "bench" / "middleware" / "compile_cache.json"
    if not path.exists():
        return []
    c = json.loads(path.read_text())
    out = [
        "", "## The compile cache on variational templates (S8 of the plan's §8)", "",
        f"Measured {c['measured']} by `bench/middleware/compile_cache.py`: each template run twice in one process. A loop",
        "compiles its parametrised circuit once and binds it at every optimizer step, so parameter updates already reuse",
        "the compiled form, and a second run hits the cache. A cache of sub-circuits was therefore not built: it would",
        "give up optimisation across block boundaries to save at most one compile per run.", "",
        "| template | backend | first run: compiles (misses) | second run: cache hits | first run (s) | second run (s) |", "|---|---|---|---|---|---|",
    ]
    out += [f"| {n} | {r['backend']} | {r['cold']['misses']} | {r['warm']['hits']} | {r['cold']['run_s']} | {r['warm']['run_s']} |" for n, r in c["templates"].items()]
    return out


def main() -> int:
    if "--one" in sys.argv:
        _one_template(sys.argv[sys.argv.index("--one") + 1])
        return 0
    check = "--check" in sys.argv
    res = measure()
    if not check:
        RESULTS.write_text(json.dumps(res, indent=1, sort_keys=True) + "\n")
        write_doc(res)
        print(f"wrote {RESULTS.relative_to(ROOT)} and {DOC.relative_to(ROOT)}")
        return 0
    recorded = json.loads(RESULTS.read_text())["summary"]
    bad = []
    for kind in ("cold", "cached"):
        now, then = res["summary"][f"middleware.{kind}"]["p95"], recorded[f"middleware.{kind}"]["p95"]
        limit = max(FLOOR_MS, FACTOR * then)
        print(f"middleware {kind}: p95 {now} ms (recorded {then} ms, limit {limit:.0f} ms)")
        if now > limit:
            bad.append(f"{kind} p95 {now} ms > {limit:.0f} ms")
        print(f"  (legacy host p95 {res['summary'][f'legacy.{kind}']['p95']} ms: the difference includes the new tier checks)")
    for b in bad:
        print("REGRESSION:", b)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
