# Compilers

> **Status: Shipped.**

Every circuit is compiled for its target before it runs. You can choose how:

| compiler | levels | what it does |
|---|---|---|
| **qiskit** (default) | 0–3 | Qiskit's preset pass managers. Higher levels search harder for a layout and simplify more. |
| **pytket** | 0–3 | TKET's optimisation passes, then Qiskit maps the result to the target at level 0, adding no optimisation of its own. Level 1 is `SynthesiseTket`; 2 is `FullPeepholeOptimise`; 3 adds `CliffordSimp` and `RemoveRedundancies`. |

Each target has a default: level 1 on MENOS and the Aer simulators, level 2 on IBM devices. A choice you make replaces it.

## Compare compilers
Open a workflow's **Compilers** view, pick a target and press **Compare**. Every compiler and level compiles each circuit for real and is checked like a run's compile. For each one you see:

- **Depth, gates and 2-qubit gates** of the compiled circuit.
- **~Fidelity:** Π(1 − ε) over its operations, using the error rates the target reports. It's an estimate from gate and readout errors only. An ideal simulator reports no error rates, so it shows —.
- **Compile time,** and whether the compile was served from the cache.
- **The check:** ✓ exact, ✓ 3 random states, "as measured", or ✗. A compile that changes what the circuit does can't be chosen.

**Use** saves the choice to the workflow, and every stage uses it. **this stage** (shown when a workflow has several circuits) saves it to that stage's nodes only. **reset** goes back to the target's default.

The Run view then shows the chosen compiler instead of the optimisation level, and *Before you run* shows the circuit it will produce.

## Approximate compiles
An approximate compile trades a measured amount of fidelity for far fewer gates. It's off unless you ask for it. In the Compilers view, pick **Approximate** to add approximate versions of three compiles to the comparison.

| method | what it does | when it helps |
|---|---|---|
| **MPS resynthesis** (`{"method": "mps", "fidelity": 0.99}`) | rebuilds the circuit's output state from \|0…0⟩ with the fewest layers of two-qubit gates that reach the target fidelity (matrix product states, Ran 2020) | circuits whose output state has little entanglement: data loading, smooth distributions, shallow dynamics. Up to 20 qubits (it needs the exact state) |
| **Qiskit approximate synthesis** (`{"method": "qiskit", "degree": 0.95}`) | Qiskit's level-3 synthesis with `approximation_degree` | varies a lot by circuit, both in gates saved and in fidelity lost: compare before choosing |

**How it's measured:**
- Every approximate compile is measured, not assumed. The compiled circuit's output state from \|0…0⟩ is simulated exactly on MENOS and compared with the original's.
- The fidelity is shown next to the gates saved, and is stored with the run (`transpile_check.fidelity`).
- A result below its target fails the run.
- Mapping the approximate circuit onto the target is then checked exactly, like any compile.

**Example:** loading an 8-qubit Gaussian exactly takes 254 two-qubit gates on MENOS.
- MPS resynthesis with a 0.99 target takes 19, at a measured fidelity of 0.9987.
- Qiskit approximate synthesis at degree 0.95 takes 4, but its measured fidelity is only 0.81.

That's why every approximate compile shows its measured fidelity next to the gates saved.

**Limits:**
- Approximation is only valid for a stage whose input is \|0…0⟩ and whose measurements are at the end. That's every stage the runner compiles, but not a block reused as a gate elsewhere.
- Parameters must be bound, so loops can't be approximated.

## In files and code
The choice is the graph's `compile` section, or a node's, which overrides the graph's for that node's stage:

<!-- doctest: skip reason="a fragment of a .qgraph.yaml file" -->
```yaml
compile:
  compiler: pytket
  optimization_level: 2
nodes:
  search:
    type: grover
    compile: {compiler: qiskit, optimization_level: 3}
```

<!-- doctest: skip reason="a fragment: g and search are the graph and node of a Python example" -->
```python
g.compile_with("pytket", 2)
search.compile_with("qiskit", 3)
```

Two nodes in the same stage can't ask for different compilers: the stage is compiled once, so the build says which two disagree.

**Options:**
- **Qiskit:** `layout_method` and `routing_method` go through to `transpile`.
- **Either compiler:** `approximate` asks for an approximate compile (see above).
- **pytket:** `passes` (a list from `SynthesiseTket`, `FullPeepholeOptimise`, `CliffordSimp`, `RemoveRedundancies`, `KAKDecomposition`, `CommuteThroughMultis`) replaces the level's list. `time_limit_s` limits how long TKET may run.

## Limits
- **Unbound parameters:** pytket can't compile a circuit that has them. A variational loop's circuit does, so loops use Qiskit, and choosing pytket for one fails with that reason. (pytket-qiskit 0.79 has no conversion for symbolic parameters.)
- **Large circuits:** above 2,000 gates, TKET runs in a separate process and is stopped after 60 seconds (or `time_limit_s` per compile). Some large circuits take TKET minutes; Shor's 35,000-gate stage is one.
- **PennyLane backends** run the circuit as built, so there's no compiler to choose; a choice there fails with that reason.
- **Other compilers** can be added as a plugin under the `qstudio.compilers` entry-point group.

## The compile cache
A compile is identified by:
- the circuit;
- the compiler, level and options;
- the seed;
- the target (its gates and the qubits each acts on);
- the compiler versions.

The same compile is never done twice:
- within a process, from memory;
- across workers, from object storage (`compile/<key>.qpy`).

A cached compile also reuses its recorded check. The run record shows `cached: true` for both.
