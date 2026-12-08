import pytest
from qiskit.circuit.library import QFTGate
from qiskit.quantum_info import Operator, Statevector

from qstudio_compile.qiskit_adapter import fragment_to_circuit
from qstudio_nodes.library.primitives import diffuser, phase_oracle, qft


@pytest.mark.parametrize("n", [1, 2, 3, 4, 5])
def test_qft_matches_qiskit(n: int) -> None:
    qc, _ = fragment_to_circuit(qft(n))
    assert Operator(qc).equiv(Operator(QFTGate(n)))


@pytest.mark.parametrize("n", [2, 3, 4])
def test_iqft_is_inverse(n: int) -> None:
    fwd, _ = fragment_to_circuit(qft(n))
    inv, _ = fragment_to_circuit(qft(n, inverse=True))
    assert Operator(fwd.compose(inv)).equiv(Operator.from_label("I" * n))


def test_phase_oracle_flips_only_marked() -> None:
    qc, _ = fragment_to_circuit(phase_oracle(3, ["101", "010"]))
    op = Operator(qc).data
    for i in range(8):
        expected = -1 if format(i, "03b") in ("101", "010") else 1
        assert op[i, i] == pytest.approx(expected)


def test_diffuser_reflects_about_uniform() -> None:
    qc, _ = fragment_to_circuit(diffuser(2))
    s = Statevector.from_label("++")
    out = s.evolve(qc)
    assert abs(abs(out.inner(s)) - 1) < 1e-9


def test_phase_oracle_rejects_bad_width() -> None:
    with pytest.raises(ValueError):
        phase_oracle(3, ["10"])
