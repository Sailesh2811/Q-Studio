# Limits and known gaps

> Plain statements about what Qaulium Studio does *not* do. What ships and what does not is in
> [What is in this release](/guide/status); numeric limits are in [Limits and quotas](/reference/limits).

## Not in this release

- Deploying workflows as their own API (instances); Compute, Functions, Databases and Storage; running imported code
  in a sandbox; experimental multiphysics templates; Amazon Braket; alarm email; upload malware scanning.
- Quantum error correction (QEC), Node Forge, an MCP server, GPU simulation, payments.

## Persistence and sharing

- **Projects and workflows are stored on the platform**, per organization, and are the same in every browser you
  sign in from. **File → Save to file** still writes a `.qstudio.json` copy.
- A saved `.qstudio.json` file contains the [graph JSON](/reference/graph-format) the [API](/guide/api-usage) accepts.

## Hardware

- **IBM Quantum** is off until it is enabled for your organization, and needs your organization's own key. It has
  been verified on IBM's simulated devices and a small number of live jobs. Variational loops on hardware are capped
  ([Hardware runs](/guide/hardware)).
- **Amazon Braket** is not in this release.

## Pipeline

- Stages S2 (data loading), S3 (compression) and S5 (error suppression) are **observe-only**: they record and change
  nothing. S0 and S1 warn and never block. See [the pipeline](/guide/pipeline).
- S4 and S6 stay in observe mode because their equivalence comparisons are unfinished.

## Batteries

- **No payments.** Plans and extra batteries are assigned by Qaulium AI staff in Qaulium Admin. Batteries are spent;
  no money is charged.
- **Prices are beta placeholders**, not calibrated to real costs.
- **Simulator time is wall time** of each stage on its worker, not CPU time across threads.
- **A run is not stopped mid-way when the battery runs out** (the next run is refused), so a level can dip slightly
  below zero. QPU work already done is charged even when a stage fails or is cancelled.

## Platform

- **Cancel** stops a run at its next logged step. A QPU job already submitted is cancelled at IBM.
- **The result cache is whole-run**, per organization; partial (per-stage) reuse is not done.
- **Only results larger than 1 MiB go to object storage**; graphs, IR and compiled code stay in the database.

## Scale

- Runs wait in a queue when the simulator workers are busy; your plan sets how many of your runs can be queued or
  running at once ([Batteries and plans](/guide/batteries)).

## Algorithms

- **Shor** supports **N = 15** (bases 2, 7, 8, 11, 13) only.
- **VQC** trains on small datasets (a built-in rule over all basis states, or an inline `{X, y}`); it is a teaching/bridging tool, not a general ML pipeline.
- **QAOA** solves weighted MaxCut.
- **Amplitude estimation** is the canonical single-estimate version.
- A training stage on a *shot-based* backend estimates every expectation from samples and is much slower than on the exact statevector backend.

## Size limits

| thing | limit |
|---|---|
| exact statevector simulation | 30 qubits |
| `aer_shots` | 63 qubits (matrix-product-state above 30) |
| `aer_noisy` | 14 qubits (density matrix) |
| PennyLane backends | 26 (default) / 30 (lightning) |
| composer | 20 qubits; live preview 12 |
| composite nesting | 256 levels |
| code panes open at once | 4 |

## Circuit features

- **PennyLane** backends cannot run dynamic circuits (`if`, `reset`, gates after a measurement); those stages need Aer.
- **Dynamic circuits**: a Conditional compares *all* measured bits to one value; `else` branches in imported QASM are not supported (use two conditions).
- **A circuit block with several classical registers** reports per-register counts (`reg:bits`), not joint counts across registers.
- Imported **Qiskit/PennyLane** code must stay within the supported subset (see [Circuit composer](/guide/composer#import-code)); symbols must appear as single-symbol affine expressions.
- A gate expression like `theta[0]*theta[1]` is not supported (parameters are affine in one symbol).

## Interface

- Supported browsers: current Chrome, Edge, Firefox and Safari. On a phone the screens fit, but editing workflows
  there is not supported.

## Scope

The **Cirq** adapter, optional in the original specification, was not built.
