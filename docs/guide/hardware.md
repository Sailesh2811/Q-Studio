# Hardware runs (IBM Quantum)

> **Status: Shipped, off until enabled for your organization.** Real-hardware runs are for IBM Quantum only; contact
> support to enable them. Each organization brings its **own IBM API key**; Qaulium Studio provides none. Costs are
> shown and charged **in Batteries only: Qaulium AI charges no money.** The jobs run on your organization's IBM
> account, so IBM's terms for that account apply. **Limits:** verified on IBM's simulated devices and a small number
> of live jobs. Amazon Braket is not in this release.

## Before you start

You need all of these:

| Need | Who provides it | If it is missing |
|---|---|---|
| Hardware enabled for your organization | Support, on request | `ibm_runtime` shows as unavailable with the reason; a submission gets 503 `hardware_disabled` |
| A plan that includes real-QPU backends | Staff assign plans (Pro and Team include it as shipped; Free does not) | Refused with the plan that unlocks it |
| Your organization's IBM API key | An org admin stores it as the org secret `QISKIT_IBM_TOKEN` (Settings → Secrets) | 409 `byok_required` |
| No kill switch is on | The platform's staff | 503 `kill_switch` or `kill_switch_org` |

The key is sealed on the server (AES-GCM) and never shown again. A project secret with the same name wins for that
project's runs. Details: [Backends and QPUs](/guide/backends#ibm-quantum).

## Run on hardware

1. In the Run view, choose an IBM device as the backend.
2. Read the estimate. It is an **estimate**: QPU seconds are known only after a job, so before it they are estimated
   with IBM's published formula (seconds per job plus seconds per shot). A variational loop
   is estimated as iterations × evaluations per iteration × observables, capped at the per-run caps. The basis is
   shown with the figure.
3. Press the confirm button. This records **your approval** on the server: who, when, the request it covers and the
   estimate. The approval expires after 15 minutes (`approvals.ttl_seconds: 900`) and starts one run only.
4. The run starts. Each IBM job is recorded before it is sent, so a double click or a page refresh never submits a
   job twice.

A different graph, different settings or a changed estimate needs a new approval. Resuming a paused hardware loop
needs its own approval too.

## What it costs

The drain is computed in Batteries from IBM's published list price per QPU second plus a platform fee
(labelled beta). The Run view shows Batteries, never money, and no money is charged by
Qaulium AI. A QPU run that drains at least `confirm_qpu_above` (1 battery as shipped) always asks first.

The work done is charged even when a stage fails, is cancelled or is stopped by a cap or a kill switch (marked
`partial` in the ledger), because the QPU time was used.

## Caps

The caps in force:

| Cap | Value |
|---|---|
| Shots per job | 10,000 |
| Jobs per run | 200 |
| QPU seconds per run | 600 |
| QPU seconds per user per UTC day | 1,200 |
| QPU seconds per organization per UTC day | 3,600 |
| QPU seconds for the whole platform per UTC day | 14,400 |

Over a cap before a run: refused with the cap's name. During a run: the job that would cross the cap is not sent,
the stage fails with the cap's name, and the work already done is charged. `GET /hardware` shows the switches, the
caps and today's QPU seconds for your organization.

## When something goes wrong

| You see | Meaning | What to do |
|---|---|---|
| `auth_expired` | IBM refused your organization's key | An org admin stores a valid key |
| `rate_limited` | IBM rate-limited the submission | Studio retries a few times; then try later |
| `maintenance` | The device is not operational | Choose another device or wait |
| `provider_outage` | IBM did not answer | Try later |
| `result_timeout` | No result before the deadline (2 hours as shipped) | The job was cancelled at IBM |
| `partial_results`, `job_failed` | Part of the run, or one job, failed | Read the stage message; the work done is charged |

The full list of codes is in [Error codes](/reference/errors).
