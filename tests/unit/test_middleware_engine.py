"""Phase 2.3 M1: the stage contract, the run policy and the engine (docs/middleware/PLAN.md §2)."""

from __future__ import annotations

import random
from pathlib import Path
from typing import Any, ClassVar

import pytest
from qstudio_middleware import (
    STAGE_IDS,
    BaseStage,
    ContractError,
    Engine,
    EngineBlocked,
    MemoryCache,
    PolicyError,
    RunContext,
    Skip,
    StageResult,
    load_policy,
)

ALL_OBSERVE = {s: "observe" for s in STAGE_IDS}


def policy(tmp_path: Path, **modes: str) -> Any:
    f = tmp_path / "middleware.yaml"
    import yaml

    f.write_text(yaml.safe_dump({"version": 1, "stages": {**ALL_OBSERVE, **modes}}))
    return load_policy(f)


class Fake(BaseStage):
    """A stage whose behaviour a test sets: status, outputs, skip, raise, and a call counter."""

    def __init__(self, sid: str, *, requires: tuple[str, ...] = (), provides: tuple[str, ...] = (), status: str = "passed", outputs: dict[str, Any] | None = None, skip: Skip | None = None, boom: Exception | None = None, cacheable: bool = False, items: list[dict[str, Any]] | None = None) -> None:
        self.id = sid
        self.requires = requires
        self.provides = provides
        self.status = status
        self.outputs = outputs if outputs is not None else {k: f"{sid}:{k}" for k in provides}
        self.skip = skip
        self.boom = boom
        self.cacheable = cacheable
        self.items = items or []
        self.calls = 0

    def applies(self, ctx: RunContext, policy: Any) -> Skip | None:
        return self.skip

    def run(self, ctx: RunContext, policy: Any) -> StageResult:
        self.calls += 1
        if self.boom:
            raise self.boom
        return StageResult(self.status, None if self.status == "passed" else f"{self.id} {self.status}", items=self.items, outputs=dict(self.outputs))  # type: ignore[arg-type]


def ctx(**values: Any) -> RunContext:
    return RunContext(kind="checked", org_id="org", values=dict(values))


# -- the contract ----------------------------------------------------------------------------------


def test_a_result_that_did_not_pass_needs_a_reason() -> None:
    with pytest.raises(ContractError):
        StageResult("failed")
    with pytest.raises(ContractError):
        StageResult("skipped", "  ")
    with pytest.raises(ContractError):
        Skip("")
    with pytest.raises(ContractError):
        Skip("why", "made_up_code")
    StageResult("passed")


def test_stages_must_be_known_unique_and_in_order(tmp_path: Path) -> None:
    p = policy(tmp_path)
    with pytest.raises(ContractError):
        Engine([Fake("s1_gates"), Fake("s0_spec")], p)
    with pytest.raises(ContractError):
        Engine([Fake("s0_spec"), Fake("s0_spec")], p)
    with pytest.raises(ContractError):
        Engine([Fake("s11_magic")], p)


def test_every_stage_is_reported_and_skips_say_why(tmp_path: Path) -> None:
    stages = [Fake(s) for s in STAGE_IDS]
    stages[2].skip = Skip("Data loading is not available yet.", "not_available")
    report = Engine(stages, policy(tmp_path)).run(ctx())
    assert [s["id"] for s in report["stages"]] == list(STAGE_IDS)
    row = report["stages"][2]
    assert row["status"] == "skipped" and row["skip"] == "not_available" and row["reason"]
    assert stages[2].calls == 0
    assert all(s["status"] == "passed" for i, s in enumerate(report["stages"]) if i != 2)
    assert {s["group"] for s in report["stages"]} == {"prepare", "optimize", "execute", "record"}


def test_a_missing_input_is_an_explicit_skip_not_a_crash(tmp_path: Path) -> None:
    a = Fake("s0_spec", provides=("ir",), skip=Skip("Checks are off.", "user_setting"))
    b = Fake("s1_gates", requires=("ir",))
    report = Engine([a, b], policy(tmp_path)).run(ctx())
    assert report["stages"][1]["skip"] == "missing_input" and "ir" in report["stages"][1]["reason"]
    assert b.calls == 0


def test_outputs_must_match_provides(tmp_path: Path) -> None:
    p = policy(tmp_path)
    with pytest.raises(ContractError, match="without providing"):
        Engine([Fake("s0_spec", provides=("ir",), outputs={})], p).run(ctx())
    with pytest.raises(ContractError, match="does not declare"):
        Engine([Fake("s0_spec", outputs={"secret": 1})], p).run(ctx())


# -- modes -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["observe", "warn"])
def test_observe_and_warn_never_block(tmp_path: Path, mode: str) -> None:
    stages = [Fake("s0_spec"), Fake("s1_gates", status="failed"), Fake("s2_load")]
    report = Engine(stages, policy(tmp_path, s1_gates=mode)).run(ctx())
    row = report["stages"][1]
    assert row["status"] == "failed" and row["mode"] == mode and row["blocking"] is False
    assert report["blocked"] is None and stages[2].calls == 1


def test_enforce_blocks_and_later_stages_say_they_did_not_run(tmp_path: Path) -> None:
    stages = [Fake("s0_spec"), Fake("s1_gates", status="failed"), Fake("s2_load"), Fake("s9_provenance")]
    engine = Engine(stages, policy(tmp_path, s1_gates="enforce"))
    with pytest.raises(EngineBlocked) as info:
        engine.run(ctx())
    assert info.value.stage == "s1_gates"
    rows = engine.report["stages"]
    assert rows[1]["blocking"] is True and engine.report["blocked"]["stage"] == "s1_gates"
    assert [r["skip"] for r in rows[2:]] == ["stopped", "stopped"]
    assert stages[2].calls == 0 and stages[3].calls == 0


def test_a_raising_stage_is_recorded_then_reraised(tmp_path: Path) -> None:
    class LegacyBlock(Exception):
        items: ClassVar[list[dict[str, Any]]] = [{"check": "unbound_parameter", "status": "error", "node": "c", "message": "theta has no value", "fix": {"action": "bind_or_sweep"}}]

    routed: list[tuple[str, dict[str, Any]]] = []
    stages = [Fake("s0_spec"), Fake("s1_gates", boom=LegacyBlock("blocked at c")), Fake("s7_execute")]
    engine = Engine(stages, policy(tmp_path), on_failure=lambda s, r: routed.append((s, r)))
    with pytest.raises(LegacyBlock):
        engine.run(ctx())
    assert engine.report["stages"][1]["status"] == "failed" and engine.report["stages"][1]["blocking"] is True
    assert engine.report["stages"][2]["skip"] == "stopped"
    assert routed == [("s1_gates", {"stage": "s1_gates", "node": "c", "message": "theta has no value", "fix": {"action": "bind_or_sweep"}, "check": "unbound_parameter"})]
    assert engine.report["route"]["node"] == "c"


def test_failure_routing_names_the_node_even_when_observing(tmp_path: Path) -> None:
    routed: list[str] = []
    s = Fake("s1_gates", status="failed", items=[{"check": "x", "status": "warning", "node": "a", "message": "m"}, {"check": "y", "status": "error", "node": "b", "field": "params.n", "message": "m"}])
    report = Engine([s], policy(tmp_path), on_failure=lambda st, r: routed.append(r["node"])).run(ctx())
    assert routed == ["b"] and report["route"]["field"] == "params.n"


# -- cache -----------------------------------------------------------------------------------------


def test_cache_by_content_marks_hits_and_respects_policy_and_org(tmp_path: Path) -> None:
    cache = MemoryCache()
    s = Fake("s4_compile", requires=("ir",), provides=("compiled",), cacheable=True)
    p = policy(tmp_path)
    first = Engine([s], p, cache=cache).run(ctx(ir="A"))
    second = Engine([s], p, cache=cache).run(ctx(ir="A"))
    assert s.calls == 1 and first["stages"][0]["cached"] is False and second["stages"][0]["cached"] is True
    assert first["stages"][0]["key"] == second["stages"][0]["key"]
    Engine([s], p, cache=cache).run(ctx(ir="B"))  # other content
    assert s.calls == 2
    Engine([s], policy(tmp_path, s4_compile="warn"), cache=cache).run(ctx(ir="A"))  # other policy
    assert s.calls == 3
    Engine([s], p, cache=cache).run(RunContext(kind="checked", org_id="other", values={"ir": "A"}))  # other org
    assert s.calls == 4


def test_failed_results_are_never_cached(tmp_path: Path) -> None:
    cache = MemoryCache()
    s = Fake("s4_compile", status="failed", cacheable=True)
    Engine([s], policy(tmp_path), cache=cache).run(ctx())
    Engine([s], policy(tmp_path), cache=cache).run(ctx())
    assert s.calls == 2 and not cache.rows


def test_events_report_running_then_the_outcome(tmp_path: Path) -> None:
    events: list[dict[str, Any]] = []
    Engine([Fake("s0_spec"), Fake("s2_load", skip=Skip("Not available yet.", "not_available"))], policy(tmp_path), emit=events.append).run(ctx())
    assert [(e["stage"], e["status"]) for e in events] == [("s0_spec", "running"), ("s0_spec", "passed"), ("s2_load", "skipped")]


# -- property: random pipelines keep the contract ---------------------------------------------------


@pytest.mark.parametrize("seed", range(40))
def test_random_pipelines_keep_the_contract(tmp_path: Path, seed: int) -> None:
    """Pre-conditions hold before each run, post-conditions after, the same key gives the same result,
    and a second run over the same context is identical (idempotence)."""
    rng = random.Random(seed)
    ids = sorted(rng.sample(STAGE_IDS, rng.randint(1, len(STAGE_IDS))), key=STAGE_IDS.index)
    produced: list[str] = []
    stages = []
    for i, sid in enumerate(ids):
        requires = tuple(rng.sample(produced, min(len(produced), rng.randint(0, 2))))
        provides = (f"v{i}",) if rng.random() < 0.7 else ()
        status = rng.choice(["passed", "passed", "warned", "failed"])
        skip = Skip("Not applicable to this run.") if rng.random() < 0.15 else None
        stages.append(Fake(sid, requires=requires, provides=provides, status=status, skip=skip, cacheable=rng.random() < 0.5))
        produced += provides
    modes = {sid: rng.choice(["observe", "warn", "enforce"]) for sid in ids}
    p = policy(tmp_path, **modes)
    cache = MemoryCache()

    def once() -> tuple[dict[str, Any], RunContext]:
        c = ctx(seed=seed)
        engine = Engine(stages, p, cache=cache)
        try:
            engine.run(c)
        except EngineBlocked:
            pass
        return engine.report, c

    r1, c1 = once()
    r2, c2 = once()
    strip = lambda r: [{k: v for k, v in s.items() if k not in ("ms", "cached")} for s in r["stages"]]
    assert strip(r1) == strip(r2) and c1.values == c2.values
    blocked_at = None
    for st, row in zip(stages, r1["stages"], strict=True):
        assert row["status"] in ("passed", "warned", "failed", "skipped")
        if row["status"] != "passed":
            assert row["reason"]
        if blocked_at is not None:
            assert row["skip"] == "stopped"
            continue
        if row["status"] in ("passed", "warned"):
            assert all(k in c1.values for k in st.requires) and all(k in c1.values for k in st.provides)
        if row["status"] == "failed" and modes[st.id] == "enforce":
            assert row["blocking"]
            blocked_at = st.id
    assert (r1["blocked"] or {}).get("stage") == blocked_at


# -- policy ----------------------------------------------------------------------------------------


#: The modes approved so far (Phase 2.4 §0.3): S0 and S1 warn; S4 and S6 wait for the missing
#: comparisons; S2, S3, S5 wait for hardware fixtures; nothing new is enforced.
SHIPPED = {"s0_spec": "warn", "s1_gates": "warn", "s7_execute": "enforce"}


def test_the_shipped_policy_matches_the_approved_promotions() -> None:
    p = load_policy()
    assert {s: p.mode(s) for s in STAGE_IDS} == {s: SHIPPED.get(s, "observe") for s in STAGE_IDS}
    assert len(p.hash) == 64


def test_policy_layers_and_validation(tmp_path: Path) -> None:
    base = policy(tmp_path)
    f = tmp_path / "middleware.yaml"
    layered = load_policy(f, project={"stages": {"s1_gates": "warn"}}, run={"stages": {"s1_gates": "enforce"}, "thresholds": {"fidelity_target": 0.9}})
    assert layered.mode("s1_gates") == "enforce" and layered.data["thresholds"]["fidelity_target"] == 0.9
    assert layered.hash != base.hash
    for bad in ({"stages": {"s1_gates": "block"}}, {"stages": {"s42": "observe"}}, {"stagez": {}}, {"version": 2}):
        with pytest.raises(PolicyError):
            load_policy(f, run=bad)
    f.write_text("version: 1\nstages: {s0_spec: observe}\n")
    with pytest.raises(PolicyError, match="every stage"):
        load_policy(f)
