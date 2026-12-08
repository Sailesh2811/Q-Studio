"""Circuit-block import: OpenQASM 3 round trip and the safe Qiskit/PennyLane translators."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from qiskit import QuantumCircuit
from qiskit.circuit import Parameter, ParameterVector
from qiskit.quantum_info import Operator

from qstudio_api.importers import ImportRejected, import_circuit
from qstudio_api.main import app
from qstudio_compile.qiskit_adapter import fragment_to_circuit
from qstudio_nodes import Fragment

client = TestClient(app)

QISKIT_SRC = """
import math
from qiskit import QuantumCircuit
from qiskit.circuit import Parameter, ParameterVector

theta = Parameter("θ")
w = ParameterVector("w", 2)
qc = QuantumCircuit(3)
qc.h(0)
for i in range(2):
    qc.cx(i, i + 1)
qc.rz(2 * theta + math.pi / 4, 2)
qc.ry(w[1], 0)
qc.ccx(0, 1, 2)
qc.mcx([0, 1], 2)
qc.measure_all()
"""


def as_fragment(r: dict) -> Fragment:
    f = Fragment(r["num_qubits"], ops=r["ops"])
    f.symbols = dict(r["symbols"])
    f.cregs = dict(r["cregs"])
    return f


def test_qiskit_import_matches_direct_construction() -> None:
    r = import_circuit("qiskit", QISKIT_SRC)
    assert r["num_qubits"] == 3 and r["symbols"] == {"theta": 1, "w": 2}
    assert r["ops"][3] == {"op": "rz", "q": [2], "p": [{"sym": "theta", "i": 0, "mul": 2.0, "add": 0.7853981633974483}]}
    # compare unitaries with bound parameters (measurements stripped)
    frag = as_fragment(r)
    frag.ops = [o for o in frag.ops if o["op"] != "measure"]
    frag.cregs = {}
    qc, _ = fragment_to_circuit(frag)
    vals = {p: 0.3 + i for i, p in enumerate(sorted(qc.parameters, key=lambda p: p.name))}
    ref = QuantumCircuit(3)
    t, wv = Parameter("t"), ParameterVector("w", 2)
    ref.h(0)
    ref.cx(0, 1)
    ref.cx(1, 2)
    ref.rz(2 * t + 3.141592653589793 / 4, 2)
    ref.ry(wv[1], 0)
    ref.ccx(0, 1, 2)
    ref.mcx([0, 1], 2)
    names = {p.name: v for p, v in vals.items()}
    ref_vals = {t: names["theta[0]"], wv[1]: names["w[1]"]}
    assert Operator(qc.assign_parameters(vals)).equiv(Operator(ref.assign_parameters(ref_vals)))


def test_pennylane_import() -> None:
    src = """
import pennylane as qml
from math import pi

dev = qml.device("default.qubit", wires=3)

@qml.qnode(dev)
def circuit(params):
    qml.Hadamard(wires=0)
    qml.CNOT(wires=[0, 1])
    qml.RX(params[0], wires=2)
    qml.Rot(0.1, params[1], 0.3, wires=1)
    qml.Toffoli(wires=[0, 1, 2])
    return qml.probs(wires=[0, 1, 2])
"""
    r = import_circuit("pennylane", src)
    assert r["num_qubits"] == 3 and r["symbols"] == {"params": 2}
    assert [o["op"] for o in r["ops"]] == ["h", "cx", "rx", "rz", "ry", "rz", "ccx", "measure", "measure", "measure"]


@pytest.mark.parametrize(
    ("src", "msg"),
    [
        ("import os\nos.system('echo hi')", "import of 'os' is not allowed"),
        ("from qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\nopen('/etc/passwd')", "only methods of the circuit"),
        ("from qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\nqc.h(0)\nwhile True:\n    pass", "unsupported statement While"),
        ("from qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\nqc.h(__import__('os'))", "unsupported call"),
        ("from qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\nfor i in range(10**9):\n    qc.h(0)", "exceeds"),
    ],
)
def test_unsafe_or_unsupported_code_is_rejected_not_run(src: str, msg: str) -> None:
    with pytest.raises(ImportRejected, match=msg):
        import_circuit("qiskit", src)


def test_import_endpoint() -> None:
    ok = client.post("/circuits/import", json={"language": "qiskit", "source": "from qiskit import QuantumCircuit\nqc = QuantumCircuit(2)\nqc.h(0)\nqc.cx(0, 1)"})
    assert ok.status_code == 200 and [o["op"] for o in ok.json()["ops"]] == ["h", "cx"]
    qasm = client.post("/circuits/import", json={"language": "qasm3", "source": 'OPENQASM 3.0; include "stdgates.inc"; qubit[1] q; x q[0];'})
    assert qasm.json()["ops"] == [{"op": "x", "q": [0]}]
    bad = client.post("/circuits/import", json={"language": "qiskit", "source": "import subprocess"})
    assert bad.status_code == 422 and "not allowed" in bad.json()["detail"]["errors"][0]["message"]


def test_composer_style_qasm_round_trip() -> None:
    """The frontend emitter's conventions: theta_i inputs, ctrl(k) @, rzz definition, U."""
    src = """OPENQASM 3.0;
include "stdgates.inc";
gate rzz(t) a, b { cx a, b; rz(t) b; cx a, b; }
input float[64] theta_0;
input float[64] theta_1;
qubit[4] q;
bit[4] c;
h q[0];
ctrl(2) @ z q[0], q[1], q[2];
ctrl(3) @ z q[0], q[1], q[2], q[3];
ctrl(3) @ x q[0], q[1], q[2], q[3];
ctrl(2) @ p(0.5) q[0], q[1], q[2];
rzz(2.0*theta_1 + 0.25) q[1], q[2];
U(0.1, 0.2, 0.3) q[3];
cp(theta_0) q[0], q[1];
c[2] = measure q[2];
if (c[2] == true) { x q[3]; }
"""
    ops = client.post("/qasm/parse", json={"source": src}).json()["ops"]
    assert [o["op"] for o in ops] == ["h", "ccz", "mcz", "mcx", "mcp", "rzz", "u", "cp", "measure", "if"]
    assert ops[5]["p"] == [{"sym": "theta", "i": 1, "mul": 2.0, "add": 0.25}]


@pytest.mark.parametrize(
    "source",
    [
        "from qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\nfor i in range(10**18):\n    x = 1\n",
        "from qiskit import QuantumCircuit\nqc = QuantumCircuit(1)\nfor i in range(100000):\n    for j in range(100000):\n        x = 1\n",
    ],
)
def test_a_loop_that_emits_nothing_cannot_pin_the_server(source: str) -> None:
    """Regression (Phase 2.5, risk AV-5): loops were bounded only by the gates they emitted, so a loop whose
    body emits nothing ran for as long as its range said, holding an API thread."""
    import threading

    from qstudio_api.importers import ImportRejected, import_circuit

    out: dict[str, BaseException | None] = {}

    def go() -> None:
        try:
            import_circuit("qiskit", source)
            out["e"] = None
        except BaseException as exc:  # noqa: BLE001 - recorded for the assertion
            out["e"] = exc

    t = threading.Thread(target=go, daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive(), "the import is still running after 5 s"
    assert isinstance(out["e"], ImportRejected) and "loop" in str(out["e"]).lower()
