# Customers

This document sets the Phase 1.5 priorities. Every feature names the persona it serves and the one metric it should move:
- **activation**: the first successful run within the first session;
- **retention**: returning within a week, with a second workflow or a re-run;
- **revenue**: a plan upgrade, more batteries, or seats.

"Today" describes the product at commit `27d5ae6` plus Save/Load.

## Personas

### 1. Student / learner
**Wants:**
- to understand algorithms rather than copy them;
- to see the state evolve step by step;
- to follow guided templates that work the first time.

**Pains today:**
- The canvas can't show what happens *between* nodes.
- The "AI assistant" and the fake runs mislead.
- There's no way to keep work, which is now fixed by Save/Load and autosave.

**Converts on:** the free tier, then a cheap Pro for more simulator qubits and runs.

**Success looks like:** opens a template, runs it, steps through it, changes one parameter and runs again, all in the first session.

**Activation metric:** the share of new users with ≥ 1 successful run and ≥ 1 step-debugger view on day 0.

### 2. Researcher
**Wants:**
- to reproduce papers;
- to compare methods and backends;
- to cite results that someone else can re-run bit for bit.

**Pains today:**
- A run keeps only the IR hash, not the IR, seed, SDK versions, transpiled code or config, so "re-run exactly" is impossible.
- No run history survives a restart.
- Comparing backends means running the graph twice by hand.
- Real QPU access means managing one IBM token per process.

**Pays for:**
- real QPU access through one account;
- run history;
- reproducibility;
- private work.

**Success looks like:** two runs of the same graph on Aer-ideal and Aer-calibrated-noise, overlaid; a diff against last week's run; a share link in a paper's supplement.

**Retention metric:** weekly active researchers with ≥ 2 runs on the same graph (re-run or compare).

### 3. Quantum startup / developer
**Wants:**
- to build fast;
- to test across SDKs and hardware;
- to ship a service.

**Pains today:**
- Workflows can't leave the canvas: no export, no API per workflow, no deploy.
- No auth, so nothing can be exposed.

**Pays for:**
- compute and QPU brokerage;
- team workspaces;
- API access and deployed instances.

**Success looks like:** export to Qiskit and a notebook for a code review, then deploy VQC→Grover as an instance with an API key and call it from their app.

**Revenue metric:** batteries drained through deployed instances per org per month.

### 4. Enterprise R&D
**Wants:**
- governance and cost control;
- private data;
- self-hosting.

**Pains today:**
- No tenancy or audit trail.
- No budgets.
- Secrets live in process environment variables.
- Nothing runs in isolation.

**Pays for:**
- annual contracts;
- SSO (OIDC);
- audit;
- spend controls;
- the self-hosted `docker compose` platform.

**Success looks like:** an admin sets an org budget and a QPU confirmation threshold. A run that would exceed the cap is blocked with the exact drain shown, and the ledger answers "who spent what on which backend".

**Revenue metric:** org-level plan assignments and budget utilisation (healthy is 50–90 %).

### 5. Educator `[NEW]`
**Wants:**
- classrooms and assignments built from templates;
- to see what students ran.

**Pays for:** seats.

**Success looks like:** forks a template into a class workspace, gifts batteries to the class, and shares a read-only link that students fork.

**Revenue metric:** seats per educator org.

**Why it's real:** it reuses share/fork, gifts and org workspaces, so the only extra is a "class" org type plus seat counting in plans.

## Feature × persona

The **●** marks the primary persona. **○** marks a secondary one.

| Feature | Student | Researcher | Developer | Enterprise | Educator | Metric | Milestone |
|---|---|---|---|---|---|---|---|
| Truth cleanup (nothing fake) | ● | ● | ● | ● | ● | activation (trust) | M1 |
| Save / Open / autosave | ● | ○ | ○ |  | ○ | retention | done |
| Formal node and edge types, inline errors with fixes | ● | ● | ● |  |  | activation | M2 |
| Pre-run preview (resources, ~batteries) | ○ | ● | ● | ● |  | activation, revenue | M3 |
| Run history, re-run exactly, diff | ○ | ● | ● | ● |  | retention | M3 |
| Backend compare | ○ | ● | ● |  |  | retention | M3 |
| Step-through debugger (≤ 20 qubits) | ● | ○ |  |  | ● | activation | M3 |
| Templates that run (CI-verified) | ● | ○ | ○ |  | ● | activation | M4 |
| Personal library (promote, version, tag) |  | ● | ● | ○ |  | retention | M4 |
| Share link + fork | ● | ● | ○ |  | ● | growth / activation | M4 |
| Export (Qiskit, PennyLane, QASM 3, notebook) | ○ | ● | ● | ○ |  | activation (trust) | M4 |
| Command palette | ○ | ○ | ● |  |  | retention | M4 |
| Auth, orgs, queue, cache, sandbox |  | ○ | ● | ● |  | revenue (enabler) | M5 |
| Batteries, plans, perks, boosts, gifts, spend controls | ○ | ● | ● | ● | ● | revenue | M6 |
| Instance deployment, CLI |  |  | ● | ● |  | revenue | M7 |

## Priorities

1. **Trust first.** Nothing fake (M1), and every number that is shown is computed. A quantum product lives or dies on whether people believe its numbers.
2. **The first ten minutes.** Templates that run, inline errors with one-click fixes, and the step debugger. These carry activation for students and educators.
3. **The reason to come back.** Run history, re-run, diff and compare for researchers, and the library for everyone who builds.
4. **The reason to pay.** Batteries and perks (M6) and deployable instances (M7). They come after people already rely on the product, so the paywall sits where the value is.

## `[NEW]` features I'm proposing beyond the prompt

Each has one line: persona, metric, and why it's real.

- **Save / Open / autosave of workflows**:
  - persona: Student and every other persona;
  - metric: retention;
  - why it's real: it is already built and tested (`lib/workflow-file.ts`), and it is the first thing a returning user needs.
- **Restore example workflows**:
  - persona: Student;
  - metric: activation;
  - why it's real: deleting an example must not be permanent in a learning tool. It already ships in the File menu.
- **"Calibration snapshot" label on noisy-Aer compare**:
  - persona: Researcher;
  - metric: retention (trust);
  - why it's real: the noise comes from Qiskit's bundled fake-backend calibration data, so the label names the device and the snapshot date instead of implying live calibration.
