"""Sweeps on the platform: the per-org point cache, cost up front, CSV and Parquet export."""

from __future__ import annotations

import csv
import io
import json
import statistics
import time
from typing import Any

from qstudio_build import IRDocument
from qstudio_exec import RunConfig
from qstudio_exec.sweep import SweepError, plan, rows

from .store import SqlStore

#: Keys per SELECT ... IN (...) when reading the point cache.
_CHUNK = 500


class SqlPointCache:
    """Computed sweep points of one org, by content key (``qstudio_exec.sweep.point_key``)."""

    def __init__(self, store: SqlStore, org_id: str) -> None:
        self.store, self.org_id = store, org_id

    def get_many(self, keys: list[str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for i in range(0, len(keys), _CHUNK):
            part = keys[i : i + _CHUNK]
            marks = ", ".join("?" * len(part))
            for row in self.store.query(f"SELECT key, value FROM sweep_points WHERE org_id = ? AND key IN ({marks})", (self.org_id, *part)):
                out[row["key"]] = json.loads(row["value"])
        return out

    def put_many(self, items: dict[str, dict[str, Any]]) -> None:
        now = time.time()
        self.store.execute_many(
            [
                ("INSERT INTO sweep_points (org_id, key, value, created) VALUES (?, ?, ?, ?) ON CONFLICT (org_id, key) DO NOTHING", (self.org_id, key, json.dumps(value, separators=(",", ":")), now))
                for key, value in items.items()
            ]
        )


def check(ir: IRDocument, config: RunConfig) -> dict[str, Any]:
    """The sweep's stage, axes and point count; raises SweepError with the reason."""
    if not config.sweep:
        raise SweepError("no sweep given")
    p = plan(ir.data, config.sweep)
    return {"stage": p["stage"]["id"], "axes": p["order"], "points": len(p["points"]), "space": p["space"]}


def estimate(ir: IRDocument, config: RunConfig, cache: SqlPointCache | None, rate: float | None) -> dict[str, Any]:
    """Points, how many are new (not in the point cache), and ~time and ~batteries for those.

    ~time = new points × the time of one point, measured now on the first new
    point (the median of three timings; the point is then cached, so the run
    does not compute it again).
    Stages before the swept one run first, as they would in the run.
    """
    from dataclasses import replace

    from qstudio_exec import Runner
    from qstudio_exec.sweep import prepare, run_sweep_stage

    info = check(ir, config)
    runner = Runner(ir, replace(config, point_cache=cache))
    routes = runner.route()
    t = time.perf_counter()
    runner.run(stop_before=info["stage"])
    upstream_ms = (time.perf_counter() - t) * 1000
    stage = next(s for s in ir.stages if s["id"] == info["stage"])
    if stage["engine"] == "classical":
        return _estimate_classical(runner, stage, info, cache, rate, upstream_ms)
    backend = runner.backends[routes[info["stage"]]]
    prep = prepare(runner, stage, backend)
    hits = cache.get_many(prep.keys) if cache is not None and prep.deterministic else {}
    new = [i for i, k in enumerate(prep.keys) if k not in hits]
    out: dict[str, Any] = {**info, "backend": backend.name, "new_points": len(new), "cached_points": len(hits), "deterministic": prep.deterministic}
    if not new:
        out.update(per_point_ms=0.0, seconds=0.0, batteries=0.0 if rate is not None else None, note="every point is already cached: nothing to compute")
        return out
    order, point = prep.plan["order"], prep.plan["points"][new[0]]
    runner.config = replace(runner.config, sweep={"params": {n: {"list": [point[k]]} for k, n in enumerate(order)}})
    probe = run_sweep_stage(runner, stage, backend)  # stores the point when deterministic
    # The median of three timings of that point (the first carries one-off costs).
    times = [probe["sweep"]["per_point_ms"] or probe["run_ms"]]
    runner.config = replace(runner.config, point_cache=None)
    for _ in range(2):
        again = run_sweep_stage(runner, stage, backend)
        times.append(again["sweep"]["per_point_ms"] or again["run_ms"])
    per_point_ms = statistics.median(times)
    seconds = per_point_ms / 1000 * len(new)
    out.update(
        per_point_ms=per_point_ms,
        compile_ms=probe["compile_ms"],
        upstream_ms=round(upstream_ms, 1),
        seconds=round(seconds, 3),
        batteries=round(seconds * rate, 6) if rate is not None else None,
        note=f"~{len(new)} new points × {per_point_ms:.2f} ms, measured now on one point" + ("; cached points cost nothing" if hits else ""),
    )
    return out


def _estimate_classical(runner: Any, stage: dict[str, Any], info: dict[str, Any], cache: SqlPointCache | None, rate: float | None, upstream_ms: float) -> dict[str, Any]:
    """A classical sweep (M7): new points × the time of one new point, run now once (simulations are long, so one
    timing, not three; the point is then cached, so the run does not compute it again)."""
    from qstudio_exec.sweep import plan, run_classical_points

    p = plan(runner.ir.data, runner.config.sweep)
    path = p["node"]
    base = dict(runner.ir.data["nodes"][path].get("params") or {})
    dry = run_classical_points(runner, stage, path, base, p["paths"], p["order"], p["points"], count_only=True)
    new = dry["new"]
    out: dict[str, Any] = {**info, "backend": "classical", "new_points": len(new), "cached_points": dry["cached"], "deterministic": True}
    if not new:
        out.update(per_point_ms=0.0, seconds=0.0, batteries=0.0 if rate is not None else None, note="every point is already cached: nothing to compute")
        return out
    probe = run_classical_points(runner, stage, path, base, p["paths"], p["order"], [p["points"][new[0]]])
    per_point_ms = float(probe["per_point_ms"] or probe["run_ms"])
    seconds = per_point_ms / 1000 * len(new)
    out.update(
        per_point_ms=per_point_ms,
        upstream_ms=round(upstream_ms, 1),
        seconds=round(seconds, 3),
        batteries=round(seconds * rate, 6) if rate is not None else None,
        note=f"~{len(new)} new points × {per_point_ms:.0f} ms, measured now on one point" + ("; cached points cost nothing" if dry["cached"] else ""),
    )
    return out


def export_csv(result: dict[str, Any]) -> str:
    data = rows(result)
    if not data:
        raise SweepError("this run has no sweep results")
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(data[0]))
    writer.writeheader()
    writer.writerows(data)
    return buf.getvalue()


def export_parquet(result: dict[str, Any]) -> bytes:
    import pyarrow as pa
    import pyarrow.parquet as pq

    data = rows(result)
    if not data:
        raise SweepError("this run has no sweep results")
    table = pa.Table.from_pylist(data)
    buf = io.BytesIO()
    pq.write_table(table, buf)
    return buf.getvalue()
