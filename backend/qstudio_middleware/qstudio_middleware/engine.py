"""Runs stages in order under a policy, checks their contract, and keeps a report.

For each stage the engine:

1. skips it, with a reason, when the run has already stopped, when an
   earlier stage did not provide what it needs, or when the stage says it
   does not apply (never a silent skip);
2. otherwise computes its cache key (the stage's own content key, its
   version, the policy hash and the org) and reuses a cached result when the
   stage allows it, marking it ``cached``;
3. runs it in a span ``qstudio.middleware.<stage>`` and checks the result:
   every ``provides`` value is present when it passed or warned, and it
   writes nothing it did not declare;
4. blocks only when the stage failed **and** its mode is ``enforce``. A stage
   may also raise (the Phase 1.9 checks block that way, as they always have):
   the engine records it as failed and blocking, then re-raises.

Every stage after a block is recorded as skipped (``stopped``), so the report
always lists every stage with what really happened to it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol

from .policy import RunPolicy
from .stage import (
    STAGE_IDS,
    STAGES,
    ContractError,
    RunContext,
    Skip,
    Stage,
    StageResult,
    content_hash,
)

REPORT_VERSION = 1

try:  # spans when OpenTelemetry is installed (it is with the API); a no-op otherwise
    from opentelemetry import trace

    _tracer: Any = trace.get_tracer("qstudio.middleware")
except ImportError:  # pragma: no cover - the package depends on opentelemetry-api
    _tracer = None


class StageCache(Protocol):
    def get(self, org_id: str, key: str) -> dict[str, Any] | None: ...

    def put(self, org_id: str, key: str, value: dict[str, Any]) -> None: ...


class MemoryCache:
    """A stage cache in memory (tests, and the SDK on one machine)."""

    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], dict[str, Any]] = {}

    def get(self, org_id: str, key: str) -> dict[str, Any] | None:
        return self.rows.get((org_id, key))

    def put(self, org_id: str, key: str, value: dict[str, Any]) -> None:
        self.rows[(org_id, key)] = value


class EngineBlocked(Exception):
    """A stage in ``enforce`` mode failed: the run stops here."""

    def __init__(self, stage_id: str, result: StageResult) -> None:
        super().__init__(result.reason or f"{stage_id} failed")
        self.stage = stage_id
        self.result = result


def _info(stage_id: str) -> Any:
    return next(s for s in STAGES if s.id == stage_id)


class Engine:
    def __init__(
        self,
        stages: Sequence[Stage],
        policy: RunPolicy,
        *,
        cache: StageCache | None = None,
        emit: Callable[[dict[str, Any]], None] | None = None,
        on_failure: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        ids = [s.id for s in stages]
        if len(set(ids)) != len(ids):
            raise ContractError("a stage appears twice")
        unknown = [i for i in ids if i not in STAGE_IDS]
        if unknown:
            raise ContractError(f"unknown stage(s) {unknown}")
        if ids != [i for i in STAGE_IDS if i in ids]:
            raise ContractError("stages must be in order S0 to S9")
        self.stages = list(stages)
        self.policy = policy
        self.cache = cache
        self.emit = emit or (lambda e: None)
        self.on_failure = on_failure
        self.report: dict[str, Any] = {}

    # -- one run -----------------------------------------------------------------------------------
    def run(self, ctx: RunContext) -> dict[str, Any]:
        """Run every stage; returns the report. Raises :class:`EngineBlocked`, or what a stage raised, after recording."""
        t0 = time.perf_counter()
        self.report = {
            "version": REPORT_VERSION,
            "kind": ctx.kind,
            "hardware": ctx.hardware,
            "policy": self.policy.hash,
            "stages": [],
            "blocked": None,
            "route": None,
        }
        stopped: str | None = None
        error: BaseException | None = None
        for stage in self.stages:
            if stopped is not None:
                self._record(stage, StageResult.skipped(Skip(f"Not run: the run stopped at {_info(stopped).title}.", "stopped")))
                continue
            result, raised = self._one(stage, ctx)
            self._record(stage, result)
            if raised is not None:
                stopped, error = stage.id, raised
                self._route(stage.id, result, raised)
                self.report["blocked"] = {"stage": stage.id, "reason": result.reason}
            elif result.status == "failed":
                self._route(stage.id, result, None)
                if result.blocking:
                    stopped = stage.id
                    error = EngineBlocked(stage.id, result)
                    self.report["blocked"] = {"stage": stage.id, "reason": result.reason}
        self.report["total_ms"] = round((time.perf_counter() - t0) * 1000, 2)
        if error is not None:
            raise error
        return self.report

    def _one(self, stage: Stage, ctx: RunContext) -> tuple[StageResult, BaseException | None]:
        missing = [k for k in stage.requires if k not in ctx]
        if missing:
            return StageResult.skipped(Skip(f"Needs {', '.join(missing)}, which no earlier stage provided.", "missing_input")), None
        skip = stage.applies(ctx, self.policy)
        if skip is not None:
            if not isinstance(skip, Skip):
                raise ContractError(f"{stage.id}.applies returned {type(skip).__name__}, not Skip or None")
            return StageResult.skipped(skip), None
        mode = self.policy.mode(stage.id)
        key = content_hash({"stage": stage.id, "v": stage.version, "in": stage.key(ctx), "policy": self.policy.hash, "org": ctx.org_id})
        if stage.cacheable and self.cache is not None:
            hit = self.cache.get(ctx.org_id, key)
            if hit is not None:
                result = StageResult(**hit)
                result.cached, result.key, result.mode = True, key, mode
                ctx.values.update(result.outputs)
                self.emit({"type": "middleware", "stage": stage.id, "status": result.status, "cached": True, "ms": result.ms})
                return result, None
        self.emit({"type": "middleware", "stage": stage.id, "status": "running"})
        start = time.perf_counter()
        span = _tracer.start_as_current_span(f"qstudio.middleware.{stage.id}", attributes={"qstudio.middleware.stage": stage.id, "qstudio.middleware.mode": mode}) if _tracer else None
        with span if span is not None else _null():
            try:
                result = stage.run(ctx, self.policy)
            except Exception as exc:  # noqa: BLE001 - recorded, then re-raised by run()
                ms = round((time.perf_counter() - start) * 1000, 2)
                failed = StageResult("failed", str(exc) or type(exc).__name__, items=list(getattr(exc, "items", []) or []), ms=ms, key=key, mode=mode, blocking=True)
                self.emit({"type": "middleware", "stage": stage.id, "status": "failed", "ms": ms, "reason": failed.reason})
                return failed, exc
            if not isinstance(result, StageResult):
                raise ContractError(f"{stage.id}.run returned {type(result).__name__}, not StageResult")
            extra = sorted(set(result.outputs) - set(stage.provides))
            if extra:
                raise ContractError(f"{stage.id} wrote {extra}, which it does not declare in provides")
            if result.status in ("passed", "warned"):
                absent = [k for k in stage.provides if k not in result.outputs]
                if absent:
                    raise ContractError(f"{stage.id} {result.status} without providing {absent}")
            result.ms = round((time.perf_counter() - start) * 1000, 2)
            result.key, result.mode = key, mode
            result.blocking = result.status == "failed" and mode == "enforce"
            if span is not None:
                current = trace.get_current_span()
                current.set_attribute("qstudio.middleware.status", result.status)
                current.set_attribute("qstudio.middleware.cached", False)
        ctx.values.update(result.outputs)
        if stage.cacheable and self.cache is not None and result.status in ("passed", "warned"):
            self.cache.put(ctx.org_id, key, {"status": result.status, "reason": result.reason, "items": result.items, "outputs": result.outputs, "summary": result.summary, "ms": result.ms})
        self.emit({"type": "middleware", "stage": stage.id, "status": result.status, "ms": result.ms, **({"reason": result.reason} if result.reason else {})})
        return result, None

    def _record(self, stage: Stage, r: StageResult) -> None:
        info = _info(stage.id)
        row: dict[str, Any] = {
            "id": stage.id,
            "group": info.group,
            "title": info.title,
            "status": r.status,
            "reason": r.reason,
            "mode": r.mode if r.status != "skipped" else self.policy.mode(stage.id),
            "ms": r.ms,
            "cached": r.cached,
            "key": r.key,
            "blocking": r.blocking,
            "items": r.items,
        }
        if r.skip_code:
            row["skip"] = r.skip_code
        if r.summary:
            row["summary"] = r.summary
        if r.status == "skipped":
            self.emit({"type": "middleware", "stage": stage.id, "status": "skipped", "reason": r.reason, "skip": r.skip_code})
        self.report["stages"].append(row)

    def _route(self, stage_id: str, result: StageResult, exc: BaseException | None) -> None:
        """Failure routing: the first error at a node names the node and field responsible."""
        for item in result.items:
            if item.get("status") == "error" and item.get("node"):
                route = {"stage": stage_id, **{k: item[k] for k in ("node", "field", "message", "fix", "check") if item.get(k) is not None}}
                self.report["route"] = route
                if self.on_failure is not None:
                    self.on_failure(stage_id, route)
                return


class _null:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *exc: object) -> None:
        return None
