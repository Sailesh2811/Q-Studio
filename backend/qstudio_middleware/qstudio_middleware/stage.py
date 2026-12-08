"""The stage contract (docs/middleware/PLAN.md §2.1).

A stage reads named values from the run's context (``requires``), writes
named values (``provides``), says explicitly when it does not apply (a
:class:`Skip` with a reason, never a silent skip), and returns a
:class:`StageResult`. The engine checks the contract around every call.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

Mode = Literal["observe", "warn", "enforce"]
Status = Literal["passed", "warned", "failed", "skipped"]
Kind = Literal["checked", "unchecked", "rerun"]
MODES: tuple[Mode, ...] = ("observe", "warn", "enforce")
STATUSES: tuple[Status, ...] = ("passed", "warned", "failed", "skipped")


@dataclass(frozen=True)
class StageInfo:
    id: str
    group: str
    title: str


#: The ten stages, in order. Their groups are what the Run page shows on narrow screens.
STAGES: tuple[StageInfo, ...] = (
    StageInfo("s0_spec", "prepare", "Build and spec"),
    StageInfo("s1_gates", "prepare", "Verification gates"),
    StageInfo("s2_load", "optimize", "Data loading"),
    StageInfo("s3_compress", "optimize", "Compression"),
    StageInfo("s4_compile", "optimize", "Compile"),
    StageInfo("s5_suppress", "optimize", "Error suppression"),
    StageInfo("s6_bounds", "optimize", "Bounds and cost"),
    StageInfo("s7_execute", "execute", "Execute"),
    StageInfo("s8_post", "execute", "Post-process"),
    StageInfo("s9_provenance", "record", "Provenance"),
)
STAGE_IDS: tuple[str, ...] = tuple(s.id for s in STAGES)
GROUPS: tuple[tuple[str, str], ...] = (("prepare", "Prepare"), ("optimize", "Optimize"), ("execute", "Execute"), ("record", "Record"))


def group_of(stage_id: str) -> str:
    return next(s.group for s in STAGES if s.id == stage_id)


class ContractError(RuntimeError):
    """A stage broke its contract (a missing output, a result without a reason): a bug, never hidden."""


#: Why a stage did not run. ``user_setting``: the user turned checks off; ``not_available``: Studio
#: cannot do it yet; ``not_applicable``: nothing to do for this run; ``too_large``: over a size limit;
#: ``missing_input``: an earlier stage did not provide what it needs; ``stopped``: the run stopped earlier.
SKIP_CODES = ("user_setting", "not_available", "not_applicable", "too_large", "missing_input", "stopped")


@dataclass(frozen=True)
class Skip:
    reason: str
    code: str = "not_applicable"

    def __post_init__(self) -> None:
        if not self.reason.strip():
            raise ContractError("a skip needs a reason")
        if self.code not in SKIP_CODES:
            raise ContractError(f"unknown skip code {self.code!r}")


@dataclass
class StageResult:
    status: Status
    #: Required unless the stage passed: what happened, in words a user can read.
    reason: str | None = None
    #: Structured findings: {check, status (passed|info|warning|error), message, node?, field?, expected?, actual?, fix?}.
    items: list[dict[str, Any]] = field(default_factory=list)
    #: What the stage provides to later stages (its ``provides`` keys) and anything else it wants recorded.
    outputs: dict[str, Any] = field(default_factory=dict)
    #: Shown in the report (e.g. the cost summary); never read by other stages.
    summary: str | None = None
    skip_code: str | None = None
    # Set by the engine.
    ms: float = 0.0
    cached: bool = False
    key: str = ""
    mode: Mode = "observe"
    blocking: bool = False

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ContractError(f"unknown status {self.status!r}")
        if self.status != "passed" and not (self.reason or "").strip():
            raise ContractError(f"a {self.status} result needs a reason")

    @classmethod
    def skipped(cls, skip: Skip) -> StageResult:
        return cls("skipped", skip.reason, skip_code=skip.code)


@dataclass
class RunContext:
    """One run's way through the stages.

    ``kind``: ``checked`` (the user asked for checks), ``unchecked`` (checks turned off) or ``rerun``.
    ``hardware``: the run uses a real QPU (checks can never be turned off for it).
    ``values``: what stages read and write, by name. ``host``: the server objects hosted stages use
    (store, principal, request…); never hashed, never recorded.
    """

    kind: Kind
    org_id: str
    hardware: bool = False
    values: dict[str, Any] = field(default_factory=dict)
    host: dict[str, Any] = field(default_factory=dict)

    def __contains__(self, key: str) -> bool:
        return key in self.values

    def __getitem__(self, key: str) -> Any:
        return self.values[key]

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)


@runtime_checkable
class Stage(Protocol):
    id: str
    #: Bump when what the stage does changes: older cached results are not reused.
    version: str
    requires: tuple[str, ...]
    provides: tuple[str, ...]
    #: Results may be reused by content (``key``); outputs must then be JSON values.
    cacheable: bool

    def applies(self, ctx: RunContext, policy: Any) -> Skip | None: ...

    def key(self, ctx: RunContext) -> str: ...

    def run(self, ctx: RunContext, policy: Any) -> StageResult: ...


def content_hash(value: Any) -> str:
    """sha256 of a JSON value with sorted keys (the cache key's building block)."""
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()


class BaseStage:
    """Defaults for a stage: applies always, keyed by its required values, not cached."""

    id = ""
    version = "1"
    requires: tuple[str, ...] = ()
    provides: tuple[str, ...] = ()
    cacheable = False

    def applies(self, ctx: RunContext, policy: Any) -> Skip | None:
        return None

    def key(self, ctx: RunContext) -> str:
        return content_hash({k: ctx.get(k) for k in self.requires})

    def run(self, ctx: RunContext, policy: Any) -> StageResult:  # pragma: no cover - every stage overrides it
        raise NotImplementedError
