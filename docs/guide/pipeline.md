# Runs and the automated pipeline

> **Status: Shipped**, with limits stated here. Every run passes ten stages, S0 to S9, on the server. **Only S7
> (execute) acts on your run. S0 and S1 show warnings but never block. S2 (data loading), S3 (compression) and
> S5 (error suppression) are observe-only: they record what they would do and change nothing.** In a 50-run sample
> of the shipped templates, S2, S3 and S5 were skipped 50 times out of 50
> Do not expect them to improve a template run.

This page explains the stages you see in the Run view. How to start a run and read its results is in
[Run and read results](/guide/running).

## The ten stages

The Run view's stepper shows the stages in four groups: **Prepare** (S0–S1), **Optimize** (S2–S6),
**Execute** (S7–S8) and **Record** (S9). Each stage shows its status as an icon and a word, its time, and whether
its result was cached. A stage that did not run says why.

| Stage | Name in the Run view | Mode in this release | What it does now |
|---|---|---|---|
| S0 | Build and spec | warn | Builds the graph into the IR and checks it against the workflow's [scientific spec](/guide/specifications), if it has one |
| S1 | Verification gates | warn | Validates each stage against its backend and runs the debug checks (see [Checks before every run](/guide/running#checks-before-every-run)) |
| S2 | Data loading | **observe** | Only for a workflow with a **Data loader** block: measures depth against fidelity for the loader and records a recommendation. Changes nothing. Skipped otherwise |
| S3 | Compression | **observe** | Only when the spec states a compression tolerance (`methods.compression.max_infidelity`). Records that compression is allowed. Skipped otherwise |
| S4 | Compile | observe | Compiles each stage. With a fidelity target, compares compilers |
| S5 | Error suppression | **observe** | Records the [error-control](/guide/error-control) recipe for the backend. Passes nothing to the hardware. Skipped on the ideal simulators |
| S6 | Bounds and cost | observe | The cost gate: estimate, plan limits and your confirmation |
| S7 | Execute | enforce | Queues the run and runs it |
| S8 | Post-process | observe | After the run: result checks (shot noise, the exact reference). No mitigation |
| S9 | Provenance | observe | After the run: a provenance bundle (see below) |

In this release the stages run in these modes:

- **observe** records only and never blocks;
- **warn** shows findings and never blocks;
- **enforce** blocks on a failure.

The checks that existed before the stages (validation errors, the fidelity target, the cost gate, a failed
**Verify**) keep blocking a run whatever the mode, exactly as described in
[Run and read results](/guide/running#checks-before-every-run). Errors stop a run; warnings never do.

A stage moves to a stricter mode only once it is measured to help. S4 and S6 stay in observe because their
equivalence comparisons are unfinished.

## Stage details and provenance

Under the stepper, **Stage details** lists each stage's findings. After a run ends, the **Provenance** panel shows
the run's bundle: its entries and their hashes. The bundle records what ran (the graph, the IR, the policy,
compiler choices and results) so a run can be checked later.

## Device profiles

**Device profiles** (in the Run view) shows snapshots of a device's calibration data: qubit and gate errors and how
they drifted between snapshots. In this release the snapshots are recorded IBM fixtures only; nothing is
interpolated. Studio uses the device's published calibration.

## What the pipeline does not do

- It does not choose a better data loader, compress a circuit, or mitigate errors for you in this release.
- It does not correct errors: there is no quantum error correction (QEC) in this release.
- It makes no claim that a run's result is better than without it.
