"""A run's stages S0–S9 on the Studio Middleware engine (Phase 2.3 M1; docs/middleware/PLAN.md §2).

The Phase 1.9 pipeline (``pipeline.py``) is hosted here **unchanged in
behaviour**: each of its six steps runs inside one middleware stage and calls
the same code, emits the same run-log events and writes the same checks
report. What the engine adds is around them: every stage S0–S9 is recorded
(status, a reason whenever it did not pass, its mode, timing, cache hit) in
the run's ``middleware`` report, under a content-hashed policy, with a span
per stage.

| Stage | Hosts | |
|---|---|---|
| S0 Build and spec | Build | no scientific spec yet (M2) |
| S1 Verification gates | Validate, Debug checks | |
| S2 Data loading, S3 Compression, S5 Error suppression, S8 Post-process, S9 Provenance | | run in observe mode (config/middleware.yaml): they report and never block; S2, S3 and S5 act on no template today |
| S4 Compile | Compile | |
| S6 Bounds and cost | Cost gate | |
| S7 Execute | Execute | |

``QSTUDIO_PIPELINE=legacy`` runs the old code path instead (the revert path,
docs/middleware/PLAN.md §15 C1). The two are tested to give identical builds,
compile choices, check verdicts, run-log events and results
(``tests/acceptance/test_middleware_equivalence.py``).

The Phase 1.9 blocks are their own: a stage that hosts them raises
``pipeline.Blocked`` exactly as before, whatever the stage's mode.
"""

from __future__ import annotations

import json
import logging
import qstudio_config
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from qstudio_exec import RunConfig
from qstudio_middleware import BaseStage, Engine, EngineBlocked, RunContext, Skip, StageResult, load_policy

if TYPE_CHECKING:
    from .auth import Principal
    from .pipeline import Pipeline, Request

log = logging.getLogger("qstudio.middleware")

PIPELINE_ENV = "QSTUDIO_PIPELINE"
HOSTS = ("middleware", "legacy")


def host_mode() -> str:
    """``middleware`` (default) or ``legacy``; anything else is refused, never guessed."""
    value = (qstudio_config.environ.get(PIPELINE_ENV) or "middleware").strip().lower()
    if value not in HOSTS:
        raise ValueError(f"{PIPELINE_ENV}={value!r}: use middleware or legacy")
    return value


@dataclass
class Legacy:
    """The Phase 1.9 run's own state: its run-log events and checks report, written as before."""

    pipeline: Pipeline
    run_id: str
    req: Request
    who: Principal
    t0: float
    events: list[dict[str, Any]]
    report: dict[str, Any]
    graph: dict[str, Any] = field(default_factory=dict)

    def emit(self, stage: str, status: str, message: str, **extra: Any) -> None:
        evt = {"t": round(time.perf_counter() - self.t0, 4), "type": "pipeline", "stage": stage, "status": status, "message": message, **extra}
        self.events.append(evt)
        self.pipeline.runs.jobs.add_event(self.run_id, evt)

    def record(self, stage: str, status: str, ms: float, items: list[dict[str, Any]], cached: bool = False, **extra: Any) -> None:
        self.report["stages"].append({"stage": stage, "status": status, "ms": round(ms, 2), "cached": cached, "items": items, **extra})

    @staticmethod
    def timed(fn: Callable[[], Any]) -> tuple[Any, float]:
        s = time.perf_counter()
        out = fn()
        return out, (time.perf_counter() - s) * 1000


def spec_check(store: Any, org_id: str, workflow_id: str | None, graph: dict[str, Any] | None) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """(the workflow's current spec version, its lock-check items); (None, []) when it has no spec."""
    if not workflow_id:
        return None, []
    from qstudio_middleware.spec import lock_check

    from .specs import SpecService

    cur = SpecService(store).current(org_id, workflow_id)
    if cur is None:
        return None, []
    ref = {"spec_id": cur["spec_id"], "version": cur["version"], "hash": cur["hash"], "pack": cur["doc"]["pack"], "doc": cur["doc"]}
    return ref, lock_check(cur["doc"], graph or {})


def _spec_result(ref: dict[str, Any] | None, items: list[dict[str, Any]], built: str, outputs: dict[str, Any]) -> StageResult:
    outputs = {**outputs, "spec": ref}
    if ref is None:
        return StageResult("passed", outputs=outputs, summary=f"{built}; no scientific spec is attached to this workflow")
    where = f"spec {ref['pack']} v{ref['version']}"
    errors = [i for i in items if i["status"] == "error"]
    if errors:
        return StageResult("failed", f"{len(errors)} locked field(s) disagree with the {where}: " + "; ".join(i["message"] for i in errors[:3]), items=items, outputs=outputs, summary=built)
    if items:
        return StageResult("warned", f"{len(items)} unlocked field(s) differ from the {where}.", items=items, outputs=outputs, summary=built)
    return StageResult("passed", outputs=outputs, summary=f"{built}; every locked field matches the {where}")


def _legacy(ctx: RunContext) -> Legacy:
    legacy: Legacy = ctx.host["legacy"]
    return legacy


# -- S0 ------------------------------------------------------------------------------------------------


class BuildStage(BaseStage):
    """S0: graph → DAG → IR (datasets and models pinned first). The scientific spec arrives in M2."""

    id = "s0_spec"
    provides = ("ir", "spec")

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        from .pipeline import Blocked, _diag

        L = _legacy(ctx)
        L.graph = dict(L.req.graph)
        (ir, errors, warnings), ms = L.timed(lambda: L.pipeline.hooks.build(L.graph, L.who))
        items = [_diag(d, "build") for d in [*errors, *warnings]]
        if ir is None:
            L.record("build", "failed", ms, items)
            raise Blocked("build", "The graph does not build.", items)
        L.record("build", "warning" if warnings else "passed", ms, items)
        L.emit("build", "passed", f"Built: {len(ir.stages)} stage(s)", ms=round(ms, 2))
        ref, spec_items = spec_check(L.pipeline.store, L.who.org_id, (L.req.workflow or {}).get("id"), L.graph)
        from .control_host import compression_plan

        tol = compression_plan((ref or {}).get("doc"))
        if tol is not None and L.req.allow_approximate is None:
            L.req.allow_approximate = tol  # before S1 computes the checks' cache key, so the key includes it (S3 reports it)
        result = _spec_result(ref, spec_items, f"Built: {len(ir.stages)} stage(s)", {"ir": ir})
        result.items = [*items, *result.items]
        if warnings and result.status == "passed":
            result.status, result.reason = "warned", f"Built with {len(warnings)} warning(s)."
        return result


# -- S1 ------------------------------------------------------------------------------------------------


class GatesStage(BaseStage):
    """S1: Validate (routing, qubit and dataset fit, stop-after, sweep) and the debug checks, or their cached report."""

    id = "s1_gates"
    requires = ("ir",)
    provides = ("config", "prior", "references")

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        from .pipeline import Blocked

        L, p, req, who = _legacy(ctx), _legacy(ctx).pipeline, _legacy(ctx).req, _legacy(ctx).who
        ir = ctx["ir"]
        config = RunConfig(backends=req.backends, conditions=req.conditions, stage_backends=req.stage_backends, sweep=req.sweep or None, stop_after=req.stop_after or None, reuse_stages=not req.no_cache)
        key = p._key(who, ir, req)
        ctx.host["check_key"] = key
        cached = p.store.query("SELECT report FROM check_results WHERE org_id = ? AND key = ?", (who.org_id, key))
        prior = None
        if cached and not req.no_cache:
            try:
                prior = json.loads(cached[0]["report"])
                assert isinstance(prior.get("stages"), list)
            except (ValueError, AttributeError, AssertionError):
                # A corrupted cache entry is never trusted: it is dropped and the checks run again (logged).
                log.warning("dropping a corrupted check cache entry for org %s", who.org_id)
                p.store.execute("DELETE FROM check_results WHERE org_id = ? AND key = ?", (who.org_id, key))
                prior = None
        if prior is not None:
            reused = []
            for st in prior["stages"]:
                if st["stage"] in ("validate", "checks"):
                    L.report["stages"].append({**st, "cached": True})
                    L.emit(st["stage"], "passed", f"{st['stage'].capitalize()}: unchanged since an earlier run (cached)", cached=True)
                    reused += st.get("items") or []
            L.report["cached"] = True
            result = StageResult("passed", items=reused, outputs={"config": config, "prior": prior}, summary="Unchanged since an earlier run: the checks report is reused (cached)")
            result.cached = True
            return _with_tiers(result, ctx, L.graph)

        L.emit("validate", "running", "Validating")
        v_items, ms = L.timed(lambda: p._validate(ir, req, config, who))
        failed = [i for i in v_items if i["status"] == "error"]
        L.record("validate", "failed" if failed else "warning" if v_items else "passed", ms, v_items)
        if failed:
            raise Blocked("validate", failed[0]["message"], v_items)
        L.emit("validate", "passed", "Valid", ms=round(ms, 2))

        L.emit("checks", "running", "Running the debug checks")
        c_items, ms = L.timed(lambda: p._debug_checks(ir, req, who))
        failed = [i for i in c_items if i["status"] == "error"]
        warned = any(i["status"] == "warning" for i in c_items)
        L.record("checks", "failed" if failed else "warning" if warned else "passed", ms, c_items)
        if failed:
            raise Blocked("checks", failed[0]["message"], c_items)
        L.emit("checks", "passed", f"{len(c_items)} check(s): no errors", ms=round(ms, 2), warnings=sum(1 for i in c_items if i["status"] == "warning"))
        items = [*v_items, *c_items]
        if v_items or warned:
            return _with_tiers(StageResult("warned", "Passed with warnings (listed).", items=items, outputs={"config": config, "prior": None}), ctx, L.graph)
        return _with_tiers(StageResult("passed", items=items, outputs={"config": config, "prior": None}), ctx, L.graph)


def _with_tiers(result: StageResult, ctx: RunContext, graph: dict[str, Any]) -> StageResult:
    """Add the tier 1–3 gates (gates.py) to S1's result; a failed gate fails the stage (its mode decides if it blocks)."""
    from .gates import tier_checks

    spec = (ctx.get("spec") or {}).get("doc")
    items, refs = tier_checks(graph, spec)
    result.items = [*result.items, *items]
    result.outputs["references"] = refs
    errors = [i for i in items if i["status"] == "error"]
    if errors:
        result.status = "failed"
        result.reason = f"{len(errors)} verification gate(s) failed: " + "; ".join(i["message"] for i in errors[:3])
    tiers = sorted({i["tier"] for i in items})
    if tiers:
        result.summary = ((result.summary + "; ") if result.summary else "") + f"tiers {', '.join(map(str, tiers))}: {len(items) - len(errors)} passed or noted, {len(errors)} failed"
    return result


# -- S4 ------------------------------------------------------------------------------------------------


class CompileStage(BaseStage):
    """S4: the default compiler, or the cheapest candidate that meets the fidelity target."""

    id = "s4_compile"
    requires = ("ir", "config", "prior")
    provides = ("ir",)

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        from .pipeline import Blocked, _diag

        L, p, req, who = _legacy(ctx), _legacy(ctx).pipeline, _legacy(ctx).req, _legacy(ctx).who
        ir, prior = ctx["ir"], ctx["prior"]
        if prior is not None:
            for st in prior["stages"]:
                if st["stage"] == "compile":
                    L.report["stages"].append({**st, "cached": True})
                    L.emit(st["stage"], "passed", f"{st['stage'].capitalize()}: unchanged since an earlier run (cached)", cached=True)
            L.report["compile"] = prior.get("compile")
            chosen = (prior.get("compile") or {}).get("chosen")
            if chosen:
                L.graph = {**L.graph, "compile": {k: v for k, v in chosen.items() if k in ("compiler", "optimization_level", "options")}}
                ir, _, _ = p.hooks.build(L.graph, who)
                assert ir is not None
            result = StageResult("passed", outputs={"ir": ir}, summary=_compile_summary(chosen) + " (cached)")
            result.cached = True
            return result

        L.emit("compile", "running", "Compiling" + (f" for an estimated fidelity ≥ {req.fidelity_target}" if req.fidelity_target else ""))
        (compiled, chosen), ms = L.timed(lambda: p._compile(ir, req, who))
        L.report["compile"] = compiled
        L.record("compile", "passed", ms, compiled.get("items", []), chosen=chosen)
        if chosen:
            L.graph = {**L.graph, "compile": {k: v for k, v in chosen.items() if k in ("compiler", "optimization_level", "options")}}
            ir, errs, _ = p.hooks.build(L.graph, who)
            if ir is None:
                raise Blocked("compile", "The chosen compiler could not be applied.", [_diag(d, "compile") for d in errs])
        L.emit("compile", "passed", "Compiled" + (f" with {chosen['compiler']} level {chosen['optimization_level']}" if chosen else " with the default compiler"), ms=round(ms, 2))
        p._save_key(who.org_id, ctx.host["check_key"], L.report)
        return StageResult("passed", items=compiled.get("items", []), outputs={"ir": ir}, summary=_compile_summary(chosen))


def _compile_summary(chosen: dict[str, Any] | None) -> str:
    if not chosen:
        return "The default compiler (or the workflow's choice); no comparison ran"
    fid = chosen.get("fidelity")
    return f"{chosen['compiler']} level {chosen['optimization_level']}" + (f", estimated fidelity {fid:.4f}" if isinstance(fid, (int, float)) else "")


# -- S6, S7 --------------------------------------------------------------------------------------------


class CostStage(BaseStage):
    """S6: the cost gate (confirmation only above the user's threshold) and admission. Bounds arrive in M7."""

    id = "s6_bounds"
    requires = ("ir", "config")

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        L, p = _legacy(ctx), _legacy(ctx).pipeline
        L.emit("cost", "running", "Estimating the cost")
        cost, ms = L.timed(lambda: p._cost(ctx["ir"], ctx["config"], L.req, L.who))
        L.record("cost", "passed", ms, [], cost=cost)
        L.emit("cost", "passed", cost.get("summary", "Cost checked"), ms=round(ms, 2))
        return _with_bounds(StageResult("passed", summary=cost.get("summary", "Cost checked")), ctx, policy, L.req.fidelity_target)


def _with_bounds(result: StageResult, ctx: RunContext, policy: Any, target: float | None) -> StageResult:
    """Add S6's predictive bounds and cost terms (control_host.bounds_for); a target above the band warns."""
    from .control_host import bounds_for

    items = bounds_for(ctx["ir"], ctx["config"].backends[0], (policy.data.get("cost_weights") or None), target)
    result.items = [*result.items, *items]
    if any(i["status"] == "warning" for i in items) and result.status == "passed":
        result.status, result.reason = "warned", "The fidelity target lies above the predicted band (estimated)."
    return result


class ExecuteStage(BaseStage):
    """S7: hand the run to the runner (queued, or served from the result cache)."""

    id = "s7_execute"
    requires = ("ir", "config")

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        L, p = _legacy(ctx), _legacy(ctx).pipeline
        L.report["total_ms"] = round((time.perf_counter() - L.t0) * 1000, 2)
        L.emit("execute", "running", "Executing")
        spec = (ctx.get("spec") or {}).get("doc") or {}
        tol = ((spec.get("tolerances") or {}).get("energy_abs")) if spec else None
        # What S8 compares the result with, recorded before the run starts (post.py).
        p.store.update(L.run_id, events=L.events, checks=L.report, middleware_post={"references": ctx.get("references") or {}, "energy_abs": tol})
        req, who = L.req, L.who
        from .pipeline import start_checked

        start_checked(lambda: p.runs.start(ctx["ir"], ctx["config"], graph=L.graph, workflow=req.workflow, org_id=who.org_id, user_id=who.user_id, use_cache=not req.no_cache, run_id=L.run_id, checks=L.report))
        return StageResult("passed", summary="Handed to the runner")


class LoadStage(BaseStage):
    """S2: the data-loading table (depth vs fidelity on MENOS) for every amplitude or MPS Data loader."""

    id = "s2_load"
    requires = ("ir",)

    def applies(self, ctx: RunContext, policy: Any) -> Skip | None:
        if not any(n.get("type") == "data_loader" for n in (_graph(ctx).get("nodes") or [])):
            return Skip("Not applicable: the workflow has no Data loader block.", "not_applicable")
        return None

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        from .control_host import loader_table

        fmin = float((policy.data.get("thresholds") or {}).get("loader_fidelity_min") or 0.99)
        items = loader_table(_graph(ctx), fmin)
        return StageResult("passed", items=items, summary=f"{len(items)} loader(s) measured; recommendations only (observe)")


class CompressStage(BaseStage):
    """S3: approximate compression, only within a tolerance the spec states (methods.compression.max_infidelity)."""

    id = "s3_compress"
    requires = ("ir",)

    def applies(self, ctx: RunContext, policy: Any) -> Skip | None:
        from .control_host import compression_plan

        if compression_plan((ctx.get("spec") or {}).get("doc")) is None:
            return Skip("Not applicable: the spec states no compression tolerance (methods.compression.max_infidelity); compression never runs without one.", "not_applicable")
        return None

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        from .control_host import compression_plan

        tol = compression_plan((ctx.get("spec") or {}).get("doc"))
        req = ctx.host["legacy"].req if "legacy" in ctx.host else None
        if req is None or req.fidelity_target is None:
            return StageResult("passed", summary=f"The spec allows approximate compression within infidelity {tol}; not used, because Compile compares candidates only for a fidelity target")
        return StageResult("passed", summary=f"Approximate compression allowed within infidelity {tol} (from the spec); Compile verifies the state fidelity of any approximate candidate and records it")


def _graph(ctx: RunContext) -> dict[str, Any]:
    if "legacy" in ctx.host:
        return ctx.host["legacy"].graph or ctx.host["legacy"].req.graph
    return ctx.host.get("graph") or {}


class SuppressStage(BaseStage):
    """S5: the error-control recipe for the run's backend class (control_host.py): what is applied, evaluated or off."""

    id = "s5_suppress"
    requires = ("ir", "config")

    def applies(self, ctx: RunContext, policy: Any) -> Skip | None:
        from .control_host import backend_class

        if backend_class(ctx["config"].backends[0]) == "simulator_ideal":
            return Skip("Not applicable: the ideal simulator has no noise to suppress or mitigate.", "not_applicable")
        return None

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        from .control_host import layout_evaluation, provider_options, recipe

        config = ctx["config"]
        backend = config.backends[0]
        r = recipe(backend)
        items = [{"check": t["technique"], "status": "info", "message": f"{t['technique']}: {t['happens']}" + (f" ({t['benefit']})" if t.get("benefit") else "")} for t in r["techniques"]]
        opts = provider_options(backend)
        if opts:
            own = (config.conditions.get(backend) or {}).get("provider_options")
            if own is not None:
                items.append({"check": "provider_options", "status": "info", "message": "Provider options set by the run's conditions are used as given; the recipe's are not added.", "provider_options": own})
            elif policy.mode(self.id) == "observe":
                items.append({"check": "provider_options", "status": "info", "message": "Observe: the recipe would pass these provider options to the hardware sampler; nothing is passed until S5 is promoted.", "provider_options": opts})
            else:
                # A copy: the request's own conditions are not changed.
                config.conditions = {**config.conditions, backend: {**(config.conditions.get(backend) or {}), "provider_options": opts}}
                items.append({"check": "provider_options", "status": "info", "message": "Passed to the hardware sampler as provider options.", "provider_options": opts})
        for ev in layout_evaluation(ctx["ir"], backend):
            best = next(row for row in ev["table"] if row["chosen"])
            items.append({"check": "layout_cost", "status": "info", "node": ev["node"], "message": f"{ev['stage']}: lowest estimated layout cost {best.get('total', 0):.4f} with {ev['chosen']} (observe: the compile is unchanged)", "table": ev["table"]})
        off = ", ".join(r["off_by_default"]) or "none"
        return StageResult("passed", items=items, summary=f"Recipe for {r['class']}: {len(r['techniques'])} technique(s); off by default: {off}; excluded pending legal review: {len(r['excluded_pending_legal_review'])}")


class PostStage(BaseStage):
    """S8: the result checks (Tier 4) run when the run ends (post.py); here, before it starts, it says so."""

    id = "s8_post"

    def applies(self, ctx: RunContext, policy: Any) -> Skip | None:
        return Skip("Runs when the run ends: Tier-4 result checks (shot noise, the exact reference); no mitigation yet.", "not_applicable")


# -- not available yet ---------------------------------------------------------------------------------


class NotYet(BaseStage):
    """A stage Studio cannot do yet: always skipped, with the reason shown."""

    def __init__(self, sid: str, reason: str, code: str = "not_available") -> None:
        self.id = sid
        self.reason = reason
        self.code = code

    def applies(self, ctx: RunContext, policy: Any) -> Skip | None:
        return Skip(self.reason, self.code)


def stages() -> list[BaseStage]:
    return [
        BuildStage(),
        GatesStage(),
        LoadStage(),
        CompressStage(),
        CompileStage(),
        SuppressStage(),
        CostStage(),
        ExecuteStage(),
        PostStage(),
        NotYet("s9_provenance", "Made when the run has ended: a provenance bundle of the run (hashes of every input and output; signed when a signing key is configured).", "not_applicable"),
    ]


# -- the checked run -----------------------------------------------------------------------------------


def run_hosted(pipeline: Pipeline, run_id: str, req: Request, who: Principal) -> None:
    """``Pipeline._run`` on the engine: the same events, report, blocks and failures, plus the stage report."""
    from .pipeline import CHECKS_VERSION, Blocked

    t0 = time.perf_counter()
    store = pipeline.store
    events: list[dict[str, Any]] = list((store.get(run_id) or {}).get("events") or [])
    report: dict[str, Any] = {"version": CHECKS_VERSION, "stages": [], "cached": False, "fidelity_target": req.fidelity_target}
    L = Legacy(pipeline, run_id, req, who, t0, events, report)
    ctx = RunContext(kind="checked", org_id=who.org_id, hardware=pipeline._uses_qpu(req), host={"legacy": L})
    engine: Engine | None = None

    def mark_stale(stage: str, route: dict[str, Any]) -> None:
        """Failure routing: the node responsible, and everything downstream of it, are stale in this run."""
        from .stale import StaleMarks

        try:
            StaleMarks(store).gate_failure(who.org_id, run_id, req.graph, stage, route)
        except Exception:  # a mark that cannot be written never changes how the run stops; it is logged
            log.exception("could not write the stale mark of run %s", run_id)

    try:
        engine = Engine(stages(), load_policy(), on_failure=mark_stale)
        engine.run(ctx)
        engine.report["references"] = ctx.get("references") or {}
        store.update(run_id, middleware=engine.report)
    except Blocked as b:
        report.update(b.report)
        report["blocked"] = {"stage": b.stage, "message": str(b), "reason": b.reason, "options": b.options}
        report["total_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        L.emit(b.stage, "failed", str(b), items=b.items[:20], options=b.options, reason=b.reason)
        evt = {"type": "status", "status": "blocked"}
        events.append(evt)
        pipeline.runs.jobs.add_event(run_id, evt)
        store.update(run_id, status="blocked", finished=time.time(), error=str(b), events=events, checks=report, middleware=engine.report if engine else None)
        pipeline.runs.jobs.finish(run_id)
    except EngineBlocked as eb:  # a middleware stage in enforce mode failed: blocked, with its findings
        items = eb.result.items
        report["blocked"] = {"stage": eb.stage, "message": str(eb), "reason": "stage_enforced", "options": []}
        report["total_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        L.emit(eb.stage, "failed", str(eb), items=items[:20], options=[], reason="stage_enforced")
        evt = {"type": "status", "status": "blocked"}
        events.append(evt)
        pipeline.runs.jobs.add_event(run_id, evt)
        store.update(run_id, status="blocked", finished=time.time(), error=str(eb), events=events, checks=report, middleware=engine.report if engine else None)
        pipeline.runs.jobs.finish(run_id)
    except Exception as exc:  # a check crashed: fail visibly, never silently run
        report["error"] = f"{type(exc).__name__}: {exc}"
        L.emit("checks", "failed", f"The checks could not complete: {exc}")
        evt = {"type": "status", "status": "failed"}
        events.append(evt)
        pipeline.runs.jobs.add_event(run_id, evt)
        store.update(run_id, status="failed", finished=time.time(), error=f"The checks could not complete: {exc}", events=events, checks=report, middleware=engine.report if engine else None)
        pipeline.runs.jobs.finish(run_id)


# -- runs without the checked pipeline: checks off, and re-runs -----------------------------------------
#
# These run in the request (as they always have): the same steps in the same order, with the
# same HTTP errors, now as stages. Checks that do not run are recorded as skipped, with why;
# a re-run of a real-hardware run always runs its gates (PLAN.md §15 Q6).

_OFF = "Skipped by user setting: checks are off."
_RERUN = "Not repeated: a re-run repeats a recorded run exactly (same IR and configuration)."


class DirectPrepare(BaseStage):
    """S0 for a direct run: the IR (built, or the stored one for a re-run), its config and sweep size."""

    id = "s0_spec"
    provides = ("ir", "config", "points", "spec")

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        ir, config, points = ctx.host["prepare"]()
        how = "The recorded IR, exactly" if ctx.kind == "rerun" else f"Built: {len(ir.stages)} stage(s)"
        spec = ctx.host.get("spec")  # (ref, items) from the caller, or None
        ref, items = spec() if spec else (None, [])
        outputs = {"ir": ir, "config": config, "points": points}
        if ref is not None and not ctx.hardware and ctx.kind == "unchecked" and "off" not in ctx.host:
            # Checks are off: the spec version is recorded, its lock check is not run.
            return StageResult("passed", outputs={**outputs, "spec": ref}, summary=f"{how}; spec v{ref['version']} recorded, its lock check skipped by user setting (checks are off)")
        return _spec_result(ref, items, how, outputs)


class DirectGates(BaseStage):
    """S1 for a direct run: skipped (checks off, or a re-run), except on real hardware, where it always runs."""

    id = "s1_gates"
    requires = ("ir", "config")

    def applies(self, ctx: RunContext, policy: Any) -> Skip | None:
        if ctx.hardware:
            if "gates" not in ctx.host:
                raise RuntimeError("a real-hardware run reached the runner without its gates")  # never silently
            return None
        if "off" in ctx.host:
            return Skip(*ctx.host["off"])
        return Skip(_RERUN, "not_applicable") if ctx.kind == "rerun" else Skip(_OFF, "user_setting")

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        items = ctx.host["gates"](ctx["ir"], ctx["config"])  # raises the HTTP error on a failed gate
        warned = [i for i in items if i.get("status") == "warning"]
        if warned:
            return StageResult("warned", "Passed with warnings (listed); real-hardware runs always run their checks.", items=items)
        return StageResult("passed", items=items, summary="Real-hardware runs always run their checks")


class DirectCompileSkip(BaseStage):
    id = "s4_compile"

    def applies(self, ctx: RunContext, policy: Any) -> Skip | None:
        if "off" in ctx.host:
            reason, code = ctx.host["off"]
            return Skip(reason + " The runner compiles with the workflow's compiler.", code)
        if ctx.kind == "rerun":
            return Skip(_RERUN + " The runner compiles as the original run did.", "not_applicable")
        return Skip(_OFF + " No compiler comparison runs; the runner compiles with the workflow's compiler.", "user_setting")


class DirectAdmit(BaseStage):
    """S6 for a direct run: admission (batteries, plan limits), as before. The confirmation threshold is part of checks."""

    id = "s6_bounds"
    requires = ("ir", "config", "points")

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        ctx.host["admit"](ctx["ir"], ctx["config"], ctx["points"])
        return _with_bounds(StageResult("passed", summary="Admitted"), ctx, policy, None)


class DirectStart(BaseStage):
    id = "s7_execute"
    requires = ("ir", "config")
    provides = ("run_id",)

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        return StageResult("passed", outputs={"run_id": ctx.host["start"](ctx["ir"], ctx["config"])}, summary="Handed to the runner")


def direct_stages() -> list[BaseStage]:
    by_id = {s.id: s for s in stages()}
    return [DirectPrepare(), DirectGates(), by_id["s2_load"], by_id["s3_compress"], DirectCompileSkip(), by_id["s5_suppress"], DirectAdmit(), DirectStart(), by_id["s8_post"], by_id["s9_provenance"]]  # S8, S9: after the run


def run_direct(
    kind: str,
    org_id: str,
    *,
    hardware: bool,
    prepare: Callable[[], tuple[Any, RunConfig, int]],
    admit: Callable[[Any, RunConfig, int], None],
    start: Callable[[Any, RunConfig], str],
    save: Callable[[str, dict[str, Any]], None],
    gates: Callable[[Any, RunConfig], list[dict[str, Any]]] | None = None,
    off: tuple[str, str] | None = None,
    spec: Callable[[], tuple[dict[str, Any] | None, list[dict[str, Any]]]] | None = None,
    on_block: Callable[[EngineBlocked], Exception] | None = None,
    graph: dict[str, Any] | None = None,
) -> tuple[str, Any]:
    """A run with checks off (``unchecked``) or a re-run (``rerun``), stage by stage; returns (run id, IR).

    ``gates`` runs S1 on real hardware (it raises the caller's error on a failed gate); ``off`` says
    why checks do not run for this kind of run, when it is not the user's setting.

    Under ``QSTUDIO_PIPELINE=legacy`` the steps run as before, without the engine. Errors raise
    exactly as before (they are HTTP errors from the callables); nothing is created then.
    """
    if host_mode() == "legacy":
        ir, config, points = prepare()
        if gates is not None and hardware:
            gates(ir, config)  # real-hardware re-runs always run their gates, under either host
        admit(ir, config, points)
        return start(ir, config), ir
    host: dict[str, Any] = {"prepare": prepare, "admit": admit, "start": start, "graph": graph or {}}
    if gates is not None:
        host["gates"] = gates
    if off is not None:
        host["off"] = off  # (reason, skip code) when the run's kind has no checks, e.g. a backend comparison
    if spec is not None:
        host["spec"] = spec
    ctx = RunContext(kind=kind, org_id=org_id, hardware=hardware, host=host)  # type: ignore[arg-type]
    engine = Engine(direct_stages(), load_policy())
    try:
        report = engine.run(ctx)
    except EngineBlocked as blocked:  # a stage in enforce mode failed: nothing was started
        raise (on_block(blocked) if on_block else RuntimeError(str(blocked))) from blocked
    run_id = ctx["run_id"]
    save(run_id, report)
    return run_id, ctx["ir"]
