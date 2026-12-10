# Run and read results

> **Status: Shipped.** The stages every run passes, and which of them only observe, are explained in [Runs and the automated pipeline](/guide/pipeline).

## The run bar

The bar above the canvas holds everything you need to start a run. It stays in every view of the workflow, including the Code view. From left to right:

| item | shows / does |
|---|---|
| **Flow \| Code** | the canvas or the notebook of the same workflow (shown on the Canvas view) |
| view name ▾ | the current view (**Canvas** or **Notebook**, **Run**, **Results**…); the menu switches to **Canvas** / **Notebook**, **Run settings and log**, **Results**, **History**, **Compare** or **Artifacts** |
| composite path | inside a composite: the path to it, and **top level** to go back |
| revision | `r` and the saved revision number, or *new* before the first save |
| save state | *saved*, *● unsaved* (edits not yet saved on the platform), or *not saved* (the platform could not be reached; your edits are kept and retried) |
| **Build** chip | the live build check of the graph: *builds*, *N problems*, *checking…* or *offline*. Click it to open the canvas |
| **Checks** chip | the [checks](#checks-before-every-run) of the last run: *not run yet*, *running*, *passed* or *cached* (with *· N warnings* when there are any), or *stopped the run*. Click it to open the **Checks** panel at the right: the report of every stage, with what to fix |
| **Results** | opens the Results view |
| **History** ▾ | the 10 most recent runs of this workflow: status, when, batteries drained (or *cached*), and **Re-run exactly** for each. Below them, **Open History (open, compare)…** and **Compare backends…** |
| **Fidelity ≥** | the [fidelity target](#fidelity-target); empty means none |
| **Compiler** chip | how every stage is compiled, unless a node says otherwise: **Auto** (the backend's default) or a compiler and level. Compilers that are not installed are listed, greyed out, with the reason. **Compare compilers per stage…** opens the Compilers view. The choice is saved with the workflow |
| cost | the estimated cost of a run on the chosen backend: *~N batteries*, *0 (cached)* when an identical run is cached, or *—* when there is no estimate yet. Hover for how it was estimated. A *~* means the number is an estimate: from this circuit's earlier runs, or only part of the cost is known before running. QPU prices are exact |
| **Run** | the green button at the far right |

**Run** starts a run on the backend and settings chosen in the Run view. In the Code view it runs the notebook's **Run all** instead. While the run is live the button becomes **Stop**: it shows a small orb and, while the checks run, the stage they are at (*Building*, *Validating*, *Checking*, *Compiling*, *Cost*, *Starting*). **Ctrl/⌘+Enter** also starts a run, unless the focus is in a cell's editor or a form field (there, Ctrl/⌘+Enter runs the cell).

When the bar is narrow, the secondary items fold into a **…** menu, starting with the compiler, then the fidelity target, the cost, History, Results and Build. **Run** never folds and never moves. A folded **Fidelity target** or **Compiler** opens the Run view at that setting: the Run view has both, under the backend picker, and they are the same settings the bar uses.

## Run a workflow

Open the **Run** tab of an executable workflow.

![Run view](/img/backends.png)

1. **Backend** — pick where to run (see [Backends](/guide/backends)). Unavailable QPUs are listed with the reason.
2. **Conditions** — each backend declares its own:

   | condition | meaning |
   |---|---|
   | **shots** | samples per circuit (editable) |
   | **opt level** | transpiler optimisation 0–3 (editable) |
   | **noise** | for Qiskit simulators: none or a depolarizing model. QPUs use the device's own noise. |
   | **max qubits** / **credentials** | the backend's limit; whether it needs credentials (`menos`: *planned per run*) |
   | **time budget**, **memory budget** | `menos` only: limits for each simulation attempt; empty = none / MENOS's default |

3. Click **Run workflow** (or the green **Run** in the run bar). The platform first runs its [checks](#checks-before-every-run). If they pass, the run starts and a live log streams in. If an error stops it, the run is *blocked* and the checks report says where and what you can do.

## Checks before every run

Every run goes through the same pipeline on the server, in this order:

**Build → Validate → Debug checks → Compile → Cost gate → Execute**

The run exists from the first moment, with the status *checking*, and a stepper shows each stage as *waiting*, *running*, *passed*, *passed with warnings*, *failed* or *not reached*, with its time. The state is always written as a word next to its icon, never colour alone.

| stage | what it checks |
|---|---|
| **Build** | the graph builds into the IR (datasets and models are pinned to exact versions first) |
| **Validate** | each stage fits a backend: qubit count, gates, and any secret the backend needs. A stop-after point and a sweep must be valid too |
| **Debug checks** | nodes connected to nothing (warning); circuit parameters without a value, that are not swept (error); blocks whose last **Verify** against their spec failed (error; passing ones are listed); assertions, checked on the exact state before running; and, for each circuit stage, that the compiled circuit does what the circuit does (transpilation equivalence). A stage built from an earlier stage's result is noted, and checked when it runs |
| **Compile** | the default compiler, or the workflow's choice. With a fidelity target, the compilers are compared (see below) |
| **Cost gate** | the cost estimate. A run that would drain at least your confirmation threshold stops here and asks you to confirm. Your own threshold (**Ask before costly runs** on the Batteries page) applies to every run. Without one, only runs on a QPU ask, from the server's `confirm_qpu_above` (see [Batteries](/guide/batteries)). Your balance and plan limits are checked too |
| **Execute** | the run is queued and runs as usual |

**Errors stop the run; warnings never do.** A stopped run has the status **blocked**. Nothing has executed and nothing is drained. The report names the stage, the node or connection, and the reason, and offers what can be done:

| option | does |
|---|---|
| **Show in Flow** | beside a finding with a node: shows that node on the canvas |
| **Add secret** | for a missing secret: opens Secrets with the name filled in (in the Code view). The canvas's build check and the Run view offer it too |
| **Confirm and run** | at the cost gate: runs again with that exact cost confirmed |
| **Allow approximate compression within 1%** | when no compiler meets the fidelity target: runs again with an approximate candidate added |
| **Lower the target to *x*** | sets the target to the closest result; press **Run** again |
| **Clear the fidelity target** | removes the target; press **Run** again |
| **Choose another backend** | opens the Run view with its backend picker focused (in the Run view, focuses it) |
| **Reduce the circuit** | shows the stage's first node on the canvas, to change it |

If a check itself crashes, the run fails with *The checks could not complete* and the reason. It is never run without its checks.

### The checks cache

Checks are cached by their content: the IR, the backend and its conditions, the compile choice, the fidelity target, any stop-after point or sweep, the Verify results of the graph's blocks, which secret **names** exist, and the version of the checks themselves. When none of these changed since an earlier run, Validate, Debug checks and Compile are not run again: their results are reused, and the report and chips say **cached**. Build and the cost gate always run. **Run all ignoring cache** in the Code view (or **Recompute anyway**) runs every check again.

### The checks report

Open it with the **Checks** chip in the run bar or the **Checks** button on the right rail; the Run view shows it under the run's buttons too. It is saved with the run. The panel also lists the workflow's earlier runs (a run opens its saved report in place) and, under **What is checked**, each stage and the checks it can raise. The report lists:

- why the run stopped, and the options above, when it was blocked;
- each stage with its status, whether it was cached, and its time;
- each check with *Passed*, *Warning*, *Error* or *Note*, the node it is about, and its time;
- the cost gate's summary;
- the compiler comparison, when there was a fidelity target;
- **Inspect the state after each node**, which opens the step debugger (the Debug view).

## Fidelity target

**Fidelity ≥** in the run bar takes a number greater than 0 and at most 1, for example `0.95`. Leave it empty for no target. An invalid value is outlined in red and ignored.

Without a target, no comparison runs: each stage is compiled with the default compiler, or with the workflow's compiler choice.

With a target, the Compile stage compares compilers on the backend you run on:

1. Each candidate is every installed compiler at each of its levels (at most 12). Every candidate is a real compile of each circuit stage, followed by the same transpilation check a run makes. A candidate whose compiled circuit does not do what the circuit does is excluded, with the reason.
2. A candidate's fidelity is the **lowest** estimated fidelity of any stage.
3. The cheapest candidate that meets the target is used: fewest two-qubit gates, then lowest depth, then shortest compile time. It applies to this run; the workflow's saved compiler choice does not change.

**Fidelity is always an estimate**, and the report says which method gave it:

| backend | estimated fidelity |
|---|---|
| reports error rates for its operations (for example a device) | the product of (1 − error rate) over the compiled circuit's operations. Operations without a reported rate count as error-free, and the report says how many there were |
| has a noise model, circuit of at most 12 qubits | a density-matrix simulation of the compiled circuit under the noise model, compared with the same circuit without noise |
| has a noise model, circuit over 12 qubits | cannot be estimated. The candidates show *unknown*, and a run with a target is blocked with **Choose another backend**, **Reduce the circuit** (to 12 qubits or fewer) and **Clear the fidelity target** |
| ideal simulator (no noise model) | exactly 1 |

The noise model is the one the run will use: the backend's, or the noise you chose in the Run view's conditions.

When no candidate meets the target, the run is blocked before executing. The report shows every candidate with its estimated fidelity (*below target*, *excluded* or *✓ chosen*) and the closest one, and offers:

- **Allow approximate compression within 1%**: adds a Qiskit level 3 candidate that may approximate the circuit, within that tolerance of state fidelity (checked), and runs again;
- **Choose another backend**;
- **Reduce the circuit** (fewer qubits or layers);
- **Lower the target** to the closest candidate's estimate.

A fidelity target needs a backend whose circuits are compiled with Qiskit (MENOS, Aer or IBM). On a backend that runs circuits as built, such as PennyLane, the run is blocked with **Choose another backend** and **Clear the fidelity target**. Loops and stages built from an earlier result compile as they run, so they are not compared.

## What it is doing right now

While a run is live, the panel under the buttons shows an animated **orb** with the current stage and the latest log line. The orb's motion says what is actually happening, from the run's own events:

| orb | when |
|---|---|
| layered columns forming | the graph is being built |
| a slow orbit | waiting in the queue (with the position when known) |
| a lattice shrinking | compiling |
| dots trading places on a graph | mapping qubits to a device's coupling map |
| a cloud on a sphere | simulating |
| mirrored pairs | simulating a composition of several blocks |
| rings of fringes | simulating Grover, QFT or phase estimation |
| collapse to bright points | reading measurement results |


The executing node on the canvas carries a small orb too. When the run ends, the orb settles on a still frame with a text label: *Run succeeded*, *Run failed* or *Run cancelled*. With *reduce motion* set in your OS, orbs show still frames and the labels keep updating.

## Variational loops (VQE, QAOA, VQC, Loop)

A loop runs inside one worker. Its circuit is compiled once, and each iteration only binds new parameters. In the node's settings:

| setting | meaning |
|---|---|
| **optimizer** | COBYLA or L-BFGS-B (SciPy), SPSA, or Adam |
| **max_iters**, **tol** | stop after that many iterations, or when it converges |
| **time_cap_s**, **battery_cap** | stop after that long, or once about that many batteries are drained (estimated live from simulator time; the ledger records the exact drain) |
| **gradient** | for L-BFGS-B and Adam: central finite differences, or the parameter-shift rule (exact only when each parameter enters one rx/ry/rz/p rotation with coefficient 1) |

While it runs, the panel shows:
- the cost per iteration as a line;
- the best value so far, the parameter norm and the drain;
- an orb that steps down an energy landscape once per real iteration.

The result says why the loop stopped: `converged`, `max_iters`, `time_cap` or `battery_cap`.

**Pause** stops the loop at its next iteration and keeps a checkpoint; **Resume from iteration N** continues from it. A cancelled loop keeps its checkpoint too, and can resume. Checkpoints are also written every 10 iterations, so a worker that stops can be resumed from there.
- SPSA and Adam resume exactly: same parameters and same result as a loop that never stopped (tested).
- SciPy's COBYLA and L-BFGS-B keep internal state they do not expose. They restart from the best parameters so far, keeping the history, and the result says `restarted_from_checkpoint`.

On IBM hardware the whole loop runs in one runtime session, and each measurement basis is transpiled for the device once.

## The stage list

![Stages and boundaries](/img/run-vqc.png)

- A row per **stage**, with its engine (`quantum` or `hybrid`), the backend and its time.
- Under a quantum stage: the SDK, qubits and **depth** of the compiled circuit.
- The dashed ⇄ lines are **boundaries**: `s0:vqc.weights → s1:c2o.weights (Params)` means the weights trained in stage 0 were handed to stage 1.
- **Run log** (collapsed, under the list) has every event with timestamps, including training progress.

Runs are **reproducible**: seeds are fixed per condition set, so the same graph and settings give the same result.

## Results

After a run, **View results** (or the **Results** tab):

![Results](/img/results-vqc.png)

| part | shows |
|---|---|
| top tiles | stage count, shots per stage, wall time, IR hash (short) |
| **Measurement distribution** | counts as bars, largest first (top 16). Rightmost bit is qubit 0. |
| **Objective** | for training stages: final value, evaluation count and a curve of the optimisation history |
| value cards | structured results — e.g. Shor's `N`, `a`, `order`, `factors`; QPE's `phase`; amplitude estimate |
| **Bitstrings** | e.g. the states a classifier marked positive |
| **Final-state probabilities** | for a stage with no Measure (simulators that can return a statevector) |
| **Stages** table | engine, backend, qubits, depth, compile and run time |

![Shor results](/img/results-shor.png)

## When a run fails

- **Validation card** (before running): the message names the node and the rule, e.g. *Counts is a measured classical result…*. Fix the graph and run again.
- **A stage fails** (during): the row turns red and the message says which stage and why. Common causes are in [Troubleshooting](/project/troubleshooting).
- **Backend not reachable**: the UI says to start it, with the command.
