# 8 · Same graph, other SDK

> **Status: Shipped.** Runs on the simulators in Studio.

**Goal:** run one graph on Qiskit and on PennyLane, then turn on noise. **Workflow:** *Custom Oracle → Grover*.

## Qiskit vs PennyLane

On the **Run** tab pick `aer_shots`, run, then pick `pennylane_default`, run again.

![PennyLane run](/img/results-pennylane.png)

Both put `1011` at about 96% and spread the remaining ~4% thinly. The graph never changed — only the SDK that compiled and ran it. Right-click a block → **Code** → toggle **Python** to see the Qiskit code; the PennyLane code appears in the stage artifacts of the API (`/graphs/compile` with `backends: ["pennylane_default"]`).

The platform's tests check that the two SDKs agree to within 0.05 total-variation distance at 8192 shots for the VQC → Grover, Shor and custom-oracle workflows, and gate by gate for every operation.

## Switch on noise

Set **noise** to `depolarizing` on `aer_shots` and run again:

![Noise setting](/img/noise-setting.png)

![Noisy results](/img/results-noisy.png)

`1011` falls from ~96% to **~47%** — still the clear winner, with the rest spread thinly. The circuit has 84 CNOTs; each is noisy at 1%. Compare with the 3-qubit [Grover Search](/tutorials/grover) (far fewer gates) under the same noise: it stays near 75%.

## And QPUs?

`ibm_runtime` and `braket` appear in the backend list. IBM needs credentials (see [Backends](/guide/backends#ibm-quantum)); Braket is a stub. Without credentials they are listed as *not configured* and never chosen.

## Where to go from here

You've now covered the whole platform. Next: the [Reference](/reference/nodes), the [HTTP API](/guide/api-usage), or [Code first](/guide/code-first).
