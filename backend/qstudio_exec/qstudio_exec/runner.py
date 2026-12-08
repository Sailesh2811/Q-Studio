"""Router + runner: execute IR stages in order across backends.

Each stage runs on the backend chosen by validation/routing. Classical outputs
are stored by ``(node, port)`` and handed to downstream stages through the IR's
bindings — these hand-offs are the execution boundaries, and each is logged.
"""

from __future__ import annotations

import hashlib
import json as _json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any

from qstudio_build import IR_SCHEMA, IRDocument, TargetSpec, get_build_factory
from qstudio_compile import Artifact, CompileError, CompileOptions, lower_assembled
from qstudio_nodes import Fragment, HybridContext, Registry, default_registry
from qstudio_nodes.assemble import AssembledStage, StageAssembler, node_inputs

from .base import Backend, ConditionSet, RawResult, get_backend

from opentelemetry import metrics, trace

_TRACER = trace.get_tracer("qstudio.exec")
_METER = metrics.get_meter("qstudio.exec")
_STAGE_MS = _METER.create_histogram("qstudio.stage.duration", unit="ms", description="Stage compile and execute time")
_LOOP_MS = _METER.create_histogram("qstudio.loop.iteration.duration", unit="ms", description="Time per variational-loop iteration (evaluations and optimizer step)")
_COMPILES = _METER.create_counter("qstudio.compile.cache", description="Stage compiles, by result: hit (served from the compile cache) or miss")
SWEEP_POINTS = _METER.create_counter("qstudio.sweep.points", description="Sweep points, by source: computed, cached or resumed")
SWEEP_RATE = _METER.create_histogram("qstudio.sweep.points_per_second", unit="1/s", description="Computed sweep points per second of simulation, per sweep")

Event = dict[str, Any]
EventSink = Callable[[Event], None]


@dataclass
class RunConfig:
    #: Backends in preference order; routing picks the first that fits a stage.
    backends: list[str] = field(default_factory=lambda: ["menos"])
    #: Per-backend condition overrides: backend name -> partial ConditionSet dict.
    conditions: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Force a stage onto a backend: stage id -> backend name.
    stage_backends: dict[str, str] = field(default_factory=dict)
    #: Secrets for backends that need them (an org's IBM token, ...). Injected
    #: at execution; never stored with the run or put on a queue.
    credentials: dict[str, str] = field(default_factory=dict, repr=False, compare=False)
    #: Widest circuit a simulator may run (the org's plan). Set at execution, never stored.
    max_sim_qubits: int | None = field(default=None, repr=False, compare=False)
    #: The org's simulation perks (``{"plan", "sim_grid_cells", "sim_max_steps", "sim_frames_stored"}``,
    #: PLAN.md §18); physics nodes narrow the server caps with them. Set at execution, never stored.
    sim_limits: dict[str, Any] | None = field(default=None, repr=False, compare=False)
    #: Batteries per simulator-second, for a loop's battery cap (None = no metering).
    sim_battery_rate: float | None = field(default=None, repr=False, compare=False)
    #: Loop checkpoints to resume from: stage id -> optimizer state. Set at execution.
    checkpoints: dict[str, dict[str, Any]] = field(default_factory=dict, repr=False, compare=False)
    #: A parameter sweep of one circuit stage (qstudio_exec.sweep): {params, sample}.
    sweep: dict[str, Any] | None = None
    #: Where computed sweep points are kept between sweeps (per org). Set at execution.
    point_cache: Any = field(default=None, repr=False, compare=False)
    #: Run only up to the stage holding this node (a graph node path; a
    #: composite path means its last stage). The notebook's "run this cell".
    stop_after: str | None = None
    #: Finished stages by content (``stage_cache_key``), so a later run reuses
    #: an unchanged upstream stage. ``get(key)`` / ``put(key, entry)``; set at execution.
    stage_cache: Any = field(default=None, repr=False, compare=False)
    #: False when the user asked to recompute everything (``no_cache``).
    reuse_stages: bool = True
    #: ``load_table(table_sha256) -> pyarrow.Table``: dataset rows for Table edges
    #: (the org's dataset store). Set at execution, never stored.
    load_table: Any = field(default=None, repr=False, compare=False)
    #: ``describe_table(table_sha256) -> (name, bytes)`` for progress reports; set at execution.
    describe_table: Any = field(default=None, repr=False, compare=False)
    #: Where physics nodes store frames and fields (``qstudio_physics.frames.FieldStore``): the org's
    #: artifact blobs in the API. None: a memory store that lives as long as the runner. Never stored.
    field_store: Any = field(default=None, repr=False, compare=False)
    #: The server's side of real-hardware jobs (``hardware.HardwareControl``: caps, kill switches, job records,
    #: the result deadline). None: a control with no caps (cancellation and the deadline still apply). Never stored.
    hardware: Any = field(default=None, repr=False, compare=False)


def _takes_progress(fn: Any) -> bool:
    """Whether a table loader accepts a progress callback (the platform's does; test loaders may not)."""
    import inspect

    try:
        return len(inspect.signature(fn).parameters) >= 2
    except (TypeError, ValueError):
        return False


def stage_bindings(ir_data: dict[str, Any], assembled: AssembledStage) -> dict[str, list[float]]:
    """Values for any unbound symbolic parameters (node bindings and Params inputs)."""
    out: dict[str, list[float]] = {}
    for path, ctx in assembled.contexts.items():
        entry = ir_data["nodes"][path]
        for name, values in entry["params"].get("bindings", {}).items():
            out[name] = list(values)
        for port, v in ctx.inputs.items():
            if isinstance(v, dict) and "values" in v:
                out[port] = list(v["values"])
            elif isinstance(v, list) and v and all(isinstance(x, int | float) for x in v):
                out[port] = [float(x) for x in v]
    return out


def values_from_result(result: dict[str, Any] | None) -> dict[tuple[str, str], Any]:
    """Stage outputs of a stored run, keyed (node, port) as the runner keeps them."""
    values: dict[tuple[str, str], Any] = {}
    for stage in (result or {}).get("stages", []):
        for key, value in (stage.get("outputs") or {}).items():
            node, _, port = key.rpartition(".")
            if isinstance(value, dict) and set(value) == {"fragment"}:
                value = Fragment.from_json(value["fragment"])
            values[(node, port)] = value
    return values


#: Larger stage results (big statevectors) are recomputed rather than cached.
STAGE_CACHE_MAX_BYTES = 2_000_000
#: ``frame`` events (PLAN.md §13): at most this many per second per stage, plus the final notice.
FRAME_EVENTS_PER_SECOND = 2


def field_refs(value: Any) -> list[dict[str, Any]]:
    """Stored field references (``qstudio.field-ref/v1``) in a value."""
    from qstudio_physics.frames import is_field_ref

    if is_field_ref(value):
        return [value] if value.get("stored") else []
    if isinstance(value, dict):
        return [r for v in value.values() for r in field_refs(v)]
    if isinstance(value, list):
        return [r for v in value for r in field_refs(v)]
    return []


def ref_shas(ref: dict[str, Any]) -> list[str]:
    """Every stored file a field reference names: its manifest and the files it lists."""
    return [str(ref["manifest_sha256"]), *(str(f["sha256"]) for f in (ref.get("files") or {}).values())]


def stage_after(ir_data: dict[str, Any], node: str) -> str | None:
    """The id of the stage after the last one holding ``node`` (or a node
    inside composite ``node``): ``stop_before`` for "run up to this node".
    None when that is the last stage."""
    stages = ir_data["stages"]

    def holds(stage: dict[str, Any]) -> bool:
        # A node used as a gate (an oracle) runs inside the stage that calls it.
        paths = [*stage["nodes"], *(p for p in stage.get("subroutines") or [] if isinstance(p, str))]
        return any(p == node or p.startswith(node + "/") for p in paths)

    last = max((i for i, st in enumerate(stages) if holds(st)), default=None)
    if last is None:
        if node in ir_data["nodes"] or any(p.startswith(node + "/") for p in ir_data["nodes"]):
            return None  # in no stage at all: run everything
        raise RunError(f"no node {node!r} in this graph to run up to")
    return stages[last + 1]["id"] if last + 1 < len(stages) else None


def stage_cache_key(ir_data: dict[str, Any], stage: dict[str, Any], inputs: list[Any], backend: str | None, conditions: dict[str, Any] | None) -> str:
    """What decides a stage's outcome, and nothing downstream of it: the stage
    without its id (ids shift when the graph grows), its nodes' IR entries and
    the edges among them, the values flowing in, the backend, its conditions
    (with the seed) and the package versions."""
    paths = set(stage["nodes"])
    for sub in stage.get("subroutines") or []:
        if isinstance(sub, str):
            paths.add(sub)
        elif isinstance(sub, dict):
            paths.update(p for p in sub.get("nodes", []) if isinstance(p, str))
    shape = {k: v for k, v in stage.items() if k not in ("id", "depends_on")}
    shape["inputs"] = [{k: v for k, v in i.items() if k != "from"} | {"from": {k: v for k, v in i["from"].items() if k != "stage"}} for i in stage["inputs"]]
    material = {
        "stage": shape,
        "nodes": {p: ir_data["nodes"][p] for p in sorted(paths) if p in ir_data["nodes"]},
        "edges": [e for e in ir_data.get("edges", []) if e["from"]["node"] in paths and e["to"]["node"] in paths],
        "inputs": inputs,
        "backend": backend,
        "conditions": conditions,
        "versions": environment_versions(),
    }
    text = _json.dumps(material, sort_keys=True, separators=(",", ":"), default=str)
    return "sha256:" + hashlib.sha256(text.encode()).hexdigest()


class RunError(RuntimeError):
    def __init__(self, message: str, stage: str | None = None) -> None:
        super().__init__(message)
        self.stage = stage


class RunCancelled(RunError):
    """Raised at the next event after a run was asked to stop."""


class RunPaused(RunError):
    """Raised at the next loop iteration after a run was asked to pause (its checkpoint is saved)."""


class StageLoop:
    """The runner's side of a variational loop (``optimizers.LoopControl``).

    Streams iterations (at most ~10 events a second, plus the first and the
    last), checkpoints through the run service, stops on pause or cancel
    after saving a checkpoint, and enforces the node's battery cap from live
    simulator time. Iterations are real: one per optimizer step.
    """

    def __init__(self, runner: Runner, sid: str, params: dict[str, Any], backend: Backend) -> None:
        self.runner, self.sid, self.backend = runner, sid, backend
        self.max_iters = int(params.get("max_iters", 150))
        self.battery_cap = float(params["battery_cap"]) if params.get("battery_cap") is not None else None
        self.started = time.perf_counter()
        self.last_emit = 0.0
        self.last_iteration = self.started
        self.last_emitted_i: int | None = None
        self.last_emitted_event: dict[str, Any] | None = None
        self.saved: dict[str, Any] | None = None
        #: A node may set its latest per-iteration metrics here (e.g. a classifier's
        #: batch accuracy); they ride on the next iteration event.
        self.metrics: dict[str, float] | None = None

    def _drained(self) -> float | None:
        rate = self.runner.config.sim_battery_rate
        if rate is None or self.backend.kind != "simulator":
            return None
        return (time.perf_counter() - self.started) * rate

    def iteration(self, i: int, value: float, x: Any, best: float, state: Callable[[], dict[str, Any]], final: bool = False) -> None:
        r = self.runner
        paused_requested = r._should_pause()
        cancelled_requested = r._should_cancel()
        if paused_requested or cancelled_requested:
            self.checkpoint(state())
            if paused_requested:
                raise RunPaused(f"paused at iteration {i} of stage {self.sid}", self.sid)
            raise RunCancelled(f"cancelled at iteration {i} of stage {self.sid}", self.sid)
        now = time.perf_counter()
        _LOOP_MS.record((now - self.last_iteration) * 1000, {"backend": self.backend.name})
        self.last_iteration = now
        if not (final or i == 1 or now - self.last_emit >= 0.1):
            return
        if final and self.last_emitted_i == i and self.last_emitted_event is not None:
            self.last_emitted_event["final"] = True
            self.last_emitted_event["best"] = best
            self.last_emitted_event["value"] = value
            return
        self.last_emit = now
        self.last_emitted_i = i
        drained = self._drained()
        self.last_emitted_event = r.emit(
            "iteration",
            f"{self.sid}: iteration {i}: {value:.6f} (best {best:.6f})",
            stage=self.sid,
            i=i,
            max_iters=self.max_iters,
            value=value,
            best=best,
            param_norm=float(sum(float(v) ** 2 for v in x) ** 0.5),
            elapsed_ms=round((now - self.started) * 1000, 1),
            drained_estimate=round(drained, 6) if drained is not None else None,
            final=final,
            **({"metrics": dict(self.metrics)} if self.metrics else {}),
        )

    def checkpoint(self, state: dict[str, Any]) -> None:
        self.saved = state
        r = self.runner
        if r._on_checkpoint:
            r._on_checkpoint(self.sid, state)

    def restored(self) -> dict[str, Any] | None:
        return self.runner.config.checkpoints.get(self.sid)

    def over_budget(self) -> str | None:
        drained = self._drained()
        if self.battery_cap is not None and drained is not None and drained >= self.battery_cap:
            return "battery_cap"
        return None


def _jsonable(v: Any) -> Any:
    if isinstance(v, Fragment):
        return {"fragment": v.to_json()}
    if hasattr(v, "descriptor"):
        # A Table by reference: its descriptor names the data exactly (content hash, split, steps).
        return v.descriptor()
    return v


class Runner:
    def __init__(
        self,
        ir: IRDocument,
        config: RunConfig,
        emit: EventSink | None = None,
        registry: Registry | None = None,
        should_cancel: Callable[[], bool] | None = None,
        meter: Callable[[dict[str, Any], Backend | None, dict[str, Any] | None], dict[str, Any] | None] | None = None,
        should_pause: Callable[[], bool] | None = None,
        on_checkpoint: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        # A stored run may carry an older IR: bring it to the current schema (migrate.upgrade_ir).
        if ir.data.get("schema") != IR_SCHEMA:
            from qstudio_build.migrate import upgrade_ir

            ir = IRDocument(upgrade_ir(ir.data))
        self.ir = ir
        self.config = config
        self.registry = registry or default_registry()
        self._emit = emit or (lambda e: None)
        self._should_cancel = should_cancel or (lambda: False)
        self._should_pause = should_pause or (lambda: False)
        self._on_checkpoint = on_checkpoint
        #: Called with each finished stage, its backend and that backend's usage; may return an event.
        self._meter = meter
        self._t0 = time.perf_counter()
        self.backends: dict[str, Backend] = {name: get_backend(name) for name in dict.fromkeys([*config.backends, *config.stage_backends.values()])}
        for backend in self.backends.values():
            configure = getattr(backend, "configure", None)
            if configure is not None:
                configure(config.credentials)
        from .hardware import HardwareControl

        #: Every QPU job of this run goes through it (caps, kill switches, job records, deadline, cancel at the provider).
        self.hardware: HardwareControl = config.hardware if config.hardware is not None else HardwareControl()
        self.hardware.should_cancel = self._should_cancel
        for backend in self.backends.values():
            attach = getattr(backend, "attach_hardware", None)
            if attach is not None:
                attach(self.hardware)
        self.values: dict[tuple[str, str], Any] = {}
        if config.field_store is None:
            from qstudio_physics.frames import MemoryFieldStore

            self.field_store: Any = MemoryFieldStore()
        else:
            self.field_store = config.field_store

    # -- events -----------------------------------------------------------------
    def frame_notifier(self, path: str, sid: str) -> Any:
        """``on_frame`` for one node: small ``frame`` events (never arrays), at most
        ``FRAME_EVENTS_PER_SECOND`` a second; each one is also a cancellation point."""
        last = [-1.0]
        gap = 1.0 / FRAME_EVENTS_PER_SECOND

        def notify(kept: int, step: int, t_physical: float | None) -> None:
            now = time.perf_counter()
            if now - last[0] < gap:
                return
            last[0] = now
            self.emit("frame", f"{sid}: {path} recorded a frame at step {step} ({kept} kept)", stage=sid, node=path, step=step, t_physical=t_physical, frames=kept)

        return notify

    def table_loader(self, path: str, sid: str) -> Any:
        """``load_table`` for one node, reporting each table's first load as ``progress`` events.

        The bytes are real: the table's stored size, and (for a blob fetched
        from object storage) how much of it has arrived. A table already
        loaded in this run is not reported again.
        """
        load = self.config.load_table
        if load is None:
            return None
        loaded: set[str] = self.__dict__.setdefault("_tables_reported", set())

        def tracked(sha: str) -> Any:
            if sha in loaded:
                return load(sha)
            loaded.add(sha)
            name, total = (self.config.describe_table(sha) if self.config.describe_table else (None, None)) or (None, None)
            label = name or f"table {sha[:12]}"
            fields = {"stage": sid, "node": path, "name": label, "unit": "bytes", "total": total}
            self.emit("progress", f"Loading {label}", done=0, **fields)
            last = [0.0]

            def report(done: int, size: int | None) -> None:
                now = time.perf_counter()
                if now - last[0] >= 0.2:  # at most five a second
                    last[0] = now
                    self.emit("progress", f"Loading {label}", done=done, **{**fields, "total": size or total})

            table = load(sha, report) if _takes_progress(load) else load(sha)
            self.emit("progress", f"Loaded {label}", done=total, final=True, **fields)
            return table

        return tracked

    def emit(self, type_: str, message: str, **extra: Any) -> dict[str, Any]:
        # Every event is a cancellation point (training loops log as they go).
        if self._should_cancel():
            raise RunCancelled("cancelled on request")
        evt = {"t": round(time.perf_counter() - self._t0, 4), "type": type_, "message": message, **extra}
        self._emit(evt)
        return evt

    def conditions(self, backend: Backend) -> ConditionSet:
        cond = backend.requirements()
        for k, v in self.config.conditions.get(backend.name, {}).items():
            if not hasattr(cond, k):
                raise RunError(f"unknown condition {k!r} for backend {backend.name}")
            setattr(cond, k, v)
        return cond

    # -- routing ----------------------------------------------------------------
    def route(self) -> dict[str, str]:
        targets: list[TargetSpec] = []
        for name in self.config.backends:
            b = self.backends[name]
            t = b.target()
            max_q = min(t.max_qubits, self.conditions(b).max_qubits)
            targets.append(TargetSpec(t.name, t.kind, max_q, t.basis_gates, t.coupling_map, t.supports_statevector, t.supports_mid_circuit_measure, t.available, t.unavailable_reason))
        report = get_build_factory().validate(self.ir, targets)
        for w in report.warnings:
            # An "info" diagnostic (a stage built from an earlier result) is a note in the log, not a warning.
            self.emit("log" if w.severity == "info" else "warning", w.message, node=w.node)
        if not report.ok:
            raise RunError("; ".join(e.message for e in report.errors))
        routes = dict(report.routes)
        routes.update(self.config.stage_backends)
        return routes

    # -- execution ----------------------------------------------------------------
    def run(self, stop_before: str | None = None) -> dict[str, Any]:
        """Run every stage in order (or only those before ``stop_before``)."""
        if stop_before is None and self.config.stop_after:
            stop_before = stage_after(self.ir.data, self.config.stop_after)
        self.emit("run_start", f"IR {self.ir.content_hash[:19]}… · {len(self.ir.stages)} stage(s)", ir_hash=self.ir.content_hash)
        routes = self.route()
        stage_results: list[dict[str, Any]] = []
        run_span = _TRACER.start_span("qstudio.run", attributes={"qstudio.ir_hash": self.ir.content_hash, "qstudio.stages": len(self.ir.stages)})
        try:
            stage_results = self._run_stages(routes, stop_before)
        finally:
            run_span.end()

        terminals = []
        for term in self.ir.data["terminals"]:
            key = (term["node"], term["port"])
            terminals.append({**term, "value": _jsonable(self.values.get(key))})
        self.emit("run_end", "run complete")
        return {"ir_hash": self.ir.content_hash, "routes": routes, "stages": stage_results, "results": terminals}

    def _save_checkpoint(self, sid: str, state: dict[str, Any]) -> None:
        if self._on_checkpoint:
            self._on_checkpoint(sid, state)

    def partial(self) -> dict[str, Any]:
        """What a run that stopped early had finished: its completed stages and the outputs produced so far."""
        terminals = []
        for term in self.ir.data["terminals"]:
            key = (term["node"], term["port"])
            if key in self.values:
                terminals.append({**term, "value": _jsonable(self.values[key])})
        return {"ir_hash": self.ir.content_hash, "routes": getattr(self, "_routes", {}), "stages": list(getattr(self, "completed_stages", [])), "results": terminals, "partial": True}

    def _run_stages(self, routes: dict[str, str], stop_before: str | None) -> list[dict[str, Any]]:
        stage_results: list[dict[str, Any]] = []
        # The same list, kept on the runner, so a run that stops early can still report what finished.
        self.completed_stages = stage_results
        self._routes = routes
        swept = None
        if self.config.sweep:
            from .sweep import SweepError, plan

            try:  # checked before any stage runs
                swept = plan(self.ir.data, self.config.sweep)["stage"]["id"]
            except SweepError as exc:
                raise RunError(f"sweep: {exc}") from exc
        for stage in self.ir.stages:
            sid = stage["id"]
            if sid == stop_before:
                break
            for inp in stage["inputs"]:
                src = inp["from"]
                self.emit(
                    "boundary",
                    f"{src['stage']}:{src['node']}.{src['port']} → {sid}:{inp['node']}.{inp['port']} ({inp['kind']})",
                    stage=sid,
                    kind=inp["kind"],
                )
            backend = self.backends[routes[sid]] if sid in routes else None
            cache_key = None if sid == swept or sid in self.config.checkpoints else self._stage_cache_key(stage, backend)
            cached = self._cached_stage(stage, backend, cache_key)
            if cached is not None:
                stage_results.append(cached)
                continue
            self.emit("stage_start", f"{sid} [{stage['engine']}] {', '.join(stage['nodes'])}" + (f" on {backend.name}" if backend else ""), stage=sid, nodes=list(stage["nodes"]))
            self.hardware.stage = sid
            t = time.perf_counter()
            span = _TRACER.start_span("qstudio.stage", attributes={"qstudio.stage": sid, "qstudio.engine": stage["engine"], "qstudio.backend": backend.name if backend else "classical"})
            try:
                if sid == swept:
                    from .sweep import run_sweep_stage

                    result = run_sweep_stage(self, stage, backend)
                elif stage["engine"] == "quantum":
                    assert backend is not None
                    result = self.run_quantum(stage, backend)
                elif stage["engine"] == "hybrid":
                    assert backend is not None
                    result = self.run_hybrid(stage, backend)
                else:
                    result = self.run_classical(stage)
            except RunError as exc:
                span.end()
                self._meter_stopped(stage, backend, t, exc)
                raise
            except Exception as exc:
                span.end()
                self._meter_stopped(stage, backend, t, exc)
                if stage_results and stage_results[-1].get("failed") and stage_results[-1]["id"] == sid:
                    stage_results[-1]["elapsed_ms"] = round((time.perf_counter() - t) * 1000, 2)
                self.emit("error", f"{sid}: {exc}", stage=sid)
                raise RunError(f"stage {sid} failed: {exc}", stage=sid) from exc
            result["elapsed_ms"] = round((time.perf_counter() - t) * 1000, 2)
            for phase in ("compile_ms", "run_ms"):
                if phase in result:
                    span.set_attribute(f"qstudio.{phase}", result[phase])
                    _STAGE_MS.record(result[phase], {"phase": phase.removesuffix("_ms"), "backend": result.get("backend", "")})
            span.end()
            self.emit("stage_end", f"{sid} done in {result['elapsed_ms']} ms", stage=sid, outputs=sorted(f"{n}.{p}" for n, p in result.get("_keys", [])))
            result.pop("_keys", None)
            take = getattr(backend, "take_usage", None)
            usage = take() if take is not None else None
            if usage:
                result["usage"] = usage
            if self._meter is not None:
                event = self._meter(result, backend, usage)
                if event is not None:
                    self._emit({"t": round(time.perf_counter() - self._t0, 4), **event})
            self._store_stage(stage, cache_key, result)
            stage_results.append(result)
        return stage_results

    def _meter_stopped(self, stage: dict[str, Any], backend: Backend | None, t: float, exc: BaseException) -> None:
        """A stage that failed, was cancelled or paused still charges the vendor work it did (BT-02): its
        backend's usage so far is metered as a partial stage, an append-only ledger row like any other.
        Simulator stages are not charged when they fail (as before); only billed QPU work is."""
        take = getattr(backend, "take_usage", None)
        usage = take() if take is not None else None
        if not usage:
            return
        outcome = "paused" if isinstance(exc, RunPaused) else "cancelled" if isinstance(exc, RunCancelled) else "failed"
        partial = {
            "id": stage["id"], "engine": stage["engine"], "backend": backend.name if backend else None, "failed": outcome == "failed",
            "partial": True, "outcome": outcome, "error": str(exc)[:500], "usage": usage, "elapsed_ms": round((time.perf_counter() - t) * 1000, 2),
        }
        if self._meter is None:
            return
        try:
            event = self._meter(partial, backend, usage)
        except Exception as meter_exc:  # noqa: BLE001 - metering must never hide why the stage stopped
            import logging

            logging.getLogger("qstudio.exec").error("partial stage could not be metered: %s", meter_exc, extra={"stage": stage["id"]})
            return
        if event is not None:
            self._emit({"t": round(time.perf_counter() - self._t0, 4), **event})

    # -- the stage cache ----------------------------------------------------------------
    def _stage_cache_key(self, stage: dict[str, Any], backend: Backend | None) -> str | None:
        """None when the stage must not be cached: no cache, hardware, no seed, or a
        classical node whose contract says it is not deterministic (its outputs may
        differ for the same inputs, so a stored result would not stand for a rerun)."""
        if self.config.stage_cache is None or not self.config.reuse_stages:
            return None
        if not self._deterministic(stage):
            return None
        if backend is None:
            cond_json: dict[str, Any] | None = None
        else:
            if backend.kind != "simulator":
                return None
            cond = self.conditions(backend)
            if cond.seed is None:
                return None
            cond_json = cond.to_json()
        try:
            inputs = [_jsonable(self.values[(i["from"]["node"], i["from"]["port"])]) for i in stage["inputs"]]
        except KeyError:
            return None
        return stage_cache_key(self.ir.data, stage, inputs, backend.name if backend else None, cond_json)

    def _deterministic(self, stage: dict[str, Any]) -> bool:
        """False when any node of the stage has a classical contract with ``deterministic: false``
        (docs/CLASSICAL_CONTRACT.md: only deterministic stages are served from the result cache)."""
        nodes = self.ir.data["nodes"]
        for path in stage["nodes"]:
            contract = (nodes.get(path) or {}).get("classical")
            if contract is not None and not contract.get("deterministic", False):
                return False
        return True

    def _cached_stage(self, stage: dict[str, Any], backend: Backend | None, key: str | None) -> dict[str, Any] | None:
        if key is None:
            return None
        entry = self.config.stage_cache.get(key)
        if not entry:
            return None
        sid = stage["id"]
        missing = [sha for _, _, value in entry["values"] for ref in field_refs(value) for sha in ref_shas(ref) if not self.field_store.exists(sha)]
        if missing:
            # The stored fields were deleted (retention, or by hand): recompute rather than hand on a dangling reference.
            self.emit("log", f"{sid}: not reused from the stage cache: {len(missing)} stored field file(s) it references no longer exist", stage=sid)
            return None
        self.emit("stage_start", f"{sid} [{stage['engine']}] {', '.join(stage['nodes'])}" + (f" on {backend.name}" if backend else ""), stage=sid, nodes=list(stage["nodes"]))
        for node, port, value in entry["values"]:
            if isinstance(value, dict) and set(value) == {"fragment"}:
                value = Fragment.from_json(value["fragment"])
            self.values[(node, port)] = value
        self.emit("cache_hit", f"{sid}: unchanged since an earlier run (same nodes, inputs, conditions, seed and versions); its results are reused, nothing was recomputed", stage=sid, drained=0)
        result = {**entry["result"], "id": sid, "cached": True, "elapsed_ms": 0.0}
        self.emit("stage_end", f"{sid} reused from the stage cache", stage=sid, outputs=sorted(f"{n}.{p}" for n, p, _ in entry["values"]))
        return result

    def _store_stage(self, stage: dict[str, Any], key: str | None, result: dict[str, Any]) -> None:
        if key is None:
            return
        nodes = set(stage["nodes"])
        values = [[n, p, _jsonable(v)] for (n, p), v in self.values.items() if n in nodes]
        entry = {"result": {k: v for k, v in result.items() if k != "usage"}, "values": values}
        try:
            text = _json.dumps(entry, separators=(",", ":"))
        except (TypeError, ValueError):
            return  # a value with no JSON form: not reusable
        if len(text) <= STAGE_CACHE_MAX_BYTES:
            self.config.stage_cache.put(key, entry)

    def _check_width(self, backend: Backend, qubits: int, sid: str) -> None:
        limit = self.config.max_sim_qubits
        if limit is not None and backend.kind == "simulator" and qubits > limit:
            raise RunError(f"stage {sid} needs {qubits} qubits; your plan simulates up to {limit}", stage=sid)

    def _bindings(self, stage: dict[str, Any], assembled: AssembledStage) -> dict[str, list[float]]:
        return stage_bindings(self.ir.data, assembled)

    def _check_assertions(self, stage: dict[str, Any], assembled: AssembledStage, bindings: dict[str, list[float]], backend: Backend) -> list[dict[str, Any]]:
        """Evaluate the stage's assertion nodes on the exact state where each sits; fail the run if one does not hold."""
        frag = assembled.fragment
        marks = [(i, op) for i, op in enumerate(frag.ops) if op["op"] == "barrier" and op.get("assert")]
        nested = any(op.get("assert") for sub in frag.subs.values() for op in sub.ops)
        if nested:
            raise RunError(f"stage {stage['id']}: assertion nodes inside a composite are not supported; place them at the top level", stage=stage["id"])
        if not marks:
            return []
        from qiskit.quantum_info import Statevector

        from qstudio_compile.qiskit_adapter import fragment_to_circuit
        from qstudio_verify import check_assertion

        from .aer import bind

        sid = stage["id"]
        self.emit("phase", f"{sid}: checking {len(marks)} assertion(s) on an exact simulation", stage=sid, phase="verifying")
        results = []
        for i, op in marks:
            spec = op["assert"]
            node = spec.get("node", "?")
            before = [o for o in frag.ops[:i] if o["op"] != "barrier"]
            if any(o["op"] in ("measure", "reset", "if") for o in before):
                raise RunError(f"assertion {node}: it comes after a measurement, reset or conditional, where the qubits no longer have a single state to check; move it earlier", stage=sid)
            if frag.num_qubits > 20:
                raise RunError(f"assertion {node}: the circuit has {frag.num_qubits} qubits; assertions are checked on an exact state, up to 20 qubits", stage=sid)
            prefix = Fragment(frag.num_qubits, ops=before, symbols=dict(frag.symbols), subs=dict(frag.subs))
            qc, _ = fragment_to_circuit(prefix, [])
            state = Statevector(bind(qc, bindings))
            local = [int(q) for q in spec.get("qubits") or range(len(op["q"]))]
            try:
                result = check_assertion({**spec, "qubits": [op["q"][q] for q in local]}, state)
            except (ValueError, IndexError) as exc:
                raise RunError(f"assertion {node}: {exc}", stage=sid) from exc
            result = {"node": node, "check": spec["check"], **result}
            if backend.kind == "qpu":
                result["note"] = f"checked on an exact simulation before running on {backend.name}"
            results.append(result)
            self.emit("assertion", f"{node}: {'holds' if result['passed'] else 'FAILED'}: {result['message']}", stage=sid, node=node, passed=result["passed"])
            if not result["passed"]:
                raise RunError(f"assertion {node} failed: {result['message']}", stage=sid)
        return results

    def run_quantum(self, stage: dict[str, Any], backend: Backend) -> dict[str, Any]:
        sid = stage["id"]
        cond = self.conditions(backend)
        t = time.perf_counter()
        self.emit("phase", f"{sid}: compiling", stage=sid, phase="compiling")
        assembled = StageAssembler(self.ir.data, self.registry).assemble(stage, self.values)
        options = stage_options(backend.compile_options(cond), stage)
        if _routes(options):
            routed: list[bool] = []

            def on_pass(name: str) -> None:
                if not routed and name in ROUTING_PASSES:
                    routed.append(True)
                    self.emit("phase", f"{sid}: mapping qubits to the device ({name})", stage=sid, phase="routing")

            options.on_pass = on_pass
        artifact = _lower(sid, assembled, backend, options)
        compile_ms = round((time.perf_counter() - t) * 1000, 2)
        self._check_width(backend, artifact.num_qubits, sid)
        self.emit("compiled", f"{sid}: {artifact.sdk} · {artifact.num_qubits} qubits · depth {artifact.depth}", stage=sid)
        bindings = self._bindings(stage, assembled)
        check = compile_check(artifact, bindings, cond.seed)
        if check["passed"] is False:
            raise RunError(f"stage {sid}: compiling changed what the circuit does ({check.get('reason')}); not run", stage=sid)
        assertions = self._check_assertions(stage, assembled, bindings, backend)
        types = sorted({self.ir.data["nodes"][path]["type"] for path in stage["nodes"]})
        self.emit("phase", f"{sid}: simulating on {backend.name}" if backend.kind == "simulator" else f"{sid}: running on {backend.name}", stage=sid, phase="simulating", node_types=types, nodes=list(stage["nodes"]), backend=backend.name)
        t = time.perf_counter()
        raw: RawResult = backend.run(artifact, cond, bindings)
        run_ms = round((time.perf_counter() - t) * 1000, 2)
        if raw.metadata.get("fallback_reason"):
            self.emit("engine_fallback", raw.metadata["fallback_reason"] + " It ran on Aer instead.", stage=sid, engine="aer", backend=backend.name)
        if raw.counts:
            self.emit("phase", f"{sid}: reading measurement results", stage=sid, phase="measuring")

        keys: list[tuple[str, str]] = []
        by_node: dict[str, dict[str, dict[str, int]]] = {}
        for g, counts in raw.counts.items():
            node, local = artifact.creg_owner[g]
            by_node.setdefault(node, {})[local] = counts
        outputs: dict[str, Any] = {}
        for path in stage["nodes"]:
            impl = self.registry.get(self.ir.data["nodes"][path]["type"])
            produced = impl.postprocess(assembled.contexts[path], by_node.get(path, {}))
            for port, value in produced.items():
                self.values[(path, port)] = value
                outputs[f"{path}.{port}"] = _jsonable(value)
                keys.append((path, port))
        return {
            "id": sid,
            "engine": "quantum",
            "backend": backend.name,
            "sdk": artifact.sdk,
            "conditions": cond.to_json(),
            "artifact": artifact.to_json(),
            "compile_ms": compile_ms,
            "run_ms": run_ms,
            "transpile_check": check,
            "assertions": assertions,
            "outputs": outputs,
            "probabilities": raw.probabilities,
            "metadata": raw.metadata,
            "_keys": keys,
        }

    def run_hybrid(self, stage: dict[str, Any], backend: Backend) -> dict[str, Any]:
        sid = stage["id"]
        path = stage["nodes"][0]
        entry = self.ir.data["nodes"][path]
        impl = self.registry.get(entry["type"])
        cond = self.conditions(backend)
        assembler = StageAssembler(self.ir.data, self.registry)
        memo: dict[str, Fragment] = {}
        inputs = node_inputs(stage, path, self.values)
        operands: dict[str, Fragment] = {}
        for slot, ref in entry.get("operands", {}).items():
            if "sub" in ref:
                operands[slot] = assembler.subroutine(stage, ref["sub"], self.values, memo)
            else:
                v = inputs.pop(slot)
                operands[slot] = v if isinstance(v, Fragment) else Fragment.from_json(v)
        compiled: dict[int, tuple[Fragment, Artifact]] = {}
        checks: list[dict[str, Any]] = []
        calls = {"evaluate": 0, "sample": 0}
        types = sorted({self.ir.data["nodes"][p]["type"] for p in stage["nodes"]})
        self.emit("phase", f"{sid}: evaluating circuits on {backend.name}", stage=sid, phase="simulating", node_types=types, nodes=list(stage["nodes"]), backend=backend.name)

        def lower(frag: Fragment) -> Artifact:
            # Keyed by identity; the fragment is kept alive in the cache so its
            # id cannot be reused by a different fragment during this stage.
            hit = compiled.get(id(frag))
            if hit is None or hit[0] is not frag:
                hit = (frag, _lower(sid, AssembledStage(frag), backend, stage_options(backend.compile_options(cond), stage)))
                self._check_width(backend, hit[1].num_qubits, sid)
                # Checked once per compile, at seeded random parameter values (the loop binds others).
                check = compile_check(hit[1], None, cond.seed)
                checks.append(check)
                if check["passed"] is False:
                    raise RunError(f"stage {sid}: compiling changed what the circuit does ({check.get('reason')})", stage=sid)
                compiled[id(frag)] = hit
            return hit[1]

        def evaluate(frag: Fragment, bindings: dict[str, list[float]], observables: list[str]) -> list[float]:
            calls["evaluate"] += 1
            return backend.expectation(lower(frag), observables, bindings, cond)

        def sample(frag: Fragment, bindings: dict[str, list[float]], shots: int | None = None, seed_offset: int | None = None) -> dict[str, int]:
            calls["sample"] += 1
            c = ConditionSet(**{**cond.to_json(), "shots": shots or cond.shots})
            if seed_offset and c.seed is not None:
                # A node that needs independent rounds (e.g. amplitude estimation without QPE) asks for a fresh,
                # still reproducible random stream per circuit; without it every call reuses the stage's seed.
                c = ConditionSet(**{**c.to_json(), "seed": int(c.seed) + int(seed_offset)})
            raw = backend.run(lower(frag), c, bindings)
            merged: dict[str, int] = {}
            for counts in raw.counts.values():
                for k, v in counts.items():
                    merged[k] = merged.get(k, 0) + v
            return merged

        ctx = HybridContext(
            node_id=path,
            params=dict(entry["params"]),
            operands=operands,
            inputs=inputs,
            evaluate=evaluate,
            sample=sample,
            log=lambda msg: self.emit("log", f"{sid}: {msg}", stage=sid),
            seed=cond.seed,
            control=StageLoop(self, sid, dict(entry["params"]), backend),
            load_table=self.table_loader(path, sid),
        )
        session = getattr(backend, "loop_session", None)
        if session is not None:
            # Hardware: the whole loop runs inside one runtime session.
            with session():
                produced = impl.run_hybrid(ctx)
        else:
            produced = impl.run_hybrid(ctx)
        fallbacks = getattr(backend, "fallbacks", None)
        if fallbacks:
            # A hybrid stage evaluates many circuits; report each distinct reason once.
            for why in dict.fromkeys(f["reason"] for f in fallbacks):
                self.emit("engine_fallback", f"MENOS cannot run stage {sid}'s circuits: {why}. They ran on Aer instead.", stage=sid, engine="aer", backend=backend.name)
            fallbacks.clear()
        outputs: dict[str, Any] = {}
        keys: list[tuple[str, str]] = []
        for port, value in produced.items():
            self.values[(path, port)] = value
            outputs[f"{path}.{port}"] = _jsonable(value)
            keys.append((path, port))
        return {
            "id": sid,
            "engine": "hybrid",
            "backend": backend.name,
            "sdk": backend.sdk,
            "conditions": cond.to_json(),
            "circuit_calls": calls,
            "transpile_checks": checks,
            "outputs": outputs,
            "_keys": keys,
        }

    def _keep_partial(self, sid: str, path: str, exc: Exception) -> None:
        """A failed classical node may still hand over outputs worth keeping (``exc.partial_outputs``): a
        simulation's frames written before it diverged (PLAN.md §7). They are recorded on a failed stage entry,
        so the run's partial result, its artifacts and the frame API reach them; the stage still fails."""
        from .boundary import plain

        partial = getattr(exc, "partial_outputs", None)
        stages = getattr(self, "completed_stages", None)
        if not isinstance(partial, dict) or not partial or stages is None:
            return
        outputs: dict[str, Any] = {}
        for name, value in partial.items():
            self.values[(path, name)] = value
            outputs[f"{path}.{name}"] = plain(value)
        stages.append({"id": sid, "engine": "classical", "node": path, "failed": True, "error": str(exc), "outputs": outputs})
        for name, value in partial.items():
            for ref in field_refs(value):
                self.emit("frame", f"{sid}: {path}.{name}: the run stopped; {ref.get('frames', 0)} frame(s) from before it are stored", stage=sid, node=path, port=name, frames=ref.get("frames", 0), final=True, stored=bool(ref.get("stored")), diverged=True)

    def run_classical(self, stage: dict[str, Any]) -> dict[str, Any]:
        path = stage["nodes"][0]
        inputs = node_inputs(stage, path, self.values)
        entry = self.ir.data["nodes"][path]
        impl = self.registry.get(entry["type"])
        contract = entry.get("classical")
        if impl.run_classical is None or not contract:
            # A hand-off stage: its inputs pass on unchanged.
            return {"id": stage["id"], "engine": "classical", "outputs": {f"{path}.{k}": _jsonable(v) for k, v in inputs.items()}, "_keys": []}
        from qstudio_nodes import ClassicalContext

        from .boundary import ContractError, check_value, plain, serialize_output

        sid = stage["id"]
        if isinstance(entry.get("params"), dict) and "sweep" in entry["params"]:
            return self._run_param_sweep(stage, path, contract)
        ins = {p["name"]: p for p in contract.get("inputs", [])}
        outs = {p["name"]: p for p in contract.get("outputs", [])}
        try:
            for name, value in inputs.items():
                if name in ins:
                    check_value(value, ins[name], f"{path}.{name} (input)")
            try:
                produced = impl.run_classical(
                    ClassicalContext(node_id=path, params=dict(entry["params"]), inputs=inputs, load_table=self.table_loader(path, sid), field_store=self.field_store, on_frame=self.frame_notifier(path, sid), sim_limits=self.config.sim_limits)
                )
            except Exception as exc:
                self._keep_partial(sid, path, exc)
                raise
            boundary: dict[str, Any] = {}
            limit = max((b.get("boundary", {}).get("max_bytes", 1_000_000) for b in self.ir.data.get("bindings", []) if b["from"]["node"] == path), default=1_000_000)
            for name, value in produced.items():
                if name not in outs:
                    raise ContractError(f"{path} produced {name!r}, which its contract does not declare")
                check_value(value, outs[name], f"{path}.{name}")
                boundary[name] = serialize_output(value, outs[name], limit, f"{path}.{name}")
        except ContractError as exc:
            raise RunError(f"stage {sid}: classical contract: {exc}", stage=sid) from exc
        outputs: dict[str, Any] = {}
        keys: list[tuple[str, str]] = []
        for name, value in produced.items():
            self.values[(path, name)] = value
            outputs[f"{path}.{name}"] = plain(value)
            keys.append((path, name))
        self.emit("log", f"{sid}: {path} ran in-process ({contract.get('image')}); " + ", ".join(f"{k} {v['bytes']} B" for k, v in boundary.items()), stage=sid)
        for name, value in produced.items():
            for ref in field_refs(value):
                # The final notice: the frames are stored and can be fetched by index from now on.
                self.emit("frame", f"{sid}: {path}.{name}: {ref.get('frames', 0)} frame(s) and the final fields stored", stage=sid, node=path, port=name, frames=ref.get("frames", 0), final=True, stored=True)
        return {"id": sid, "engine": "classical", "node": path, "contract": {"image": contract.get("image"), "deterministic": contract.get("deterministic"), "resources": contract.get("resources")}, "boundary": boundary, "outputs": outputs, "_keys": keys}


    def _run_param_sweep(self, stage: dict[str, Any], path: str, contract: dict[str, Any]) -> dict[str, Any]:
        """A classical node with a ``sweep`` parameter (``sweep.run_param_sweep``): one run per point, each
        output handed on as a sweep record, checked against the boundary limit like any output."""
        from .boundary import ContractError, serialize_output
        from .sweep import run_param_sweep

        sid = stage["id"]
        records, summary = run_param_sweep(self, stage, path)
        limit = max((b.get("boundary", {}).get("max_bytes", 1_000_000) for b in self.ir.data.get("bindings", []) if b["from"]["node"] == path), default=1_000_000)
        boundary: dict[str, Any] = {}
        try:
            for name, value in records.items():
                boundary[name] = serialize_output(value, {"format": "json"}, limit, f"{path}.{name} (sweep record)")
        except ContractError as exc:
            raise RunError(f"stage {sid}: classical contract: {exc}", stage=sid) from exc
        outputs: dict[str, Any] = {}
        keys: list[tuple[str, str]] = []
        for name, value in records.items():
            self.values[(path, name)] = value
            outputs[f"{path}.{name}"] = value
            keys.append((path, name))
        self.emit("log", f"{sid}: {path} swept {summary['total']} points ({summary['computed']} computed, {summary['cached']} from the point cache, {summary['resumed']} resumed)", stage=sid)
        return {
            "id": sid,
            "engine": "classical",
            "node": path,
            "contract": {"image": contract.get("image"), "deterministic": contract.get("deterministic"), "resources": contract.get("resources")},
            "boundary": boundary,
            "run_ms": summary["run_ms"],
            "param_sweep": summary,
            "outputs": outputs,
            "_keys": keys,
        }


_CHECKED: dict[str, dict[str, Any]] = {}


def compile_check(artifact: Artifact, bindings: dict[str, list[float]] | None, seed: int | None) -> dict[str, Any]:
    """Does the compiled circuit equal the circuit before transpiling? (qstudio_verify)

    With ``bindings`` the check uses those parameter values; without, seeded
    random ones (a loop's circuit is compiled once and bound many times).
    The same source, compiled circuit and values are checked once per process.
    """
    import hashlib
    import json as _json

    from qstudio_compile.compilers import remember_check

    stored = artifact.compile_info.get("check")
    if stored is not None:  # recorded with this compile in the compile cache
        return dict(stored, cached=True)
    key = hashlib.sha256(_json.dumps([artifact.python_source, artifact.qasm3, bindings, seed], sort_keys=True, default=str).encode()).hexdigest()
    if key in _CHECKED:
        return dict(_CHECKED[key], cached=True)
    out = _compile_check(artifact, bindings, seed)
    if len(_CHECKED) > 512:
        _CHECKED.clear()
    _CHECKED[key] = out
    if out.get("passed") is not False:
        remember_check(artifact.compile_info.get("key"), out)
    return out


def _compile_check(artifact: Artifact, bindings: dict[str, list[float]] | None, seed: int | None) -> dict[str, Any]:
    if artifact.approx_source is not None:
        return _approximate_check(artifact, seed)
    return _exact_check(artifact, bindings, seed)


def _approximate_check(artifact: Artifact, seed: int | None) -> dict[str, Any]:
    """An approximate compile: its fidelity from |0…0⟩, measured on MENOS, against its target;
    and the mapping of the approximate circuit to the target, checked exactly as any compile."""
    from qstudio_verify import check_compiled

    from .menos_backend import state_fidelity

    info = artifact.compile_info.get("approximate") or {}
    target = float(info.get("target_fidelity") or info.get("min_fidelity") or 0.0)
    fidelity = state_fidelity(artifact.source, artifact.approx_source)
    mapping = check_compiled(artifact.approx_source, artifact.native, seed or 0)
    out: dict[str, Any] = {
        "passed": bool(fidelity >= target - 1e-9) and mapping.get("passed") is not False,
        "method": "state_fidelity",
        "approximate": True,
        "fidelity": fidelity,
        "target_fidelity": target or None,
        "engine": "menos",
        "mapping": {k: mapping.get(k) for k in ("passed", "method", "reason") if k in mapping},
        "note": "approximate by request: the compiled circuit prepares the source's output state from |0…0⟩ up to this fidelity, measured on MENOS",
    }
    if not out["passed"]:
        out["reason"] = f"fidelity {fidelity:.6f} below the target {target}" if fidelity < target - 1e-9 else f"mapping to the target changed the approximate circuit: {mapping.get('reason')}"
    return out


def _exact_check(artifact: Artifact, bindings: dict[str, list[float]] | None, seed: int | None) -> dict[str, Any]:
    from qstudio_verify import check_compiled

    from .aer import bind

    source, native = artifact.source, artifact.native
    if source is None or not hasattr(native, "assign_parameters"):
        return check_compiled(None, None)
    if source.parameters or native.parameters:
        import numpy as np

        if bindings is None or any(p.vector.name not in bindings if hasattr(p, "vector") else p.name not in bindings for p in native.parameters):
            rng = np.random.default_rng(seed)
            values = {p: float(rng.uniform(-np.pi, np.pi)) for p in sorted(source.parameters, key=lambda p: p.name)}
            source = source.assign_parameters(values)
            native = native.assign_parameters({p: values[q] for p in native.parameters for q in values if q.name == p.name})
            out = check_compiled(source, native, seed or 0)
            out["parameters"] = "seeded random values"
            return out
        source, native = bind(source, bindings), bind(native, bindings)
    return check_compiled(source, native, seed or 0)


def stage_options(options: CompileOptions, stage: dict[str, Any]) -> CompileOptions:
    """The backend's compile options, with the stage's own choice (the graph's ``compile``) on top."""
    choice = stage.get("compile") or {}
    if "compiler" in choice:
        options.compiler = str(choice["compiler"])
    if "optimization_level" in choice:
        options.optimization_level = int(choice["optimization_level"])
    if "options" in choice:
        options.extra = dict(choice["options"])
    return options


def _lower(sid: str, assembled: AssembledStage, backend: Backend, options: CompileOptions) -> Artifact:
    try:
        artifact = lower_assembled(sid, assembled, sdk=backend.sdk, options=options)
        _COMPILES.add(1, {"result": "hit" if artifact.compile_info.get("cached") else "miss", "compiler": options.compiler})
        return artifact
    except CompileError as exc:
        raise RunError(f"stage {sid}: {exc}", stage=sid) from exc


#: Qiskit layout and routing passes: when one runs, qubits are being mapped to a device.
ROUTING_PASSES = frozenset(
    {"SabreLayout", "SabreSwap", "VF2Layout", "VF2PostLayout", "DenseLayout", "TrivialLayout", "BasicSwap", "LookaheadSwap", "StochasticSwap", "ApplyLayout", "SetLayout"}
)


def _routes(options: Any) -> bool:
    """True when compiling for a coupling map (routing can happen at all)."""
    if options.coupling_map:
        return True
    target = getattr(options.backend, "target", None)
    try:
        return target is not None and target.build_coupling_map() is not None
    except Exception:
        return False


def run_graph(graph: dict[str, Any], config: RunConfig | None = None, emit: EventSink | None = None) -> dict[str, Any]:
    ir = get_build_factory().build(graph)
    return Runner(ir, config or RunConfig(), emit).run()


#: Distributions whose versions decide what a run computes.
_VERSIONED = ("qiskit", "qiskit-aer", "qiskit-ibm-runtime", "pennylane", "pennylane-lightning", "numpy", "scipy")


@lru_cache(maxsize=1)
def _package_versions() -> tuple[tuple[str, str], ...]:
    # Installed versions cannot change while the process runs; reading them costs ~20 ms.
    import platform
    from importlib.metadata import PackageNotFoundError, version

    out = [("python", platform.python_version())]
    for name in (*_VERSIONED, "qstudio-nodes", "qstudio-physics", "qstudio-build", "qstudio-compile", "qstudio-exec"):
        try:
            out.append((name, version(name)))
        except PackageNotFoundError:
            continue
    return tuple(out)


def environment_versions() -> dict[str, str]:
    """Python and SDK versions plus the qstudio packages: recorded with every run.

    ``physics_solver`` is the multiphysics solver's numerics version (``qstudio_physics.SOLVER_VERSION``):
    it enters every stage-cache key, so a change to the numerics never serves a stale result.
    """
    from qstudio_physics import SOLVER_VERSION

    return {**dict(_package_versions()), "build_factory": get_build_factory().name, "physics_solver": SOLVER_VERSION}
