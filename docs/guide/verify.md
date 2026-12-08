# Verify, assertions and compile checks

> **Status: Shipped.** Locked scientific facts of a whole workflow are covered in [Specifications and verification](/guide/specifications).

There are three ways to know a circuit is right, beyond "the counts look plausible".

## Verify a block
Right-click a circuit block, composite or subroutine and choose **Verify…**. Then say what it should do:

| spec | what you give | what is compared |
|---|---|---|
| Oracle truth table | the marked basis states, one per line (qubit n−1 … qubit 0) | the block's unitary against the diagonal oracle with −1 on those states |
| Reference circuit | an OpenQASM 3 circuit | the two unitaries |
| Unitary matrix | JSON rows of `[re, im]` | the block's unitary against the matrix |

**How the comparison works:**
- It is exact, up to global phase, on the full 2ⁿ × 2ⁿ unitary, for up to 12 qubits.
- A failure says by how much the two differ, and for an oracle, which states the block marks against which the spec marks (`block marks 1101 · spec marks 1011`).

**Badges.** The result is recorded for that exact version of the block, and the block shows a badge: **✓ verified**, **✗ verification failed** or **– not verified**. Editing the block makes it a new version, and the badge goes back to *not verified*.

**Promotion needs a pass.** Promoting a circuit block to a **Subroutine** (reused as a known unitary) requires a passing verification first, on the canvas and when saving it to the library.

From code, declare specs with `graph.expect(node, spec)` or in a file's `verify:` section, and check them with `graph.verify()` or `qstudio verify file.qgraph.yaml`.

## Assertion nodes
Put one on a qubit wire, between blocks. It adds no gates.

| node | asserts |
|---|---|
| **Assert classical** | the qubits are in one basis state (optionally a given value) |
| **Assert uniform** | measuring them gives every outcome with equal probability |
| **Assert probability** | P(bitstring) compared with p (`>`, `>=`, `<`, `<=`) |
| **Assert expectation** | ⟨Pauli⟩ lies in [low, high] |

**How they are checked:**
- On every run, the circuit up to each assertion is simulated exactly and the assertion is checked. The orb shows *Verifying…* while that happens.
- A failed assertion fails the run with a message naming the node and what it found, e.g. `assertion check failed: P(11) = 0.250000, asserted > 0.8`.
- On a QPU run, assertions are checked on an exact simulation before the job is sent, and the result says so.

**Limits:**
- An assertion must come before any measurement, reset or conditional, where the qubits still have one state to check.
- It must sit at the top level of a stage, not inside a composite.
- The circuit can have up to 20 qubits.

## Every compile is checked
Each time a stage is compiled, the compiled circuit is compared with the circuit before transpiling. The result is in the stage's record as `transpile_check`:

| circuit | method |
|---|---|
| up to 10 qubits, not routed onto a device | exact unitary comparison (up to global phase and the transpiler's layout) |
| wider (up to 20 qubits), or routed onto a device's qubits | random product input states through both, following the layout; idle ancillas must return to \|0⟩. This is evidence, not proof, and the record says so |
| mid-circuit measurement, reset, branches, or wider than the limits | not checked; the reason is recorded. It never claims a check it did not make |

Measurements are part of the check:
- every qubit must still be measured into the same classical bit, following the layout;
- when every qubit is measured at the end, a compiler may drop phases just before measurement, which measurement cannot see (TKET does). Such a compile passes as **equal as measured**: the two circuits differ only by a diagonal V·U†, and the record says `as_measured: true`.

**Rounding:** two unitaries count as equal when their entries differ by at most 1e-6, or when their process fidelity |Tr(U†V)/d|² is within 1e-6 of 1. That covers rounding and compilers that drop near-identity rotations (TKET), and the record gives the infidelity. A dropped gate or a sign error is far outside it.

**Approximate compiles** (see [Compilers](/guide/compilers)) are checked differently: their output state's fidelity is measured on MENOS against the target fidelity, and their mapping onto the device is checked exactly.

A compile that changed what the circuit does fails the run before anything executes. A compile served from the compile cache reuses the check recorded with it. A loop's circuit is compiled once and checked once, at seeded random parameter values.

## Templates
Every template ships a verification, run in CI (`tests/acceptance/test_template_verification.py`). Each states what the template must do from theory:
- **Grover's success probability:** sin²((2k+1)θ), checked with a chi-squared test at 99% confidence.
- **Shor's period-4 peaks.**
- **QPE:** reads exactly `001` for the T gate.
- **VQE:** reaches the exact ground-state energy.
- **The template oracles:** checked against their truth tables.
