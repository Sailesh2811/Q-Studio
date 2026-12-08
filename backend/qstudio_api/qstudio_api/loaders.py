"""Data Loader preview: what a loading costs (depth, 2-qubit gates) and how faithful it is.

The loader's circuit is compiled as a run would compile it for MENOS, and its
state is simulated exactly on MENOS and compared with the normalised data
(for amplitude and mps loading). The exact amplitude loading of the same
data is reported beside it, for the depth vs fidelity trade-off.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from qstudio_build import get_build_factory
from qstudio_compile import lower_assembled
from qstudio_exec import get_backend
from qstudio_exec.menos_backend import statevector
from qstudio_nodes.assemble import StageAssembler
from qstudio_nodes.library.loaders import amplitudes


def _compile(params: dict[str, Any]) -> Any:
    graph = {"schema": "qstudio-graph/v0.3", "name": "loader", "nodes": [{"id": "load", "type": "data_loader", "params": params}], "edges": []}
    ir = get_build_factory().build(graph)
    stage = ir.stages[0]
    backend = get_backend("menos")
    return lower_assembled(stage["id"], StageAssembler(ir.data).assemble(stage), sdk=backend.sdk, options=backend.compile_options(backend.requirements()))


def preview(params: dict[str, Any]) -> dict[str, Any]:
    kind = params.get("kind", "mps")
    art = _compile(params)
    out: dict[str, Any] = {"kind": kind, "num_qubits": art.num_qubits, "depth": art.depth, "two_qubit_gates": art.two_qubit_gates}
    if kind == "angle":
        out["fidelity"] = None
        out["note"] = "angle loading is exact by construction: one ry per value"
        return out
    target = amplitudes([float(x) for x in params["data"]], int(params["n"]))
    state = statevector(art.source)
    out["fidelity"] = float(abs(np.vdot(target, state)) ** 2)
    out["engine"] = "menos"
    if kind == "mps":
        exact = _compile({**params, "kind": "amplitude"})
        out["exact"] = {"depth": exact.depth, "two_qubit_gates": exact.two_qubit_gates}
    return out
