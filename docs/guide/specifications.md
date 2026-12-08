# Specifications and verification

> **Status: Shipped.** A workflow can carry a **scientific spec** that locks the facts a run must keep (for
> example the number of electrons of a molecule). Stage S0 checks every run against it and shows **warnings**: in
> this release a spec mismatch never blocks a run ([the pipeline](/guide/pipeline)). Measured: the drift-injection
> suite catches 78 of 78 injected faults on five bundled templates.
> That is a test on five templates, not a guarantee for every workflow.

Qaulium Studio has three ways to check that a circuit or workflow is right. They work together:

| Tool | Checks | Page |
|---|---|---|
| **Verify** a block | A block against what it should do (a truth table, a unitary, a state) | [Verify, assertions and compile checks](/guide/verify) |
| **Assertion nodes** and compile checks | The exact state at a point; that compiling did not change the circuit | [Verify, assertions and compile checks](/guide/verify) |
| **Scientific spec** | The scientific facts of the whole workflow, locked and versioned | this page |

## The scientific spec

Open the Run view and expand **Scientific spec**.

1. **Draft from this workflow** builds a draft spec from the graph. Nothing is typed from scratch: the draft takes
   the facts from the workflow's nodes.
2. Read the draft (shown as JSON), change it if needed, and press **Save and lock**.

A spec belongs to one **pack**, which says which facts it can lock:

| Pack | Examples of lockable facts |
|---|---|
| `chemistry` | qubits, electrons, charge, multiplicity, frozen core, geometry fingerprint |
| `optimization` | the problem instance's hash, the objective sense, constraints |
| `hamiltonian` | the Hamiltonian's hash, time step, Trotter order, observables |
| `multiphysics` | dimensionless numbers, boundary conditions, grid, convergence criteria |

The packs are defined in `backend/qstudio_middleware/qstudio_middleware/spec.py`.

## Changing a locked fact

Specs are versioned. Nothing is edited in place: every save makes a new version.

1. Edit the JSON and press **Preview the change**. The panel lists the changes and which of them touch locked
   fields.
2. For a change to a locked field it also shows what becomes **stale**: the runs, their check reports and the
   artifacts that relied on the old value.
3. Tick the approval and press **Save as a new version**. Your name is recorded as the approver.

Only a person can approve a change to a locked field. The server refuses such a change from an
automated stage, whatever it says.

## What happens at run time

Stage S0 compares the workflow with the current spec version. A mismatch is reported with the node, the field, the
expected value and the actual value. In this release S0 is in **warn** mode: you see the finding and the run goes
on. Read the Stage details before you trust the result.

## API

`POST /workflows/{id}/spec/draft`, `GET` and `POST /workflows/{id}/spec`, `GET /workflows/{id}/spec/diff` and
`POST /workflows/{id}/spec/invalidation`. See the [API reference](/reference/api).
