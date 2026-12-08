# FAQ

> Answers follow [What is in this release](/guide/status).

### Do I pay money for anything?

No. Qaulium Studio meters work in **Batteries**. Batteries are spent; no money is charged, and there is no payment
provider. Plans and extra batteries are assigned by Qaulium AI staff. Prices in Batteries are beta placeholders.
See [Batteries and plans](/guide/batteries).

### Then why does a hardware run cost so many Batteries?

Its drain is computed from IBM's list price per QPU second plus a platform fee, converted into Batteries. That is
still Batteries only. The job runs on your organization's own IBM account, so IBM's own terms for that account
apply. See [Hardware runs](/guide/hardware).

### Can I run on a real quantum computer?

On IBM Quantum, once hardware is enabled for your organization (ask support), your plan includes real-QPU
backends, and your organization has stored its own IBM key. Amazon Braket is not in this release.

### Does Studio correct quantum errors?

No. There is no quantum error correction (QEC) in this release. Stage S5 records which error-suppression and
mitigation techniques would fit your backend, but in this release it applies none. See
[Error control](/guide/error-control).

### Do the optimization stages make my runs better?

Not in this release. Stages S2 (data loading), S3 (compression) and S5 (error suppression) are observe-only: they
record and change nothing. On the shipped templates they were skipped in 50 of 50 sampled runs. See
[the pipeline](/guide/pipeline).

### Is there an MCP server, or an API for agents?

There is no MCP server in this release. Agents and scripts can use the [HTTP API](/guide/api-usage) with a
personal access token (**Account → Security… → New token**).

### Can I write my own node types (Node Forge)?

Not in this release: Node Forge does not exist. You can draw circuits, group composites, import OpenQASM 3,
Qiskit or PennyLane code (read, never run) and save them to your [library](/guide/library).

### Can I deploy a workflow as its own API?

Not in this release. Run workflows in Studio, or call them through the [HTTP API](/guide/api-usage).

### Why can't I find Compute, Functions, Databases or Storage?

They are not in this release, so they are left out of the navigation, and their API answers 404 `not_enabled`.

### Which simulator runs my workflow?

MENOS by default. It estimates what each simulation method would cost and runs the cheapest one that fits. You can
also pick Qiskit Aer or PennyLane. See [Backends and QPUs](/guide/backends).

### Are my uploads scanned for malware?

Not yet: upload scanning is not in this release. Upload only files you trust.

### How do I delete my account?

Contact support. There is no self-service button in this release: support schedules the deletion, and the account
is purged on its date. Your projects, runs, files and personal data are removed. Kept: the battery ledger (usage, no
money) and the audit trail, with your user id no longer linked to you, as the Privacy Policy describes.
