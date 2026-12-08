"""Parameter sweeps: one circuit stage at many parameter values, compiled once.

A sweep names elements of circuit symbols (``node.symbol[i]``, or
``node.symbol`` for a one-element symbol) and the values each takes::

    {"params": {"rot.theta[0]": {"range": {"start": 0, "stop": 3.14, "num": 21}},
                "rot.theta[1]": {"grid": [0.0, 1.57]}},
     "sample": {"n": 30, "seed": 1}}

* ``grid`` (values) and ``range`` (``start``, ``stop`` and ``num`` or
  ``step``) axes are crossed: every combination is a point;
* ``list`` axes are zipped: they must have the same length, and their i-th
  values go together (the zipped list is crossed with the grid axes);
* ``sample`` (optional) keeps ``n`` points of that set, chosen with ``seed``.

The swept stage is compiled once with the swept symbols left symbolic, and
checked once. Each point then binds its values and runs with the run's
seed, so a point gives exactly what a single run with those values gives.
(On IBM hardware the points go as one Sampler job.) Points are processed in
chunks; between chunks the run can be cancelled or paused, completed points
are checkpointed (a resumed sweep only computes the rest), and each point is
stored in the point cache when the run is deterministic, so an overlapping
sweep only computes the new points.

**Classical stages (Phase 2.0, M7; no IR change).** An axis may also name a
parameter of a deterministic, in-process classical node, as a dotted path
into its params (``node.param`` or ``node.param.field``, e.g.
``metrics.case.active_sites``). Its values may be any JSON (``list``), or
every subset of ``of`` items with the given sizes::

    {"params": {"metrics.case.active_sites": {"subsets": {"of": 12, "sizes": [1, 2]}}}}

Each point runs the node with that parameter replaced. Its point-cache key is
the SHA-256 of the node's IR entry with the point's parameters (contract
included), its input values and the package and solver versions, so a point
any earlier sweep computed with the same inputs is reused. A classical node
can also carry its own sweep as the parameter ``sweep`` (same ``params`` form,
paths relative to the node, e.g. ``case.active_sites``): the runner then runs
it once per point inside the graph and hands each output on as a sweep record
(``qstudio.sweep/v1``: the points, their parameter values and that output's
value), which nodes such as ``qubo_builder`` and ``placement_rank`` read.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import math
import qstudio_config
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

import numpy as np

if TYPE_CHECKING:
    from .base import Backend
    from .runner import Runner

#: Most points one sweep may compute (``QSTUDIO_SWEEP_MAX_POINTS``).
DEFAULT_MAX_POINTS = 10_000
#: Most points in one hardware job.
BATCH_MAX = 300
#: Largest point set a sweep may describe before sampling.
MAX_SPACE = 10_000_000
_NAME = re.compile(r"^(?P<node>[^.\s]+)\.(?P<symbol>[A-Za-z_][A-Za-z0-9_]*)(?:\[(?P<index>\d+)\])?$")


class SweepError(ValueError):
    pass


class PointCache(Protocol):
    """Where computed points are kept between sweeps (per org)."""

    def get_many(self, keys: list[str]) -> dict[str, dict[str, Any]]: ...

    def put_many(self, items: dict[str, dict[str, Any]]) -> None: ...


def max_points() -> int:
    return int(qstudio_config.environ.get("QSTUDIO_SWEEP_MAX_POINTS", DEFAULT_MAX_POINTS))


@dataclass(frozen=True)
class Axis:
    name: str
    node: str
    symbol: str
    index: int


#: Most items a ``subsets`` axis may choose from.
SUBSETS_MAX_OF = 24
#: Sweep record kind (classical in-graph sweeps).
SWEEP_RECORD = "qstudio.sweep/v1"


def subsets(of: int, sizes: list[int]) -> list[list[int]]:
    """Every subset of ``range(of)`` with one of ``sizes`` elements: by size, then lexicographic."""
    return [list(c) for k in sizes for c in itertools.combinations(range(of), k)]


def _classical_values(name: str, spec: Any) -> tuple[str, list[Any]]:
    """Values of a classical-parameter axis: ``list`` (any JSON values), ``subsets``, or numbers (``grid``, ``range``)."""
    if not isinstance(spec, dict) or len(spec) != 1:
        raise SweepError(f"{name}: give exactly one of grid, list, range or subsets")
    kind, body = next(iter(spec.items()))
    if kind == "list":
        if not isinstance(body, list) or not body:
            raise SweepError(f"{name}: list needs a non-empty list of values")
        try:
            json.dumps(body, allow_nan=False)
        except (TypeError, ValueError) as exc:
            raise SweepError(f"{name}: list values must be plain JSON (finite numbers, strings, lists, objects)") from exc
        return "list", list(body)
    if kind == "subsets":
        if not isinstance(body, dict) or set(body) - {"of", "sizes"} or "of" not in body or "sizes" not in body:
            raise SweepError(f"{name}: subsets needs of (how many items) and sizes (a list of subset sizes)")
        of, sizes = body["of"], body["sizes"]
        if isinstance(of, bool) or not isinstance(of, int) or not 1 <= of <= SUBSETS_MAX_OF:
            raise SweepError(f"{name}: subsets of must be an integer 1…{SUBSETS_MAX_OF}")
        if not isinstance(sizes, list) or not sizes or any(isinstance(k, bool) or not isinstance(k, int) or not 0 <= k <= of for k in sizes) or len(set(sizes)) != len(sizes):
            raise SweepError(f"{name}: subsets sizes must be distinct integers 0…{of}")
        count = sum(math.comb(of, k) for k in sizes)
        if count > MAX_SPACE:
            raise SweepError(f"{name}: {count:,} subsets; describe at most {MAX_SPACE:,}")
        return "list", subsets(of, sizes)
    return _values(name, spec)


def _values(name: str, spec: Any) -> tuple[str, list[float]]:
    if not isinstance(spec, dict) or len(spec) != 1:
        raise SweepError(f"{name}: give exactly one of grid, list or range")
    kind, body = next(iter(spec.items()))
    if kind in ("grid", "list"):
        if not isinstance(body, list) or not body:
            raise SweepError(f"{name}: {kind} needs a non-empty list of numbers")
        values = body
    elif kind == "range":
        if not isinstance(body, dict) or "start" not in body or "stop" not in body:
            raise SweepError(f"{name}: range needs start, stop and num (or step)")
        start, stop = float(body["start"]), float(body["stop"])
        if "num" in body:
            num = int(body["num"])
            if num < 1:
                raise SweepError(f"{name}: range num must be at least 1")
            values = np.linspace(start, stop, num).tolist()
        elif "step" in body:
            step = float(body["step"])
            if step <= 0:
                raise SweepError(f"{name}: range step must be positive")
            count = int(math.floor((stop - start) / step + 1e-9)) + 1
            if count < 1:
                raise SweepError(f"{name}: range is empty")
            values = [start + i * step for i in range(count)]
        else:
            raise SweepError(f"{name}: range needs num or step")
        kind = "grid"
    else:
        raise SweepError(f"{name}: unknown kind {kind!r}; use grid, list or range")
    try:
        out = [float(v) for v in values]
    except (TypeError, ValueError) as exc:
        raise SweepError(f"{name}: values must be numbers") from exc
    if not all(math.isfinite(v) for v in out):
        raise SweepError(f"{name}: values must be finite")
    return kind, out


def expand(sweep: dict[str, Any], classical: bool = False) -> tuple[list[str], list[tuple[Any, ...]], int]:
    """(axis names, points, size of the full set before sampling). ``classical``: the axes are classical
    parameters, whose values may be any JSON or ``subsets`` (``_classical_values``)."""
    params = sweep.get("params")
    if not isinstance(params, dict) or not params:
        raise SweepError("a sweep needs params: {name: {grid|list|range}}")
    unknown = set(sweep) - {"params", "sample"}
    if unknown:
        raise SweepError(f"unknown sweep field {sorted(unknown)[0]!r}; use params and sample")
    names = sorted(params)
    grids: list[tuple[str, list[Any]]] = []
    lists: list[tuple[str, list[Any]]] = []
    for name in names:
        kind, values = (_classical_values if classical else _values)(name, params[name])
        (lists if kind == "list" else grids).append((name, values))
    if lists and len({len(v) for _, v in lists}) > 1:
        raise SweepError("list axes are paired by position, so they must have the same length: " + ", ".join(f"{n} has {len(v)}" for n, v in lists))
    # Axes in a fixed order: grid axes, then the zipped list axes.
    order = [n for n, _ in grids] + [n for n, _ in lists]
    dims = [len(v) for _, v in grids] + ([len(lists[0][1])] if lists else [])
    space = math.prod(dims)
    if space > MAX_SPACE:
        raise SweepError(f"this sweep describes {space:,} points; describe at most {MAX_SPACE:,} (and sample)")
    sample = sweep.get("sample")
    if sample is not None:
        if not isinstance(sample, dict) or int(sample.get("n", 0)) < 1:
            raise SweepError("sample needs n ≥ 1 (and optionally seed)")
        n = int(sample["n"])
        rng = np.random.default_rng(int(sample.get("seed", 0)))
        indices = sorted(rng.choice(space, size=min(n, space), replace=False).tolist()) if n < space else list(range(space))
    else:
        indices = list(range(space))
    limit = max_points()
    if len(indices) > limit:
        raise SweepError(f"this sweep has {len(indices):,} points; the limit is {limit:,}. Use fewer values, or sample")
    points = []
    for flat in indices:
        coords = np.unravel_index(flat, dims) if dims else ()
        values: list[Any] = [grids[i][1][int(c)] for i, c in enumerate(coords[: len(grids)])]
        if lists:
            j = int(coords[-1])
            values += [v[j] for _, v in lists]
        points.append(tuple(values))
    return order, points, space


def parse_axis(name: str) -> tuple[str, str, int | None]:
    m = _NAME.match(name)
    if not m:
        raise SweepError(f"{name!r} is not node.symbol or node.symbol[i]")
    return m["node"], m["symbol"], int(m["index"]) if m["index"] is not None else None


def _classical_axis_node(ir: dict[str, Any], name: str) -> str | None:
    """The classical node an axis ``node.param[.field…]`` names, or None when it names no classical node."""
    head, _, rest = name.partition(".")
    entry = ir["nodes"].get(head)
    if not rest or entry is None or not entry.get("classical"):
        return None
    return head


def check_classical_node(ir: dict[str, Any], path: str) -> dict[str, Any]:
    """The stage running classical node ``path``, if its points may be swept (deterministic, in-process)."""
    entry = ir["nodes"][path]
    contract = entry.get("classical") or {}
    if not contract.get("deterministic", False):
        raise SweepError(f"{path} is not deterministic (its contract says so), so its points cannot stand for reruns; only deterministic classical nodes can be swept")
    if contract.get("image") != "in-process":
        raise SweepError(f"{path} runs in {contract.get('image')!r}; only in-process classical nodes can be swept")
    stage = next((s for s in ir["stages"] if path in s["nodes"]), None)
    if stage is None or stage["engine"] != "classical":
        raise SweepError(f"{path} is not in a classical stage")
    return stage


def plan_classical(ir: dict[str, Any], sweep: dict[str, Any]) -> dict[str, Any]:
    """A sweep of one classical node's parameters (axes ``node.param[.field…]``)."""
    order, points, space = expand(sweep, classical=True)
    heads = {name.partition(".")[0] for name in order}
    if len(heads) != 1:
        raise SweepError("a sweep varies one node; these parameters are on " + ", ".join(sorted(heads)))
    path = heads.pop()
    stage = check_classical_node(ir, path)
    later = [s["id"] for s in ir["stages"] if any(i["from"]["stage"] == stage["id"] for i in s["inputs"])]
    if later:
        raise SweepError(f"a sweep runs stage {stage['id']} once per point; {', '.join(later)} use its results. To hand the points on inside the graph, give {path} the parameter 'sweep' instead")
    paths = [name.partition(".")[2] for name in order]
    return {"stage": stage, "node": path, "axes": [], "paths": paths, "order": order, "points": points, "space": space, "classical": True}


def plan(ir: dict[str, Any], sweep: dict[str, Any]) -> dict[str, Any]:
    """Check a sweep against the IR: the stage it sweeps, its axes and points."""
    params = sweep.get("params") if isinstance(sweep, dict) else None
    if isinstance(params, dict) and params and all(_classical_axis_node(ir, n) for n in params):
        return plan_classical(ir, sweep)
    order, points, space = expand(sweep)
    nodes = ir["nodes"]
    axes: list[Axis] = []
    for name in order:
        node, symbol, index = parse_axis(name)
        entry = nodes.get(node)
        if entry is None:
            raise SweepError(f"{name}: no node {node!r} in this graph")
        symbols = (entry.get("params") or {}).get("symbols") or {}
        if symbol not in symbols:
            known = ", ".join(sorted(symbols)) or "none"
            raise SweepError(f"{name}: {node} has no symbol {symbol!r} (its symbols: {known})")
        size = int(symbols[symbol])
        if index is None:
            if size != 1:
                raise SweepError(f"{name}: {symbol} has {size} elements; name one, e.g. {node}.{symbol}[0]")
            index = 0
        if index >= size:
            raise SweepError(f"{name}: {symbol} has {size} element(s)")
        axes.append(Axis(name, node, symbol, index))
    by_stage = {path: s for s in ir["stages"] for path in s["nodes"]}
    stages = {by_stage[a.node]["id"] for a in axes if a.node in by_stage}
    if len(stages) != 1:
        raise SweepError("a sweep varies one circuit stage; these parameters are in " + (", ".join(sorted(stages)) or "no stage"))
    stage = next(s for s in ir["stages"] if s["id"] in stages)
    if stage["engine"] != "quantum":
        raise SweepError(f"stage {stage['id']} is a {stage['engine']} stage (a loop sets its own parameters); sweep a circuit stage")
    for inp in stage["inputs"]:
        for a in axes:
            if inp["node"] == a.node and inp["port"] == a.symbol:
                raise SweepError(f"{a.name}: {a.symbol} comes from {inp['from']['node']}.{inp['from']['port']}; sweep a symbol that is not wired")
    later = [s["id"] for s in ir["stages"] if any(i["from"]["stage"] == stage["id"] for i in s["inputs"])]
    if later:
        raise SweepError(f"a sweep runs stage {stage['id']} once per point; {', '.join(later)} use its results, which a sweep cannot pass on yet")
    if any(nodes[p]["type"].startswith("assert_") for p in stage["nodes"]):
        raise SweepError("assertion nodes are checked on a single run; remove them to sweep this stage")
    return {"stage": stage, "axes": axes, "order": order, "points": points, "space": space}


def _full_vectors(base: dict[str, list[float]], axes: list[Axis], point: tuple[float, ...], sizes: dict[str, int]) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for axis, value in zip(axes, point, strict=True):
        vec = out.get(axis.symbol)
        if vec is None:
            start = base.get(axis.symbol)
            vec = list(start) if start is not None and len(start) == sizes[axis.symbol] else [math.nan] * sizes[axis.symbol]
            out[axis.symbol] = vec
        vec[axis.index] = value
    for symbol, vec in out.items():
        missing = [i for i, v in enumerate(vec) if math.isnan(v)]
        if missing:
            raise SweepError(f"{symbol}[{missing[0]}] has no value: sweep it too, or give the node a binding for {symbol}")
    return out


def point_key(ir_hash: str, stage: str, bindings: dict[str, list[float]], backend: str, conditions: dict[str, Any], versions: dict[str, str]) -> str:
    material = [ir_hash, stage, sorted((k, [repr(float(x)) for x in v]) for k, v in bindings.items()), backend, conditions, sorted(versions.items())]
    return "pt:" + hashlib.sha256(json.dumps(material, sort_keys=True, default=str).encode()).hexdigest()


@dataclass
class Prepared:
    """A sweep stage, assembled with the swept symbols left symbolic, and each point's values and cache key."""

    plan: dict[str, Any]
    assembled: Any
    others: dict[str, list[float]]
    vectors: list[dict[str, list[float]]]
    keys: list[str]
    deterministic: bool


def prepare(runner: Runner, stage: dict[str, Any], backend: Backend) -> Prepared:
    from qstudio_nodes.assemble import StageAssembler

    from .runner import RunError, environment_versions, stage_bindings

    sid = stage["id"]
    try:
        p = plan(runner.ir.data, runner.config.sweep or {})
    except SweepError as exc:
        raise RunError(f"sweep: {exc}", stage=sid) from exc
    axes: list[Axis] = p["axes"]
    swept = {a.symbol for a in axes}
    nodes = dict(runner.ir.data["nodes"])
    base: dict[str, list[float]] = {}
    sizes: dict[str, int] = {}
    for a in axes:
        entry = nodes[a.node]
        params = dict(entry["params"])
        bindings = dict(params.get("bindings") or {})
        if a.symbol in bindings:
            base[a.symbol] = [float(x) for x in bindings[a.symbol]]
        params["bindings"] = {k: v for k, v in bindings.items() if k not in swept}
        nodes[a.node] = {**entry, "params": params}
        sizes[a.symbol] = int(params["symbols"][a.symbol])
    ir_data = {**runner.ir.data, "nodes": nodes}
    assembled = StageAssembler(ir_data, runner.registry).assemble(stage, runner.values)
    others = stage_bindings(ir_data, assembled)
    try:
        vectors = [_full_vectors(base, axes, point, sizes) for point in p["points"]]
    except SweepError as exc:
        raise RunError(f"sweep: {exc}", stage=sid) from exc
    cond = runner.conditions(backend)
    deterministic = backend.kind == "simulator" and cond.seed is not None
    versions = environment_versions()
    keys = [point_key(runner.ir.content_hash, sid, {**others, **v}, backend.name, cond.to_json(), versions) for v in vectors]
    return Prepared(p, assembled, others, vectors, keys, deterministic)


def run_sweep_stage(runner: Runner, stage: dict[str, Any], backend: Backend | None) -> dict[str, Any]:
    """Run ``stage`` at every point of the run's sweep (called by the runner)."""
    from .runner import (
        RunError,
        RunPaused,
        _jsonable,
        _lower,
        compile_check,
        stage_options,
    )

    sid = stage["id"]
    if stage["engine"] == "classical":
        return run_classical_sweep_stage(runner, stage)
    assert backend is not None
    prep = prepare(runner, stage, backend)
    p, assembled, others, vectors, keys = prep.plan, prep.assembled, prep.others, prep.vectors, prep.keys
    axes: list[Axis] = p["axes"]
    points: list[tuple[float, ...]] = p["points"]
    cond = runner.conditions(backend)
    t = time.perf_counter()
    runner.emit("phase", f"{sid}: compiling once for {len(points)} sweep points", stage=sid, phase="compiling")
    artifact = _lower(sid, assembled, backend, stage_options(backend.compile_options(cond), stage))
    compile_ms = round((time.perf_counter() - t) * 1000, 2)
    runner._check_width(backend, artifact.num_qubits, sid)
    check = compile_check(artifact, None, cond.seed)
    if check["passed"] is False:
        raise RunError(f"stage {sid}: compiling changed what the circuit does ({check.get('reason')}); not run", stage=sid)
    runner.emit("compiled", f"{sid}: {artifact.sdk} · {artifact.num_qubits} qubits · depth {artifact.depth} · {len(points)} points", stage=sid)
    cache: PointCache | None = runner.config.point_cache if prep.deterministic else None

    checkpoint = (runner.config.checkpoints.get(sid) or {}).get("sweep") or {}
    done: dict[int, dict[str, Any]] = {int(i): r for i, r in (checkpoint.get("done") or {}).items()}
    resumed = len(done)
    hits = cache.get_many([k for i, k in enumerate(keys) if i not in done]) if cache is not None else {}
    cached = 0
    for i, k in enumerate(keys):
        if i not in done and k in hits:
            done[i] = {**hits[k], "cached": True}
            cached += 1

    types = sorted({runner.ir.data["nodes"][path]["type"] for path in stage["nodes"]})
    runner.emit("phase", f"{sid}: {len(points) - len(done)} of {len(points)} points to compute on {backend.name}", stage=sid, phase="simulating", node_types=types, nodes=list(stage["nodes"]), backend=backend.name)
    total = len(points)
    runner.emit("sweep_point", f"{sid}: {len(done)}/{total} points ({cached} from the cache, {resumed} from the checkpoint)", stage=sid, done=len(done), total=total, cached=cached)

    todo = [i for i in range(total) if i not in done]
    getattr(backend, "warm", lambda: None)()  # one-time start-up is not a point's time
    batch = getattr(backend, "run_batch", None)
    # Simulators: ~20 chunks, for progress and pause points. A batching backend
    # (hardware): as few jobs as possible, each one queue wait.
    chunk = max(1, min(BATCH_MAX, len(todo))) if batch is not None else max(1, min(64, math.ceil(total / 20)))
    run_s = 0.0
    fallback_said = False
    for start in range(0, len(todo), chunk):
        if runner._should_pause():
            runner._save_checkpoint(sid, {"sweep": {"done": done}})
            raise RunPaused(f"{sid}: paused after {len(done)} of {total} sweep points", stage=sid)
        part = todo[start : start + chunk]
        t = time.perf_counter()
        if batch is not None:
            raws = batch(artifact, cond, [{**others, **vectors[i]} for i in part])
        else:
            raws = [backend.run(artifact, cond, {**others, **vectors[i]}) for i in part]
        run_s += time.perf_counter() - t
        fresh: dict[str, dict[str, Any]] = {}
        for i, raw in zip(part, raws, strict=True):
            if raw.metadata.get("fallback_reason") and not fallback_said:
                runner.emit("engine_fallback", raw.metadata["fallback_reason"] + " It ran on Aer instead.", stage=sid, engine="aer", backend=backend.name)
                fallback_said = True
            by_node: dict[str, dict[str, dict[str, int]]] = {}
            for g, counts in raw.counts.items():
                node, local = artifact.creg_owner[g]
                by_node.setdefault(node, {})[local] = counts
            outputs: dict[str, Any] = {}
            for path in stage["nodes"]:
                impl = runner.registry.get(runner.ir.data["nodes"][path]["type"])
                for port, value in impl.postprocess(assembled.contexts[path], by_node.get(path, {})).items():
                    outputs[f"{path}.{port}"] = _jsonable(value)
            entry = {"outputs": outputs}
            if raw.probabilities:
                entry["probabilities"] = raw.probabilities
            done[i] = entry
            fresh[keys[i]] = entry
        if cache is not None and fresh:
            cache.put_many(fresh)
        runner._save_checkpoint(sid, {"sweep": {"done": done}})
        runner.emit("sweep_point", f"{sid}: {len(done)}/{total} points", stage=sid, done=len(done), total=total, cached=cached)

    computed = total - cached - resumed
    from .runner import SWEEP_POINTS, SWEEP_RATE

    for source, count in (("computed", computed), ("cached", cached), ("resumed", resumed)):
        if count:
            SWEEP_POINTS.add(count, {"source": source, "backend": backend.name})
    if computed and run_s > 0:
        SWEEP_RATE.record(computed / run_s, {"backend": backend.name})
    return {
        "id": sid,
        "engine": "quantum",
        "backend": backend.name,
        "sdk": artifact.sdk,
        "conditions": cond.to_json(),
        "artifact": artifact.to_json(),
        "compile_ms": compile_ms,
        "run_ms": round(run_s * 1000, 2),
        "transpile_check": check,
        "outputs": {},
        "metadata": {"sweep": True},
        "sweep": {
            "axes": [{"name": a.name, "node": a.node, "symbol": a.symbol, "index": a.index, "values": sorted({pt[k] for pt in points})} for k, a in enumerate(axes)],
            "points": [{"index": i, "values": dict(zip(p["order"], points[i], strict=True)), **done[i]} for i in range(total)],
            "total": total,
            "space": p["space"],
            "computed": computed,
            "cached": cached,
            "resumed": resumed,
            "per_point_ms": round(run_s * 1000 / computed, 3) if computed else None,
            "spec": runner.config.sweep,
        },
        "_keys": [],
    }


def rows(result: dict[str, Any]) -> list[dict[str, Any]]:
    """A sweep's results as long-format rows: one per point, output and outcome (CSV and Parquet)."""
    out: list[dict[str, Any]] = []
    for stage in result.get("stages", []):
        sweep = stage.get("sweep")
        if not sweep:
            continue
        names = [a["name"] for a in sweep["axes"]]
        for point in sweep["points"]:
            base = {"point": point["index"], **{n: json.dumps(v) if isinstance(v, list | dict) else v for n, v in ((n, point["values"][n]) for n in names)}, "cached": bool(point.get("cached", False))}
            for output, value in sorted((point.get("outputs") or {}).items()):
                if isinstance(value, dict) and value and all(isinstance(c, int) for c in value.values()):
                    shots = sum(value.values())
                    for outcome, count in sorted(value.items()):
                        out.append({**base, "output": output, "outcome": outcome, "count": count, "probability": count / shots if shots else 0.0})
            for outcome, prob in sorted((point.get("probabilities") or {}).items()):
                out.append({**base, "output": "probabilities", "outcome": outcome, "count": None, "probability": prob})
            if stage.get("engine") == "classical":
                for output, value in sorted((point.get("outputs") or {}).items()):
                    for name, number in _numbers(value):
                        out.append({**base, "output": output, "outcome": name, "value": number})
    return out


def _numbers(value: Any) -> list[tuple[str, float]]:
    """A classical point's numbers: the value itself, or each ``metrics[name].value`` of a metrics record."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return [("", float(value))]
    metrics = value.get("metrics") if isinstance(value, dict) else None
    if isinstance(metrics, dict):
        return [(k, float(m["value"])) for k, m in sorted(metrics.items()) if isinstance(m, dict) and isinstance(m.get("value"), int | float)]
    return []


# -- classical stages (M7) ------------------------------------------------------------------------------


def set_path(params: dict[str, Any], path: str, value: Any) -> dict[str, Any]:
    """A copy of ``params`` with the dotted ``path`` set to ``value`` (intermediate records are copied)."""
    import copy

    out = copy.deepcopy(params)
    parts = path.split(".")
    cur = out
    for i, part in enumerate(parts[:-1]):
        nxt = cur.get(part)
        if not isinstance(nxt, dict):
            raise SweepError(f"{'.'.join(parts[: i + 1])} is not a record in this node's parameters, so {path} cannot be set")
        cur = nxt
    cur[parts[-1]] = value
    return out


def classical_point_key(entry: dict[str, Any], params: dict[str, Any], inputs: dict[str, Any], versions: dict[str, str]) -> str:
    """``sha256(node type + contract + the point's params + input values + package and solver versions)``."""
    material = {"type": entry["type"], "classical": entry.get("classical"), "params": params, "inputs": inputs, "versions": sorted(versions.items())}
    text = json.dumps(material, sort_keys=True, separators=(",", ":"), default=str)
    return "pt:" + hashlib.sha256(text.encode()).hexdigest()


def run_classical_points(runner: Runner, stage: dict[str, Any], path: str, base: dict[str, Any], paths: list[str], order: list[str], points: list[tuple[Any, ...]], *, count_only: bool = False) -> dict[str, Any]:
    """Run classical node ``path`` once per point (each point sets ``paths`` in ``base``).

    Points come from the point cache when it holds them, then from the stage's checkpoint; the rest are
    computed one at a time, with a pause and cancel check, a checkpoint and a progress event after each.
    Returns the points (each with its outputs and timing) and the counts."""
    from qstudio_nodes import ClassicalContext
    from qstudio_nodes.assemble import node_inputs

    from .boundary import ContractError, check_value, plain
    from .runner import RunError, RunPaused, _jsonable, environment_versions

    sid = stage["id"]
    entry = runner.ir.data["nodes"][path]
    impl = runner.registry.get(entry["type"])
    contract = entry.get("classical") or {}
    outs = {p["name"]: p for p in contract.get("outputs", [])}
    ins = {p["name"]: p for p in contract.get("inputs", [])}
    inputs = node_inputs(stage, path, runner.values)
    try:
        for name, value in inputs.items():
            if name in ins:
                check_value(value, ins[name], f"{path}.{name} (input)")
    except ContractError as exc:
        raise RunError(f"stage {sid}: classical contract: {exc}", stage=sid) from exc
    inputs_json = {k: _jsonable(v) for k, v in inputs.items()}
    versions = environment_versions()
    try:
        point_params = []
        for pt in points:
            params = base
            for p_, v in zip(paths, pt, strict=True):
                params = set_path(params, p_, v)
            point_params.append(params)
    except SweepError as exc:
        raise RunError(f"sweep: {exc}", stage=sid) from exc
    for params in point_params[:1]:
        problems = impl.validate_params(params) if hasattr(impl, "validate_params") else []
        if problems:
            raise RunError(f"sweep: {path}: {problems[0]}", stage=sid)
    keys = [classical_point_key(entry, params, inputs_json, versions) for params in point_params]
    cache: PointCache | None = runner.config.point_cache
    checkpoint = (runner.config.checkpoints.get(sid) or {}).get("sweep") or {}
    done: dict[int, dict[str, Any]] = {int(i): r for i, r in (checkpoint.get("done") or {}).items()}
    resumed = len(done)
    hits = cache.get_many([k for i, k in enumerate(keys) if i not in done]) if cache is not None else {}
    cached = 0
    for i, k in enumerate(keys):
        if i not in done and k in hits:
            done[i] = {**hits[k], "cached": True}
            cached += 1
    total = len(points)
    if count_only:  # the cost preview: which points are new, without computing any
        return {"new": [i for i in range(total) if i not in done], "cached": cached, "total": total}
    runner.emit("phase", f"{sid}: {total - len(done)} of {total} points of {path} to compute", stage=sid, phase="simulating", node_types=[entry["type"]], nodes=[path])
    runner.emit("sweep_point", f"{sid}: {len(done)}/{total} points ({cached} from the cache, {resumed} from the checkpoint)", stage=sid, done=len(done), total=total, cached=cached)
    run_s = 0.0
    for i in range(total):
        if i in done:
            continue
        if runner._should_pause():
            runner._save_checkpoint(sid, {"sweep": {"done": done}})
            raise RunPaused(f"{sid}: paused after {len(done)} of {total} sweep points", stage=sid)
        t = time.perf_counter()
        try:
            # No field store for a sweep point: a point's frames could not be opened (a sweep record is not a frame set)
            # and hundreds of points would fill the org's storage; a node's own run stores them (field_metrics' picks).
            produced = impl.run_classical(ClassicalContext(node_id=path, params=point_params[i], inputs=inputs, load_table=runner.table_loader(path, sid), field_store=None, on_frame=None, sim_limits=runner.config.sim_limits))
            for name, value in produced.items():
                if name not in outs:
                    raise ContractError(f"{path} produced {name!r}, which its contract does not declare")
                check_value(value, outs[name], f"{path}.{name}")
        except ContractError as exc:
            raise RunError(f"stage {sid}: classical contract: {exc}", stage=sid) from exc
        except RunError:
            raise
        except Exception as exc:
            runner._save_checkpoint(sid, {"sweep": {"done": done}})
            raise RunError(f"stage {sid}: sweep point {i} ({dict(zip(order, points[i], strict=True))}) failed: {exc}", stage=sid) from exc
        ms = (time.perf_counter() - t) * 1000
        run_s += ms / 1000
        point = {"outputs": {name: plain(v) for name, v in produced.items()}, "elapsed_ms": round(ms, 2)}
        done[i] = point
        if cache is not None:
            cache.put_many({keys[i]: point})
        runner._save_checkpoint(sid, {"sweep": {"done": done}})
        runner.emit("sweep_point", f"{sid}: {len(done)}/{total} points", stage=sid, done=len(done), total=total, cached=cached)
    computed = total - cached - resumed
    from .runner import SWEEP_POINTS, SWEEP_RATE

    for source, count in (("computed", computed), ("cached", cached), ("resumed", resumed)):
        if count:
            SWEEP_POINTS.add(count, {"source": source, "backend": "classical"})
    if computed and run_s > 0:
        SWEEP_RATE.record(computed / run_s, {"backend": "classical"})
    return {
        "points": [{"index": i, "values": dict(zip(order, points[i], strict=True)), "key": keys[i], **done[i]} for i in range(total)],
        "total": total,
        "computed": computed,
        "cached": cached,
        "resumed": resumed,
        "run_ms": round(run_s * 1000, 2),
        "per_point_ms": round(run_s * 1000 / computed, 3) if computed else None,
    }


def run_classical_sweep_stage(runner: Runner, stage: dict[str, Any]) -> dict[str, Any]:
    """A run whose sweep (``RunConfig.sweep``) names a classical node's parameters."""
    from .runner import RunError

    sid = stage["id"]
    try:
        p = plan(runner.ir.data, runner.config.sweep or {})
    except SweepError as exc:
        raise RunError(f"sweep: {exc}", stage=sid) from exc
    path = p["node"]
    base = dict(runner.ir.data["nodes"][path].get("params") or {})
    res = run_classical_points(runner, stage, path, base, p["paths"], p["order"], p["points"])
    return {
        "id": sid,
        "engine": "classical",
        "node": path,
        "backend": "classical",
        "run_ms": res["run_ms"],
        "outputs": {},
        "metadata": {"sweep": True},
        "sweep": {
            "axes": [
                {"name": n, "node": path, "param": q, "values": list({json.dumps(pt[k], sort_keys=True): pt[k] for pt in p["points"]}.values())}
                for k, (n, q) in enumerate(zip(p["order"], p["paths"], strict=True))
            ],
            "points": [{**pt, "outputs": {f"{path}.{k}": v for k, v in pt["outputs"].items()}} for pt in res["points"]],
            "total": res["total"],
            "space": p["space"],
            "computed": res["computed"],
            "cached": res["cached"],
            "resumed": res["resumed"],
            "per_point_ms": res["per_point_ms"],
            "spec": runner.config.sweep,
        },
        "_keys": [],
    }


def run_param_sweep(runner: Runner, stage: dict[str, Any], path: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """A classical node with its own ``sweep`` parameter: run it once per point, inside the graph.

    Returns (each output port's sweep record, the sweep summary). The record of port ``p`` is
    ``{"kind": "qstudio.sweep/v1", "node", "port", "axes", "points": [{"index", "values", "value",
    "cached", "elapsed_ms"}], "total", "computed", "cached", "resumed"}``."""
    from .runner import RunError

    sid = stage["id"]
    entry = runner.ir.data["nodes"][path]
    params = dict(entry.get("params") or {})
    spec = params.pop("sweep")
    try:
        check_classical_node(runner.ir.data, path)
        if not isinstance(spec, dict) or "params" not in spec:
            raise SweepError(f"{path}: the sweep parameter needs params: {{name: {{list|grid|range|subsets}}}}")
        keep = spec.get("keep")
        if keep is not None and (not isinstance(keep, list) or not all(isinstance(k, str) for k in keep)):
            raise SweepError(f"{path}: sweep keep must be a list of field names of the output records")
        order, points, space = expand({k: v for k, v in spec.items() if k != "keep"}, classical=True)
    except SweepError as exc:
        raise RunError(f"sweep: {exc}", stage=sid) from exc
    res = run_classical_points(runner, stage, path, params, order, order, points)
    ports = [p["name"] for p in (entry.get("classical") or {}).get("outputs", [])]

    def kept(value: Any) -> Any:
        # ``keep``: only these fields of each point's record cross the boundary (the point cache holds them all).
        return {k: value[k] for k in keep if k in value} if keep is not None and isinstance(value, dict) else value

    records: dict[str, Any] = {}
    for port in ports:
        records[port] = {
            "kind": SWEEP_RECORD,
            "node": path,
            "port": port,
            "axes": order,
            "keep": keep,
            "points": [{"index": pt["index"], "values": pt["values"], "value": kept(pt["outputs"].get(port)), "cached": bool(pt.get("cached", False)), "elapsed_ms": pt.get("elapsed_ms")} for pt in res["points"]],
            "total": res["total"],
            "computed": res["computed"],
            "cached": res["cached"],
            "resumed": res["resumed"],
        }
    summary = {"axes": order, "total": res["total"], "space": space, "computed": res["computed"], "cached": res["cached"], "resumed": res["resumed"], "per_point_ms": res["per_point_ms"], "run_ms": res["run_ms"]}
    return records, summary


def is_sweep_record(value: Any) -> bool:
    return isinstance(value, dict) and value.get("kind") == SWEEP_RECORD and isinstance(value.get("points"), list)
