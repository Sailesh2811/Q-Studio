# QML workflows

> **Status: Shipped.** Runs on the simulators in Studio.

Three workflows that train a small quantum model, the "agent", and then hand what it learned to the next quantum step. Each is built only from nodes in the palette, wired on the canvas like Grover Search, and ships as a template under **Workflows**.

<div class="qs-steps">
  <span>Train a quantum model</span><i>→</i><span>Hand off what it learned</span><i>→</i><span>Quantum step uses it</span><i>→</i><span>Measure</span>
</div>

## 1 · Learn a rule, then search
**Template:** *QML · learn a rule, then search*

<div class="qs-steps">
  <span>VQC</span><i>→ weights →</i><span>Classifier → Oracle</span><i>→ oracle, count →</i><span>Grover</span><i>→</i><span>Measure</span><i>→</i><span>Bitstring → Int</span>
</div>

- **Train:** a variational quantum classifier (3 qubits) learns from all 8 labelled examples: positive when qubits 0 and 1 are both 1.
- **Hand off:** its decisions become a phase oracle that marks exactly the states it accepts, `011` and `111`, and it passes their count to Grover.
- **Act:** Grover amplifies those states from a uniform start; the decoder reads them as integers.

**Result on MENOS:** the oracle marks `011` and `111`, and the decoder's top two are **3 and 7**, with about 50% each. Watch the classifier's loss fall in **Run** while it trains.

## 2 · Train a circuit, then run it
**Template:** *QML · train a circuit, then run it*

<div class="qs-steps">
  <span>Circuit block (policy, θ)</span><i>→ body →</i><span>Loop</span><i>→ trained θ →</i><span>Circuit block (same circuit)</span><i>→</i><span>Measure</span>
</div>

- **Train:** the Loop adjusts the policy circuit's six angles θ (two RY layers with a CX chain) to minimise the energy of +Z₀ − Z₁ + Z₂. Its lowest value, −3, is the pattern `101`.
- **Hand off:** the trained θ flows into the θ port of a copy of the same circuit.
- **Act:** that circuit runs with the learned angles and is measured.

**Result on MENOS:** the energy reaches **−3.000**, and the measured circuit gives `101` in **all 2,048 shots**. Change the Loop's `hamiltonian` (for example, flip a sign) and re-run: the circuit learns the new pattern.

## 3 · QAOA agent → Grover
**Template:** *QML · QAOA agent → Grover*

<div class="qs-steps">
  <span>QAOA</span><i>→ best cuts →</i><span>Bitstrings → Oracle</span><i>→ oracle →</i><span>Grover (2 solutions)</span><i>→</i><span>Measure</span>
</div>

- **Train:** QAOA (p = 2) is trained to find the maximum cut of a 4-node ring.
- **Hand off:** its two best cuts, `0101` and `1010`, are marked by a phase oracle.
- **Act:** Grover amplifies them from a uniform start. It's told there are 2 solutions; told 1, it overshoots and only about 34% of shots land on the cuts.

**Result on MENOS:** QAOA's energy reaches **−4.000**, the cut value 4. After Grover, **about 95%** of the shots land on `0101` or `1010`.

## Checked in CI
- `tests/acceptance/test_templates.py` runs all three on Aer and PennyLane and checks each one's purpose: the learned states, the trained pattern, the amplified cuts.
- `tests/acceptance/test_template_verification.py` checks the train-then-run workflow against theory: the minimum energy −3 is on `|101⟩`.
