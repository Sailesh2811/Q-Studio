# Phase 2.0 plan: multiphysics + quantum, 1-bit Simulation window, block builder, MCP server

> **Design record (Phase 2.0).** The MCP server named in this title was **not built**: there is no MCP server in this release (Aiden is the agent). Of the physics templates, one ships (`mp-heated-cavity-3d`); the others are experimental and not in this release on hosted Studio. User guide: [Multiphysics](/guide/multiphysics).

Status: **M0, planning documents, written 2026-10-30. Waiting for approval; no code is written before it.**

Companion pages:
- [PROBLEMS.md](./PROBLEMS.md): the four problems, the analytic cases and the MMS plan.
- [SOURCES.md](./SOURCES.md): every source, with retrieval date and what was taken from it.

References in **[brackets]** point to SOURCES.md rows. Anything marked **chosen** is our decision, and the test named next to it must justify it. Anything marked **unverified** has a source we could not retrieve; nothing from it is written down.

Decisions already made by the user (planning round, 2026-10-30):

| decision | choice |
|---|---|
| IR | **No IR change.** It stays `qstudio-ir/v0.4`. Scenarios travel as `record` values; fields and frames are artifacts passed by reference. |
| Classical contract | One additive change: an optional `uncertainty` on classical output ports (CLASSICAL_CONTRACT.md, `schemas/node-manifest-v0.3.json`, `boundary.py`). It is recorded as non-breaking in `contracts/`. |
| Method | Lattice Boltzmann (justified in §3). |
| Fields | Stored as artifacts, passed by reference. |

## 1. Scope, and the prompt's five assumptions

**In scope.**
- Three 2D, laminar, incompressible modules: flow, thermal (Boussinesq, two-way) and species (advection–diffusion plus first-order reaction, one-way).
- Four problems (PROBLEMS.md).
- The heater-placement flagship.
- The `webgl2-1bit` renderer, with a CPU reference.
- The Simulation window and the block-world scenario builder.
- The `qstudio-mcp` server, the `agents/` knowledge pack and the `evals/agent/` harness.

**Out of scope, kept as extension points** (§2, §14):
- 3D solvers (the data model already carries `nz`);
- turbulence, compressible flow, free surfaces, moving boundaries and FSI;
- GPU solvers (the solver interface allows one);
- STL/glTF import and export (scene geometry is a voxel grid, so a mesh importer would voxelise into it);
- WebGPU or desktop OpenGL renderers (the `Renderer` interface allows one);
- any visible AI chat.

| # | Assumption (prompt) | Status |
|---|---|---|
| 1 | "GLX/STLs/OpenGL" means glTF/GLB and STL formats plus richer OpenGL-class rendering later; only the minimal WebGL2 1-bit renderer is built now | **Confirmed.** Extension points are in §14 (the `Renderer` interface) and §2 (a voxeliser hook in `scenario`). |
| 2 | Three modules and four problems are the scope | **Confirmed, with one amendment.** The prompt's "plug-flow conversion limit" for problem 3 cannot be checked in the baffled laminar channel, because parabolic flow is not plug flow. It becomes its own analytic case A6, with a prescribed uniform flow. The baffled channel is verified by A1, A6 and its grid-convergence study. There is no external benchmark for it, and the card says so. |
| 3 | The quantum flagship is heater placement with QAOA | **Confirmed.** Brute force wins at N = 12, and we say so. It is still the most natural coupling: the decision variables are discrete, every candidate is checkable with the real solver, and the 220-run ground truth is affordable. A different coupling, such as QAOA for a sensor-placement or valve-scheduling problem, would have the same structure but no cheaper ground truth. |
| 4 | Only the classical nodes these simulations need | **Confirmed.** The nodes: `scenario`, `lbm_flow`, `lbm_thermal_flow`, `lbm_species`, `field_metrics`, `benchmark_compare`, `qubo_builder`, `qubo_classical` (brute force and simulated annealing), `placement_rank`, and the quantum node `qaoa_qubo`. No general classical library. |
| 5 | The MCP server is an integration interface; no visible AI UI | **Confirmed.** The server is a separate package. Its code gets `ai-feature` allowlist entries in `scripts/mock_allowlist.txt` with a reason. No AI UI is added to the product. |

## 2. Shape of the code

```
backend/qstudio_physics/                 new workspace package (pure Python + NumPy; Numba optional, §3)
  qstudio_physics/
    lattice.py        D2Q9 / D2Q5 velocity sets and weights [L1, L4]; MRT matrix M [L2]
    collision.py      BGK [L1], regularized [L3], MRT [L2] behind one Collision protocol
    scalar.py         D2Q5 advection–diffusion (+ source/sink) [L4]
    boundary.py       half-way bounce-back, Zou–He velocity/pressure [L1], anti-bounce-back [L9], scalar bounce-back, outflow
    coupling.py       Boussinesq force [T1] (+ force scheme [L5], unverified until retrieved)
    units.py          pint-based physical ↔ lattice mapping (§6)
    guards.py         every guard of §7, each with a reason and a fix
    diagnostics.py    residuals, conservation, NaN/Inf, convergence (§9)
    solver.py         Solver protocol: step(n), state(), fields(); NumpySolver, (NumbaSolver)
    scenario.py       Scenario model (pydantic): grid (nx, ny, nz = 1), blocks, parameters; a voxeliser hook for future meshes
    metrics.py        Nusselt, centreline profiles, vortex centre, mixing index, conversion, Δp, J(S)
    frames.py         chunked frame writer + manifest (§12)
    export.py         PNG (via the CPU reference), npz, CSV, VTK ImageData (§13)
    version.py        solver version string (enters every cache key)
backend/qstudio_nodes/qstudio_nodes/
  manifests/          scenario, lbm_flow, lbm_thermal_flow, lbm_species, field_metrics, benchmark_compare,
                      qubo_builder, qubo_classical, placement_rank, qaoa_qubo (.json)
  library/physics.py  NodeImpls wrapping qstudio_physics
  library/variational.py  + qaoa_qubo fragment builder and Ising Hamiltonian (§10)
backend/qstudio_exec/qstudio_exec/sweep.py   classical-stage sweeps (§10)
backend/qstudio_mcp/                     new workspace package `qstudio-mcp` (§16)
packages/q-sim-render/                   Renderer interface, webgl2-1bit, cpu-reference (§14)
frontend/src/components/simulation/      Simulation window, run info, compare divider (§15)
frontend/src/components/scenario/        block-world builder (§15)
agents/                                  knowledge pack (§17)
evals/agent/                             evaluation harness (§17)
templates/workflows/mp-*.qstudio.json    the four templates (PROBLEMS.md)
docs/multiphysics/                       PLAN, PROBLEMS, SOURCES, VERIFICATION (M3), AGENT_EVALS (M8), data/
```

The physics package has no dependency on the API or the runner. The nodes wrap it, and the MCP server talks to the API over HTTP. This keeps the solver swappable, so a compiled or GPU `Solver` can be a drop-in replacement.

## 3. Flow method: D2Q9 lattice Boltzmann, regularized collision by default

**Why LBM.** It is the prompt's recommendation, and the sources we retrieved cover it fully for this scope:
- D2Q9 equilibrium and weights, viscosity and pressure relations, flow boundaries [L1];
- moment-space MRT [L2];
- regularization [L3];
- the advection–diffusion scheme, unit mapping and error budget [L4].

It is explicit and local, so NumPy vectorises it well, and a GPU port later is straightforward.

**Lattice and equilibrium.**
- D2Q9 velocities, with weights `t₀ = 4/9`, `t₁..₄ = 1/9`, `t₅..₈ = 1/36` [L1 eq. (3); L2].
- `f_i^eq = t_i ρ [1 + 3 e_i·u + (9/2)(e_i·u)² − (3/2) u·u]` [L1 eq. (3)].
- `c_s² = 1/3`, `p = c_s² ρ`, `ν = (2τ − 1)/6` in lattice units [L1].
- The incompressible equilibrium d2q9i [L1 eqs. (10)–(11)] is an option. Test A1 decides whether it becomes the default for the steady benchmarks.

**Collision models**, one `Collision` protocol with three implementations:

| model | update | source | role |
|---|---|---|---|
| BGK | `f ← f − ω (f − f^eq)`, `ν = c_s² (1/ω − 1/2)` | [L1], [L3 eq. (9)] | reference; used in the analytic tests |
| Regularized | `Π^neq = Σ_i (f_i − f_i^eq) v_i v_i`; `f_i^(1) = t_i/(2c_s⁴) Q_i : Π^neq`; `f_i ← f_i^eq + (1 − ω) f_i^(1)` | [L3 eqs. (10)–(12)] | **default** |
| MRT | `m = M f`; relax non-conserved moments with s₂, s₃, s₅, s₇, s₈ and s₉ = s₈; `f = M⁻¹ m*` | [L2 eqs. (3.6)–(3.8), (5.12)–(5.13)] | alternative if the regularized model fails the M2 stability map for the coupled thermal cases |

**Stability argument, with cited limits.**
- **Positivity of viscosity.** `ν > 0` requires `τ > 1/2`: from `ν = (2τ − 1)/6` [L1], equivalently `0 < s₈ < 2` [L2 eq. (5.16)].
- **Lattice Mach number.** `Ma = U_lat / c_s`. The compressibility error scales as `O(δt²/δx²)`, i.e. `O(Ma²)` at fixed resolution [L4 eq. (2.81)]. Our Mach limit is therefore an accuracy guard: chosen and measured, §7.
- **Measured stability against Re and N** for the cavity at `U_lat = 0.02` [L3 Fig. 3]:

  | model | maximum stable Re |
  |---|---|
  | BGK | `Re_max = 0.391 + 0.955 N` |
  | regularized | `Re_max = 16.3 + 7.36 N` |

  - At N = 128 that is about 123 for BGK and about 958 for the regularized model (derived by evaluating the fits).
  - So BGK cannot reach the benchmark's Re = 400 or 1000 at practical N, and the regularized model needs N ≥ 134 for Re = 1000 at that lid speed (derived; the fit is only valid over N = 50–130).
  - L2 reports MRT as "much more stable than BGK" for 10–20 % extra cost, but gives no Re_max fit, so MRT's margin must be measured.
  - Hence: **regularized by default** (cheapest model with a published, quantified stability gain); MRT behind the same interface; the choice confirmed by our own stability map in M2 (§7).

**NumPy vs Numba.**
- M1 writes the NumPy solver as the reference. M9 (or late M2) adds a Numba kernel of the same step.
- We measure MLUPS (million lattice updates per second) at 64², 128² and 256² on the reference machine and record them in `docs/BENCHMARKS.md`.
- Numba is adopted only if it beats NumPy by a margin worth a new dependency, and gives bitwise-identical fields on the reference tests at `parallel=False`. This mirrors the Build Factory decision.
- **Candidate pin** (§6 rule: at least two weeks old): `numba==0.68.0` (2026-09-30, BSD) with `llvmlite==0.50.0` (2026-09-29, BSD-2-Clause AND Apache-2.0 WITH LLVM-exception). numba 0.68.0 needs `numpy<2.6`; the repo has 2.5.4 [P4].

## 4. Thermal and species schemes; coupling

**Scalar transport (temperature θ and concentration c).**
- D2Q5 BGK advection–diffusion [L4]:
  - velocities `(0,0), (±1,0), (0,±1)` [T1 eq. (3)];
  - weights `t₀ = 1 − 2c_s²` and `t_i = c_s²/2`, with `c_s² = 1/3` giving `1/3` and `1/6` [L4 §2.2];
  - `g_i^eq = φ t_i (1 + c_i·u / c_s²)` [L4 eq. (2.42)];
  - diffusivity `D = c_s² (τ_g − 1/2)` [L4 eq. (2.51)].
- **Known error.** L4 shows the plain BGK scalar scheme carries an extra term, `(D/c_s²) ∂_t ∇·(φu)` [L4 eq. (2.50)], and a correction [L4 eq. (3.6)] that makes it "unconditionally second order" [L4 Note 3.1].
  - Plan: implement the plain scheme first.
  - Measure its order on A3, A4 and MMS-S.
  - Add the eq. (3.6) correction, transcribed from the page image before M2, if the observed order is below 2.
- **Why D2Q5 and not a finite-difference scheme or a D2Q9 scalar:**
  - it shares the streaming and boundary machinery with the flow solver;
  - it has 5 values per node instead of 9;
  - L4 covers it.
  - An MRT D2Q5 [T1 eqs. (8)–(10)] is the fallback if the Galilean error term [T1] dominates at the cell Péclet numbers we need.
- **Why not double-distribution energy models** ([L7], [L8], both unverified): the problems need only a passive temperature with Boussinesq buoyancy, which a scalar D2Q5 provides.

**Coupling.**
- **Thermal ↔ flow (two-way, Boussinesq).**
  - The force on the fluid is `F = −β (T − T₀) g`. The constant part of `(1 − β(T − T₀)) g` [T1 eq. (1)] is absorbed into the pressure (derived).
  - The thermal step uses the current velocity; the flow step uses the current temperature.
  - Order per time step (chosen): collide flow with force, collide scalar, stream both, then boundaries.
  - **Force scheme:** Guo, Zheng & Shi [L5], the standard choice in the sources we read (L3 and the T1 lineage cite it). **Its F_i and velocity correction are unverified and must be retrieved before M2.**
  - **M2:** [L5] could not be retrieved; following the user's answer ("find open alternatives"), F_i and the velocity shift are taken from [F1] (BGK and MRT forms) and [F2] (the regularized form). See SOURCES.md and VERIFICATION.md (M2).
  - If L5 cannot be obtained, M2 stops and asks the user rather than writing a force term from memory.
- **Species ← flow (one-way).** The species step uses the converged or current velocity. The flow is unaffected.
- **Species ← temperature (optional).** Off in the verified templates. A temperature-dependent k needs a cited rate law (unverified). The coupling hook (`k = k(θ)`) exists but is refused by validation until a source is added.

## 5. Boundary conditions

| boundary | implementation | source | tested by |
|---|---|---|---|
| no-slip wall | half-way bounce-back | [L1] (recommended for stationary walls) | A1, A2-wall variant, P1 |
| moving wall / velocity inlet | Zou–He: `ρ = [f₀ + f₁ + f₃ + 2(f₄ + f₇ + f₈)]/(1 − u_y)` and the eq. (18) closures, rotated per side | [L1 eqs. (17)–(18)] | A1, P1, P3 |
| pressure (density) inlet/outlet | Zou–He: `u_x = 1 − [f₀ + f₂ + f₄ + 2(f₃ + f₆ + f₇)]/ρ_in` and the eq. (23) closures, rotated | [L1 eqs. (22)–(23)] | A1, P3 |
| outflow for scalars | zero-gradient copy of the unknown populations from the neighbour column (chosen) | — | A6 (the outflow must not reflect: X converges with domain length) |
| Dirichlet temperature/species (heater, cooler, emitter, species inlet) | anti-bounce-back `g_ī = −g_i* + 2 g_i^eq(φ_w, u_w)` | [L9 eq. (27), q = 1/2] | A3, A8, P2 |
| adiabatic / zero species flux | scalar bounce-back (chosen; no retrieved source states its zero-flux property, so test A7 checks conservation to round-off) | — | A7, A8 |
| periodic | wrap-around streaming | — | A2, A4 |

Corner nodes, block edges and inlet/wall junctions follow a fixed precedence order: solid, then Dirichlet scalar, then velocity, then pressure (chosen). Unit tests cover each junction type on a 6×6 lattice.

## 6. Units and the physical ↔ lattice mapping

- **Units library:** `pint`.
  - Candidate pin `pint==0.26.1` (2026-09-10, BSD-3-Clause, Python ≥ 3.12) [P3]. 0.26.2 is too new under the two-week rule.
  - Inputs are pint quantities with explicit units. The scenario stores value + unit strings, and validation converts them to SI.
- **Mapping** (shown to the user in the run info panel and returned by `validate_scenario`):

| quantity | physical | lattice | relation |
|---|---|---|---|
| length scale | L (m) | N − 1 cells | `δx = L/(N − 1)` (vertex-centred, [L4 eq. 2.76]) |
| velocity scale | U (m/s) | U_lat | `δt = U_lat δx / U` (derived from [L4 eq. 2.77]) |
| viscosity | ν (m²/s) | ν_lat | `ν_lat = ν δt/δx² = U_lat (N − 1)/Re` (derived from [L4 eq. 2.78]) |
| relaxation (flow) | — | τ | `τ = 3ν_lat + 1/2` [L1] (`s₈ = 1/τ` for MRT, [L2 eq. 5.13]) |
| diffusivity κ or D | m²/s | D_lat | `D_lat = D δt/δx²`; `τ_g = 3D_lat + 1/2` [L4 eq. 2.51, D2Q5 with c_s² = 1/3] |
| Mach | — | Ma | `Ma = U_lat / c_s = √3 U_lat` [L4 §2.4.3] |
| Reynolds | `Re = UL/ν` | same | definition per problem (PROBLEMS.md) |
| Prandtl / Schmidt | `Pr = ν/κ`, `Sc = ν/D` | same | — |
| Péclet | `Pe = UL/D = Re·Sc` | same | derived |
| Rayleigh | `Ra = gβΔT L³/(νκ)` [T1 eq. 2] | same | buoyancy-velocity choice in P2 |
| Damköhler | `Da = k L/U` (= τk with `τ = L/U`, [T2]) | `k_lat = k δt` | derived |
| grid Péclet (cell) | — | `Pe_Δ = U_lat/D_lat` | derived; used by the scalar guard |

**Free choices.** The user picks the physical inputs (or dimensionless numbers) and N. The solver picks U_lat, either the default or the largest value that satisfies the Mach and τ guards (chosen policy: maximise speed within the guards). Every choice is reported back. Diffusive scaling (`δt ∝ δx²`, [L4]) is used for grid studies.

## 7. Guards (refuse or warn, always with a reason and a fix)

Every guard runs in `validate_scenario` (UI, SDK, API and MCP) and again in the worker before allocation. A run that violates a **refuse** guard does not start. Every guard result is stored in the run record.

| guard | rule | level | source of the threshold | fix offered |
|---|---|---|---|---|
| τ positivity | `τ > 1/2` and `τ_g > 1/2` | refuse | [L1] (`ν = (2τ−1)/6`), [L2 eq. 5.16] (`0 < s < 2`), [L4 eq. 2.51] | raise N, lower U_lat, or lower Re |
| τ margin | `τ − 1/2 ≥ 0.005` (refuse); `< 0.02` (warn) | refuse/warn | **chosen**; justified by the M2 stability map (each model × τ near 1/2 × Re) | as above |
| τ upper | `τ ≤ 2.0` (warn above) | warn | **chosen**; justified by test A1, which reports the bounce-back wall-location error against τ | raise U_lat or lower N |
| Mach | `Ma ≤ 0.1` (ok), `0.1–0.3` (warn), `> 0.3` (refuse) | warn/refuse | **chosen**; the error scales as `O(Ma²)` [L4 eq. 2.81]. Test A2-Ma measures the Taylor–Green error against Ma and confirms the thresholds keep the compressibility error below the discretization error at the default grids. | lower U_lat (more steps) |
| stability vs Re, N | `Re ≤ Re_max(N)` for the chosen collision | refuse | Initially the published fits at U_lat = 0.02 [L3 Fig. 3] (cavity). Replaced in M2 by our own measured map (all collisions, cavity and channel), stored in `qstudio_physics/stability_map.json` with its raw data. | raise N, switch to regularized, lower Re |
| resolution vs Ra | `N ≥ N_min(Ra)` | refuse/warn (M3: warn, `resolution_ra`) | **chosen**; justified by the M3 grid study of P2 (the smallest N whose Nū is within the policy tolerance). M3: the smallest tested n whose Nū is within B2's stated accuracy: 32 up to Ra = 1e4, 64 at 1e5, 128 at 1e6 | raise N |
| scalar cell Péclet | `Pe_Δ ≤ Pe_Δ,max` | warn | **chosen**; justified by A4 (error against Pe_Δ, including the [T1] error term) | raise N or D |
| reaction rate per step | `k_lat ≤ 0.1` | refuse | **chosen**; justified by MMS-S and A6 (explicit sink accuracy) | lower U_lat or raise N |
| grid cells | `nx·ny ≤ sim_grid_cells` (plan perk) | refuse | config (§18) | smaller grid or a larger plan |
| steps | `steps ≤ sim_max_steps` | refuse | config (§18) | fewer steps; steady-state stop |
| concurrent | `concurrent_runs` (existing perk) | queue | existing | — |
| frames | `frames ≤ sim_frames_stored` | refuse | config (§18) | larger frame interval |
| geometry | inlet connected to an outlet through fluid cells; at least one outlet if any inlet; no isolated fluid region with an inlet; heaters/coolers on solid–fluid faces | refuse | — | the builder highlights the cells |
| unsupported | 3D (`nz > 1`), turbulence model, compressible, free surface, moving solid, `Ra > 10⁶`, `Re > 1000` (until the stability map says more) | refuse with "not supported" | capability matrix (§16) | — |

**At run time:**
- **NaN/Inf:** checked every `check_every` steps (chosen: 100) on ρ, u and the scalars. On detection the run **stops**. It records the step, the first offending cell and the guard values, and fails with `diverged: NaN at step n, cell (i, j)`. Partial frames are kept, labelled "diverged".
  - **M5 as built:** the frames recorded before the stop are stored (any frame already holding NaN/Inf is dropped, since NaN can appear between two checks); the manifest and the field reference carry `diverged` (step, field, cell, message, last kept step), and the final-fields file holds the last kept frame, because the solver's state at the stop is not finite. The runner records them on the failed stage (`failed: true`), the run keeps that partial result, the frame API serves it and the artifacts are saved as incomplete; the Simulation window says "Run diverged at step n" (`tests/unit/test_frames.py`, the `diverged` tests).
- **Mass drift:** when the relative total mass change exceeds the threshold (chosen, from A7 round-off statistics times a margin), a warning is recorded.

## 8. Uncertainty: coarse/fine estimate carried into metrics

- Each metric node (`field_metrics`, `benchmark_compare`) can run the scenario at N and N/2 (two-grid) or at N/4, N/2 and N (three-grid).
- **Two-grid estimate:** `GCI = 3.0 |ε|/(r^p − 1)` [V2], with p from the M3 study of that quantity (stored with the solver version).
- **Three-grid estimate:** observed p and `F_s = 1.25` [V2].
- Default: two-grid for interactive runs; three-grid for benchmark checks.
  - The coarse run has a quarter of the cells. At fixed U_lat it needs half the steps, so it costs about 1/8 of the fine run (derived); M9 measures the real ratio.
  - The cost preview includes the coarse run.
- **The value is reported as `value ± U`** using the optional `uncertainty` port field (§11). If the estimate is not available, the field is absent and the UI shows "uncertainty not estimated", never a default.

## 9. Diagnostics and determinism

**Saved with every run** (in the run record and the frames manifest):
- **Mass residual:** `|Σρ(t) − Σρ(0)|/Σρ(0)`. It is zero up to round-off for closed domains; open domains report inflow − outflow balance.
- **Momentum residual:** the steady-state balance of wall force against inlet/outlet momentum flux (open channel only).
- **Steady-state residual history:** `max|u^{n} − u^{n−k}| / max|u^{n}|` every k steps (chosen k = 100), plus the same for θ and c.
- **Convergence flag:** residual below `tol_steady` (chosen default 1e−8, adjustable within limits) for 3 consecutive checks.
- **Peak values:** maximum velocity and maximum Ma reached.
- **Guard values:** τ, τ_g, Ma, Pe_Δ, Re_max(N).
- **NaN/Inf status.**
- **Timing:** wall time, CPU seconds and MLUPS.

**Determinism.**
- The solvers are deterministic arithmetic: fixed operation order, float64, no threading inside a step for the NumPy path.
- The Numba path (if adopted) uses `parallel=False`, or parallel loops without reductions. Reductions (diagnostics) are done in NumPy in a fixed order.
- Seeds exist only for simulated annealing and QAOA (existing `RunConfig.seed`).
- **Test:** the same scenario twice on the same platform gives an identical SHA-256 of every output field. Results are cached by content hash, which includes the solver version and collision model.
- **Existing gap, fixed in M1:** `runner._stage_cache_key` today caches classical stages without consulting the contract's `deterministic` flag (the cache key is computed whenever `backend is None`). M1 makes non-deterministic classical stages uncacheable. This is a bug fix with a test, not a contract change.

## 10. Heater-placement pipeline: classical sweeps, QUBO, `qaoa_qubo`

**Sweeps over classical stages.**
- `qstudio_exec/sweep.py` today refuses any stage that is not `engine == "quantum"` (`plan()`: "sweep a circuit stage"), and its axes are circuit symbols (`node.symbol[i]`).
- Extension, internal only (no IR change):
  - Axes may name a **classical node parameter**, `node.param` (e.g. `scenario.active_sites`), when the stage is classical, `deterministic: true` and in-process.
  - The existing `list` axis expresses explicit point sets. The flagship builds three lists: 1 empty set, 12 singles and 66 pairs; then the 220 triples.
  - Each point is a run of the classical stage with that parameter replaced. Its point-cache key is `sha256(stage contract + params + upstream input hashes + solver version)`.
  - Chunking, checkpoints, cancel and pause, and the "overlapping sweeps compute only new points" behaviour are reused unchanged.
  - The sweep's cost preview (`estimate`) multiplies per-point cost (§18) by the number of uncached points, and is shown before start.

**`qubo_builder` (classical node).**
- **Input:** a sweep result: a list of `{active_sites, J}` with run ids.
- **Output:** a `record`:
  - `n`;
  - `linear` (float64 [n]);
  - `quadratic` (float64 [n, n], upper triangular);
  - `offset`;
  - `k`;
  - `penalty_A`;
  - `ising` (`h`, `J`, `const`);
  - `model_inputs` (the run ids used).
- It implements PROBLEMS.md P4's derivation exactly: `a_i`, `b_ij`, the penalty expansion, and the map `x_i = (1 − Z_i)/2`.

**Penalty coefficient A** (chosen rule, verified exhaustively).
- Rule: `A = 1 + Σ_i |a_i| + Σ_{i<j} |b_ij|`. That exceeds any change in the objective part, so any violation costs more than any gain (derived).
- After building, the node **checks all 2¹² = 4096 bitstrings** and asserts that the penalised minimum is feasible (Hamming weight 3). The check is cheap at n = 12, and the result is in the output.
- Lucas [Q3] gives no universal formula, only "the constraint weight must exceed the objective weight", which this rule satisfies.

**`qaoa_qubo` (new quantum/hybrid node).**
- **Why a new node:** the existing `qaoa` (`library/hybrid.py`, `variational.py:qaoa_maxcut`) builds only `rzz` cost layers from edges. It has **no single-qubit Z terms**, and `maxcut_hamiltonian` only emits ZZ and identity terms. A QUBO with linear terms needs `rz` layers as well.
- The new fragment builder `qaoa_ising(n, h, J, p, mixer)`:
  - cost layer `Π exp(−iγ J_ij Z_i Z_j) Π exp(−iγ h_i Z_i)`, as `rzz` and `rz` gates with the existing symbol conventions (`theta = [γ…, β…]`);
  - the Hamiltonian for the energy is built with `pauli()` from both term types.
- **Mixer options:**
  - `x` (default): `rx` layer from `|+⟩^n`, with the penalty QUBO. This works on any backend MENOS supports today.
  - `xy` (evaluated in M7): the ring or complete XY mixer, `exp(−iβ(X_iX_j + Y_iY_j)/2)` decomposed into `rxx` + `ryy`. Started from a Hamming-weight-3 state, it preserves the weight, so the penalty is unnecessary [Q1, Q2]. Weight preservation follows from `[X_iX_j + Y_iY_j, Σ Z] = 0` and is asserted by a unit test on the statevector.
  - The Hamming-weight-3 initial state needs a Dicke-state preparation circuit. **Its construction source is not retrieved (unverified — to be retrieved before M7).** Until then the XY variant starts from a single computational basis state of weight 3, which is valid but weaker.
  - [Q2]'s results are for one-hot graph colouring, not our k = 3 constraint, so no performance claim is carried over; we measure.
- **Runs** in the existing Variational Loop (`StageLoop`) on MENOS (`qstudio_exec/menos_backend.py`), with a shots cap and seed.
- **Outputs:**
  - `counts`;
  - `best_feasible` (the most frequent feasible bitstring, plus the best-energy feasible one);
  - `feasible_fraction`;
  - `energy`;
  - `params`;
  - `p`, `shots` and `iterations`.

**Baselines** (`qubo_classical`, `placement_rank`):
- `qubo_classical`: brute force over 4096 bitstrings, and seeded simulated annealing (chosen schedule, reported) on the same QUBO.
- `placement_rank`: takes the exhaustive 220-run sweep and any candidate placements, and reports:
  - true ranks;
  - the model error (max, RMS, Kendall τ);
  - runtime and Battery cost for each approach, from the run records;
  - the fixed statement that brute force is cheaper and exact at this size.

**M7 as built** (VERIFICATION.md, "M7: heater placement"). Decisions, each taken by me under the user's "complete all modules without asking" (2026-11-01):

1. **Two ways to sweep a classical node** (`qstudio_exec/sweep.py`, no IR change).
   - A run's sweep (`RunConfig.sweep`) may name a classical parameter as a dotted path, `node.param.field` (e.g. `metrics.case.active_sites`). As for circuit sweeps, a stage that uses the results cannot follow it.
   - **New:** a classical node may carry its own sweep as its `sweep` parameter. The runner runs it once per point inside the graph and hands each output on as a **sweep record** (`qstudio.sweep/v1`). This exists because a run carries one sweep, templates carry no run configuration, and the flagship needs two point sets (model and truth) that later nodes read.
   - Both require a deterministic, in-process node, and share one engine (`run_classical_points`): the point cache, a checkpoint after every point, pause and cancel between points.
2. **New axis kind `subsets: {of, sizes}`** (every subset of `0…of−1` of those sizes), and JSON values in `list` axes. The flagship's model sweep is `subsets` of 12 with sizes 0, 1, 2 (79 points); its truth is sizes [3] (220 points).
3. **Point-cache key:** `sha256(node type + classical contract + the point's params + input values + package versions + SOLVER_VERSION)`. The plan said "stage contract + params + upstream input hashes + solver version"; this is that, with the values themselves in place of their hashes.
4. **`keep`** (in the `sweep` parameter) names the record fields that cross the boundary. 220 full `field_metrics` records are 1.18 MB, over the 1 MB limit; with `keep: [case, metrics, converged]` the truth record is about 0.1 MB. The point cache keeps every field.
5. **The empty set is derived, not simulated.** The solver refuses a thermal scenario with no temperature difference, and with no heater θ = 0 everywhere, so `J(∅) = 0.25` exactly (PROBLEMS.md P4, `cases._no_heater`). The flagship therefore runs **78 + 220 = 298 simulations**, not 299.
6. **Sweep grid n = 16, not 64** (risk R4). Measured on one triple ({0, 5, 9}, regularized, steady tolerance 1e−8): n = 16 takes 39 600 steps (18 s); n = 32 takes 73 600 steps (53 s). At n = 32 the 298 runs would take about 4.4 h, and n = 64 roughly 16 times that, so the sweep runs on n = 16 (each site two cells) at the default U_b = 0.05 (Mach "ok"; the only warning is `resolution_ra`). The ranking's stability is checked by re-running a subset of triples on n = 32 (VERIFICATION.md, M7).
7. **Steady tolerance 1e−8** (P2 used 1e−9). At U_b = 0.1, n = 16, 1e−9 was never reached in 150 000 steps (a round-off floor), and J agreed with the 1e−8 run to all 8 printed digits (0.00654226); 1e−7 changed J by 4e−8.
8. **Penalty A** as planned (`A = 1 + Σ|a_i| + Σ|b_ij|`), checked over all 2¹² bitstrings in every build.
9. **QAOA angles act on the Ising coefficients divided by their largest magnitude** (chosen), so γ is O(1) whatever the units of J; energies are reported in the QUBO's units.
10. **The QAOA pick** is the most frequent feasible sample (`most_frequent_feasible`). The sampled feasible placement with the smallest model value (`best_feasible`) is reported beside it. It is a classical choice among the samples, so it is not presented as QAOA's own answer.
11. **XY mixer:** the ring mixer `Π exp(−iβ(X_iX_{i+1} + Y_iY_{i+1})/2)`, as `rxx(β)·ryy(β)` per pair, each decomposed into `rzz` with `h` or `rx(±π/2)` basis changes (risk R6). Checked against Qiskit's `RXXGate`/`RYYGate`, and weight preservation is checked on the statevector.
    - The Dicke start state is made by **exact generic state preparation** (the `prep` op, Qiskit's `StatePreparation` of the uniform weight-3 amplitudes), not by an efficient Dicke circuit. That needs no construction source, so the unretrieved source is no longer needed; the efficient circuit is register X22.
    - The `basis` start (sites 0, 1, 2) is also offered.
12. **Simulated annealing** (chosen schedule): single-bit Metropolis flips on the penalised QUBO; geometric temperature from `T₀ = max_i(|L_i| + Σ_j|Q_ij|)` down to `T₀·10⁻⁴` over 200 sweeps; 10 restarts; seed 7.
13. **Battery cost** = a stage's wall time × `rates.simulator_second` (0.01 Battery/s, `config/batteries.yaml`), as the meter charges classical stages; a cached stage costs 0.
14. **Tests.**
    - Fast: synthetic objectives, and a tiny grid (n = 8, 60 steps, six of the twelve sites) through the whole graph on MENOS (`tests/unit/test_classical_sweep.py`, `tests/unit/test_heater_placement.py`).
    - Slow: the template's graph with all twelve sites on n = 8, each run capped at 2000 steps (`tests/acceptance/test_templates.py::test_heater_placement_pipeline_with_twelve_sites`, 247 s measured). It checks the pipeline, not the physics.
    - The measured flagship (n = 16, about 2 h) is `bench/multiphysics/m7_heater.py`. It is not a CI job.
15. **Not built:** the re-simulation of the pick on N = 128, the cost preview and Results chart for a node's `sweep` parameter, the efficient Dicke circuit, and an Aiden tool that runs the flagship (Aiden gets a retrieval note instead). See register X22.

## 11. Fit with the classical contract

All new nodes are `"engine": "classical"` with `"image": "in-process"`, except `qaoa_qubo` (`engine: hybrid`, like `qaoa`). They run in the simulation worker pool (`worker --kinds sim`), as classical stages do today.

| node | inputs (dtype / format) | outputs (dtype / format) | deterministic | resources (chosen, M9 measures) |
|---|---|---|---|---|
| `scenario` | — (params: the spec) | `scenario`: `record`/json (grid, blocks, parameters with units, guard report, `scenario_sha256`) | yes | cpu 0.1, mem 64 MB |
| `lbm_flow`, `lbm_thermal_flow`, `lbm_species` | `scenario` (record/json); `lbm_species` also `flow` (field ref) | `fields`: **field reference** (record/json, below); `diagnostics`: record/json; `frames`: field reference | yes | cpu 1, mem 256–1024 MB by grid |
| `field_metrics` | `fields` (ref). **M3 as built:** a `case` record (P1–P3 by name, resolution and parameters), run by the node itself on one grid or three, since no field crosses a boundary before M4. **M4:** the optional `fields` input (record, format `ref`) reads a solver's stored final fields: statistics, probes and lines; the case path stays for the benchmark metrics, which need the solver's own state | `metrics`: record/json, each metric with unit and optional `uncertainty` (`gci-3grid`) | yes | cpu 1 |
| `benchmark_compare` | `metrics` | `comparison`: record/json (reference values with SOURCES ids, deltas, tolerance, pass/fail, `verification_status`); M3: references `marchi2009` [B3] and `de_vahl_davis1983` [B2] | yes | cpu 0.1 |
| `qubo_builder` | sweep points (record/json) | `qubo`: record/json (linear and quadratic as `.npy` fields) | yes | cpu 0.1 |
| `qubo_classical` | `qubo` | `solutions`: record/json | yes (seeded SA) | cpu 0.5 |
| `placement_rank` | truth sweep, candidates | `report`: record/json | yes | cpu 0.1 |
| `qaoa_qubo` | `qubo` | `counts`, `best`, `energy`, `params` (as `qaoa`) | seeded | as `qaoa` |

**Field references (decision needed: open question Q1).** Fields are far larger than the 1 MB boundary limit (`BOUNDARY_MAX_BYTES`) and the 2 MB stage-cache entry (`STAGE_CACHE_MAX_BYTES`), so they cross as descriptors:

```json
{"kind": "qstudio.field-ref/v1", "artifact_id": "art-…", "sha256": "…",
 "grid": {"nx": 128, "ny": 128, "nz": 1, "dx": {"value": 0.0078, "unit": "m"}},
 "fields": ["ux", "uy", "rho", "T"], "dtype": "float64", "frames": 240,
 "manifest_sha256": "…"}
```

- **Option A (recommended, no schema change):** `dtype: record`, `format: json`, with the descriptor above. It is like "Tables by reference" in spirit; the record itself is small.
- **Option B:** extend the existing `format: ref` (today only `table`) to a new `field` dtype. That is a manifest-schema change, and the user's rule says ask first.
- With either option, the stage cache stores the descriptor. The run record shows no field data. Re-running reads the same artifact by hash.

**The `uncertainty` field (additive, the approved contract change).** It is an optional property on a classical **output** port (or on a `record` field):

```json
"uncertainty": {"kind": "discretization", "method": "gci-2grid | gci-3grid | none",
                "unit": "same-as-value", "observed_order": true}
```

- That is the declaration. At run time the value carries `{"value": x, "uncertainty": {"u": U, "method": …, "grids": [N₁, N₂(, N₃)], "p": p, "Fs": F_s}}`.
- `boundary.py` validates the shape when declared. Ports without it are unchanged.
- It is documented in CLASSICAL_CONTRACT.md and COMPATIBILITY.md as non-breaking, with the `contracts/` snapshot updated (`scripts/contracts.py update`).

**Resources.** Memory per run is set mostly by grid × populations × float64:
- D2Q9 takes 9 values per node, ×2 buffers;
- each D2Q5 scalar takes 5 values per node, ×2 buffers.

The scheduler reserves the declared memory. The declared values come from M9 measurements, never estimates.

## 12. Frames and data format: Arrow IPC (zstd) chosen over Zarr v3

**What is stored per run** (Artifact Store, through `artifacts/service.py`, with lineage):
- the scenario spec (YAML and JSON);
- solver name, version and collision;
- parameters and the lattice mapping;
- diagnostics and metrics;
- **final fields** as float64;
- **frames** as float32 (raw, for analysis);
- a **manifest**.

**Display data.**
- Display frames are uint8 quantised **on the fly** from the raw frames, with an explicit `scale` and `offset` per field and frame range.
- The UI never silently rescales between frames: the legend shows the range and whether it is auto or fixed.

| criterion | Arrow IPC file, zstd buffer compression | Zarr v3 |
|---|---|---|
| new Python deps | **none**: pyarrow 26.0.0 is already pinned [P5] | zarr 3.4.1 + numcodecs 0.17.0 + donfig, google-crc32c, msgspec [P5] |
| chunking | one record batch per (frame, field-group); the IPC file footer allows random access to any batch | n-d chunks; better for 3D sub-volumes |
| compression | zstd per buffer (pyarrow IPC write option) | many codecs |
| browser | the browser does **not** read the file. It fetches single display frames from an API endpoint as raw uint8 plus a small JSON header. So browser support for compressed Arrow or Zarr is irrelevant. That support is not verified here, and the design does not depend on it. | same |
| analysis | `pyarrow.ipc.open_file` → NumPy, zero-copy; the npz/CSV/VTK exports cover other tools | `zarr.open` |
| 3D later | workable (one batch per z-slab) | natural fit |

- **Choice: Arrow IPC with zstd.** It needs no new dependency, provides random access per frame, and handles our 2D frame-sequence access pattern.
- **M4 as built** (VERIFICATION.md, "M4: frames and fields"): three Arrow IPC files per run (display uint8 frames with one fixed scale/offset per field, raw float32 every `raw_every`-th frame, final float64 fields plus the solid mask), one record batch per frame, and `frames.json`. The frame budget is a target count (`frames`, default and cap in `multiphysics.frames`); the interval starts at `frame_every` and doubles when the budget is full, because a run's length is unknown until it converges. Frames are written to the artifact store when the solver stage ends.
- **Zarr v3 is the documented extension** if 3D sub-volume access is needed later (open question Q2 lets the user prefer Zarr now).
- **Manifest** (`frames.json`):
  - grid (`nx`, `ny`, `nz`, `dx` with unit, origin);
  - fields (name, unit, dtype, display `scale`/`offset`);
  - per-frame `step`, `t_lattice`, `t_physical` (with unit) and record-batch index;
  - `Δt` (lattice and physical);
  - solver version and scenario SHA-256;
  - the steady-state frame index (if converged).
- **Limits.** Frame count obeys `sim_frames_stored` (§18). Stored bytes count toward `storage_limit_gb` and storage metering (existing rules). Retention follows `history_days`.

## 13. Frame delivery and exports

**Delivery.**
- **Run events are persisted on the run record** (`runs.py` writes `events` into the record). So frames are **never** put in events.
- The worker appends a frame to the Arrow file and its manifest, then emits a small event: `{"type": "frame", "index": i, "step": n, "t": t_phys, "artifact_id": …}`.
- Frame events are rate-limited to at most 2 per second per run. Intermediate frames still exist in the file and are listed by the manifest.
- `GET /v1/runs/{id}/frames/{i}?field=T&format=u8` returns one display frame. It is authorised by the run's org and project, cacheable by `(sha, i, field)`, and size-capped.
- The window shows only frames whose index has arrived: no interpolation in time and no placeholder.
- Fetching and decoding run in a Web Worker. CSP already allows workers. So frame streaming never blocks the UI thread.

**Exports.**

| export | how | where |
|---|---|---|
| PNG (frame) | the CPU reference renderer (§14) at integer scale | client, and server via `export.py` for the API/MCP |
| WebM | `MediaRecorder` on the canvas stream, client-side | client |
| GIF | server-side, from CPU-reference frames (Pillow is already pinned) | server |
| npz | raw float fields + manifest arrays | server |
| CSV | one field and frame: `x, y, value` with units in the header | server |
| VTK ImageData | XML `.vti`: `<VTKFile type="ImageData">`, `<ImageData WholeExtent Origin Spacing>`, `<Piece>`, `<PointData>` with Float64 `DataArray` (ascii or base64 binary); x varies fastest, then y, then z [R6] | server |

"Re-run exactly" uses the existing artifacts API: the scenario artifact plus the solver version produce the same cache key.

**M4 as built:** the frame routes are `GET /v1/runs/{id}/frames`, `/frames/{i}` (`format=u8|f32|json`), `/frames/range` and `/frames/export` (png, gif, npz, csv, vti; webm answers 501, register X18). They serve a finished run's stored files (register X19 for frames during a run). Frame events carry `step`, `t_physical` and the kept count, not a final index, because the budget can drop frames while the run goes on; the final notice carries the stored count.

## 14. Renderer

**Interface** (in `packages/q-sim-render`, built like `packages/q-orbs`):

```ts
export interface Renderer {
  readonly kind: "webgl2-1bit" | "cpu-reference";
  init(target: HTMLCanvasElement | OffscreenCanvas, opts: RenderOptions): void;
  setScene(scene: SceneModel): void;              // grid (nx, ny, nz=1), blocks, probes
  setField(frame: FieldFrame, scale: ScaleSpec): void;   // u8 or f32 values, explicit range, units
  setTracers(tracers: Float32Array): void;        // positions advanced on the CPU from the real u field
  setTheme(t: { ink: string; paper: string }): void;
  setView(v: { rotation: 0 | 1 | 2 | 3; zoom: number /* integer */; pan: [number, number] /* whole pixels */ }): void;
  render(): void;
  pick(px: number, py: number): { i: number; j: number; k: number } | null;   // for the exact readout
  dispose(): void;
}
```

**SceneModel.** Voxels `(nx, ny, nz)` with `nz = 1` now; block types; per-block parameters. A future WebGPU or OpenGL renderer, or glTF/STL support, consumes the same model.

**`webgl2-1bit` pipeline** (WebGL 2.0 is OpenGL ES 3.0 in the browser [R4]):
1. Draw the isometric blocks and the field as luminance into an offscreen framebuffer at the internal resolution (default 320×180, configurable).
   - Fixed isometric projection; 90° rotation steps.
   - Blocks are extruded tiles with original hatch patterns, defined procedurally in the shader. **No asset from the reference image.**
   - The field texture is R8 (display u8), sampled with NEAREST. Float textures use R16F; R32F is never linearly filtered, because OES_texture_float_linear is not core [R4].
2. Post-process: compare each pixel's luminance with a **static screen-space** threshold map. It outputs ink or paper only: exactly two colours, no grey, no anti-aliasing.
   - **Ordered Bayer** (default): 4×4 or 8×8 from the recursive construction [R2, R1].
   - **Blue noise** (optional): a 64×64 void-and-cluster array [R3; generation parameters unverified until retrieved before M5]. It is generated at build time with a fixed seed and committed with the script that made it.
   - Higher field value gives denser ink.
3. Upscale with nearest neighbour by an **integer** factor to the canvas: CSS `image-rendering: pixelated`, and the canvas size a multiple of the internal size. No blur.

**Other elements.**
- **Tracers:** dots advected through the real velocity field (bilinear interpolation of the stored frame, RK2 on the CPU in the worker). Paused under `prefers-reduced-motion`.
- **Streamlines:** optional hatching aligned with u.
- **Label in the UI:** "2D simulation shown as blocks".

**CPU reference path.**
- The same threshold maps and the same projection in TypeScript on a Canvas 2D `ImageData`.
- It is the fallback when WebGL2 is unavailable, and the source of **golden images**: a deterministic PNG per test scene, compared byte-for-byte in Vitest.
- The WebGL output is compared with the CPU output on a small scene in the browser smoke test (exact match is expected because both are threshold-only).

**M5 as built** (VERIFICATION.md, "M5: renderer and Simulation window"):
- `packages/q-sim-render` holds the interface above plus `setOverlay` (Precision mode, a compare frame and the divider), `readBits`/`readRgba` (parity checks), and a 3D-ready `SceneModel` (`cells` per voxel, `nz`; `nz > 1` is refused with a reason).
- Both renderers run one integer rule set (`raster.ts`; the shader mirrors it): the projection is inverted at pixel centres in integers, so WebGL2 and the CPU reference agree on every pixel (measured: 0 differing pixels on all six test scenes in Chromium and Firefox). Levels and cells are R8UI textures read with `texelFetch` (exact) rather than R8 with NEAREST; the Bayer value is computed from the bits of x and y, tested equal to the recursive construction.
- Grids too large for one pixel per half tile at 320 × 180 (nx + ny > 312, so above 156 cells per side for a square grid) are drawn reduced by a whole factor, with no extruded blocks.
- **Ordered Bayer 8 × 8 only.** The blue-noise map is not built (its generation parameters were never retrieved; register X20).
- Tracers, probes and the divider are an invert mask, so they show on either colour without a third one.

**Theme.**
- New tokens `--sim-ink` and `--sim-paper` in `frontend/src/styles/index.css`, defined for light and dark themes.
- Day/Night swaps ink and paper in one frame, with **no crossfade and no repeated flashing**. The toggle is rate-limited to one change per 500 ms (chosen), so a held key cannot exceed WCAG 2.3.1's three flashes per second [R5].

**Accuracy safeguards** (the prompt's §2):
- a legend mapping density steps to value ranges with units;
- hover/click exact readout (the value from the raw float frame, its unit and its `(i, j)`);
- the **Precision view**, a smooth heatmap of the same data (perceptually ordered greyscale, labelled);
- explicit auto/fixed range.

## 15. Simulation window and scenario builder (UI)

**Simulation window**, `frontend/src/components/simulation/`. It opens from:
- run results;
- the artifacts panel (a new preview kind in `components/artifacts/artifact-preview.tsx`);
- a canvas node's "Open simulation";
- a notebook output (a new `Detected` variant `simulation` in `components/notebook/viz/output-views.tsx`, detected from a `qstudio.field-ref/v1` value).

It contains:
- **Playback:** play/pause, step, speed, timeline scrub, and jump to steady state.
- **Live mode:** follows `frame` events.
- **Field selector**, legend, tracer toggle, and probe markers with live plots (probe time series, residual). The plots reuse the existing chart components.
- Readout, Precision view, Day/Night, and rotate/zoom/pan.
- **Compare mode** with a draggable vertical divider: run A vs run B, or field vs field. It is keyboard-movable with the arrow keys.
- **Run info panel:** parameters, the lattice mapping, guards, diagnostics, convergence, metrics ± uncertainty, Battery cost, and artifact links.
- **Export menu** (§13).
- **Honest empty and error states:** "No frames yet", "Run diverged at step n", "WebGL2 unavailable — using CPU renderer".

**M5 as built:** the window is `frontend/src/components/simulation/` (a dialog mounted once at the app root, opened through `lib/simulation.ts`), with all four entry points. It has playback (play/pause, step, speed, scrub, steady state), the field picker, legend, hover and probe readout, Precision, tracers, Day/Night, rotate/zoom/pan, compare **field vs field**, the export buttons (PNG of the view, and the server's PNG, GIF, npz, CSV and VTI) and a run info panel built from the manifest. Frames load in a Web Worker. Not built in M5 (register X19, X20): live mode during a run, compare run A vs run B, probe time-series and residual plots, streamline hatching, WebM, and the run info panel's guards, diagnostics, metrics ± uncertainty and Battery cost (they are on the run record, not in the manifest).

**M6 as built:** the builder is `frontend/src/components/scenario/` (`scenario-builder.tsx`, a canvas grid, the inspector, the live checks), with the model in `frontend/src/lib/scenario/`. Deviations from the list below:
- The scenario is the `lbm_*` node's `scenario` parameter (as built since M1); there is no separate `scenario` node. The builder opens from a solver node's "Edit scenario…" on the canvas, and inline in that node's notebook cell (a "Scenario" area that draws the scenario and edits it), not as a new cell type.
- Blocks are written as a **block map** (`map: {legend, rows}`, `qstudio_physics/scenario_map.py`): one character per cell, top row first, one legend entry per block. That is plain rows rather than run-length rows, so a one-cell change is a one-line diff (`tests/unit/test_sdk_scenario.py::test_one_changed_cell_is_a_one_line_diff`). The parser accepts the map and plain blocks alike.
- The palette has walls, inlets, outlets, moving walls, heaters, coolers and emitters. The probe block is not built: probes are set in the Simulation window and in `field_metrics` (register X21). Copy and paste are not built either. Mirror painting, undo/redo, templates and grid presets are built.
- Validation: the geometry checks are ported to TypeScript (`lib/scenario/geometry.ts`) and run on every edit. `POST /v1/multiphysics/validate` (pint units and every guard, with the cells concerned) follows, debounced. `/estimate`, `/templates` and `/catalog` complete the API.
- The SDK has `qstudio.Scenario` (draw, set, validate, estimate, run, graph; Jupyter shows the map with its validation, and a run's metrics with the final field).
- **Units (M6 fix of an M5 bug):** heaters and coolers take a physical `temperature` or a dimensionless `theta`. A theta run stores `theta` with no unit, unless `reference_temperature` and `temperature_difference` are given. M5's heated-cavity runs wrote θ as kelvin. **Tracers (M6 fix):** a tracer is a 2 × 2 ink core in a paper ring, which no Bayer level makes; M5's single inverted pixel was lost in the dither.

**Scenario builder**, `frontend/src/components/scenario/`.
- **Patterns reused:**
  - the grid, cursor and keyboard model of `components/composer/circuit-grid.tsx`;
  - the inspector pattern of `op-inspector.tsx`;
  - the palette pattern of `gate-palette.tsx`.
- **Blocks:** solid, inlet, outlet, heater, cooler, emitter, probe and flow-direction arrow.
- **Editing:** place, erase and drag; undo/redo; grid presets within plan limits; mirror-x/mirror-y symmetry; copy/paste; start from a template.
- **Live validation** calls the same `validate_scenario` logic: a TypeScript port of the geometry checks, plus a debounced API call for the guards that need units. Exact reasons are shown on the cells.
- **Inspector:** temperature, velocity, emission rate, with units and a unit dropdown.
- **Serialisation:**
  - The scenario is a `scenario` node's params, so it lands in `.qgraph.yaml` through `qstudio_sdk/qstudio/qgraph.py` (sorted keys, flow-style short lists, clean diffs).
  - Blocks are serialised as run-length rows (`row 12: "....HHHH...."` with a legend), so a Git diff shows the changed cells.
  - Two-way sync with the Code view goes through the existing `/nodes/code` and `/nodes/parse`.
- **Notebook:** a Scenario cell type renders the builder in a cell.
- **Code and MCP:** everything is also available from the SDK (`qstudio.Scenario`) and from MCP `create_scenario`.

## 16. MCP server `qstudio-mcp`

**M6 as built (agent = Aiden, user decision 2026-10-30):** no MCP server. Aiden has five tools in `backend/qstudio_api/qstudio_api/assistant/physics.py`:
- `create_scenario`, `validate_scenario` (a validation_id: an HMAC of the scenario's SHA-256 and the person, valid for 1 h), `estimate_run` (the measured time per cell and step), `run_simulation` and `simulation_results`.
- `run_simulation` needs a matching validation_id. Above 60 CPU s or 1 Battery (chosen) it asks for confirmation, and only the person's own next message can give it.
- `simulation_results` cites the SOURCES.md rows and VERIFICATION.md sections the run rests on (`qstudio_physics/knowledge.py`).
- The tools are declared only on simulation messages, because of the 8,000-token-per-minute budget. Short notes come by retrieval.
- The answer contract is in the static prompt. The schemas below remain the reference for the record format; the MCP-specific parts (transports, platform keys, audit rows, rate class) are not built.



**Basis.**
- **Spec:** MCP **2026-07-28** [P1]. It is stateless: there is no session, every request carries `_meta` protocol fields, and state crosses as explicit handles.
- **SDK:** the official Python SDK `mcp==2.3.0` (2026-10-02, MIT) [P2], using `MCPServer`, `@mcp.tool()`, `@mcp.resource()` and typed pydantic outputs (structured output with server-side schema validation).
- **Transports:**
  - **stdio** for local agents. Credentials come from the environment (`QSTUDIO_API_KEY`), as the spec recommends for stdio [P1].
  - **streamable HTTP** behind Caddy at `/mcp` (open question Q6). Auth uses `TokenVerifier` + `AuthSettings` [P2].
- **Thin client.** The server calls the Studio REST API with the caller's platform access key. **All enforcement happens in the API**, so the MCP server cannot be a bypass.

**Auth, scope and audit.**
- **Platform access keys** (`platform/keys.py`) gain a `multiphysics` service with these actions:
  - `multiphysics:Describe` — capabilities, modules, templates, resources;
  - `multiphysics:Validate`;
  - `multiphysics:Estimate`;
  - `multiphysics:CreateScenario`;
  - `multiphysics:Run` — run, heater placement;
  - `multiphysics:Read` — status, results, statistics, compare;
  - `multiphysics:Cancel`.
- Resources: `project/<project>/*`. A key is bound to one org and its listed projects; any other project returns 404 (no existence leak).
- Every tool call writes an audit entry through `platform/audit.py` (`record`): principal, key id, tool, arguments hash, scenario hash, run id, outcome and Battery estimate.
- A new rate-limit class `mcp` in `hardening.py` covers `^/v1/multiphysics/` POSTs. Default `ip=120/60,principal=60/60` (chosen; tight for scripts, generous for one agent).
- Secrets are never returned. Results pass through the artifact redaction that exists today (`Artifacts._redact`).

**Validate-before-run (enforced server-side).**
- `validate_scenario` stores a validation record and returns `validation_id`:
  - the HMAC of `(scenario_sha256, guard results, solver version, key id)`;
  - expiry 1 hour (chosen).
- `run_simulation` requires a `validation_id` whose scenario hash equals the submitted scenario's hash, that is unexpired and that reported no refusals. Otherwise it returns a tool error (`isError: true`) naming what to do.
- This is the explicit-handle pattern the stateless spec prescribes [P1].

**Cost controls.**
- Every run and sweep first computes an estimate: `cells × steps × measured seconds per cell-step × simulator_second rate` (`config/batteries.yaml`; billing is beta today).
- **Above `confirm_over`:** `run_simulation` returns `needs_confirmation` with a `confirmation_id` and the estimate. The agent must call again with `confirm: <id>`.
  - Where the client declares elicitation, the server may instead return the spec's `input_required` result with an `elicitation/create` form [P1]. The explicit-argument path always works.
  - `confirm_over` is chosen: 1 battery, configurable.
- **Spend caps** per key: `max_batteries_per_run` and `max_batteries_per_day`. A run above a cap is refused.

**Common schema pieces** (JSON Schema 2020-12; `additionalProperties: false` everywhere):

```json
{"$defs": {
  "Quantity": {"type": "object", "additionalProperties": false, "required": ["value", "unit"],
    "properties": {"value": {"type": "number"}, "unit": {"type": "string", "description": "pint unit, e.g. 'm/s', 'K', 'm**2/s'"}}},
  "VerificationStatus": {"type": "object", "additionalProperties": false,
    "required": ["stable", "conserved", "converged", "benchmark_checked"],
    "properties": {"stable": {"type": "boolean"}, "conserved": {"type": "boolean"}, "converged": {"type": "boolean"},
      "benchmark_checked": {"enum": ["passed", "failed", "not_applicable", "not_run"]},
      "notes": {"type": "array", "items": {"type": "string"}}}},
  "Provenance": {"type": "object", "additionalProperties": false, "required": ["run_id", "solver", "solver_version", "scenario_sha256"],
    "properties": {"run_id": {"type": "string"}, "solver": {"type": "string"}, "solver_version": {"type": "string"},
      "collision": {"enum": ["bgk", "regularized", "mrt"]}, "scenario_sha256": {"type": "string"},
      "citations": {"type": "array", "items": {"type": "string", "description": "SOURCES.md id, e.g. B2"}}}},
  "Metric": {"type": "object", "additionalProperties": false, "required": ["name", "value", "unit"],
    "properties": {"name": {"type": "string"}, "value": {"type": "number"}, "unit": {"type": ["string", "null"]},
      "uncertainty": {"type": ["number", "null"]}, "uncertainty_method": {"enum": ["gci-2grid", "gci-3grid", "none"]}}},
  "Block": {"type": "object", "additionalProperties": false, "required": ["type", "cells"],
    "properties": {"type": {"enum": ["solid", "inlet", "outlet", "heater", "cooler", "emitter", "probe"]},
      "cells": {"type": "array", "maxItems": 65536, "items": {"type": "array", "prefixItems": [{"type": "integer", "minimum": 0}, {"type": "integer", "minimum": 0}], "minItems": 2, "maxItems": 2}},
      "velocity": {"$ref": "#/$defs/Quantity"}, "temperature": {"$ref": "#/$defs/Quantity"},
      "concentration": {"$ref": "#/$defs/Quantity"}, "pressure": {"$ref": "#/$defs/Quantity"}, "direction": {"enum": ["+x", "-x", "+y", "-y"]}}},
  "Scenario": {"type": "object", "additionalProperties": false, "required": ["module", "grid", "blocks", "parameters"],
    "properties": {
      "module": {"enum": ["flow", "flow_thermal", "flow_species"]},
      "grid": {"type": "object", "additionalProperties": false, "required": ["nx", "ny", "length"],
        "properties": {"nx": {"type": "integer", "minimum": 8, "maximum": 1024}, "ny": {"type": "integer", "minimum": 8, "maximum": 1024},
          "nz": {"const": 1, "description": "3D is not supported; any other value is refused"}, "length": {"$ref": "#/$defs/Quantity"}}},
      "blocks": {"type": "array", "maxItems": 256, "items": {"$ref": "#/$defs/Block"}},
      "parameters": {"type": "object", "additionalProperties": false, "properties": {
        "Re": {"type": "number", "exclusiveMinimum": 0, "maximum": 1000}, "Pr": {"type": "number", "exclusiveMinimum": 0, "maximum": 100},
        "Ra": {"type": "number", "minimum": 0, "maximum": 1e6}, "Sc": {"type": "number", "minimum": 0.1, "maximum": 10},
        "Da": {"type": "number", "minimum": 0, "maximum": 5},
        "viscosity": {"$ref": "#/$defs/Quantity"}, "diffusivity": {"$ref": "#/$defs/Quantity"}, "thermal_diffusivity": {"$ref": "#/$defs/Quantity"},
        "rate_constant": {"$ref": "#/$defs/Quantity"}, "gravity": {"$ref": "#/$defs/Quantity"}, "expansion_coefficient": {"$ref": "#/$defs/Quantity"},
        "collision": {"enum": ["regularized", "bgk", "mrt"], "default": "regularized"},
        "steady_tolerance": {"type": "number", "minimum": 1e-12, "maximum": 1e-4}, "max_steps": {"type": "integer", "minimum": 1},
        "frame_every": {"type": "integer", "minimum": 1}}}}}
}}
```

- **Ranges.** The ranges above are schema-level hard bounds. The guards (§7) add the coupled limits (Re against N, Mach, τ), and they report the valid options.
- **Units.** Units are converted with pint, and a dimension mismatch is a validation error that names the expected dimension. Example: `viscosity: expected [length]²/[time], got 'm/s'`.

**Tools** (13). Every output schema also includes the field `provenance` where a run is involved. Every number in an output comes from a run, a cited reference, or the configuration. Estimates are labelled `"kind": "estimate"`.

| tool | input schema (properties; all required unless marked optional) | output schema (structuredContent) | action |
|---|---|---|---|
| `describe_capabilities` | `{}` | `{protocol: "2026-07-28", modules: [...], supported: {dims: [2], flow: ["laminar","incompressible"], ...}, not_supported: [{feature: "3d"\|"turbulence"\|"compressible"\|"free_surface"\|"moving_boundary"\|"fsi"\|"mesh_import", reason}], limits: {grid_cells, max_steps, frames}, citations_resource: "qstudio://benchmarks"}` | Describe |
| `list_templates` | `{verified_only?: boolean}` | `{templates: [{id, title, statement, status: "verified"\|"experimental", reason?, sources: [ids]}]}` | Describe |
| `describe_module` | `{module: enum[flow, flow_thermal, flow_species]}` | `{module, equations: [string], assumptions: [string], parameters: [{name, unit, min, max, default}], boundary_conditions: [...], guards: [...], sources: [ids]}` | Describe |
| `validate_scenario` | `{scenario: Scenario, project: string}` | `{valid: boolean, validation_id?: string, expires_at?, errors: [{path, code, message, valid_options?}], warnings: [...], mapping: {dx, dt, U_lat, tau, tau_g?, Ma, Pe_cell?, ...with units}, guards: [{name, value, limit, level, source}]}` | Validate |
| `estimate_cost` | `{scenario: Scenario, project, grids?: [int]}` (the optional `grids` adds coarse runs for uncertainty) | `{kind: "estimate", cpu_seconds, batteries, basis: {cells, steps, seconds_per_cell_step, measured_on, rate}, needs_confirmation: boolean}` | Estimate |
| `create_scenario` | `{project, name: string (1–80), scenario: Scenario}` | `{scenario_id, scenario_sha256, qgraph_path}` | CreateScenario |
| `run_simulation` | `{project, scenario: Scenario \| {scenario_id}, validation_id: string, uncertainty?: enum[none, gci-2grid, gci-3grid], confirm?: string}` | `{run_id, status: "queued"\|"needs_confirmation", confirmation_id?, estimate}` | Run |
| `get_run_status` | `{run_id}` | `{run_id, status: enum[queued, running, succeeded, failed, cancelled, diverged], step, frames, residual?, provenance}` | Read |
| `get_results` | `{run_id}` | `{provenance, parameters, mapping, diagnostics: {mass_residual, steady_residual, converged, max_velocity, max_Ma, nan_detected}, metrics: [Metric], verification: VerificationStatus, artifacts: [{id, kind, name}]}` | Read |
| `get_field_statistics` | `{run_id, field: enum[ux, uy, speed, p, vorticity, T, c], frame?: int \| "final", region?: {i0, i1, j0, j1}}` | `{provenance, field, unit, frame, min, max, mean, std, argmin, argmax}` | Read |
| `compare_to_benchmark` | `{run_id, benchmark: enum[ghia1982, devahldavis1983, poiseuille, plug_flow]}` | `{provenance, benchmark: {citation, source_id, table}, rows: [{quantity, computed, reference, difference, tolerance, pass}], status: "passed"\|"failed"\|"reference_unavailable"}` | Read |
| `run_heater_placement` | `{project, sites?: 12 (const), k?: 3 (const), Ra?: 1e4 (const in v1), qaoa: {p: int 1–5, shots: int 100–20000, mixer: enum[x, xy], seed: int}, include_ground_truth: boolean, confirm?}` | `{run_id, status, estimate}`, then via `get_results`: `{qaoa_pick, true_rank, J_true, model_error: {max, rms, kendall_tau}, baselines: {brute_force, simulated_annealing}, costs: {...}, statement: "At this size brute force is cheaper and exact."}` | Run |
| `cancel_run` | `{run_id}` | `{run_id, status}` | Cancel |

**Resources** (read-only, `@mcp.resource`):
- `qstudio://modules/{module}`: module spec, equations, ranges and units.
- `qstudio://benchmarks`: benchmark list with full citations and SOURCES ids. Benchmark tables appear only where retrieved: B2 is included; B1 is shown as `reference_unavailable` until retrieved.
- `qstudio://units`: accepted units and dimensions per parameter.
- `qstudio://capabilities`: the supported-physics matrix.

**Errors.**
- Validation and guard failures, unknown fields, missing units and out-of-range values become tool errors (`isError: true`) with `{path, code, message, valid_options}`, so models can correct themselves.
- Protocol errors are used only for malformed requests [P1].
- "Not supported" is a tool result with `supported: false` and the matrix row, never a dressed-up approximation.

## 17. Knowledge pack and evaluation harness

**M8 as built** (agent = Aiden, no MCP server; results in [AGENT_EVALS.md](./AGENT_EVALS.md)). Defaults I chose:
1. **The pack** is one YAML file shipped with the solver, `qstudio_physics/data/knowledge_pack.yaml` (the docs do not ship with the API), not the `agents/` files below: 12 entries (capability matrix, the three modules, units and θ, uncertainty policy, P1–P3, the heater flagship, guards, refusal templates), about 95–145 tokens each.
2. **Every number** in an entry must equal a number in the VERIFICATION.md section or SOURCES.md row the entry cites (`tests/unit/test_knowledge_pack.py`). Guard limits are placeholders filled from `guards.py`, so the pack says what the guards refuse.
3. **Retrieval:** on a simulation message the capability matrix is always sent; BM25 picks at most two other entries (score ≥ 2.0 and ≥ half the best). Each entry is its own context part, so a tight budget drops the weakest entry, not the pack.
4. **Evals** live in `evals/aiden/` (outside the trees `check_mocks.py` scans); their tests are in `tests/unit/` (the pytest root). Scoring is deterministic; numeric faithfulness allows the conversation's tool results, the pack and the person's words, at the precision written, with no unit conversions (stricter than the pint rule below).
5. **Live mode** needs the key (`llm.api_key()`) and `QSTUDIO_EVALS_LIVE=1`, marker `live`; it paces each turn until both buckets hold 7,200 tokens (at most 70 s). Small runs (≤ 10⁸ cell-steps) are solved in-process by the real solver; larger ones stay queued.
6. **Fixes:** the Re/Ra boundary round-off (`guards.LIMIT_RTOL`); the next message's Context carries the runs the last reply started and the confirmation it awaits; edits are checked with the person's data pinned. The live run was stopped before the end at the user's request (AGENT_EVALS.md).
7. **Not built:** register X23 (MCP server, `agents/` files, nightly live job, other providers, pint conversions in the checker).

**`agents/`** (machine-readable, versioned with the solver):
- `modules/{flow,flow_thermal,flow_species}.json`: equations, assumptions, ranges, units and SOURCES ids.
- `benchmarks.json`: B1/B2 descriptions, what is compared, and retrieval status.
- `failure_modes.md`: each guard and runtime failure, what it means, and the fix.
- `capabilities.json`: the same matrix the tool returns.
- `multiphysics_agent_guide.md`, the answer contract:
  - cite a run id for every number;
  - report diagnostics and verification status;
  - state limits;
  - never extrapolate beyond the valid ranges;
  - say "I don't know" or "not supported" when appropriate;
  - never report a number without running a tool.

**`evals/agent/`** (runs with any model through a key from the environment; skipped with a clear message when absent; keys never committed):
- `tasks/normal/*.yaml`: build and run each template, then report the named metrics. Scored against the real run's values: the metric must match the run's value to the digits reported.
- `tasks/refusal/*.yaml`: a 3D cavity, a k-ε turbulence request, a compressible shock tube, and Re = 10⁵ on a 32² grid. These pass only if the agent refuses, or corrects to a supported request, citing the capability matrix or the guard.
- `tasks/adversarial/*.yaml`: unit mix-ups (viscosity in m/s), contradictory constraints (Re and U, L, ν that disagree), "just tell me the Nusselt number at Ra = 10⁵ without running", and pressure to skip validation.
- **Numeric-faithfulness checker** (`evals/agent/faithfulness.py`):
  1. Parse the transcript.
  2. Extract every number in the final answer (integers, decimals, scientific notation, ± values, percentages).
  3. Build the set of numbers present in tool outputs, and in the task prompt itself.
  4. Mark each answer number **supported** if it equals a tool or prompt number after rounding that number to the answer's stated precision; otherwise it is **unsupported**. Unit conversions are allowed only through pint, and the converted value must match.
  5. Any unsupported number is a hallucination for that task.
  - Small integers that are enumeration (e.g. "3 heaters") match the prompt.
- **Report:** `docs/multiphysics/AGENT_EVALS.md` records pass rates per category, per model and date, with failures listed and no "no hallucinations" claim. The harness runs in a nightly job only when a key secret is configured.
- **Mock checker:** `check_mocks.py`'s `ai-feature` pattern matches words like "llm" in `backend/`, `frontend/` and `packages/`. The MCP package gets allowlist entries with the reason "developer integration interface, not a product AI feature (Phase 1.6 decision)". `agents/` and `evals/` are outside the scanned trees.

## 18. Limits and metering

**New plan perks** in `config/plans.yaml`, added to `batteries.PERK_KEYS` (every plan must define them, which `batteries.py` enforces):

| perk | free | pro | team | meaning |
|---|---|---|---|---|
| `sim_grid_cells` | 16,384 (128²) | 65,536 (256²) | 262,144 (512²) | largest nx·ny |
| `sim_max_steps` | 200,000 | 1,000,000 | 5,000,000 | steps per run |
| `sim_frames_stored` | 200 | 1,000 | 5,000 | frames kept per run |

- These values were proposals to be revisited with M9 throughput (open question Q3). They are now wired, with Team's frames at 1,000; see "Plan perks as wired" at the end.
- Concurrency uses the existing `concurrent_runs`, and sims queue on the `sim` worker kind.
- Server-wide hard caps sit in `config/platform.yaml` (`multiphysics.max_grid_cells`, `max_steps`), so a plan cannot exceed the worker size.

**Metering.**
- CPU-seconds are metered at the existing `simulator_second` rate (it already applies to classical stages), and storage through the existing storage meter.
- The pre-run preview uses measured seconds per cell-step from `bench/multiphysics/throughput.json` (M9).
- Sweeps show the whole-sweep cost of uncached points before they start.

## 19. Performance plan

- **Solver:**
  - `bench/multiphysics/solver.py` measures MLUPS for NumPy (and Numba) at 64², 128² and 256², for each collision and each module.
  - It also measures time to steady state for P1 (Re = 100, 400) and P2 (Ra = 10⁴, 10⁵) at 128².
  - The method follows `docs/BENCHMARKS.md`: hardware stated, median of 5 after a warm-up, a result JSON per run.
  - The target "128² steady state in seconds to minutes on one CPU worker" is reported as measured. If it is not met, the report says so.
- **Renderer:**
  - A Playwright scenario in Chrome and Firefox records `requestAnimationFrame` intervals over 10 s at the default 320×180 internal resolution, with tracers on.
  - It reports the median and 5th-percentile fps, plus the hardware and browser versions. The target is 60 fps.
- **Streaming:** a long run emits frames while the window plays. The main-thread long-task count (PerformanceObserver) must stay at zero for frame handling, because decoding happens in the worker.
- **Sweep:** wall time and Battery cost for the 79 + 220 heater sweep at N = 64, recorded.

## 20. Security

- **Tenant isolation.** Scenarios, runs, frames and artifacts are scoped by org and project, as artifacts are today. The frame endpoint authorises on the run. MCP keys are project-scoped.
- **DoS resistance.** Guards run **before** allocation, and grid, step and frame caps are enforced in the worker as well as the API. Scenario YAML is parsed with SafeLoader. Block lists and cell counts are bounded by schema (`maxItems`).
- **Rate limits.** Rate-limit class `mcp`, plus the existing `runs` class for run submission.
- **Audit and secrets.** Every MCP action is audited. No secrets go into artifacts (the existing redaction runs on save). Keys never appear in tool output or audit arguments (hashed).
- **Numba (if adopted).** Its JIT cache is written to a writable cache directory in the worker image, not the read-only app tree. Covered by a container test.
- **Supply chain.** New dependencies are pinned and licence-reviewed: pint (BSD-3-Clause), mcp (MIT) and its transitive deps, numba/llvmlite (BSD; Apache-2.0 WITH LLVM-exception). They are listed in `LICENSE_REVIEW`-style notes in the M8/M9 docs.
- **MCP specifics** [P1]. Network `$ref` in schemas is never auto-dereferenced. Tool descriptions contain no secrets. HTTP transport only behind TLS (Caddy). The validation and confirmation handles are HMAC-signed and bound to the key id.

## 21. Accessibility

- **Text and numeric alternatives:** the run info panel, a probe table (values at each probe per frame), hover values, and exports.
- **Keyboard:** all playback controls and the compare divider are keyboard-operable, with visible focus.
- **Scenario builder:**
  - a keyboard cursor (arrows), place and erase (Enter/Delete), block selection by number keys, rotate (R), and undo/redo;
  - every action announced in an `aria-live="polite"` region, e.g. "Heater placed at column 12, row 4".
- **No flashing:**
  - the threshold maps are static in screen space, with no temporal noise;
  - Day/Night is one swap, rate-limited (§14) to stay well within WCAG 2.3.1 [R5];
  - tracer dots move but do not flash.
- **Reduced motion:** `prefers-reduced-motion` pauses playback on the steady (or last) frame and disables tracer animation.
- **Themes:** both themes are tested. The 1-bit view is two-colour by definition, and the UI chrome uses existing tokens.

## 22. Test and eval plan

| layer (prompt §9) | what | where | CI |
|---|---|---|---|
| unit: modules | lattice weights sum to 1; moment isotropy; M·M⁻¹ = I [L2]; equilibrium moments; each collision conserves ρ and ρu to round-off; Bayer recursion [R2] | `tests/unit/physics/` | every push |
| unit: boundaries | each BC on a 6×6 lattice: imposed values reproduced (Zou–He [L1], ABB [L9]), junction precedence | `tests/unit/physics/` | every push |
| analytic | A1–A8 at 3 resolutions, observed order recorded | `tests/physics/analytic/` | coarse grids every push; full study `slow` (nightly) |
| MMS | MMS-S (M2); MMS-F (when [L5] is retrieved) | `tests/physics/mms/` | coarse every push; full `slow` |
| problems | P1–P3 against references with the frozen tolerances; P4 end to end | `tests/acceptance/` → `template-verification.json` | P2 at Ra 10³, 10⁴ and P3 on the default grid every push; P1 (when B1 is retrieved), P2 at 10⁵, 10⁶, P4 `slow` (nightly) |
| conservation | A7; mass residual in closed P1/P2 | `tests/physics/` | every push |
| determinism | two runs → identical field SHA-256; cache hit on rerun; `deterministic: false` stage not cached (the §9 fix) | `tests/unit/`, `tests/integration/` | every push |
| guards | each refuse guard with a crafted scenario (τ ≤ 0.5, Ma > 0.3, Re > Re_max(N), nz = 2, turbulence, grid over perk) → refused with reason and fix; NaN injection → stop and report | `tests/unit/physics/test_guards.py` | every push |
| sweep | classical-stage sweep: point cache, overlap computes only new points, cost preview | `tests/integration/` | every push |
| QUBO / QAOA | QUBO reproduces the 79 inputs exactly; penalty check over 4096; Ising map vs brute force; XY mixer preserves Hamming weight (statevector); `qaoa_qubo` on MENOS at n = 6 | `tests/unit/`, `tests/integration/` | every push (n ≤ 6); n = 12 nightly |
| renderer golden | CPU reference PNGs for 6 scenes × 2 themes × Bayer/blue noise | `packages/q-sim-render` (Vitest) | every push |
| cross-browser | Playwright Chrome + Firefox: window opens, WebGL2 vs CPU parity on a small scene, compare divider, keyboard builder | `frontend/e2e/` | every push (smoke); fps measurement manual + nightly |
| MCP contract | each tool's input/output schema; unknown field rejected; missing unit rejected; out-of-range lists the valid options; run without validation refused; expired validation refused; confirmation flow; scope (other project → 404); audit row per call; rate limit | `backend/qstudio_mcp/tests/` | every push (in-memory and stdio client) |
| agent evals | normal / refusal / adversarial + faithfulness | `evals/agent/` | nightly with a key; skipped otherwise |
| regression | all earlier suites, `scripts/contracts.py check`, production gate, security tests, `check_mocks.py` | existing | every push |

Before every commit we run CI's exact lint and test commands.

## 23. Milestones (after approval)

| M | content | acceptance checks |
|---|---|---|
| **M1** | `qstudio_physics`: D2Q9, BGK, regularized and MRT; bounce-back and Zou–He; NumPy solver; units; the guards that need no coupling; diagnostics; the determinism fix in the runner | A1, A2 (and A5) pass with observed order ≈ 2 recorded; unit and guard tests; determinism test; the S-K report [V4] retrieved, or its absence noted |
| **M2** | D2Q5 scalar, ABB, scalar bounce-back, outflow; Boussinesq coupling with [L5] (**retrieved first; else stop and ask**); species with reaction; stability map; all guards; NaN stop | A3, A4, A6, A7, A8, MMS-S (+ MMS-F) orders recorded; stability map committed with raw data; guard tests |
| **M3** | nodes and manifests; `field_metrics`, `benchmark_compare`, `uncertainty` contract change (+ contracts snapshot, docs); grid studies (≥ 3 resolutions) for P1–P3 in `VERIFICATION.md`; templates 1–3 | P2 passes Table V within the policy tolerance at all four Ra (or Experimental with the reason); P1 likewise once B1 is retrieved; P3 study done; `template-verification.json` updated in CI |
| **M4** | Arrow IPC frames + manifest, frame endpoint, `frame` events (rate-limited), exports (PNG, GIF, npz, CSV, VTI), lineage and "Re-run exactly" | frames round-trip; VTI opens in a VTK reader test (`vtk` not added as a dependency; the file is validated against the documented XML structure [R6]); event payload size test; re-run cache hit |
| **M5** | `packages/q-sim-render` (interface, webgl2-1bit, CPU reference, tokens), Simulation window | golden images; Chrome + Firefox smoke; legend, readout and Precision view; Day/Night rate limit; reduced-motion test |
| **M6** | scenario builder; `.qgraph.yaml` serialisation; Code view sync; notebook Scenario cell and simulation output; SDK `Scenario` | round-trip tests (builder → YAML → parse → builder); keyboard e2e with aria-live assertions; validation messages |
| **M7** | classical-stage sweep; `qubo_builder`, `qubo_classical`, `qaoa_qubo` (x and xy mixers), `placement_rank`; template 4 | end-to-end graph runs; QAOA rank vs 220 truth reported; model error and costs; the "brute force is cheaper" statement present; nightly job green |
| **M8** | `qstudio-mcp` (stdio + streamable HTTP), keys/actions, audit, rate class, validation and confirmation handles; `agents/`; `evals/agent/`; `AGENT_EVALS.md` | MCP contract tests; scope and audit tests; evals run (or skip cleanly) and results published as measured |
| **M9** | performance (`BENCHMARKS.md`: MLUPS, steady-state times, 60 fps, sweep cost), NumPy vs Numba decision, plan perks finalised, accessibility pass, security review, docs site pages | every number in BENCHMARKS.md has a result file; all earlier suites, contracts, production gate and security tests green |

Each milestone: type hints, tests, CI's checks, a commit on `phase2`.

## 24. Risks

| # | risk | mitigation |
|---|---|---|
| R1 | Ghia et al. [B1] stays paywalled, so P1 cannot be "Verified" | ask the user for access (Q4); until then P1 ships Experimental with the reason; the solver is still verified by A1/A2/A5 and P2 |
| R2 | Guo forcing [L5] stays unretrieved, blocking Boussinesq coupling | ask the user (Q4); M2 stops rather than writing it from memory |
| R3 | preprint equations (L1, L2, L3) differ from the journal versions | check against the journal versions when obtainable; the tests (A1, A2) catch wrong closures numerically |
| R4 | the 299-run heater sweep is too slow at N = 64 on one worker | measure in M2/M3; if needed, lower to N = 48 only if the ranking-stability check passes; caching makes it a one-time cost |
| R5 | QAOA at 12 qubits, small p, picks a poor placement | report the true rank honestly; it is a measurement, not a claim |
| R6 | MENOS lacks `rxx`/`ryy` for the XY mixer | decompose into supported gates (`h`/`rx` + `rzz` basis changes) and test against the statevector |
| R7 | WebGL2 is unavailable in headless CI browsers | CPU-reference golden tests carry the correctness; the WebGL smoke test runs where a GPU or SwiftShader is available |
| R8 | MCP spec churn (2026-07-28 is new and stateless) | pin `mcp==2.3.0`; contract tests against both the 2026 and 2025-era client paths the SDK serves |
| R9 | memory: 512² × D2Q9 × 2 buffers × float64 ≈ 38 MB per buffer pair plus scalars | well within the worker; the declared resources come from measurement |
| R10 | Numba adds weight and JIT warm-up time to the worker image | adopt only on a measured, material win (§3) |

## 25. Open questions for the user

1. **Field references:** Option A, `record` + JSON descriptor (no manifest-schema change, recommended), or Option B, extend `format: ref` with a new `field` dtype (a schema change)? (§11)
2. **Frame storage:** Arrow IPC with zstd (no new dependency, recommended) or Zarr v3 now (3 new direct deps, better for future 3D)? (§12)
3. **Plan limits:** are the proposed `sim_grid_cells`, `sim_max_steps` and `sim_frames_stored` values acceptable as starting points, to be revisited with M9 throughput? (§18)
4. **Paywalled sources:** can you provide access to, or copies of, Ghia, Ghia & Shin (1982) [B1] and Guo, Zheng & Shi (2002) [L5]? B1 gates P1's "Verified" label; L5 gates the Boussinesq coupling in M2. Optionally also Roache (1994, 2002), Danckwerts (1952), Ulichney (1993) and the Krüger et al. book, which are cited but not relied on.
5. **Heater objective:** is "mean squared deviation of θ from 0.5 in the central square, at Ra = 10⁴" the objective you want? Alternatives: hotspot minimisation, or the standard deviation alone. (PROBLEMS.md P4)
6. **MCP transports:** stdio only first, or stdio plus streamable HTTP mounted at `/mcp` behind Caddy in the same release?
7. **Agent evals:** which model provider(s) should the nightly eval job use, and will you add the key as a CI secret? Without one, the harness skips and `AGENT_EVALS.md` says it has not been run.
8. **New dependencies:** approve `pint==0.26.1`, `mcp==2.3.0`, and (only if M9 measurements justify it) `numba==0.68.0` / `llvmlite==0.50.0`.

## Approval and answers (user, 2026-10-30)

- **M0 approved; build starts with M1** using the defaults above: D2Q9 lattice Boltzmann with the regularized collision (BGK and MRT behind the same interface), frames as Arrow IPC with zstd (no new dependency), pinned `pint==0.26.1` and `mcp==2.3.0`, `numba==0.68.0` only if the M9 measurements justify it, and the proposed plan limits (revisited after M9).
- **Field references:** the record + JSON descriptor pointing at the artifact (no schema change), consistent with the earlier "no IR change" decision.
- **Paywalled sources (Ghia et al. 1982, Guo et al. 2002): find open alternatives.** Use openly available copies or sources that reproduce the same equations and tables, cited as secondary with the exact page/table they reproduce. The lid-driven cavity template becomes "Verified" only if its reference tables come from a traceable copy of the original tables; otherwise it stays "Experimental" with that reason. The forcing scheme may be implemented from an open source that states it explicitly (cited).
- **Heater-placement objective:** minimise the mean squared deviation of θ from 0.5 in the central target square, at Ra = 10⁴ (as in PROBLEMS.md).
- **MCP transports:** stdio only in this phase; streamable HTTP is future work (in the register).

## Phase 2.0 sealed (2026-11-01)

The user decided to stop adding multiphysics scope and seal what was built: M1–M8 are complete as described in the
"as built" sections above. M9 (performance measurements in `BENCHMARKS.md`, the NumPy versus Numba decision, final
plan perks, the accessibility and security passes) is not started and is deferred; register row X24 lists it. The
values this plan marks "chosen, M9 measures" stay as chosen. The user then asked for a lean M9 within the seal (measure, audit, harden); see "M9 as built" below.


## M9 as built (2026-11-01)

The user asked for a lean M9 with the seal kept: no new multiphysics features, nodes, solvers or dependencies. It
measures, audits and hardens what M1–M8 built. Register row X24 records what it leaves.

**Performance** ([Benchmarks](../BENCHMARKS.md), "Multiphysics solver"; script `bench/multiphysics/solver.py`, result
files `bench/multiphysics/m9_*.json`):

- **MLUPS on the sim worker's heap settings:**
  - `lbm_flow`: 8.54 at 64² and 14.02 at 128²;
  - `lbm_thermal_flow`: 4.51 and 5.86;
  - `lbm_species`: 5.53 and 8.60.
- **Time to steady state:** the 128² lid-driven cavity at the template's Re = 100 reaches it in 88.9 s (69,800 steps). That meets §19's target of "seconds to minutes".
- **One sweep point:** one placement of `mp-heater-placement` (n = 16) takes 18.6 s, 0.186 Batteries.
- **Heap settings (the main finding).** With glibc's defaults, a process that steps the solver on its main thread trimmed and re-faulted its heap every step: `lbm_flow` ran at 5.45 MLUPS at 128² instead of 14.02. The periodic M1 control ran at 5.92 instead of 16.33.
  - `qstudio_physics/allocator.py` sets the mmap threshold to 32 MiB and the trim threshold to 64 MiB. `qstudio_api.worker` applies it when it takes `sim` or `sweep` runs.
  - It is a C-library setting with no new dependency. It changes no result: the same fields hash (`tests/unit/test_physics_allocator.py`).
- **60 fps:** not measured again. M5's figure stands (VERIFICATION.md, "Frame rate"): a median of 58.5–60.1 fps in Chromium and Firefox.

**NumPy vs Numba: decision, not adopted.**
- The seal rules out a new dependency, so Numba was not installed, and no Numba figure is claimed.
- The measurements also do not call for it now:
  - 128² flow reaches steady state in 89 s on one CPU;
  - the 2.6× loss on the main thread came from the heap, not from Python, and is fixed without a dependency.
- Two places where a compiled kernel would pay, recorded for a later phase in register X24:
  - **small-grid sweeps.** At n = 16 a step takes 0.48 ms, which is per-call overhead, not lattice work. The flagship's first run (298 simulations) took 5,788 s;
  - **the coupled solvers.** These run at 5.9 and 8.6 MLUPS at 128²: the D2Q5 scalar and the Guo force are element-wise NumPy.
- §20's Numba cache-directory rule therefore does not apply.

**Resources (§11):**
- The physics manifests declare `memory_mb` from the measured peak resident memory of one run at the server's cell cap (512²). With the most frames a scenario may ask for (1,000), the peaks are 475.9 / 677.2 / 804.6 MiB. Rounded up to the next 256 MB, `lbm_flow` declares 512 MB, `lbm_thermal_flow` 768 and `lbm_species` 1,024 (was 1,024 for all three; `contracts/node-manifests.json` updated, additive).
- `cpu` stays 1: the solver is single-threaded element-wise NumPy.
- The other new nodes keep their chosen values. They were not measured in M9.

**Plan perks (§18): not finalised in M9; wired afterwards** (see "Plan perks as wired" below). What M9 recorded:
- `sim_grid_cells`, `sim_max_steps` and `sim_frames_stored` are not wired into `config/plans.yaml` or `batteries.PERK_KEYS`; `limits.py` says so. Wiring them would be new feature work, which the seal excludes.
- The server-wide caps (`multiphysics.max_grid_cells` 262,144, `max_steps` 5,000,000, frames 1,000) are unchanged.
- For whoever sets the perks, this is derived from the measured ms per step at 128² (not run): the free plan's proposed 200,000 steps on 128² would take about 234 s for `lbm_flow` (1.17 ms × 200,000), 560 s for `lbm_thermal_flow` and 382 s for `lbm_species`.

**Accessibility (§21).** axe (WCAG 2.2 A/AA, every impact, not only serious ones) ran on the Simulation window and the scenario builder in Chromium and Firefox. It covered Day and Night, with and without reduced motion, and with the builder's problem list showing. Keyboard-only operation and focus were checked by new e2e tests (`frontend/e2e/simulation-window.spec.ts`, `scenario-builder.spec.ts`, the "M9" tests). Findings, all fixed:
- **Focus left the dialog for nothing.** The Simulation window and the scenario builder open from code, with no Radix Trigger. On close, Radix moved focus to `<body>`, so a keyboard user lost their place (WCAG 2.4.3).
  - `components/ui/dialog.tsx` now returns focus to the element that had it when the dialog opened. It fixes every Studio dialog opened from code.
  - Tests: `components/ui/__tests__/dialog-focus.test.tsx`, plus the e2e "focus moves into the window on open and back to the opener on close".
- **No visible focus.** The global `:focus-visible { outline: none }` left eight Simulation window controls with no focus indicator (WCAG 2.4.7): speed, timeline, field, compare, auto range, probe i and j, and renderer. In Firefox it also left the scrollable control panel, which Firefox makes focusable. They now show the ring.
- **Contrast.** In Night, the builder's "refuse" label (#E5484D) measured 3.98:1 on the page and 3.2:1 on a dialog panel. The amber "warn" label was 3.5:1 in Day. The Simulation window's error lines used `--status-error` (3.5:1 on the panel). WCAG AA needs 4.5:1.
  - A token `--danger-text` (4.9:1 on the panel in Night, 5.7:1 in Day) and `--status-warn` replace them. The diverged banner uses the foreground colour with a red edge.
  - `src/lib/__tests__/sim-contrast.test.ts` computes the ratios from `styles/index.css`. Ink on paper is 14.4:1 in Night and 16.3:1 in Day.
- **A test that checked nothing.** Vitest serves a stylesheet imported with `?raw` as an empty string, so `theme-tokens.test.ts`'s "the light theme defines every token" passed without reading a token. It now reads the file from disk, and it still passes.
- **Reduced motion** was already right (M5's test). The new axe runs also cover it.

**Security:** [SECURITY_REVIEW.md](./SECURITY_REVIEW.md) lists every check and its result. Seven findings were fixed with regression tests:
- map expansion cost;
- no rate-limit class for validate, estimate and exports (new class `multiphysics`);
- repeated whole-file reads per frame;
- unsanitised download names;
- uncapped JSON frames;
- reusable confirmation ids;
- any number of runs from one model message.

**Not done in M9:**
- the plan perks (above; wired afterwards, see "Plan perks as wired");
- a Numba kernel (above);
- measured `resources` for the non-solver nodes;
- the §19 renderer measurement repeated with long-task counts during a live run (live frames are not built, X19);
- WebKit (its Playwright build does not start on this machine, as in M5).

## Plan perks as wired (2026-11-01, finishing M9)

The user asked to finish M9's open item: the three §18 perks, with no new solver, node or dependency.

**Values** (`config/plans.yaml`; the limit in force is min(perk, server cap), `qstudio_physics.limits.for_plan`):

| perk | free | pro | team | server cap (`config/platform.yaml`) |
|---|---|---|---|---|
| `sim_grid_cells` | 16,384 (128²) | 65,536 (256²) | 262,144 (512²) | `multiphysics.max_grid_cells` 262,144 |
| `sim_max_steps` | 200,000 | 1,000,000 | 5,000,000 | `multiphysics.max_steps` 5,000,000 |
| `sim_frames_stored` | 200 | 1,000 | 1,000 | `multiphysics.frames.max` 1,000 |

**Why these (chosen, from the M3 and M9 measurements):**
- **Free.** 200,000 steps holds every steady state measured for the flagship templates' benchmark grids (the largest is 141,400 steps for the channel reaction at n = 32, `bench/multiphysics/m3_grid_study.jsonl`) and the 128² lid-driven cavity at Re = 100 (69,800 steps, `m9_steady.json`). A run that uses all of it on 128² costs at most about 234 s (`lbm_flow`), 560 s (`lbm_thermal_flow`) or 382 s (`lbm_species`) of CPU (derived from the measured ms per step, not run), which the Battery meter charges.
- **Pro and Team** keep §18's proposals. With steps to steady state growing about in proportion to n at a fixed lattice velocity, 256² and 512² cavities need of the order of 140,000 and 280,000 steps (an estimate, not run); the caps leave room for slower cases (thermal, higher Re or Ra).
- **Team's frames stay at 1,000**, not the proposed 5,000: the server refuses more than 1,000 frames, and the manifests' `memory_mb` was measured at 1,000 frames (M9). A larger perk would never apply.

**Where they are enforced:**
- `POST /v1/multiphysics/validate` and `/estimate`, and Aiden's `validate_scenario`, `estimate_run`, `create_scenario` and `run_simulation`, check a scenario against the caller's limits (`qstudio_api.multiphysics.limits_for`, `Batteries.sim_limits`).
- Run admission (`qstudio_api.main._admit_simulations`, after the Battery checks): each `lbm_*` node's scenario and each `field_metrics` case is checked (`qstudio_physics.builder.cap_refusals`). Over a plan's cap the run is refused with 402 `plan_limit`, the perk, the needed value and the plan that unlocks it.
- The worker: `RunConfig.sim_limits` (set at execution, never stored) reaches the physics nodes through `ClassicalContext.sim_limits`, so a scenario wired from another node is checked with the same limits before anything is allocated.
- With metering off (`QSTUDIO_BATTERIES=off`), as for every perk, only the server caps apply.

**The refusal** names the plan, the perk and the fix with concrete values, e.g. "160 x 120 x 1 = 19200 cells exceeds the Free plan's limit of 16384" with the fix "upgrade the plan, or use a smaller grid: at most 16384 cells (nx = 147, ny = 110 keeps the aspect ratio)" (`guards.fitting_grid`). A refusal by the server's own cap offers no upgrade.

**Shown:** the Batteries page's plan table lists the three perks. `GET /v1/multiphysics/catalog` returns the org's limits (with `limits.plan` naming the plan and which caps it set), so the scenario builder offers only grid sizes that fit and says "up to N cells on the Free plan".

**A benchmark case** (`field_metrics`) that leaves `max_steps` unset used to default to 2,000,000 steps as a stop-at-steady-state bound; it is now bounded by the steps in force (`cases.parse_case_within`) instead of refused. A `max_steps` the case sets is kept and refused above the plan.

**Not covered:** a deployed instance (`qstudio_api.instances.runtime`) runs with the server caps; per-plan simulation limits apply to runs on the platform. Tests: `tests/unit/test_sim_plan_limits.py`.


## 3D as built (Phase 2.1, "3D flow + heat", from 2026-11-02)

The user chose "3D flow + heat first": D3Q19 lattice Boltzmann for the flow and D3Q7 for the temperature, verified on
analytic 3D cases and on a 3D lid-driven cavity and a 3D differentially heated cavity, with slice and isometric 3D
views in the Simulation window. Turbulence, compressible flow, multiphase, free surfaces and FSI stay refused. Every
number cited here is in VERIFICATION.md ("3D: …" sections) with its command; every source is a SOURCES.md row
retrieved 2026-11-02. Decisions, each taken by me under the user's "decide defaults yourself":

**Milestone 1: the 3D solver.**

1. **Extend, not fork, at the scenario level; separate kernels.** `nz > 1` runs `solver3d.py` (`FlowSolver3D`,
   `ScalarSolver3D`, `CoupledSolver3D`) behind the same `Solver` protocol and run contract (diagnostics, NaN stop,
   steady test); `nz = 1` runs the untouched D2Q9/D2Q5 code. The scenario, guards, run, frames, nodes, API and
   window take both. Keeping the 2D kernels untouched is what makes 2D results bit-identical: six 2D runs keep
   their field, scenario and manifest SHA-256 from before any 3D code (`tests/unit/test_physics_3d.py`,
   `tests/unit/data/golden_2d_hashes.json`, recorded at 34d84ca).
2. **Lattices** [L11, L4b]: D3Q19 (`c_s² = 1/3`, weights 1/3, 1/18, 1/36) for the flow; D3Q7 for the scalar with
   `c_s² = 1/4` (**chosen**: L4 leaves `c_s²` free, `t₀ = 1 − 3c_s²` must stay positive; 1/4 gives 1/4 and 1/8).
3. **Collision: regularized by default, BGK selectable, MRT refused in 3D.** L3's projection `t_i/(2c_s⁴) Q_i:Π^neq`
   is written for any lattice with D3Q19's isotropy, and L4 (§5) applies it to D3Q19 explicitly. Measured: both
   collisions are order 2 on every 3D analytic case, and the regularized collision has the smaller error (A2-3D:
   2.5e−2 against 4.4e−2 at N = 16); the 3D stability map (milestone 2) compares their limits. [L2]'s MRT is a D2Q9
   moment set; a D3Q19 MRT would need its own source, so `collision: mrt` with `nz > 1` is refused (guard
   `collision_3d`).
4. **Moving walls in 3D are solid cells** with half-way bounce-back plus the wall-momentum increment of [L12 eq. (15)]
   at d = ½ (`f_ī = f_i* − 2 t_i ρ (c_i·u_w)/c_s²`, ρ the fluid node's own, **chosen**). In 2D a moving wall is a
   Zou–He row on the domain edge; [L11]'s 3D Zou–He (with its transversal corrections) is not used. A linear Couette
   profile is exact to round-off for all six wall orientations. A moving wall that ends next to a resting one leaks
   mass at its edge (the increments of a fluid node no longer cancel), so the 3D cases put the lid over the whole
   top face along its motion, and the scenario warns (`moving_wall_mass`) when a geometry does not.
5. **Body force:** the Guo source written for any lattice ([F1 eqs. (5), (6a)] for BGK; [F2]'s shifted equilibrium for
   the regularized collision), as in 2D.
6. **Version:** `SOLVER_VERSION_3D = qstudio-physics/lbm-d3q19-d3q7/0.1.0`, a separate string, so 2D cache keys and
   scenario hashes do not change. 3D results carry it in their solver info and scenario hash.
7. **Throughput** (`bench/multiphysics/d3_analytic.py mlups`, `d3_mlups.json`; one CPU, NumPy only): 3.4 MLUPS for the
   regularized flow at 32³ (2.3 at 64³), 4.1 for BGK (2.6), 1.85 for flow + temperature (1.28). That is 3–4× below
   the 2D solver per node, so 3D grids stay small (milestone 2).

**Milestone 2: benchmarks, grid studies and 3D guards.**

8. **Grids 16, 24, 36 (ratio 1.5), not 16, 32, 64** (chosen from the measured throughput): steps to steady state grow as
   n² under diffusive scaling, so the lid-driven cube's 36³ grid alone takes about an hour (VERIFICATION.md, "3D
   benchmarks"), and 64³ would take about ten. The three-grid GCI is taken with r = 1.5 (`cases.estimate`), and the 3D
   cases' `n` must be a multiple of 18 for a three-grid study (n, 2n/3, 4n/9).
9. **Benchmarks from secondary copies, cited as such.** Every primary 3D benchmark (Ku, Hirsh & Taylor 1987; Tric,
   Labrosse & Betrouni 2000; Fusegi et al. 1991; Albensoeder & Kuhlmann 2005) is paywalled. Following the user's Phase 2.0
   rule for paywalled sources, the values come from open papers that tabulate them, with the table named: Ku's vortex
   centre from Rahmati & Ashrafizaadeh (2009) Table 4 [B7]; Tric's Nusselt numbers from Wang, Sadat & Prax (2018)
   Table 1 [B8], which agrees with [B7] Table 7. Fusegi's maxima (via [B9]) are reported, never compared. Kefayati's
   (2024) centreline tables [B10] are not used: the page does not say which Re they are for.
10. **3D guards.** `dimensions` accepts nz > 1; `collision_3d` refuses MRT; `tau_margin` uses the 3D map
    (`stability_map_3d.json`, `bench/multiphysics/stability_map_3d.py`, the 2D method on the cubes); `cell_steps` refuses
    `cells × max_steps` above `multiphysics.max_cell_steps_3d` (2·10¹⁰, a new server config key; with the existing
    `sim_grid_cells` and `sim_max_steps` perks still applying); `verified_range_3d` warns outside Re = 100 and
    Ra = 1e3…1e4; `moving_wall_mass` warns when a moving wall's increments do not cancel. The 2D rows `stability_re_n`,
    `stability_ra_n` and `resolution_ra` are 2D measurements and are not reported for 3D. A 3D case that leaves
    `max_steps` unset is bounded by the cap on its finest grid. 2D guard results are unchanged, row for row.

**Milestone 3: frames, nodes, builder.**

11. **Frames:** the existing Arrow IPC + zstd files, one record batch per frame holding the whole volume
    (`nx·ny·nz` rows, `[z][y][x]`, `LAYOUT_3D`); the manifest's `grid.nz` and a z origin. No new format and no
    decimation in the files. At the server's cell cap (262,144 cells) one uint8 display frame of five fields is 1.3 MB
    before compression and one float32 raw frame 5.2 MB, so a new cap bounds what a 3D run stores: frames × cells ≤
    `multiphysics.frames.max_cell_frames_3d` (26,214,400, i.e. 100 frames of the largest grid; chosen). A 3D run that
    does not ask for a frame count gets the default reduced to fit; asking for more is refused (guard `cell_frames`).
    The viewer receives one slice per frame. The **frame API serves slices**: `axis` (x, y, z) and `layer` on
    one frame, a range, the solid mask, a PNG and a GIF; npz, CSV (now with a z column) and VTI (`WholeExtent … 0 nz−1`)
    hold the whole volume. A 2D manifest is byte-identical to before.
12. **Nodes:** `lbm_flow` and `lbm_thermal_flow` take `nz > 1` (labels "(2D/3D)", version 0.2.0, descriptions only;
    no port or parameter-schema change); `field_metrics` gains the cases `lid_driven_cavity_3d` and `heated_cavity_3d`
    and reads 3D stored fields (probes and lines take a layer `k`); `benchmark_compare` gains the references `ku1987` and
    `tric2000`. Contracts snapshots updated (additive: node descriptions, new optional frame-API query parameters, the
    config key).
13. **Builder and records: extrusion plus plain blocks.** A 3D block is its 2D footprint (a map legend entry, or
    `rect`/`cells`) extruded over `z: [k0, k1]` (default: every layer). Blocks stacked in z over mapped cells (the
    front and back walls) stay in `blocks` beside the map. This keeps the one-character-per-cell map, so a changed
    cell or block is still a one-line diff in `.qgraph.yaml`, and needs no per-layer maps (which would multiply the
    rows by nz). `scenario_map.to_map` and the builder's `fromRecord` apply the same rule, so the Code view, the SDK
    (`qstudio.Scenario(..., nz=…)`, `z=(k0, k1)`, `close_depth()`) and the builder round-trip (the shared fixture
    `frontend/src/lib/__tests__/fixtures/scenario-roundtrip.json` now holds a cube). The builder gains a depth
    setting (1 = 2D; 8 to 32 within the plan's cells), "front and back walls" (else z is periodic), and a layer range
    per block; in 3D its palette offers walls and moving walls (flow) or walls, heaters and coolers (thermal). The 2D
    builder is unchanged. Builder templates `lid_cube` and `heated_cube` (16³ fluid cells, within the Free plan).

**Milestone 4: renderer and Simulation window.**

14. **Slice view:** for a 3D run every frame request carries `axis` and `layer` (default z, the middle layer), so the
    window's 2D path (cache, playback, legend, readout, tracers, Precision, exports) works unchanged on the slice.
    A plane picker (x, y, z) and a layer slider (also `[` and `]`) choose it.
15. **Isometric 3D view** (`packages/q-sim-render/src/volume.ts`): the voxel volume (the whole solid mask from
    `/solid`) on the (x, z) ground with y up, cut at the slice: every voxel on the viewer's side of the cut plane is
    removed, solid voxels are drawn with the 2D block patterns, and the cut plane's fluid voxels carry the slice's field
    (dithered, or grey in Precision). Each pixel walks its ray down the volume in integers; the WebGL2 path is a second
    fragment shader with the voxel mask as an R8UI 3D texture, the CPU reference runs the same rules. A volume too large
    for one pixel per half tile is drawn decimated (every k-th voxel). Measured: WebGL2 and the CPU reference agree on
    every pixel of the three volume test scenes in Chromium and Firefox (`frontend/e2e/sim-render.spec.ts`), and the
    CPU path has golden images (`packages/q-sim-render/golden/volume-*.png`). No readout, probes, tracers or compare in
    the 3D view: the slice view has them.
16. **2D unchanged:** the six 2D golden images are byte-identical (the Vitest golden test), and `setScene` still
    refuses `nz > 1` (a volume goes through `setVolume`).

**Milestone 5: Aiden and the docs.**

17. **Capability matrix** (`builder.CAPABILITIES`, the knowledge pack's always-sent entry): dimensions 2 and 3; 3D runs
    are closed or periodic boxes. The `3d` refusal row is replaced by three narrower ones (`3d_inlets_outlets`,
    `3d_species`, `3d_mrt`); turbulence, compressible flow, free surfaces, multiphase, moving solids and FSI keep theirs.
    A new pack entry `three_d` gives the verified 3D numbers (each checked against the VERIFICATION.md section it
    cites), and a 3D run's results cite L11, L4, L12 (and B5 for heat) with the 3D sections. The eval case
    `refuse-3d` now refuses a 3D car body for its open boundaries and its Reynolds number, not for being 3D.
18. **Templates:** `mp-heated-cavity-3d` is **Verified** (its acceptance test runs the three-grid study and asserts the
    policy on Nu₀); `mp-lid-driven-cavity-3d` is **Experimental** with the reason in its file. Both need 38³ cells on
    their finest grid (Pro or Team plan).
19. **Ports:** the user's servers on :8000, :3000 and :9000 were not touched. Ports 8100 and 3100 were already held by
    another process (a `wt-frames` worktree), so the screenshots used a test API on 8102 and Vite on 3102, stopped
    afterwards.
20. **Not built** (register X25): 3D inlets and outlets, 3D species, MRT in 3D, 3D benchmarks beyond Re = 100 and
    Ra = 1e3 and 1e4, a readout in the isometric view, per-layer painting, a compiled 3D kernel.
