"""Golden-run equivalence: the legacy pipeline and the Studio Middleware give the same run (PLAN.md §15 C1).

Each graph runs twice with checks, once per host (``QSTUDIO_PIPELINE=legacy``
and ``middleware``), on a throwaway database. The two runs must agree on the
build (IR hash), the compile output, every check verdict, the run-log events
and the results; only timings and ids may differ.

    uv run python scripts/middleware_equivalence.py --replay ~/.qstudio/runs.db [--limit 200]

replays past runs (read-only: the database is opened with ``mode=ro`` and
nothing is written to it). A run that needs a backend this machine cannot
reach (a QPU, a missing secret) is reported as not replayable, with the
reason. A run with a multiphysics solver (a classical solve that can take an
hour) is left out unless ``--physics`` is given, as in the template suite; a
run that does not finish within ``--run-timeout`` seconds is cancelled and
reported as not replayable (never compared half-finished). The report prints
counts and differences, never graph contents.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

#: Keys that legitimately differ between two runs of the same thing.
NOISE = {"t", "ms", "total_ms", "compile_ms", "created", "started", "finished", "id", "run_id", "queued_ms", "wall_ms", "elapsed", "elapsed_ms", "duration_ms", "seconds", "timings", "timing"}


#: Measured times inside a simulator's text report (MENOS: ``execute_s=0.000058 sample_s=0.000000``).
_TIMED = re.compile(r"\b(\w+_s)=[0-9.eE+-]+")


def timed_key(k: str) -> bool:
    """A measured duration: ``*_ms``, ``*_seconds``, or a short ``*_s`` (``execute_s``, ``sample_s``)."""
    return k.endswith(("_ms", "_seconds")) or (k.endswith("_s") and k.count("_") == 1)


def strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: strip(v) for k, v in value.items() if k not in NOISE and not timed_key(k)}
    if isinstance(value, list):
        return [strip(v) for v in value]
    if isinstance(value, str) and "_s=" in value:
        return _TIMED.sub(r"\1=…", value)
    return value


def strip_cache_state(value: Any) -> Any:
    """Inside a run's result, whether a compile was served from a worker's warm cache (``cached``) and the
    transpile check it carried from that cache (``compile.check``) depend on what ran before in that
    process, not on the host. The checks report keeps its ``cached`` flags and verdicts, compared strictly."""
    if isinstance(value, dict):
        return {k: strip_cache_state(v) for k, v in value.items() if k != "cached" and not (k == "check" and "compiler" in value)}
    if isinstance(value, list):
        return [strip_cache_state(v) for v in value]
    return value


def normalize(rec: dict[str, Any]) -> dict[str, Any]:
    """What must be identical: status, error, IR, the checks report, the pipeline events, the results."""
    return {
        "status": rec.get("status"),
        "error": rec.get("error"),
        "ir_hash": rec.get("ir_hash"),
        "checks": strip(rec.get("checks")),
        "events": [strip(e) for e in rec.get("events") or [] if e.get("type") in ("pipeline", "status")],
        "result": strip_cache_state(strip(rec.get("result"))),
    }


def differences(a: Any, b: Any, path: str = "") -> list[str]:
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            if k not in a or k not in b:
                out.append(f"{path}.{k}: only in {'legacy' if k in a else 'middleware'}")
            else:
                out += differences(a[k], b[k], f"{path}.{k}")
        return out
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{path}: {len(a)} vs {len(b)} entries"]
        return [d for i, (x, y) in enumerate(zip(a, b, strict=True)) for d in differences(x, y, f"{path}[{i}]")]
    return [] if a == b else [f"{path}: {str(a)[:120]!r} vs {str(b)[:120]!r}"]


def cold() -> None:
    """Empty the in-process compile and transpile-check caches and the (throwaway) store's sweep-point cache,
    so each host's run starts cold. ``no_cache`` keeps the point cache on purpose (a sweep reuses its points),
    so without this the second host would serve the first host's points (``computed: 79 vs 0``)."""
    from qstudio_api.main import runs
    from qstudio_compile.compilers import clear_cache
    from qstudio_exec import runner

    clear_cache()
    runner._CHECKED.clear()
    runs.store.execute("DELETE FROM sweep_points")


class TimedOut(Exception):
    pass


#: Seconds a replayed run may take before it is cancelled (--run-timeout).
RUN_TIMEOUT = 600.0


def physics_nodes() -> set[str]:
    """Node types implemented by the multiphysics solvers (their python implementation is in ``library.physics``)."""
    import qstudio_nodes

    out = set()
    for f in (Path(qstudio_nodes.__file__).parent / "manifests").glob("*.json"):
        m = json.loads(f.read_text())
        if any(".physics:" in str(v) for v in (m.get("implementations") or {}).values()):
            out.add(m["id"])
    return out


def run_both(graph: dict[str, Any], backends: list[str], **request: Any) -> tuple[dict[str, Any], dict[str, Any]]:
    """The same checked run under each host; returns (legacy record, middleware record)."""
    from qstudio_api.auth import Principal
    from qstudio_api.main import pipeline, runs
    from qstudio_api.pipeline import Request
    from qstudio_api.runs import STOPPED

    who = Principal(user_id="local", email=None, name=None, org_id="local")
    out = []
    before = os.environ.get("QSTUDIO_PIPELINE")
    try:
        for host in ("legacy", "middleware"):
            os.environ["QSTUDIO_PIPELINE"] = host
            cold()
            run_id = pipeline.start(Request(graph=json.loads(json.dumps(graph)), backends=list(backends), **request), who, wait=True)
            rec = runs.wait(run_id, RUN_TIMEOUT)
            if rec is None or rec.get("status") not in STOPPED:
                runs.cancel(run_id)
                runs.wait(run_id, 60)
                raise TimedOut(f"{host}: did not finish within {RUN_TIMEOUT:.0f} s (cancelled)")
            out.append(rec)
    finally:
        if before is None:
            os.environ.pop("QSTUDIO_PIPELINE", None)
        else:
            os.environ["QSTUDIO_PIPELINE"] = before
    return out[0], out[1]


def compare(graph: dict[str, Any], backends: list[str], **request: Any) -> tuple[list[str], dict[str, Any], dict[str, Any]]:
    legacy, middleware = run_both(graph, backends, **request)
    return differences(normalize(legacy), normalize(middleware)), legacy, middleware


def _replay(db: Path, limit: int, physics: bool = False, *, ids: list[str] | None = None, physics_only: bool = False, report: Path | None = None) -> int:
    """Replay past runs; ``ids``: only these; ``physics_only``: only the multiphysics solves (implies ``physics``).
    ``report``: a JSON file with each run's outcome (identical, different with the differences, not replayable with why)."""
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    rows = conn.execute("SELECT id, graph, backends, config, status FROM runs WHERE graph IS NOT NULL ORDER BY created DESC LIMIT ?", (limit,)).fetchall()
    conn.close()
    if ids is not None:
        rows = [r for r in rows if r["id"] in set(ids)]
    solvers_all = physics_nodes()
    if physics_only:
        rows = [r for r in rows if solvers_all & {n.get("type") for n in json.loads(r["graph"]).get("nodes") or []}]
        physics = True
    same = differ = skipped = 0
    reasons: dict[str, int] = {}
    outcomes: list[dict[str, Any]] = []
    solvers = set() if physics else solvers_all

    def note(row: Any, outcome: str, **extra: Any) -> None:
        outcomes.append({"run": row["id"], "outcome": outcome, **extra})
        if report:
            report.write_text(json.dumps({"runs": outcomes}, indent=1) + "\n")

    for i, row in enumerate(rows, 1):
        graph = json.loads(row["graph"])
        if solvers & {n.get("type") for n in graph.get("nodes") or []}:
            skipped += 1
            reason = "a multiphysics solve (left out; run with --physics)"
            reasons[reason] = reasons.get(reason, 0) + 1
            note(row, "not_replayable", reason=reason)
            continue
        backends = json.loads(row["backends"] or '["menos"]')
        config = json.loads(row["config"] or "{}")
        request = {k: config[k] for k in ("conditions", "stage_backends", "sweep", "stop_after") if config.get(k)}
        t0 = time.time()
        try:
            diffs, legacy, _ = compare(graph, backends, no_cache=True, **request)
        except Exception as exc:  # noqa: BLE001 - reported as not replayable
            skipped += 1
            reason = f"{type(exc).__name__}: {str(exc)[:80]}"
            reasons[reason] = reasons.get(reason, 0) + 1
            note(row, "not_replayable", reason=reason, seconds=round(time.time() - t0))
            continue
        if diffs:
            differ += 1
            print(f"[{i}] run {row['id'][:8]} ({legacy.get('status')}): {len(diffs)} difference(s)", flush=True)
            for d in diffs[:10]:
                print(f"    {d}", flush=True)
            note(row, "different", status=legacy.get("status"), differences=diffs[:50], seconds=round(time.time() - t0))
        else:
            same += 1
            note(row, "identical", status=legacy.get("status"), seconds=round(time.time() - t0))
        print(f"... {i}/{len(rows)}: identical {same}, different {differ}, not replayable {skipped}", flush=True)
    print(f"replayed {len(rows)} past run(s): identical {same}, different {differ}, not replayable {skipped}")
    for r, n in sorted(reasons.items(), key=lambda kv: -kv[1]):
        print(f"  not replayable ({n}): {r}")
    return 1 if differ else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--replay", type=Path, required=True, help="a runs.db to replay (opened read-only)")
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--physics", action="store_true", help="also replay runs with multiphysics solvers (slow)")
    ap.add_argument("--ids", type=Path, help="a JSON list of run ids: replay only these")
    ap.add_argument("--physics-only", action="store_true", help="replay only the runs with multiphysics solvers")
    ap.add_argument("--report", type=Path, help="write each run's outcome to this JSON file (updated as it goes)")
    ap.add_argument("--run-timeout", type=float, default=RUN_TIMEOUT, help="seconds a run may take before it is cancelled")
    args = ap.parse_args()
    if not args.replay.exists():
        print(f"{args.replay}: not found", file=sys.stderr)
        return 2
    # A throwaway database and object store: the replayed runs never touch the user's data.
    tmp = tempfile.mkdtemp(prefix="qstudio-replay-")
    os.environ["QSTUDIO_DB"] = os.path.join(tmp, "runs.db")
    os.environ["QSTUDIO_OBJECTS_DIR"] = os.path.join(tmp, "objects")
    for k, v in {"QSTUDIO_AUTH": "off", "QSTUDIO_BATTERIES": "off", "QSTUDIO_SEED_CATALOG": "off", "QSTUDIO_PLATFORM_LOOPS": "off", "QSTUDIO_RATE_LIMITS": "off", "QSTUDIO_COMPUTE_DRIVER": "none", "QSTUDIO_DATABASE_DRIVER": "none", "QSTUDIO_FUNCTIONS_DRIVER": "none"}.items():
        os.environ[k] = v
    globals()["RUN_TIMEOUT"] = args.run_timeout
    t0 = time.time()
    ids = json.loads(args.ids.read_text()) if args.ids else None
    code = _replay(args.replay.expanduser(), args.limit, args.physics, ids=ids, physics_only=args.physics_only, report=args.report)
    print(f"took {time.time() - t0:.0f} s")
    return code


if __name__ == "__main__":
    raise SystemExit(main())
