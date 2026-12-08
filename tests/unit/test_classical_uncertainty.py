"""The optional ``uncertainty`` on classical output ports (Phase 2.0, node-manifest v0.4) and the
stage cache honouring the contract's ``deterministic`` flag (Phase 2.0 M1 fix)."""

from __future__ import annotations

import copy
import json
from typing import Any

import jsonschema
import numpy as np
import pytest

from conftest import ROOT
from qstudio import Graph
from qstudio_exec import RunConfig, Runner
from qstudio_exec.boundary import ContractError, check_uncertainty, check_value, serialize_output
from qstudio_nodes.registry import builtin_manifests

DECL = {"kind": "discretization", "method": "gci-2grid", "unit": "same-as-value", "observed_order": True}
EST = {"u": 0.012, "method": "gci-2grid", "grids": [64, 128], "p": 1.98, "Fs": 3.0}


def test_a_scalar_port_may_carry_value_and_uncertainty() -> None:
    spec = {"name": "nu", "dtype": "float64", "shape": [], "format": "json", "uncertainty": DECL}
    check_value({"value": 4.52, "uncertainty": EST}, spec, "n.nu")
    check_value(4.52, spec, "n.nu")  # the estimate stays optional
    out = serialize_output({"value": 4.52, "uncertainty": EST}, spec, 1_000_000, "n.nu")
    assert out["parts"]["value"]["format"] == "json"
    with pytest.raises(ContractError, match="declared float64"):
        check_value({"value": "high", "uncertainty": EST}, spec, "n.nu")


def test_records_carry_estimates_on_their_metrics() -> None:
    spec = {"name": "metrics", "dtype": "record", "format": "json", "uncertainty": DECL}
    value = {"Nu": {"value": 4.5, "unit": None, "uncertainty": EST}, "u_max": {"value": 34.7, "unit": "m/s"}}
    check_value(value, spec, "m.metrics")
    bad = copy.deepcopy(value)
    bad["Nu"]["uncertainty"]["grids"] = [64, 128, 256]
    with pytest.raises(ContractError, match=r"m.metrics.Nu: gci-2grid needs grids as a list of 2"):
        check_value(bad, spec, "m.metrics")


@pytest.mark.parametrize(
    ("est", "match"),
    [
        ({**EST, "u": -1.0}, "u must be a finite number >= 0"),
        ({**EST, "u": float("nan")}, "u must be a finite number >= 0"),
        ({**EST, "method": "gci-3grid"}, "differs from the declared"),
        ({**EST, "grids": [64, 0]}, "positive integers"),
        ({**EST, "Fs": 0}, "Fs must be positive"),
        ({**EST, "p": "two"}, "p must be a finite number"),
        ({**EST, "sigma": 1}, "unknown uncertainty fields"),
        (0.01, "must be an object"),
    ],
)
def test_malformed_estimates_are_refused(est: Any, match: str) -> None:
    with pytest.raises(ContractError, match=match):
        check_uncertainty({"value": 1.0, "uncertainty": est}, DECL, "n.x")


def test_method_none_forbids_an_estimate_and_bad_declarations_are_refused() -> None:
    none = {"kind": "discretization", "method": "none"}
    check_uncertainty({"a": {"value": 1.0}}, none, "n.x")
    with pytest.raises(ContractError, match="declares method 'none'"):
        check_uncertainty({"a": {"value": 1.0, "uncertainty": EST}}, none, "n.x")
    for decl, match in (({"kind": "statistical", "method": "none"}, "kind"), ({"kind": "discretization", "method": "magic"}, "method"), ({**DECL, "extra": 1}, "unknown")):
        with pytest.raises(ContractError, match=match):
            check_uncertainty(1.0, decl, "n.x")


def test_an_estimate_cannot_cross_as_npy() -> None:
    spec = {"name": "x", "dtype": "float64", "shape": [], "format": "npy", "uncertainty": DECL}
    with pytest.raises(ContractError, match="crosses as json"):
        serialize_output({"value": 1.0, "uncertainty": EST}, spec, 1_000_000, "n.x")


def test_ports_without_the_declaration_are_unchanged() -> None:
    spec = {"name": "v", "dtype": "float64", "shape": [-1], "format": "npy"}
    check_value(np.array([1.0, 2.0]), spec, "n.v")
    with pytest.raises(ContractError, match="declared float64"):
        check_value({"value": 1.0, "uncertainty": EST}, spec, "n.v")


def test_manifest_schema_v04_adds_the_optional_uncertainty() -> None:
    v3 = json.loads((ROOT / "schemas" / "node-manifest-v0.3.json").read_text())
    v4 = json.loads((ROOT / "schemas" / "node-manifest-v0.4.json").read_text())
    lbm = next(m for m in builtin_manifests() if m["id"] == "lbm_flow")
    jsonschema.validate(lbm, v4)
    bad = copy.deepcopy(lbm)
    bad["classical"]["outputs"][0]["uncertainty"]["method"] = "magic"
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(bad, v4)
    # Additive: every manifest without the new field still validates against v0.3.
    for m in builtin_manifests():
        if "uncertainty" not in json.dumps(m.get("classical") or {}):
            jsonschema.validate(m, v3)


# -- the stage cache and the deterministic flag ----------------------------------------


class _Cache:
    def __init__(self) -> None:
        self.entries: dict[str, dict[str, Any]] = {}

    def get(self, key: str) -> dict[str, Any] | None:
        return self.entries.get(key)

    def put(self, key: str, entry: dict[str, Any]) -> None:
        self.entries[key] = entry


def _flow_ir() -> Any:
    """One classical stage (lbm_flow) whose outputs are plain JSON, so the stage cache can store them."""
    from physicskit import channel_scenario
    from qstudio.nodes import CLASSES
    from qstudio_build import IRDocument

    g = Graph("flow")
    g.add(CLASSES["lbm_flow"](scenario=channel_scenario(max_steps=50)), "flow")
    return IRDocument(g.build())


def _cache_hits(ir: Any, cache: _Cache, store: Any = None) -> list[str]:
    """Stages served from ``cache``; ``store`` is the field store shared by the runs (as the org's blobs are)."""
    from qstudio_physics.frames import MemoryFieldStore

    events: list[dict[str, Any]] = []
    Runner(ir, RunConfig(backends=["menos"], stage_cache=cache, field_store=store if store is not None else MemoryFieldStore()), emit=events.append).run()
    return [e["stage"] for e in events if e["type"] == "cache_hit"]


def test_a_deterministic_classical_stage_is_reused_from_the_stage_cache() -> None:
    from qstudio_physics.frames import MemoryFieldStore

    ir = _flow_ir()
    (stage,) = ir.data["stages"]
    assert stage["engine"] == "classical" and ir.data["nodes"]["flow"]["classical"]["deterministic"] is True
    cache, store = _Cache(), MemoryFieldStore()
    assert _cache_hits(ir, cache, store) == []
    assert len(cache.entries) == 1
    assert _cache_hits(ir, cache, store) == [stage["id"]]


def test_a_cached_stage_whose_stored_fields_are_gone_is_recomputed() -> None:
    """M4: the cached outputs name stored field files; if those were deleted the stage runs again."""
    ir = _flow_ir()
    cache = _Cache()
    assert _cache_hits(ir, cache) == []
    # A new, empty store: the files the cache entry references do not exist there.
    assert _cache_hits(ir, cache) == []


def test_a_non_deterministic_classical_stage_is_never_cached() -> None:
    from qstudio_build import IRDocument

    data = copy.deepcopy(_flow_ir().data)
    data["nodes"]["flow"]["classical"]["deterministic"] = False
    ir = IRDocument(data)
    cache = _Cache()
    assert _cache_hits(ir, cache) == []
    assert cache.entries == {}  # not even stored
    assert _cache_hits(ir, cache) == []
