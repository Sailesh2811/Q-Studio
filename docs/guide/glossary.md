# Glossary

> Terms as Qaulium Studio uses them.

| Term | Meaning |
|---|---|
| **Approval** | A person's recorded consent, stored on the server, to start one specific run: a hardware run (the confirm button). Single use, with an expiry |
| **Artifact** | Something a run produced and saved: a model, metrics, a plot, frames. [Artifacts](/guide/artifacts) |
| **Backend** | Where a stage runs: a simulator (MENOS, Qiskit Aer, PennyLane) or a quantum computer (IBM Quantum). [Backends](/guide/backends) |
| **Battery** | The unit Qaulium Studio meters compute in. Batteries are spent; no money is charged. [Batteries](/guide/batteries) |
| **Boundary** | A classical edge between two stages: the first stage runs, and its result feeds the next |
| **Build Factory** | The part of the server that checks a graph and turns it into the [IR](/reference/ir). |
| **BYOK** | Bring your own key: each organization stores its own IBM API key; the platform provides none |
| **Cache hit** | A run whose identical result already exists; it is served again and drains 0 |
| **Composite** | A saved group of blocks that behaves as one block. [Composites](/guide/composites) |
| **Dataset** | A named, versioned file of data in your workspace. [Datasets](/guide/datasets) |
| **Device profile** | A snapshot of a quantum device's calibration data. In this release, recorded IBM fixtures only |
| **Hosted Studio** | Qaulium Studio at [studio.qauliumai.com](https://studio.qauliumai.com) |
| **IR** | The intermediate representation: a deterministic JSON document of what will run. [IR](/reference/ir) |
| **Kill switch** | A switch that stops new hardware runs (for the platform or one organization) |
| **Ledger** | The append-only record of every Battery recharge and drain. Every balance is read from it |
| **Marketplace** | Where datasets are found and published as listings. [Marketplace](/guide/marketplace) |
| **MENOS** | Qaulium AI's default simulator. It estimates what each simulation method would cost and runs the cheapest feasible one |
| **Mode (observe, warn, enforce)** | How a pipeline stage acts: observe records only; warn shows findings; enforce blocks on a failure |
| **Not in this release** | Not offered on hosted Studio; its API answers a typed 404 |
| **Organization** | The owner of projects, runs, the library and Batteries. Every account has a personal one; a team has several members |
| **Pipeline (S0–S9)** | The ten stages every run passes on the server. [The pipeline](/guide/pipeline) |
| **Port** | A typed connection point on a block. [Port types](/reference/ports) |
| **Provenance bundle** | A record of what a run used and produced, with hashes. [The pipeline](/guide/pipeline) |
| **QPU** | A quantum processing unit: real quantum hardware |
| **Qaulium Admin** | The separate staff application that assigns plans, grants Batteries and manages accounts |
| **Scientific spec** | Locked, versioned scientific facts of a workflow, checked on every run. [Specifications](/guide/specifications) |
| **Stage** | A part of a workflow that runs as one unit on one backend |
| **Template** | A workflow that ships with the release; using it copies it into your project. [Templates](/guide/templates) |
| **Verified** | The mark a template or component gets when its acceptance check passed against its current version |
| **Workflow** | A graph of blocks and connections that Qaulium Studio builds, compiles and runs |
