# What is in this release

> What Qaulium Studio 0.9 (beta) at [studio.qauliumai.com](https://studio.qauliumai.com) offers, and what it does not.

Every feature page in these docs starts with one of these labels:

| Label | Meaning |
|---|---|
| **Shipped** | In this release and tested. |
| **Beta** | In this release and usable, labelled Beta in the product: its quality or coverage is still being measured. |
| **Not in this release** | Not offered in Studio yet. Its API answers a typed 404 ([error codes](/reference/errors)). |

## Status by feature

| Feature | Status | Notes |
|---|---|---|
| [Sign-in](/guide/sign-in) (email and password, Google where offered, two-step verification) | Shipped | |
| [Projects](/guide/projects), [canvas](/guide/canvas), [Code view](/guide/code-view), [composer](/guide/composer) | Shipped | |
| [Templates](/guide/templates) (quantum and QML) | Shipped | |
| [Library and components](/guide/library) | Shipped | |
| [Datasets](/guide/datasets) and [Marketplace](/guide/marketplace) | Shipped | Uploads are not malware-scanned yet: upload only data you trust |
| [Artifacts](/guide/artifacts) | Shipped | "Deploy as predictor" is not in this release |
| [Runs and the automated pipeline](/guide/pipeline) | Shipped | Stages S2, S3 and S5 are observe-only and never act on the shipped templates |
| [Specifications and verification](/guide/specifications) | Shipped | |
| [Error control](/guide/error-control) (stage S5) | Shipped as observe-only | Records what it would do; changes nothing |
| [Sweeps](/guide/sweeps), [compilers](/guide/compilers), [history, compare, debug](/guide/history) | Shipped | |
| [Hardware runs](/guide/hardware) (IBM Quantum, your organization's own key) | Shipped, **off until enabled for your organization** | Ask support to enable it; you bring your own IBM Quantum key |
| [Batteries and plans](/guide/batteries) | Shipped | Batteries are spent; no money is charged. Prices are beta placeholders |
| [Multiphysics](/guide/multiphysics) | 1 template Shipped (`mp-heated-cavity-3d`) | Other multiphysics templates are not in this release |
| Deploying a workflow as its own API (instances) | **Not in this release** | |
| Compute, Functions, Databases, Storage | **Not in this release** | |
| Monitor | Shipped | |
| Running imported Qiskit code in a sandbox | **Not in this release** | Importing code (read, never run) is shipped |
| Amazon Braket | **Not in this release** | |
| Alarm email (SMTP) | **Not in this release** | Webhook alarm actions are shipped |
| QEC (quantum error correction) | **Not in this release** | Does not exist: no node, template or code |
| Node Forge | **Not in this release** | Does not exist |
| MCP server | **Not in this release** | There is no MCP server |
| GPU simulation, payments | **Not in this release** | Simulations run on CPU; plans are assigned by staff |

Something not working as described? See [Troubleshooting](/project/troubleshooting) or contact support.
