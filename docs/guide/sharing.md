# Accounts, library, sharing, export

> **Status: Shipped.** Sign-in is described in [Sign in](/guide/sign-in).

## Accounts {#accounts}

How you sign in is in [Sign in](/guide/sign-in).

Every account has a personal **organisation**; teams are organisations with several members (**New team or class…** in the account menu, then add members by email). Runs, history, projects, the library and shares belong to an organisation, and nothing in one is visible from another. The account menu at the top right shows who you are and switches between your organisations.

Projects and workflows are stored on the platform, so they are the same in every browser you sign in from ([Projects](/guide/projects)).

## Library {#library}

Right-click a **circuit block** or a **composite** → **Save to library…**: give it a name, a version (`1.0.0`), tags and a visibility.

| visibility | who sees it |
|---|---|
| Private | only you |
| Org | everyone in your organisation |
| Public | every signed-in user |

Versions are immutable — to change a saved block, save it as a new version. Each item is checked by the Build Factory when saved and records its node type and whether it is unitary. Your library (and what is shared with you) is the **My library** section at the top of the Components panel; drag an item onto any canvas.

## Share a read-only link {#share}

**File → Share link…** creates a link to a snapshot of the open workflow, with the results of its latest run when that run is of this exact graph. Anyone with the link can open it — no account needed to view — and see the graph and the results; it is read-only. Later edits are not shared: share again for a new link. The owner can revoke a link (`DELETE /shares/{token}`).

![A share link](/img/m4-share.png)

![The shared page](/img/m4-shared.png)

**Fork into my project** (signed in) copies the snapshot into your own account and opens it in your latest project, named "… (fork)". The share page counts its forks.

## Export {#export}

**File → Export · …** downloads files that run without Qaulium Studio:

| format | what you get |
|---|---|
| Qiskit script (`.py`) | every circuit, transpiled and sampled exactly as the `aer_shots` backend does — same optimisation level and seeds, so the same counts as the platform |
| PennyLane script (`.py`) | every circuit for `default.qubit`, seeded |
| OpenQASM 3 (`.qasm`) | one file per circuit |
| Jupyter notebook (`.ipynb`) | the Qiskit script, cell by cell |

A circuit built from an earlier stage's result (a measured bridge, a trained classifier) needs that result: the export uses this workflow's latest successful run of the same graph — run it first. Training stages are not exported; their results are built into the circuits that use them, and the file says so. Tests execute every format and compare with the platform's own run.

## Command palette {#palette}

**Ctrl/⌘-K** opens a list of every action: new, open, save, share and export; switch to Build, Run, Results, History, Compare or Debug; add any node; open any workflow. Type to filter, ↑/↓ and Enter to run.

## Templates {#templates}

The **Templates** gallery (the Project panel's **+** menu) shows files in `templates/workflows`; a new project starts empty, and using a template copies it in as your own workflow. CI runs every one of them on Aer and PennyLane and checks it does its job (Grover finds its item, Shor factors 15, VQE reaches H₂'s ground energy within 0.02 Ha, …); the dynamic-circuit template must be refused by PennyLane with a reason, since PennyLane has no mid-circuit measurement.
