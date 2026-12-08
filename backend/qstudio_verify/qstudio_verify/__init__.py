"""Proof that a circuit is what it claims to be (Phase 1.6, M4).

* ``equivalence`` — exact unitary equivalence against a declared spec (a
  matrix, a reference circuit, or a truth table for an oracle), up to global
  phase, for up to ``EXACT_MAX_QUBITS`` qubits.
* ``transpile_check`` — the compiled circuit equals the circuit before
  transpiling (up to global phase and qubit layout): exactly for small
  circuits, by random product input states above that, and said plainly when
  a circuit is too wide or not unitary to check.
* ``statistics`` — chi-squared and total-variation tests of measured counts
  against an expected distribution, with the confidence level stated.
* ``assertions`` — the checks assertion nodes make on the exact state of the
  circuit at their position.
"""

from .assertions import AssertionFailed, check_assertion
from .equivalence import EXACT_MAX_QUBITS, Spec, check_equivalent, spec_hash
from .statistics import check_distribution
from .transpile_check import check_compiled

__all__ = [
    "EXACT_MAX_QUBITS",
    "AssertionFailed",
    "Spec",
    "check_assertion",
    "check_compiled",
    "check_distribution",
    "check_equivalent",
    "spec_hash",
]
