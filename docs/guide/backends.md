# Backends and QPUs

> **Status: Shipped** for the simulators (MENOS, Qiskit Aer, PennyLane). IBM Quantum is shipped but **off by default on hosted Studio** and needs your organization's own key ([Hardware runs](/guide/hardware)). Amazon Braket is **not in this release**.

A **backend** runs compiled stages. Pick one in the Run view; every backend has its own **condition set**.

| backend | kind | notes |
|---|---|---|
| `menos` | simulator | **Default.** [MENOS](https://www.qauliumai.com/menos/docs/) (Apache-2.0) plans every stage: it estimates what each engine (dense, stabilizer, Pauli propagation, MPS, tensor network, cutting) would cost and runs the cheapest feasible one. Large low-entanglement and Clifford circuits fit (GHZ-50 and a 60-qubit MPS circuit run in milliseconds here). Time and memory budgets per run. |
| `aer_statevector` | simulator | exact state simulation, ≤ 30 qubits; an *unmeasured* stage returns exact probabilities (a measured one is still sampled with shots) |
| `aer_shots` | simulator | sampling; up to 63 qubits (switches to matrix-product-state above 30) |
| `aer_noisy` | simulator | density-matrix simulation with a depolarizing noise model; ≤ 14 qubits |
| `pennylane_default` | simulator | PennyLane `default.qubit`; no dynamic circuits |
| `pennylane_lightning` | simulator | PennyLane `lightning.qubit`; no dynamic circuits |
| `ibm_runtime` | **QPU** | IBM Quantum via Qiskit Runtime; needs credentials |
| `braket` | **QPU** | **Not in this release**: a stub, listed nowhere (no picker offers it) |

The live table (with limits and defaults) is the [Backend reference](/reference/backends).

## MENOS: the plan, budgets and fallbacks

After a run on `menos`, the **Plan** panel (Run view and Results) shows, per quantum stage:
- which engine MENOS chose and whether the result is exact;
- every candidate it weighed, and why the others lost (for example "direct dense simulation requires 18014398509481984 bytes, budget is …");
- estimated against actual memory and time. MENOS's own docs say its MPS time estimates can be very optimistic, so both are shown.

**Budgets.** *time budget* (seconds) and *memory budget* (MB) in the conditions apply to each simulation attempt. MENOS replans or refuses past them. A time budget is also priced in batteries (simulator seconds × the plan's rate).

**When no engine fits**, the stage fails with MENOS's reason and what to change: fewer qubits, counts instead of a statevector (a statevector needs 16·2ⁿ bytes, and only the dense engine can produce one), or a larger budget.

**What MENOS can't run goes to Aer, visibly.** MENOS needs every measurement at the end of the circuit. Stages with reset, mid-circuit measurement or classical control (the *Dynamic circuit · feed-forward* example) run on Aer instead. So do noisy runs, because MENOS's noise path pins a different Aer version. The run log and the Run view say so ("MENOS cannot run stage s0: it uses classical control … It ran on Aer instead"), and the stage records `engine: aer` with the reason.

## Routing

When you run, each stage goes to the first selected backend that **fits**: enough qubits, a measurement if the backend can't return a statevector, dynamic-circuit support if needed, and available. If none fits, the run is refused before anything executes, with one line per reason. In the UI you choose one backend; through the [API](/guide/api-usage) you can give an ordered list and per-stage overrides.

## Noise

On Qiskit simulators set **noise** to `depolarizing` (per-gate error rates 0.1% single-qubit, 1% two-qubit). The circuit is compiled into the gates the noise model covers (`u`, `cx`), so every gate is noisy. Deeper circuits suffer more: 4-qubit Grover on `1011` (84 CNOTs) drops from ~96% to ~48% — still the clear peak, the runner-up is ~3%. PennyLane backends are noiseless, and QPUs use their own noise, so setting noise there is refused rather than silently ignored.

## IBM Quantum

The adapter transpiles your circuit to the device's native gates and coupling map, runs it with Qiskit Runtime's `Sampler`, and returns counts per classical register.

**Credentials are your organization's own key**, never the graph, the browser or the repository. An org admin
stores it as the org secret `QISKIT_IBM_TOKEN` (**Settings → Secrets**; sealed with AES-GCM); a project secret of the
same name wins for that project's runs. Qaulium Studio holds **no** shared IBM key: an organization without its own
key sees `ibm_runtime` as unavailable with that reason. Hardware must also be enabled for your organization
([Hardware runs](/guide/hardware)).

An **Open (free) plan** IBM account cannot open Runtime sessions: a variational loop (VQE, QAOA) then sends its jobs
as a batch, and the run's metadata says so (`execution_mode_note`).

::: warning Start small
Use real hardware with small circuits first: each optimiser evaluation in a training stage is one or more jobs, which
is slow and costly on a real QPU.
:::

## Real hardware: what Studio enforces

Hardware runs use real QPU time on your organization's IBM account and cannot be undone, so every rule below is
enforced on the server, at admission **and** again for every provider job. Nothing depends on the browser.

| What | How |
|---|---|
| Your own key | The organization's sealed secret only (409 `byok_required` without one). |
| Caps | Shots per job, jobs per run, QPU seconds per run, per user, per organization and per day ([Hardware runs](/guide/hardware#caps)). Over a cap before the run: refused (422 or 429, with the cap's name). During a run: the job that would cross it is not sent, the stage fails with the cap's name, and the work already done is charged. |
| Estimate | Every hardware stage is estimated: a quantum stage is one job; a variational loop is `max_iters × evaluations per iteration × observables (+1)` jobs, capped at the per-run caps. The basis is shown with the figure. |
| Approval | The run starts only after you approve that exact estimate with the confirm button. A different graph, settings or estimate, or an expired approval, is refused. Resuming a paused hardware loop needs its own approval. |
| No double submission | Each provider job is recorded before it is sent, and its IBM job id as soon as IBM accepts it: a double click or a refresh never submits a job twice. |
| Waiting | The result is polled with a deadline; a cancelled run, or one past its deadline, cancels its job at IBM. |
| Failures | Typed, with what to do: `auth_expired` (the org's key was refused: store a valid one), `rate_limited`, `maintenance` (the device is not operational), `provider_outage`, `result_timeout`, `partial_results`, `job_failed`. |
| Charging | QPU work is metered per stage in Batteries, including the jobs of a stage that failed, was cancelled or paused (marked `partial`). No money is charged. |
| Stopping | Support can stop hardware runs for an organization or for everyone at once: new runs are refused (`kill_switch`, `kill_switch_org`), running loops stop at their next job, and a job waiting at IBM is cancelled there. |

`GET /hardware` shows the switches, the caps and today's QPU seconds for your org.

## Amazon Braket

> **Status: Not in this release.** The adapter is an **explicit stub**, so it is listed nowhere: no backend picker, list or price table offers it, and a run that names `braket` is refused with 404 `not_in_this_release`. The code stays in `qstudio_exec/braket.py`.
