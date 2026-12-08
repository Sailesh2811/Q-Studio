"""The Studio Middleware: every run passes stages S0–S9 (docs/middleware/PLAN.md).

This package holds the parts that need no server: the stage contract
(:mod:`.stage`), the run policy (:mod:`.policy`) and the engine that runs
stages in order (:mod:`.engine`). The API hosts the stages that need its
store, batteries and backends.
"""

from .engine import Engine, EngineBlocked, MemoryCache, StageCache
from .policy import PolicyError, RunPolicy, load_policy
from .stage import (
    GROUPS,
    STAGE_IDS,
    STAGES,
    BaseStage,
    ContractError,
    RunContext,
    Skip,
    Stage,
    StageResult,
    group_of,
)

__all__ = [
    "GROUPS",
    "STAGES",
    "STAGE_IDS",
    "BaseStage",
    "ContractError",
    "Engine",
    "EngineBlocked",
    "MemoryCache",
    "PolicyError",
    "RunContext",
    "RunPolicy",
    "Skip",
    "Stage",
    "StageCache",
    "StageResult",
    "group_of",
    "load_policy",
]
