"""PennyLane adapter/backends: gate-by-gate equivalence with Qiskit, bit order, limits."""

from __future__ import annotations

import math

import numpy as np
import pytest

from qstudio_compile import CompileOptions, lower_assembled
from qstudio_compile.pennylane_adapter import UnsupportedForPennyLane
from qstudio_exec import ConditionSet, get_backend
from qstudio_nodes import Fragment, sym
from qstudio_nodes.assemble import AssembledStage


def every_op() -> Fragment:
    f = Fragment(4)
    sub = Fragment(2).g("h", 0).g("cx", 0, 1).g("rz", 1, params=[sym("theta", 1)])
    f.subs["blk"] = sub
    f.ops.append({"op": "prep", "q": [0, 1], "amps": [0.6, 0.0, 0.0, 0.8]})
    for name in ["h", "x", "y", "z", "s", "sdg", "t", "tdg", "sx", "id"]:
        f.g(name, 2)
    f.g("rx", 0, params=[0.3]).g("ry", 1, params=[sym("theta", 0, mul=2.0, add=0.1)]).g("rz", 2, params=[-0.7])
    f.g("p", 3, params=[0.4]).g("u", 3, params=[0.5, 0.6, 0.7])
    f.g("cx", 0, 1).g("cy", 1, 2).g("cz", 2, 3).g("ch", 3, 0).g("cp", 0, 2, params=[0.9])
    f.g("crx", 1, 3, params=[0.2]).g("cry", 2, 0, params=[0.3]).g("crz", 3, 1, params=[0.4])
    f.g("rzz", 0, 3, params=[1.1]).g("swap", 1, 2).g("cswap", 0, 1, 3).g("ccx", 0, 1, 2).g("ccz", 1, 2, 3)
    f.g("mcx", 0, 1, 2, 3).g("mcz", 0, 1, 3, 2).g("mcp", 1, 2, 3, 0, params=[0.8])
    f.call("blk", [1, 3])
    f.call("blk", [2, 0], inv=True)
    f.call("blk", [3, 1, 0], ctrl=1, pow=3)
    f.symbols = {"theta": 2}
    return f


def probabilities(backend: str, frag: Fragment, bindings: dict[str, list[float]]) -> dict[str, float]:
    b = get_backend(backend)
    art = lower_assembled("s0", AssembledStage(frag), sdk=b.sdk, options=b.compile_options(b.requirements()))
    raw = b.run(art, b.requirements(), bindings)
    assert raw.probabilities is not None
    return raw.probabilities


@pytest.mark.parametrize("pl", ["pennylane_default", "pennylane_lightning"])
def test_every_op_matches_qiskit(pl: str) -> None:
    bindings = {"theta": [0.37, -1.2]}
    ref = probabilities("aer_statevector", every_op(), bindings)
    got = probabilities(pl, every_op(), bindings)
    keys = sorted(set(ref) | set(got))
    assert np.allclose([ref.get(k, 0) for k in keys], [got.get(k, 0) for k in keys], atol=1e-9)


def test_counts_keep_qiskit_bit_order_per_register() -> None:
    f = Fragment(3).g("x", 0).g("x", 2)
    f.ops.append({"op": "measure", "q": [0], "c": "a", "b": [1]})  # a[1] = q0 = 1
    f.ops.append({"op": "measure", "q": [2], "c": "b", "b": [0]})  # b[0] = q2 = 1
    f.ops.append({"op": "measure", "q": [1], "c": "a", "b": [0]})  # a[0] = q1 = 0
    f.cregs = {"a": 2, "b": 1}
    for name in ["aer_shots", "pennylane_default"]:
        b = get_backend(name)
        art = lower_assembled("s0", AssembledStage(f), sdk=b.sdk, options=b.compile_options(b.requirements()))
        raw = b.run(art, ConditionSet(shots=50), {})
        assert raw.counts == {"a": {"10": 50}, "b": {"1": 50}}, name


@pytest.mark.parametrize(
    ("ops", "msg"),
    [
        ([{"op": "measure", "q": [0], "c": "c"}, {"op": "x", "q": [0]}], "after it was measured"),
        ([{"op": "reset", "q": [0]}], "dynamic circuits"),
        ([{"op": "measure", "q": [0], "c": "c"}, {"op": "if", "c": "c", "value": 1, "body": [{"op": "x", "q": [1]}]}], "dynamic circuits"),
    ],
)
def test_unsupported_features_are_rejected_clearly(ops: list[dict], msg: str) -> None:
    f = Fragment(2, ops=ops, cregs={"c": 1})
    with pytest.raises(UnsupportedForPennyLane, match=msg):
        lower_assembled("s0", AssembledStage(f), sdk="pennylane", options=CompileOptions())


def test_exact_expectations_match() -> None:
    frag = Fragment(2).g("ry", 0, params=[sym("theta", 0)]).g("cx", 0, 1).g("rx", 1, params=[0.4])
    frag.symbols = {"theta": 1}
    labels = ["ZZ", "XI", "IY", "ZI", "II"]
    out = {}
    for name in ["aer_statevector", "pennylane_default"]:
        b = get_backend(name)
        art = lower_assembled("s0", AssembledStage(frag), sdk=b.sdk, options=b.compile_options(b.requirements()))
        out[name] = b.expectation(art, labels, {"theta": [0.7]}, b.requirements())
    assert np.allclose(out["aer_statevector"], out["pennylane_default"], atol=1e-9)
    assert out["pennylane_default"][-1] == 1.0


def test_generated_pennylane_source_runs() -> None:
    frag = Fragment(2).g("h", 0).call("blk", [0, 1], ctrl=0)
    frag.subs["blk"] = Fragment(2).g("cx", 0, 1)
    frag.measure([0, 1], "c")
    art = lower_assembled("s0", AssembledStage(frag), sdk="pennylane", options=CompileOptions())
    ns: dict = {}
    exec(art.python_source, ns)
    samples = np.asarray(ns["circuit"]({}))
    assert samples.shape == (1024, 2) and set(map(tuple, samples.tolist())) <= {(0, 0), (1, 1)}
    assert math.isclose(art.depth, 3)
