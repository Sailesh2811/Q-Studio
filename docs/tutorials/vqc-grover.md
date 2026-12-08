# 4 · VQC → Grover

> **Status: Shipped.** Runs on the simulators in Studio.

**Goal:** train a quantum classifier, then hand it to Grover as the oracle. **Workflow:** *VQC → Grover Bridge*. This is the platform's flagship "bridge two large algorithms" example.

## The graph

```
VQC ──weights──► Classifier→Oracle ═oracle═► Grover ──► Measure
 (trains)                  └─num_solutions──────┘
 stage s0         stage s1                     stage s2
```

| block | what it does |
|---|---|
| **VQC Classifier** | trains a 4-qubit variational classifier on a built-in toy dataset: *"positive when qubits 0 and 1 are both 1"*. Feature map: angle encoding. Ansatz: RealAmplitudes. It runs as a **bounded training stage** (`max_iters = 150`, optimizer COBYLA). |
| **Classifier → Oracle** | evaluates the trained classifier on all 16 basis states and builds an oracle marking the ones it labels positive. Also reports *how many* it marked. |
| **Grover Search** | uses that oracle (slot) and that count (`num_solutions`) to choose the number of iterations. |

## Run it

**Run → Run workflow** (about 8 seconds on `aer_shots`: training makes many small circuit evaluations). Watch the stage list:

![Three stages with boundaries](/img/run-vqc.png)

1. `s0 [hybrid] vqc` trains. Open the **Run log** to see progress lines every 25 evaluations.
2. `⇄ s0:vqc.weights → s1:c2o.weights (Params)` — the trained weights cross a boundary.
3. `s1 [hybrid] c2o` marks states: *classifier marks 4 of 16 basis states*.
4. Two more boundaries (the oracle and the count) lead into `s2 [quantum] search, m1`.

## Results

![VQC results](/img/results-vqc.png)

- **Objective** — the training loss curve falls steadily over the 150 evaluations.
- **Bitstrings** — the four states the classifier marked: `0011`, `0111`, `1011`, `1111` — exactly those whose two rightmost bits (qubits 0 and 1) are `1`.
- **Measurement distribution** — Grover now concentrates the probability on those four states, roughly 25% each. A random guess would put 25% *in total* on them; Grover pushes essentially *all* the probability there.

## Why this matters

The oracle is not written by hand — it was **learned**. The result of one algorithm (classifier weights, classical numbers) crossed an execution boundary and parameterised a circuit in another (a gate in Grover's slot). Both ends are ordinary blocks you can swap: a different dataset, a custom ansatz in the VQC's `ansatz` slot, a different search.

## Try

Parameters that are structured data (like `dataset`) are edited as **JSON** in the block's **Settings**: type, then press **Ctrl/⌘+Enter** (or click away) to apply. Invalid JSON is outlined and not applied.

- **A different rule.** Set `dataset` to `{"rule": "parity", "bits": [0, 1]}` ("positive when exactly one of qubits 0 and 1 is 1"). The classifier still trains to 100% accuracy and now marks **8** of the 16 states. But look at the Grover result: the distribution stays ~50% on those states and ~50% elsewhere. That is correct — when *half* of all states are marked, a Grover iteration cannot amplify anything. Grover helps when the marked set is small.
- **Under-train it.** Set `max_iters` to `20`. Accuracy falls to about 75% and the classifier marks the wrong set of 8 states. The oracle is only as good as the classifier — and the loss curve ends visibly higher.
- **Another SDK.** Run it on `pennylane_default` — same positives, same distribution (see [tutorial 8](/tutorials/sdk-parity)).

**Next:** [Shor factors 15](/tutorials/shor).

## Run it here

The template version of this tutorial's workflow, on a running API (the
training stage takes a few seconds; the log streams as it goes):

<ApiPlayground template="vqc-grover" backend="aer_statevector" actions="run,preview" />
