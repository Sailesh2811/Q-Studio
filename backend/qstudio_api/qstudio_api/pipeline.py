"""Run with checks: Build → Validate → Debug checks → Compile → Cost gate → Execute.

Clicking Run starts this pipeline (``POST /runs`` with ``checks: true``). The
run record exists from the first moment (status ``checking``), so its stepper
streams on the run's own event log (``pipeline`` events, one per stage and
outcome). Errors stop the run at the exact node or edge, with the reason and
the fix the build gives (status ``blocked``); warnings never stop it and are
listed in the report. The report is saved with the run (``runs.checks``).

Checks are cached by content: the IR, the compile choice, the fidelity
target, the backend, the check code's version, the verifications involved and
which secret *names* exist. Re-running an unchanged graph skips Validate,
Debug checks and Compile, and the report says "cached" (with the timings of
the run that computed it).

With a fidelity target, Compile compares the backend's compilers and picks
the cheapest candidate that meets the target (fewest two-qubit gates, then
depth, then compile time). Fidelity is always an *estimate*, with its method:
the product of (1 − ε) over the backend's reported error rates; a
density-matrix simulation under the noise model where the circuit is small
enough (≤ 12 qubits); or exactly 1 on an ideal simulator. When no candidate
meets the target the run stops before executing, with the closest result and
what can be done.
"""

from __future__ import annotations

import hashlib
import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from qstudio_build import IRDocument, get_build_factory
from qstudio_exec import RunConfig, RunError, get_backend
from qstudio_exec.runner import Runner, compile_check, stage_after, stage_bindings, stage_options
from qstudio_nodes.assemble import MissingInput, StageAssembler

from .auth import Principal
from .batteries import BatteryError, micro, preview_cost
from .batteries import config as battery_config
from .batteries import enabled as batteries_enabled
from .cache import cache_key

#: Bump when what a check does changes: cached reports from older code are not reused.
CHECKS_VERSION = "2"
STAGES = ("build", "validate", "checks", "compile", "cost", "execute")
#: Largest circuit (qubits) whose noisy fidelity is computed by density-matrix simulation.
DENSITY_MATRIX_QUBITS = 12


class Blocked(Exception):
    """The run stops here: at a stage, with diagnostics (node, edge, fix) and options."""

    def __init__(self, stage: str, message: str, items: list[dict[str, Any]] | None = None, options: list[dict[str, Any]] | None = None, reason: str = "check_failed", report: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.stage = stage
        self.items = items or []
        self.options = options or []
        self.reason = reason
        #: More for the report (e.g. the compiler comparison that found no candidate).
        self.report = report or {}


def start_checked(start: Callable[[], Any]) -> Any:
    """Hand a checked run to the runner; a refusal at the write itself (the plan's concurrency limit or an empty
    battery, re-checked atomically there: BT-10) blocks the run at the cost stage like any battery refusal."""
    try:
        return start()
    except BatteryError as exc:
        detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
        raise Blocked("cost", str(detail.get("message") or detail), reason=str(detail.get("code") or "batteries")) from exc


@dataclass
class Request:
    graph: dict[str, Any]
    backends: list[str]
    conditions: dict[str, dict[str, Any]] = field(default_factory=dict)
    stage_backends: dict[str, str] = field(default_factory=dict)
    workflow: dict[str, Any] | None = None
    no_cache: bool = False
    confirm_drain: int | None = None
    sweep: dict[str, Any] | None = None
    stop_after: str | None = None
    fidelity_target: float | None = None
    #: Allow approximate compression within this tolerance (1 − fidelity), offered when no compiler meets the target.
    allow_approximate: float | None = None
    #: A real-hardware run whose start checked and used a person's recorded approval (hardware.py).
    hardware_approved: bool = False


@dataclass
class Hooks:
    """What the pipeline needs from the API (kept here as callables, so it can be tested on its own)."""

    build: Callable[[dict[str, Any], Principal], tuple[IRDocument | None, list[dict[str, Any]], list[dict[str, Any]]]]
    #: (who, ir, config, use_cache, confirm_drain, points, hardware_ok=...): refuses with a BatteryError.
    admit: Callable[..., None]
    secret_names: Callable[[Principal, str | None], list[str]]
    confirm_above: Callable[[Principal], float | None]
    sweep_points: Callable[[IRDocument, RunConfig], int]
    #: The org's and the project's secrets (decrypted), for a backend that lacks only those.
    credentials: Callable[[Principal, str | None], dict[str, str]] = lambda who, project_id: {}


def _diag(d: dict[str, Any], stage: str) -> dict[str, Any]:
    sev = d.get("severity", "error")
    return {"check": d.get("code"), "status": "error" if sev == "error" else "info" if sev == "info" else "warning", "message": d.get("message"), **{k: d[k] for k in ("node", "edge", "fix") if d.get(k) is not None}, "stage": stage}


class Pipeline:
    def __init__(self, runs: Any, hooks: Hooks) -> None:
        self.runs = runs
        self.store = runs.store
        self.hooks = hooks

    # -- entry -----------------------------------------------------------------------------------
    def start(self, req: Request, who: Principal, *, wait: bool = False, run_id: str | None = None) -> str:
        """Create the run (``checking``) and run its checks in the background; returns its id (``run_id`` if given)."""
        from .store import uuid7

        run_id = run_id or uuid7()
        wf = req.workflow or {}
        first = {"t": 0.0, "type": "pipeline", "stage": "build", "status": "running", "message": "Building the graph"}
        self.store.create(
            {
                "id": run_id,
                "created": time.time(),
                "status": "checking",
                "ir_hash": "",
                "workflow_id": wf.get("id"),
                "workflow_name": wf.get("name") or req.graph.get("name"),
                "project_id": wf.get("project_id"),
                "backends": list(req.backends),
                "graph": req.graph,
                "org_id": who.org_id,
                "user_id": who.user_id,
                "events": [first],
            }
        )
        self.runs.jobs.add_event(run_id, first)
        from .telemetry import correlate, current_request_id

        request_id = current_request_id()

        def checks() -> None:
            # The request's id follows the run into its checks thread and from there into the queue (M7).
            with correlate(request_id, run_id):
                self._run(run_id, req, who)

        thread = threading.Thread(target=checks, name=f"checks-{run_id[:8]}", daemon=True)
        thread.start()
        if wait:
            thread.join()
        return run_id

    # -- the stages --------------------------------------------------------------------------------
    def _run(self, run_id: str, req: Request, who: Principal) -> None:
        from .run_stages import host_mode, run_hosted

        try:
            hosted = host_mode() == "middleware"
        except ValueError as exc:  # a mistyped QSTUDIO_PIPELINE: the run fails visibly, it never hangs in "checking"
            self.store.update(run_id, status="failed", finished=time.time(), error=str(exc))
            self.runs.jobs.add_event(run_id, {"type": "status", "status": "failed"})
            self.runs.jobs.finish(run_id)
            return
        if hosted:
            run_hosted(self, run_id, req, who)  # the same steps, hosted as stages S0–S9 (run_stages.py)
            return
        # QSTUDIO_PIPELINE=legacy: the Phase 1.9 code path, kept as the revert path (PLAN.md §15 C1).
        t0 = time.perf_counter()
        events: list[dict[str, Any]] = list((self.store.get(run_id) or {}).get("events") or [])
        report: dict[str, Any] = {"version": CHECKS_VERSION, "stages": [], "cached": False, "fidelity_target": req.fidelity_target}

        def emit(stage: str, status: str, message: str, **extra: Any) -> None:
            evt = {"t": round(time.perf_counter() - t0, 4), "type": "pipeline", "stage": stage, "status": status, "message": message, **extra}
            events.append(evt)
            self.runs.jobs.add_event(run_id, evt)

        def record(stage: str, status: str, ms: float, items: list[dict[str, Any]], cached: bool = False, **extra: Any) -> None:
            report["stages"].append({"stage": stage, "status": status, "ms": round(ms, 2), "cached": cached, "items": items, **extra})

        def timed(fn: Callable[[], Any]) -> tuple[Any, float]:
            s = time.perf_counter()
            out = fn()
            return out, (time.perf_counter() - s) * 1000

        graph = dict(req.graph)
        try:
            # 1. Build: graph → DAG → IR (datasets and models pinned first).
            (ir, errors, warnings), ms = timed(lambda: self.hooks.build(graph, who))
            items = [_diag(d, "build") for d in [*errors, *warnings]]
            if ir is None:
                record("build", "failed", ms, items)
                raise Blocked("build", "The graph does not build.", items)
            record("build", "warning" if warnings else "passed", ms, items)
            emit("build", "passed", f"Built: {len(ir.stages)} stage(s)", ms=round(ms, 2))

            config = RunConfig(backends=req.backends, conditions=req.conditions, stage_backends=req.stage_backends, sweep=req.sweep or None, stop_after=req.stop_after or None, reuse_stages=not req.no_cache)
            key = self._key(who, ir, req)
            cached = self.store.query("SELECT report FROM check_results WHERE org_id = ? AND key = ?", (who.org_id, key))
            if cached and not req.no_cache:
                prior = json.loads(cached[0]["report"])
                for st in prior["stages"]:
                    if st["stage"] in ("validate", "checks", "compile"):
                        report["stages"].append({**st, "cached": True})
                        emit(st["stage"], "passed", f"{st['stage'].capitalize()}: unchanged since an earlier run (cached)", cached=True)
                report["cached"] = True
                report["compile"] = prior.get("compile")
                if prior.get("compile", {}).get("chosen"):
                    graph = {**graph, "compile": {k: v for k, v in prior["compile"]["chosen"].items() if k in ("compiler", "optimization_level", "options")}}
                    ir, _, _ = self.hooks.build(graph, who)
                    assert ir is not None
            else:
                # 2. Validate: routing, qubit and dataset fit, stop-after and sweep.
                emit("validate", "running", "Validating")
                v_items, ms = timed(lambda: self._validate(ir, req, config, who))
                failed = [i for i in v_items if i["status"] == "error"]
                record("validate", "failed" if failed else "warning" if v_items else "passed", ms, v_items)
                if failed:
                    raise Blocked("validate", failed[0]["message"], v_items)
                emit("validate", "passed", "Valid", ms=round(ms, 2))

                # 3. Debug checks: static checks, verifications, assertions, transpilation.
                emit("checks", "running", "Running the debug checks")
                c_items, ms = timed(lambda: self._debug_checks(ir, req, who))
                failed = [i for i in c_items if i["status"] == "error"]
                record("checks", "failed" if failed else "warning" if any(i["status"] == "warning" for i in c_items) else "passed", ms, c_items)
                if failed:
                    raise Blocked("checks", failed[0]["message"], c_items)
                emit("checks", "passed", f"{len(c_items)} check(s): no errors", ms=round(ms, 2), warnings=sum(1 for i in c_items if i["status"] == "warning"))

                # 4. Compile: the default compiler, or the cheapest that meets the fidelity target.
                emit("compile", "running", "Compiling" + (f" for an estimated fidelity ≥ {req.fidelity_target}" if req.fidelity_target else ""))
                (compiled, chosen), ms = timed(lambda: self._compile(ir, req, who))
                report["compile"] = compiled
                record("compile", "passed", ms, compiled.get("items", []), chosen=chosen)
                if chosen:
                    graph = {**graph, "compile": {k: v for k, v in chosen.items() if k in ("compiler", "optimization_level", "options")}}
                    ir, errs, _ = self.hooks.build(graph, who)
                    if ir is None:
                        raise Blocked("compile", "The chosen compiler could not be applied.", [_diag(d, "compile") for d in errs])
                emit("compile", "passed", "Compiled" + (f" with {chosen['compiler']} level {chosen['optimization_level']}" if chosen else " with the default compiler"), ms=round(ms, 2))
                self._save_key(who.org_id, key, report)

            # 5. Cost gate: confirmation only above the user's threshold.
            emit("cost", "running", "Estimating the cost")
            cost, ms = timed(lambda: self._cost(ir, config, req, who))
            record("cost", "passed", ms, [], cost=cost)
            emit("cost", "passed", cost.get("summary", "Cost checked"), ms=round(ms, 2))

            # 6. Execute.
            report["total_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            emit("execute", "running", "Executing")
            self.store.update(run_id, events=events, checks=report)
            start_checked(lambda: self.runs.start(ir, config, graph=graph, workflow=req.workflow, org_id=who.org_id, user_id=who.user_id, use_cache=not req.no_cache, run_id=run_id, checks=report))
        except Blocked as b:
            report.update(b.report)
            report["blocked"] = {"stage": b.stage, "message": str(b), "reason": b.reason, "options": b.options}
            report["total_ms"] = round((time.perf_counter() - t0) * 1000, 2)
            emit(b.stage, "failed", str(b), items=b.items[:20], options=b.options, reason=b.reason)
            evt = {"type": "status", "status": "blocked"}
            events.append(evt)
            self.runs.jobs.add_event(run_id, evt)
            self.store.update(run_id, status="blocked", finished=time.time(), error=str(b), events=events, checks=report)
            self.runs.jobs.finish(run_id)
        except Exception as exc:  # a check crashed: fail visibly, never silently run
            report["error"] = f"{type(exc).__name__}: {exc}"
            emit("checks", "failed", f"The checks could not complete: {exc}")
            evt = {"type": "status", "status": "failed"}
            events.append(evt)
            self.runs.jobs.add_event(run_id, evt)
            self.store.update(run_id, status="failed", finished=time.time(), error=f"The checks could not complete: {exc}", events=events, checks=report)
            self.runs.jobs.finish(run_id)

    # -- cache -------------------------------------------------------------------------------------
    def _key(self, who: Principal, ir: IRDocument, req: Request) -> str:
        from .verify import node_hash

        hashes = sorted(node_hash(n, req.graph.get("library")) for n in req.graph.get("nodes") or [] if n.get("type"))
        verified = self.store.query(
            "SELECT node_hash, passed FROM verifications WHERE org_id = ? ORDER BY created", (who.org_id,)
        )
        relevant = sorted({(r["node_hash"], r["passed"]) for r in verified if r["node_hash"] in hashes})
        doc = {
            "v": CHECKS_VERSION,
            "ir": ir.content_hash,
            "backends": req.backends,
            "stage_backends": req.stage_backends,
            "conditions": req.conditions,
            "compile": req.graph.get("compile"),
            "fidelity": req.fidelity_target,
            "approx": req.allow_approximate,
            "stop_after": req.stop_after,
            "sweep": req.sweep,
            "verifications": relevant,
            "secrets": sorted(self.hooks.secret_names(who, (req.workflow or {}).get("project_id"))),
        }
        # Phase 2.3 M5: a backend's recorded calibration snapshot is part of the key, so new calibration
        # invalidates cached checks (absent for backends without a snapshot: their keys are unchanged).
        profiles = {b: h for b in dict.fromkeys([*req.backends, *req.stage_backends.values()]) if (h := self._profile_hash(b))}
        if profiles:
            doc["profiles"] = profiles
        return hashlib.sha256(json.dumps(doc, sort_keys=True, default=str).encode()).hexdigest()

    def _profile_hash(self, backend: str) -> str | None:
        try:
            rows = self.store.query("SELECT content_hash FROM device_profiles WHERE backend = ? ORDER BY created DESC LIMIT 1", (backend,))
        except Exception:  # noqa: BLE001 - a database without the table (before migration step 22) has no profiles
            return None
        return rows[0]["content_hash"] if rows else None

    def _save_key(self, org_id: str, key: str, report: dict[str, Any]) -> None:
        text = json.dumps({"stages": [s for s in report["stages"] if s["stage"] in ("validate", "checks", "compile")], "compile": report.get("compile")}, default=str)
        if self.store.count("UPDATE check_results SET report = ?, created = ? WHERE org_id = ? AND key = ?", (text, time.time(), org_id, key)) == 0:
            self.store.execute("INSERT INTO check_results (org_id, key, report, created) VALUES (?, ?, ?, ?)", (org_id, key, text, time.time()))

    # -- 2. validate -------------------------------------------------------------------------------
    def _backend(self, name: str, who: Principal, req: Request) -> Any:
        """A backend as the run will see it: one that only lacks a secret gets the org's and project's secrets."""
        backend = get_backend(name)
        configure = getattr(backend, "configure", None)
        if configure is not None and backend.target().missing_secrets:
            configure(self.hooks.credentials(who, (req.workflow or {}).get("project_id")))
        return backend

    def _validate(self, ir: IRDocument, req: Request, config: RunConfig, who: Principal) -> list[dict[str, Any]]:
        names = list(dict.fromkeys([*req.backends, *req.stage_backends.values()]))
        try:
            targets = [self._backend(n, who, req).target() for n in names]
        except LookupError as exc:
            return [{"check": "unknown_backend", "status": "error", "message": str(exc), "stage": "validate"}]
        report = get_build_factory().validate(ir, targets).to_json()
        items = [_diag(d, "validate") for d in [*report["errors"], *report["warnings"]]]
        if config.stop_after:
            try:
                stage_after(ir.data, config.stop_after)
            except RunError as exc:
                items.append({"check": "stop_after", "status": "error", "message": str(exc), "stage": "validate"})
        if config.sweep:
            try:
                self.hooks.sweep_points(ir, config)
            except Exception as exc:  # noqa: BLE001 - reported as the check's error
                items.append({"check": "sweep", "status": "error", "message": str(exc), "stage": "validate"})
        return items

    # -- 3. debug checks ---------------------------------------------------------------------------
    def _debug_checks(self, ir: IRDocument, req: Request, who: Principal) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        items += static_checks(ir, req.graph, sweep=req.sweep)
        items += self._verifications(req.graph, who)
        backend = self._backend(req.backends[0], who, req)
        cond = backend.requirements()
        assembler = StageAssembler(ir.data)
        runner = Runner(ir, RunConfig(backends=req.backends), emit=lambda e: None)
        for stage in ir.stages:
            if stage["engine"] != "quantum":
                continue
            try:
                assembled = assembler.assemble(stage, {})
            except MissingInput:
                items.append({"check": "late_bound", "status": "info", "stage": "checks", "node": stage["nodes"][0], "message": f"Stage {stage['id']} is built from an earlier stage's result; its circuit is checked when it runs."})
                continue
            bindings = stage_bindings(ir.data, assembled)
            if any(s not in bindings for s in assembled.fragment.symbols):
                continue  # reported by the static check unbound_parameter
            # Assertions, on an exact state (the same check a run makes, made before it).
            if any(op.get("assert") for op in assembled.fragment.ops):
                s = time.perf_counter()
                try:
                    results = runner._check_assertions(stage, assembled, bindings, backend)
                    for r in results:
                        items.append({"check": "assertion", "status": "passed", "node": r["node"], "message": r.get("message", "holds"), "stage": "checks", "ms": round((time.perf_counter() - s) * 1000, 2)})
                except RunError as exc:
                    items.append({"check": "assertion", "status": "error", "node": stage["nodes"][0], "message": str(exc), "stage": "checks"})
            # Transpilation equivalence: the compiled circuit does what the circuit does.
            s = time.perf_counter()
            try:
                from qstudio_compile import CompileError, lower_assembled

                artifact = lower_assembled(stage["id"], assembled, sdk=backend.sdk, options=stage_options(backend.compile_options(cond), stage))
                check = compile_check(artifact, bindings or None, cond.seed)
                # passed None: not checked (the SDK keeps no circuit to compare, or parameters are bound later): a note, not an error.
                passed = check.get("passed", True)
                status = "info" if passed is None else "passed" if passed else "error"
                items.append({"check": "transpile_equivalence", "status": status, "node": stage["nodes"][0], "stage": "checks", "message": check.get("reason") or (f"{check.get('method', 'checked')}: the compiled circuit matches" if status == "passed" else "the compiled circuit differs"), "ms": round((time.perf_counter() - s) * 1000, 2), "method": check.get("method")})
            except CompileError as exc:
                items.append({"check": "compile", "status": "error", "node": stage["nodes"][0], "stage": "checks", "message": str(exc)})
        return items

    def _verifications(self, graph: dict[str, Any], who: Principal) -> list[dict[str, Any]]:
        """Blocks with a stored Verify result: a failing one is an error, a passing one is listed."""
        from .verify import node_hash

        out = []
        for node in graph.get("nodes") or []:
            if not node.get("type"):
                continue
            try:
                h = node_hash(node, graph.get("library"))
            except Exception:  # noqa: BLE001,S112 - an unknown type is the build's to report
                continue
            path = str(node.get("id"))
            rows = self.store.query("SELECT passed FROM verifications WHERE org_id = ? AND node_hash = ? ORDER BY created DESC LIMIT 1", (who.org_id, h))
            if not rows or rows[0]["passed"] is None:
                continue
            ok = bool(rows[0]["passed"])
            out.append({"check": "verify", "status": "passed" if ok else "error", "node": path, "stage": "checks", "message": "Verified against its spec" if ok else "Its last Verify against its spec failed; fix the block or its spec, then Verify again"})
        return out

    # -- 4. compile --------------------------------------------------------------------------------
    def _compile(self, ir: IRDocument, req: Request, who: Principal) -> tuple[dict[str, Any], dict[str, Any] | None]:
        if req.fidelity_target is None:
            return {"target": None, "note": "No fidelity target: the default compiler (or the workflow's choice) is used, no comparison runs.", "items": []}, None
        backend_name = req.backends[0]
        target = float(req.fidelity_target)
        backend = self._backend(backend_name, who, req)
        if backend.sdk != "qiskit":
            raise Blocked("compile", f"{backend_name} runs circuits as built: there are no compilers to compare for a fidelity target. Choose MENOS, Aer or IBM, or clear the target.", reason="fidelity_unsupported", options=[{"action": "change_backend"}, {"action": "clear_target"}])
        from .compare import compare, default_candidates

        picks = default_candidates()
        if req.allow_approximate:
            tol = float(req.allow_approximate)
            picks = [*picks[:8], {"compiler": "qiskit", "optimization_level": 3, "options": {"approximate": {"method": "qiskit", "degree": max(0.0, 1.0 - tol)}}}]
        result = compare(ir, backend_name, picks[:12], backend=backend)
        stages = [s for s in result["stages"] if s.get("candidates")]
        if not stages:
            return {"target": target, "note": "No circuit stage to compile before running (loops and later stages compile as they run).", "items": [], "comparison": result["stages"]}, None
        # The conditions the run will use: the backend's, with the user's settings (noise…) applied.
        cond = backend.requirements()
        for k, v in (req.conditions.get(backend_name) or {}).items():
            if hasattr(cond, k):
                setattr(cond, k, v)
        method = None
        # Per candidate (same choice for every stage): total cost and the lowest fidelity of any stage.
        table: dict[tuple[str, int, str], dict[str, Any]] = {}
        for st in stages:
            for row in st["candidates"]:
                k = (row["compiler"], row["optimization_level"], json.dumps(row.get("options") or {}, sort_keys=True))
                agg = table.setdefault(k, {"compiler": row["compiler"], "optimization_level": row["optimization_level"], **({"options": row["options"]} if row.get("options") else {}), "two_qubit_gates": 0, "depth": 0, "compile_ms": 0.0, "fidelity": 1.0, "ok": True, "stages": []})
                if "error" in row or not (row.get("check") or {}).get("passed", True):
                    agg["ok"] = False
                    agg["reason"] = row.get("error") or (row.get("check") or {}).get("reason") or "the compiled circuit differs"
                    continue
                fid, how = self._fidelity(backend, cond, ir, st["stage"], row)
                method = method or how
                agg["two_qubit_gates"] += int(row.get("two_qubit_gates") or 0)
                agg["depth"] += int(row.get("depth") or 0)
                agg["compile_ms"] += float(row.get("compile_ms") or 0)
                # Unknown (not zero) when a stage cannot be estimated: it can never meet a target.
                agg["fidelity"] = None if fid is None or agg["fidelity"] is None else min(agg["fidelity"], fid)
                agg["stages"].append({"stage": st["stage"], "depth": row.get("depth"), "two_qubit_gates": row.get("two_qubit_gates"), "estimated_fidelity": fid})
        rows = sorted(table.values(), key=lambda r: (r["two_qubit_gates"], r["depth"], r["compile_ms"]))
        passing = [r for r in rows if r["ok"] and r["fidelity"] is not None and r["fidelity"] >= target]
        compiled = {"target": target, "backend": backend_name, "method": method, "candidates": rows, "items": []}
        if not passing:
            usable = [r for r in rows if r["ok"] and r["fidelity"] is not None]
            if not usable and any(r["ok"] for r in rows):
                raise Blocked(
                    "compile",
                    f"{method}. A fidelity target cannot be checked, so nothing was run.",
                    [{"check": "fidelity_target", "status": "error", "stage": "compile", "message": "fidelity cannot be estimated"}],
                    options=[
                        {"action": "change_backend", "label": "Run on another backend"},
                        {"action": "reduce_size", "label": f"Reduce the circuit (to {DENSITY_MATRIX_QUBITS} qubits or fewer)", "stage": stages[0]["stage"], "node": (stages[0].get("nodes") or [None])[0]},
                        {"action": "clear_target", "label": "Clear the fidelity target"},
                    ],
                    reason="fidelity_unknown",
                    report={"compile": compiled},
                )  # fmt: skip
            best = max(usable, key=lambda r: r["fidelity"]) if usable else None
            compiled["closest"] = best
            options = [
                *([{"action": "allow_approximate", "tolerance": 0.01, "label": "Allow approximate compression within 1% (state fidelity checked)"}] if not req.allow_approximate else []),
                {"action": "change_backend", "label": "Run on another backend"},
                {"action": "reduce_size", "label": "Reduce the circuit (fewer qubits or layers)", "stage": stages[0]["stage"], "node": (stages[0].get("nodes") or [None])[0]},
                *([{"action": "lower_target", "value": int(best["fidelity"] * 1000) / 1000, "label": f"Lower the target to {int(best['fidelity'] * 1000) / 1000}"}] if best else []),
            ]
            closest = f"; the closest is {best['compiler']} level {best['optimization_level']} at {best['fidelity']:.4f} (estimated, {method})" if best else ""
            raise Blocked("compile", f"No compiler meets the estimated fidelity target {target}{closest}. Nothing was run.", [{"check": "fidelity_target", "status": "error", "stage": "compile", "message": f"target {target} not met"}], options=options, reason="fidelity_not_met", report={"compile": compiled})
        chosen = passing[0]
        compiled["chosen"] = {k: chosen[k] for k in ("compiler", "optimization_level", "two_qubit_gates", "depth", "fidelity") if k in chosen} | ({"options": chosen["options"]} if chosen.get("options") else {})
        return compiled, compiled["chosen"]

    def _fidelity(self, backend: Any, cond: Any, ir: IRDocument, stage_id: str, row: dict[str, Any]) -> tuple[float | None, str]:
        """(estimated fidelity, how it was estimated) of one stage compiled one way; None when it cannot be estimated."""
        est = row.get("estimated_fidelity")
        approx = (row.get("check") or {}).get("fidelity") if row.get("approximate") else None
        if isinstance(est, dict) and est.get("value") is not None:
            value = float(est["value"]) * (float(approx) if approx else 1.0)
            return value, f"product of (1 − error rate) over {est.get('rated_ops')} rated operations of {backend.name}" + (f" ({est.get('unrated_ops')} unrated counted as error-free)" if est.get("unrated_ops") else "")
        noisy = self._density_matrix_fidelity(backend, cond, ir, stage_id, row)
        if noisy is not None:
            return noisy * (float(approx) if approx else 1.0), f"density-matrix simulation under {backend.name}'s noise model"
        if cond.noise:
            return None, f"{backend.name} has a noise model but this circuit is too large to estimate its fidelity (over {DENSITY_MATRIX_QUBITS} qubits)"
        return (float(approx) if approx else 1.0), f"{backend.name} is an ideal simulator (no noise model): fidelity 1" + (", times the approximation's state fidelity" if approx else "")

    def _density_matrix_fidelity(self, backend: Any, cond: Any, ir: IRDocument, stage_id: str, row: dict[str, Any]) -> float | None:
        if not cond.noise or not hasattr(backend, "_simulator"):
            return None
        stage = next(s for s in ir.stages if s["id"] == stage_id)
        if int(stage.get("num_qubits") or 0) > DENSITY_MATRIX_QUBITS:
            return None
        from qiskit.quantum_info import DensityMatrix, Statevector, state_fidelity
        from qiskit_aer import AerSimulator

        from qstudio_compile import lower_assembled
        from qstudio_exec.aer import bind

        assembled = StageAssembler(ir.data).assemble(stage, {})
        bindings = stage_bindings(ir.data, assembled)
        options = backend.compile_options(cond)
        options.compiler, options.optimization_level = row["compiler"], row["optimization_level"]
        options.extra = dict(row.get("options") or {})
        native = bind(lower_assembled(stage_id, assembled, sdk="qiskit", options=options).native, bindings).remove_final_measurements(inplace=False)
        if native.num_qubits > DENSITY_MATRIX_QUBITS:
            return None
        # The compiled circuit without noise is the reference: the transpile check has already shown it does what the source does.
        ideal = Statevector(native)
        sim = backend._simulator(cond, native.num_qubits)
        dm_sim = AerSimulator(method="density_matrix", noise_model=sim.options.noise_model)
        qc = native.copy()
        qc.save_density_matrix()
        rho = DensityMatrix(dm_sim.run(qc).result().data(0)["density_matrix"])
        if rho.num_qubits != ideal.num_qubits:
            return None  # a layout over extra qubits: compare only like with like
        return float(state_fidelity(rho, ideal))

    # -- 5. cost -----------------------------------------------------------------------------------
    @staticmethod
    def _uses_qpu(req: Request) -> bool:
        names = dict.fromkeys([*req.backends, *req.stage_backends.values()])
        kinds = []
        for n in names:
            try:
                kinds.append(get_backend(n).target().kind)
            except Exception:  # noqa: BLE001 - an unknown backend is the build's to report
                continue
        return "qpu" in kinds

    def _cost(self, ir: IRDocument, config: RunConfig, req: Request, who: Principal) -> dict[str, Any]:
        out: dict[str, Any] = {"metered": batteries_enabled()}
        if batteries_enabled():
            from .preview import preview

            pv = preview(ir, config, self.store, org_id=who.org_id)
            key = cache_key(ir, config)
            cached = bool(key and not req.no_cache and self.runs.cache.lookup(who.org_id, key))
            cost = preview_cost(pv.get("stages", []), cached) if pv.get("ok") else {"total": None, "complete": False}
            out.update(cost)
            total = cost.get("total")
            # The user's own threshold applies to every run; without one, only QPU runs ask (the server's confirm_qpu_above).
            threshold = self.hooks.confirm_above(who)
            mine = threshold is not None
            if not mine and self._uses_qpu(req):
                threshold = float(battery_config().batteries["spend"]["confirm_qpu_above"])
            out["threshold"] = threshold
            if threshold is not None and isinstance(total, (int, float)) and total >= threshold and req.confirm_drain != micro(total):
                whose = "your confirmation threshold" if mine else "the QPU confirmation threshold"
                raise Blocked("cost", f"This run drains {'~' if cost.get('estimate') else ''}{total} batteries, at or over {whose} of {threshold}. Confirm to run it.", reason="confirm_cost", options=[{"action": "confirm_cost", "drain": micro(total), "batteries": total}])
            out["summary"] = "Served from cache: drains 0" if cached else (f"{'~' if cost.get('estimate') else ''}{total} batteries" if total is not None else "Cost known after the run")
        else:
            out["summary"] = "Batteries are not metered on this server"
        try:
            points = self.hooks.sweep_points(ir, config) if config.sweep else 1
            self.hooks.admit(who, ir, config, not req.no_cache, req.confirm_drain, points, hardware_ok=req.hardware_approved)
        except BatteryError as exc:
            detail = exc.detail if isinstance(exc.detail, dict) else {"message": str(exc.detail)}
            options: list[dict[str, Any]] = []
            if detail.get("code") == "confirm_drain":
                options = [{"action": "confirm_cost", "drain": (detail.get("drain") or {}).get("micro")}]
            elif detail.get("code") == "concurrency" and detail.get("active"):
                # Other runs hold the plan's places (often ones stuck in the queue): offer the stop-all switch.
                options = [{"action": "stop_simulations", "label": "Stop my simulations and run this"}]
            raise Blocked("cost", str(detail.get("message") or detail), reason=str(detail.get("code") or "batteries"), options=options) from exc
        return out


# -- static checks ---------------------------------------------------------------------------------


def static_checks(ir: IRDocument, graph: dict[str, Any], sweep: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Checks that need no simulation: unused nodes, unbound parameters, qubit budgets."""
    items: list[dict[str, Any]] = []
    nodes = graph.get("nodes") or []
    edges = graph.get("edges") or []
    touched = {e.get("source") for e in edges} | {e.get("target") for e in edges}
    if len(nodes) > 1:
        for n in nodes:
            if n.get("id") not in touched:
                items.append({"check": "unused_node", "status": "warning", "node": n["id"], "stage": "checks", "message": f"{n['id']} is not connected to anything; it runs on its own.", "fix": {"action": "show_node"}})
    swept = {str(k).split(".")[-1].split("[")[0] for k in ((sweep or {}).get("params") or {})}
    assembler = StageAssembler(ir.data)
    for stage in ir.stages:
        if stage["engine"] != "quantum":
            continue
        try:
            assembled = assembler.assemble(stage, {})
        except MissingInput:
            continue
        bound = stage_bindings(ir.data, assembled)
        missing = [s for s in assembled.fragment.symbols if s not in bound and s not in swept]
        if missing:
            items.append({"check": "unbound_parameter", "status": "error", "node": stage["nodes"][0], "stage": "checks", "message": f"Stage {stage['id']} has parameters without values ({', '.join(missing)}). Bind them, wire in trained parameters, or sweep them.", "fix": {"action": "bind_or_sweep", "symbols": missing}})
    return items
