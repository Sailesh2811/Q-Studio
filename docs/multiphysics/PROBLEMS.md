# Multiphysics problems (Phase 2.0)

Status: **M0 planning, updated in M3** (P1's reference, the as-built geometry and P3's boundary notes; results in [VERIFICATION.md](./VERIFICATION.md), "M3 benchmarks"). This page defines the four problems and the analytic verification cases. Each problem becomes a template, and its template card shows the "Statement" paragraph word for word.

Rules for this page:
- Every equation, coefficient or benchmark value cites a row of [SOURCES.md](./SOURCES.md), e.g. **[B2]**. A few relations are our own algebra on cited definitions; those say **"derived"**.
- Values whose source we could not retrieve are marked **unverified** and are not written down.
- Any choice that is ours, not a source's, is marked **"chosen"**, together with the test that will justify it.
- **No tolerance is written here.** Each tolerance is decided by the M3 grid-convergence study, using the policy below, and recorded in `docs/multiphysics/VERIFICATION.md`.

Notation used throughout:
- **Lattice units:** `δx = δt = 1`. On D2Q9, `c_s² = 1/3` [L1].
- **Relaxation times:** τ for the flow and τ_g for a scalar (temperature or species).
- **Coordinates:** x horizontal, y vertical, gravity along −y.

## Tolerance policy (all problems)

1. Each benchmark quantity f is computed on at least three grids with a constant refinement ratio r (chosen: r = 2, e.g. N = 32, 64, 128; or N = 64, 128, 256 where the guards demand more). The time step follows **diffusive scaling**, `δt ∝ δx²`, so that the compressibility error `O(δt²/δx²)` falls with `δx²` [L4 eq. 2.81].
2. From the three values we compute four things [V2]:
   - the observed order `p = ln[(f₃ − f₂)/(f₂ − f₁)] / ln r`;
   - the Richardson estimate `f_ext = f₁ + (f₁ − f₂)/(r^p − 1)`;
   - `GCI_fine = 1.25 |(f₂ − f₁)/f₁| / (r^p − 1)`;
   - the asymptotic-range ratio `GCI₂₃ / (r^p GCI₁₂)`, which should be close to 1.
3. **Acceptance tolerance on the production grid**, for comparison against a reference value f_ref:
   - Rule: `|f_prod − f_ref| ≤ GCI_prod·|f_prod| + e_ref·|f_ref|`.
   - `e_ref` is the reference's own stated uncertainty, for example de Vahl Davis Table VII [B2]. If a reference states none, `e_ref = 0`.
   - The tolerance is therefore numerical uncertainty plus reference uncertainty; nothing is invented.
   - If the observed p is not within the method's expected order, or the asymptotic ratio is far from 1, then the quantity is not in the asymptotic range. That result is recorded in `VERIFICATION.md`, the template stays **Experimental**, and the reason is shown on its card.
4. Analytic cases use the same three-grid procedure. They are accepted when the observed order matches the scheme's nominal order (2 for the D2Q9 flow solver with half-way bounce-back and Zou–He boundaries [L1]) **and** the fine-grid error is below the GCI estimate. What counts as "matches" is decided from the study's scatter, written in `VERIFICATION.md`, and frozen there before CI uses it.
5. The CI check compares against the frozen tolerance from `VERIFICATION.md`. Changing a tolerance means a new grid study and a reviewed diff of that file.

## P1 — Lid-driven cavity (flow only) — template `mp-lid-driven-cavity`

**Statement.** Fluid fills a closed square box. The top wall slides sideways at a constant speed; the other three walls are fixed. The flow settles into a large central vortex with small corner vortices. We compute that steady flow for a chosen Reynolds number and compare the velocity along the two centrelines, and the extrema of the main vortex, with the published benchmark of Marchi, Suero and Araki (2009). The classic tables of Ghia, Ghia and Shin (1982) are not used, because we could not obtain them from a traceable copy.

**Governing equations and assumptions.**
- 2D incompressible Navier–Stokes, constant density and viscosity, no body force, laminar and steady (the time-marching solution is run to steady state).
- Solved with the D2Q9 lattice Boltzmann method [L1]. Its macroscopic limit is the continuity and momentum equations with `p = c_s² ρ` and `ν = (2τ − 1)/6`, in lattice units [L1 eqs. (4)–(5)]. The incompressible variant d2q9i [L1 eqs. (10)–(13)] removes the density-variation error terms in steady state. It is the default (chosen; justified by test A1, which compares d2q9 and d2q9i on Poiseuille flow).
- Collision: regularized [L3] by default; BGK [L1] and MRT [L2] are selectable (PLAN.md §3).

**Domain and boundary conditions.**
- Domain: unit square `[0, L] × [0, L]`.
- Moving lid (y = L): velocity `(U, 0)`, imposed with the Zou–He velocity boundary [L1 eqs. (17)–(18), written there for a bottom wall and mirrored for the top].
- Other walls: no-slip by half-way bounce-back [L1, §1, recommended for stationary walls].
- Corner nodes where the lid meets the side walls: the lid velocity is not applied at the two top corner nodes. This is chosen; its effect is tested as a sensitivity case in the M3 study.

**Parameters and ranges.**
- `Re = U L / ν`. Supported: 1 to 1000 (chosen). The benchmark points are Re = 100, 400 and 1000.
- Lattice choice:
  - `ν_lat = U_lat (N − 1) / Re` (derived from the Re definition with `δx = 1/(N − 1)` [L4 eq. 2.76]);
  - `τ = 3 ν_lat + 1/2` (derived from [L1]).
- Lid lattice velocity U_lat: default 0.05 (chosen; the Mach guard is in PLAN.md §7).
- Grids: N = 64 to 256.
- Published stability guidance at `U_lat = 0.02`: `Re_max ≈ 16.3 + 7.36 N` for the regularized model and `0.391 + 0.955 N` for BGK [L3 Fig. 3]. So BGK at N = 128 would not reach Re = 400. Our own stability map replaces this guidance in M2 (PLAN.md §7).

**Outputs and metrics.**
- `u(x = L/2, y)` along the vertical centreline and `v(x, y = L/2)` along the horizontal centreline, normalised by U, at the benchmark's tabulated points (linear interpolation between nodes; chosen).
- The primary vortex centre `(x_c, y_c)/L`, located as the minimum of the stream function. ψ is computed by integrating u along y from the bottom wall, with trapezoid rule and sub-cell location by quadratic fit (chosen; the method is checked on the Taylor–Green field, case A2, whose ψ is known).
- Steady-state residual history, maximum velocity, mass residual, and the convergence flag (PLAN.md §9).

**Reference.** Marchi, Suero & Araki (2009) [B3], Tables 6 and 7 (M3).
- Ghia, Ghia & Shin (1982) [B1] could not be retrieved from a traceable copy (SOURCES.md B1); per the user's decision its tables are not used, and no value from B1 is in this repository.
- B3 is an independent solution of the same problem (1024 × 1024 finite volumes with multiple Richardson extrapolation), open access, with an estimated error U for every value. Its values for Re = 100, 400 and 1000 are in `docs/multiphysics/data/marchi_2009_tables6_7.csv`.
- The comparison quantities: u on x = ½ and v on y = ½ at y (or x) = k/16, k = 1…15; ψ_min and its location (the primary vortex centre); u_min, v_min, v_max and their locations.
- Context only, from a retrieved source: Latt & Chopard report an error, against B1, of 3.71·10⁻³ (BGK) and 2.40·10⁻³ (regularized) at Re = 100, N = 129, U_lat = 0.02 [L3]. This is not a tolerance for us.

**Geometry as built (M3, `qstudio_physics/cases.py`).** Side walls by half-way bounce-back n cells apart; the bottom wall and the lid as Zou–He velocity rows (u = 0 and u = U) n cells apart, so the cavity is exactly square at every n. The lid's corner discontinuity lies between the lid row's end nodes and the side walls; no node carries both velocities (this replaces the corner-node choice above).

**Tolerance.**
- Per the policy above, with e_ref = B3's U (Table 7), as an absolute error.

**Known limits.**
- 2D, laminar, steady only.
- Above the stability limit for a grid, the run is refused (PLAN.md §7).
- The corner singularity (discontinuous wall velocity) lowers the local accuracy near the top corners.
- The Mach-number error `O(Ma²)` [L4] is controlled by the lid speed and diffusive scaling.

## P2 — Differentially heated square cavity (flow + thermal, two-way) — template `mp-heated-cavity`

**Statement.** Air fills a closed square box. The left wall is hot, the right wall is cold, and the top and bottom are insulated. Warm air rises along the hot wall and cold air sinks along the cold wall, so a circulation forms. We compute the steady flow and temperature for a chosen Rayleigh number, with the Prandtl number of air (0.71), and compare the average heat transfer (Nusselt number) and the peak velocities with the benchmark of de Vahl Davis (1983).

**Governing equations and assumptions.** The Boussinesq system [T1 eq. (1)], with ρ = 1:

```
div u = 0
∂u/∂t + u·∇u + ∇p − ν Δu = (1 − β (T − T₀)) g
∂T/∂t + u·∇T − κ ΔT = 0
```

- The constant part of the body force, g, is balanced by a hydrostatic pressure and absorbed into p (derived). The solver therefore applies only `F = −β (T − T₀) g`, with T₀ the mean of T_h and T_c (chosen).
- Constant ν, κ and β; viscous heating and compressibility neglected (as in [B2], "Boussinesq fluid").
- Steady state reached by time marching.
- Thermal field: D2Q5 passive scalar [L4 eqs. (2.41)–(2.42), (2.51)], two-way coupled through the force above.
- Force scheme: Guo et al. [L5], whose paper stayed paywalled; per the user's decision the formula is taken from open sources that state it, [F1] (BGK, MRT) and [F2] (regularized) (M2, SOURCES.md). Verified by the body-force Poiseuille study (VERIFICATION.md, M2).

**Domain and boundary conditions** [B2 "The problem"]:
- square of side L;
- no-slip on all walls (half-way bounce-back [L1]);
- `T = T_h` at x = 0 and `T = T_c` at x = L, imposed by anti-bounce-back [L9];
- insulated horizontal walls (zero normal flux), imposed by scalar bounce-back. The scheme's zero-flux property is checked by test A7 (conservation in a closed adiabatic box), since we did not retrieve a source for it.

**Parameters and ranges.**
- `Ra = g β ΔT L³ / (ν κ)` [T1 eq. (2)], with `ΔT = T_h − T_c`, and `Pr = ν/κ`.
- Pr = 0.71 (fixed, as in [B2]). Supported Ra: 10³ to 10⁶ (the benchmark range).
- Lattice mapping (derived from the Ra and Pr definitions):
  - pick a lattice buoyancy velocity `U_b = sqrt(g β ΔT L)` (chosen reference speed);
  - then `ν = U_b L sqrt(Pr/Ra)` and `κ = ν/Pr`;
  - `τ = 3ν + 1/2` [L1], and `τ_g = κ/c_s² + 1/2` with `c_s² = 1/3` on D2Q5 [L4 eq. 2.51 and §2.2].
- Grids: N = 64 to 256. Higher Ra needs finer grids (PLAN.md §7); the M3 study fixes the minimum N per Ra.

**Outputs and metrics** (definitions from [B2]):
- **Heat flux:** in B2's units (length L, velocity κ/L, `θ = (T − T_c)/(T_h − T_c)`), the local horizontal flux is `Q(x, y) = u θ − ∂θ/∂x`.
- **Nusselt numbers:**
  - `Nu_x = ∫₀¹ Q(x, y) dy`;
  - `Nu₀` = the average on the hot wall;
  - `Nu_½` = the average on the vertical mid-plane;
  - `Nū` = the average over the whole cavity;
  - `Nu_max` and `Nu_min` on x = 0, with their locations.
- **Velocities:** `u_max` on the vertical mid-plane (with its y), and `w_max` (B2's vertical velocity) on the horizontal mid-plane (with its x), both in units of κ/L.
- **Stream function:** `|ψ|_mid` and `|ψ|_max` (with its location).
- Derivatives are second-order central in the interior and second-order one-sided at walls (following [B2], which found the second-order wall formula best).

**Reference values: de Vahl Davis (1983), Table V** [B2], transcribed in `docs/multiphysics/data/de_vahl_davis_1983_table5.csv` (in the repository):

| quantity | Ra = 10³ | Ra = 10⁴ | Ra = 10⁵ | Ra = 10⁶ |
|---|---|---|---|---|
| \|ψ\|_mid | 1.174 | 5.071 | 9.111 | 16.32 |
| \|ψ\|_max | – | – | 9.612 | 16.750 |
| (x, z) of \|ψ\|_max | – | – | 0.285, 0.601 | 0.151, 0.547 |
| u_max | 3.649 | 16.178 | 34.73 | 64.63 |
| z of u_max | 0.813 | 0.823 | 0.855 | 0.850 |
| w_max | 3.697 | 19.617 | 68.59 | 219.36 |
| x of w_max | 0.178 | 0.119 | 0.066 | 0.0379 |
| Nū | 1.118 | 2.243 | 4.519 | 8.800 |
| Nu_½ | 1.118 | 2.243 | 4.519 | 8.799 |
| Nu₀ | 1.117 | 2.238 | 4.509 | 8.817 |
| Nu_max | 1.505 | 3.528 | 7.717 | 17.925 |
| z of Nu_max | 0.092 | 0.143 | 0.081 | 0.0378 |
| Nu_min | 0.692 | 0.586 | 0.729 | 0.989 |
| z of Nu_min | 1 | 1 | 1 | 1 |

- **Stated accuracy** [B2 Table VII]: 0.1 % (Ra 10³), 0.2 % (10⁴), 0.3 % (10⁵), 1 % (10⁶). These are the `e_ref` values in the tolerance policy.
- **Coordinates:** B2's z is our y.
- **Transcription:** from the rendered page image of p. 256, cross-checked for Nū at 10⁵ and 10⁶ against [B2x Table 1].

**Tolerance.** Per the policy above, with e_ref from Table VII. Checked metrics: Nū, Nu₀, u_max and its location, and w_max and its location, at Ra = 10³, 10⁴, 10⁵ and 10⁶.

**Known limits.**
- Boussinesq only; constant properties.
- Pr fixed at 0.71 in the benchmark template; other Pr values are allowed but unverified.
- For Ra above 10⁶ we do not claim steady laminar flow; requests are refused (PLAN.md §7).
- The D2Q5 scalar scheme has a non-Galilean-invariant error term proportional to `(1/s_E − 1/2) V²` [T1]. The cell Péclet guard limits it.

## P3 — Mixing and reaction in a channel (flow + species) — template `mp-channel-mixing-reaction`

**Statement.** Liquid flows through a straight 2D channel. Baffle blocks on the walls make the flow weave. At the inlet, a reactant enters through the lower half of the channel and clean liquid through the upper half. The reactant spreads by diffusion and is carried by the flow, and it is consumed by a first-order reaction. We report how well mixed the outlet is, how much reactant was converted, and the pressure drop across the channel.

**Governing equations and assumptions.**
- **Flow:** 2D incompressible Navier–Stokes (as in P1), steady and laminar.
- **Species:** advection–diffusion with a first-order sink:

  ```
  ∂c/∂t + u·∇c = D Δc − k c
  ```

  The advection–diffusion part is from [L4 eq. (2.40)]. The first-order rate `−r = k c` follows [T2] ("first order", isothermal).
- **Coupling:** one-way (the flow is unaffected by c).
- **Optional temperature dependence of k:** off in the verified template. It needs a rate law with a source (e.g. Arrhenius), which we have not retrieved: **unverified, to be retrieved before M2 if kept in scope**.
- **Species scheme:** D2Q5 [L4], with the sink as a local source term in the collision. The first-order accuracy of a naive source is checked by tests A6 and MMS-S. The scheme correction of [L4 eq. (3.6)] is implemented if the observed order is below 2.

**Domain and boundary conditions** (geometry chosen):
- **Channel:** height H, length 10H.
- **Baffles:** two solid blocks of height H/2 and thickness H/8, at x = 3H (on the bottom wall) and x = 6H (on the top wall).
- **Inlet (x = 0):**
  - parabolic velocity profile with mean U, imposed by Zou–He velocity boundary [L1 eqs. (17)–(18), rotated];
  - species `c = c₀` for `y < H/2` and `c = 0` above, by anti-bounce-back [L9].
- **Outlet (x = 10H):** Zou–He pressure boundary [L1 eqs. (22)–(23), mirrored], with zero-gradient species (the outflow condition; a zero-gradient copy, chosen; tested in A6). M3: the inlet velocity is ramped up at the start, and the metrics are means over two consecutive steps (VERIFICATION.md, M3, P3 boundary finding).
- **As built (M3):** the baffles' solid cells start at columns 3n and 6n, so their upstream faces sit half a cell upstream of 3H and 6H (the offset vanishes with refinement); Re and Da use the mean inlet velocity.
- **Walls and baffles:** no-slip by half-way bounce-back [L1] and zero species flux (bounce-back, test A7).

**Parameters and ranges.**
- `Re = U H / ν`: 1 to 100 (chosen).
- `Sc = ν / D`: 0.1 to 10 (chosen; bounded by the τ_g margin).
- `Pe = U H / D = Re·Sc` (derived).
- `Da = k L_c / U`, with `L_c = 10H` the channel length. This makes Da the τk of an ideal reactor with space time `τ = L_c/U` [T2]. Range 0 to 5 (chosen).

**Outputs and metrics.**
- **Outlet mixing index** (relative mixing index [T4 eq. (3)]):
  - `M = 1 − σ_out / σ_in`;
  - σ_out is the standard deviation of c over the outlet cross-section's cells;
  - σ_in is that over the inlet cross-section, the unmixed state;
  - range: 0 means unmixed, 1 means homogeneous.
  - With reaction on, c is first normalised by its cross-section mean, so that consumption is not counted as mixing (chosen; documented on the card).
- **Conversion:** `X = 1 − ṅ_out/ṅ_in`, with `ṅ = ∫ u_x c dy` the flux-weighted species flow at each cross-section (definition by analogy to [T2]'s molar-flow conversion; derived).
- **Pressure drop:** `Δp = p̄(x = 0⁺) − p̄(x = 10H⁻)`, cross-section averages, with `p = c_s² ρ` [L1], reported as `Δp/(ρU²)` with U the mean inlet velocity (M3: the scenario has no density, so physical units are not defined).

**Reference or analytic checks.**
- Poiseuille profile in the empty channel (case A1).
- The plug-flow conversion limit, `X = 1 − e^(−Da)` [T2], in case A6.
- There is **no literature benchmark for the baffled geometry**. The template is "Verified" on its analytic sub-cases plus a grid-convergence study of M, X and Δp, reported as values ± GCI. The card says plainly: "verified against analytic limits and by grid convergence, not against an external benchmark".

**Known limits.**
- 2D, laminar, isothermal reaction.
- The laminar parabolic flow is **not** plug flow, so the baffled case's X differs from `1 − e^(−Da)`; the limit is checked only in A6.
- The mixing index depends on the chosen σ_in normalisation.

## P4 — Heater placement (flow + thermal + quantum) — template `mp-heater-placement`

**Statement.**
- **Setup:** a closed square box of air is cooled along its right wall. Twelve places along the floor and the left wall could each hold a heater, and we may switch on exactly three.
- **Goal:** keep a target region in the middle of the box as close as possible to a set temperature.
- **Model:** we simulate the response to every single heater and every pair, and fit a pairwise model of the objective. We turn the model into a QUBO and solve it with QAOA on MENOS.
- **Honest comparison:** we compare against the true best placement, found by simulating all 220 possible choices. **At this size, exhaustive search is cheaper and exact.** This template shows a measured, coupled pipeline, not a quantum advantage.

**Governing equations and assumptions.** As in P2 (Boussinesq, D2Q9 + D2Q5, two-way), steady state.

**Domain and boundary conditions** (geometry chosen):
- **Cavity:** square of side L, with gravity along −y.
- **Cooled wall:** x = L, with `θ = 0`, where `θ = (T − T_c)/(T_h − T_c)`.
- **Candidate sites:** N = 12 wall segments, each of length L/8.
  - Sites 0–5 are on the bottom wall (y = 0): x/L ∈ [m/8, (m+1)/8] for m = 0…5.
  - Sites 6–11 are on the left wall (x = 0): y/L ∈ [(m+1)/8, (m+2)/8] for m = 0…5.
- **An active heater** imposes θ = 1 on its segment (Dirichlet, anti-bounce-back [L9]).
- **Everything else:** inactive segments and all other wall parts are adiabatic. Velocity is no-slip on every wall.
- **Parameters:** Ra (based on L and `T_h − T_c`) = 10⁴, Pr = 0.71 (chosen: inside P2's verified range, steady and laminar).
- **Grids:**
  - sweep grid N = 64 (chosen; justified only if the M3/M7 grid study shows the **ranking** of placements is stable between N = 64 and N = 128);
  - verification runs on N = 128.

**Objective** (chosen; it is exact and computable from one steady field). Target region `R = [0.25L, 0.75L]²`, with target `θ* = 0.5`. For a set S of active sites:

```
J(S) = (1/|R|) Σ_{cells c ∈ R} (θ_c(S) − θ*)²
```

- The sum is over the lattice cells whose centres lie in R. Smaller is better.
- With no heater, θ → 0 everywhere at steady state, so `J(∅) = θ*² = 0.25` (derived). This is also a solver check.
- Secondary metric (reported, not optimised): the hotspot `max_{c∈R} θ_c(S)`.

**QUBO derivation from single and pair responses** (derived).
- Binary variables `x_i ∈ {0, 1}` (site i on).
- Simulate the empty set, all 12 singles and all 66 pairs: 1 + 12 + 66 = **79 runs**. Then:

  ```
  J₀  = J(∅)
  a_i = J({i}) − J₀                                  (12 values)
  b_ij = J({i,j}) − J({i}) − J({j}) + J₀   (i < j)   (66 values)
  ```

- The pairwise model `Ĵ(x) = J₀ + Σ_i a_i x_i + Σ_{i<j} b_ij x_i x_j` reproduces exactly the 79 simulated values (by construction). Its error on triples, the **QUBO-model error**, is what we measure.
- The cardinality `Σ x_i = 3` is added as a penalty, so the QUBO is:

  ```
  minimise  Σ_i a_i x_i + Σ_{i<j} b_ij x_i x_j + A (Σ_i x_i − 3)²
  ```

- A is chosen as described in PLAN.md §10. Expanding the penalty with `x_i² = x_i` gives:
  - linear terms `A(1 − 2·3) = −5A` on each x_i;
  - pair terms `2A` on each x_i x_j;
  - a constant `9A`.
- Mapped to Ising form by `x_i = (1 − Z_i)/2`, where Z_i has eigenvalue +1 on |0⟩. This gives linear Z_i and quadratic Z_i Z_j terms; the linear terms are why a new `qaoa_qubo` node is needed (PLAN.md §10).
- The XY-mixer variant drops the penalty and keeps `Σ x_i = 3` by construction [Q1, Q2].

**Ground truth (exhaustive).**
- Simulate all `C(12,3) = 12!/(3!·9!) = 220` placements on the sweep grid and rank them by J.
- 79 + 220 = 299 runs in total. No triple is among the 79, so all 220 are new runs.
- Every run is cached by content hash, so re-running the template recomputes nothing.

**Reported** (all from real runs):
- QAOA's selected placement and its **true rank** among the 220;
- J of the QAOA pick (re-simulated on N = 128);
- **QUBO-model error** over the 220 triples: max |Ĵ − J|, RMS, and Kendall τ between Ĵ and J rankings;
- the same items for brute force on the QUBO (2¹² = 4096 bitstrings) and for simulated annealing on the QUBO (seeded);
- runtime and Battery cost of each approach (sweep, QUBO solve, verification run, exhaustive truth);
- QAOA depth p, shots and optimiser iterations.

The card states that exhaustive search is cheaper and exact at this size.

**As built (M7)** (PLAN.md §10 "M7 as built"; results in VERIFICATION.md, "M7: heater placement"):
- The statement drops "We then re-simulate the chosen placement": every pick's J comes from the exhaustive sweep, on the same grid. Re-simulating on N = 128 is not built (register X22).
- The empty set is not simulated: J(∅) = 0.25 is exact (above), and the solver refuses a thermal scenario with no temperature difference. So the runs are 78 + 220 = **298**.
- The sweep grid is **n = 16** (each site two cells), not 64, for cost: 298 runs took 97 minutes at n = 16, and one run takes 3–4 times as long on n = 32. A subset of triples is re-run on n = 32 to check the ranking.
- Measured: the pairwise model's ranking of the 220 triples is uncorrelated with the simulations (Kendall τ = −0.02), so "how much that matters" is "most of it" for this objective.

**Known limits.**
- The pairwise model omits three-body interactions; the measured model error shows how much that matters.
- The ranking is only as good as the sweep grid; its stability is checked as described above.
- 12 qubits is small, and QAOA quality at small p is not guaranteed.

## P5 — Lid-driven cube (3D flow) — template `mp-lid-driven-cavity-3d` (Phase 2.1)

- **Geometry** (`cases.cube_scenario`): a unit cube, n fluid cells per side inside a one-cell solid frame, every wall
  half a cell beyond the outer fluid nodes. y is up and z is the span. The lid is the top face (y = 1) sliding along
  +x at U; it covers the whole top face along x, so the moving-wall increments cancel at every fluid node and mass is
  conserved (PLAN.md, "3D as built"). The other five walls are at rest.
- **Parameters:** Re = UL/ν = 100.
- **Compared quantity:** the centre of the main vortex in the mid-plane z = ½, where the in-plane velocity (u, v)
  vanishes, against Ku, Hirsh & Taylor [B4] as tabulated by [B7] Table 4: x = 0.6, y = 0.75 (their mid-plane Y = 0.5,
  vertical z). e_ref = 0.005, half a unit of the printed digit (chosen). Centreline profiles, the transversal vortex and
  the velocity extrema are reported, not compared: the only retrieved profile tables [B10] do not state their Reynolds
  number.
- **Grids:** n = 16, 24, 36 (refinement ratio 1.5, chosen from the measured 3D throughput), diffusive scaling.

## P6 — Differentially heated cube (3D flow + thermal) — template `mp-heated-cavity-3d` (Phase 2.1)

- **Geometry:** the same frame; hot face θ = 1 at x = 0, cold face θ = 0 at x = 1 (anti-bounce-back [L9]), the four
  other faces adiabatic (bounce-back); gravity −y; Pr = 0.71.
- **Compared quantity:** the hot wall's mean Nusselt number `Nu₀`, from the exact anti-bounce-back fluxes, against
  Tric, Labrosse & Betrouni [B5] as tabulated by [B8] Table 1 (and [B7] Table 7): 1.0700 at Ra = 10³, 2.0542 at 10⁴;
  e_ref = 5e−5, half a unit of the last printed digit (chosen). The velocity maxima on the mid-plane centrelines are
  reported beside Fusegi et al. [B6] as tabulated by [B9], without a pass criterion.
- **Grids:** n = 16, 24, 36 at Ra = 10³ and 10⁴.

The tolerance policy above applies unchanged (|f₁ − f_ref| ≤ U + e_ref with the three-grid GCI, and p within 1.5–2.5),
with r = 1.5 in the GCI.

## Analytic verification cases (run before the benchmarks)

| id | case | exact solution (source) | what it checks | grids | M |
|---|---|---|---|---|---|
| A1 | Poiseuille channel, width 2L | `u_x = u₀ (1 − y²/L²)`, `G = 2ρνu₀/L²` [L1 eqs. (6)–(7)] | velocity inlet and pressure outlet (Zou–He), half-way bounce-back, d2q9 vs d2q9i compressibility error [L1 §2]. The body-force variant (Guo force from [F1]/[F2]) is in M2's study. | 3+ | M1 |
| A2 | decaying Taylor–Green vortex, periodic | `u = −u₀ cos kx sin ky e^(−2k²νt)`, `v = u₀ sin kx cos ky e^(−2k²νt)` [L10 eqs. (38)–(39)] | interior scheme order in space and time, viscosity `ν = c_s²(τ − ½)` [L3 eq. (9)], collision models | 3+ | M1 |
| A3 | 1D diffusion decay, Dirichlet ends | `θ = sin(πx/l) e^(−π² κ t / l²)` [T3 eq. (20), n = 1, made dimensional with T3's scales] | D2Q5 diffusivity `d = c_s²(λ − ½)` [L4 eq. (2.51)], anti-bounce-back Dirichlet [L9] | 3+ | M2 |
| A4 | Gaussian hill, advection–diffusion, periodic | [L9 eq. (29)] | scalar advection, the Galilean-invariance error term [T1], cell Péclet guard | 3+ | M2 |
| A5 | Kovasznay flow | [L3 eq. (15)] | steady Navier–Stokes with Dirichlet inflow and outflow, Re = 10 as in L3 (optional, if time allows) | 3+ | M1 |
| A6 | plug-flow reactor limit | `X = 1 − e^(−Da)` [T2], with Da = kL/U | a prescribed uniform velocity, free-slip channel walls (no velocity gradient), large Pe. The species sink term and outflow condition must approach the PFR limit as Pe grows; we record X(Pe) and its trend, not one point. | 3+ in N, 3+ in Pe | M2 |
| A7 | closed adiabatic box | total scalar `Σ c` is constant | zero-flux bounce-back for scalars, the mass-conservation residual | 1 (round-off level) | M2 |
| A1-3D, A2-3D, A3-3D, A4-3D | square-duct Poiseuille [T6 eq. (76)], Taylor–Green in each coordinate plane [L10], 3D diffusion and 3D advection–diffusion (derived) | as listed | the D3Q19 and D3Q7 solvers (Phase 2.1; VERIFICATION.md, "3D: solver and analytic tests") | 3+ | 2.1 |
| A8 | conduction-only heated cavity, g = 0 | linear `θ = 1 − x/L` with insulated top and bottom (derived from A3's PDE at steady state) | Dirichlet and adiabatic walls together, the Nusselt integration (`Nū = 1`, derived) | 3+ | M2 |

## Method-of-manufactured-solutions plan

The procedure [V4, abstract; V3]:
1. Choose a smooth analytic field.
2. Substitute it into the PDE to get a source term.
3. Add that source in the solver.
4. Measure the error on three or more grids, with the observed order computed by [V2].

| id | equation | manufactured field (chosen) | needs |
|---|---|---|---|
| MMS-S | `∂c/∂t + u·∇c = DΔc − kc + s(x,t)`, with u prescribed (divergence-free, from A2's field) | `c = 1 + ε sin(2πx/L) cos(2πy/L) e^(−t/t₀)` | a source term in the D2Q5 collision (the same entry point as the reaction sink). M2. |
| MMS-F | `∂u/∂t + u·∇u + ∇p − νΔu = f(x,t)` | a divergence-free trigonometric field (chosen in M2, with its source derived symbolically by sympy, which is already used in tests) | the force scheme, now available from [F1]/[F2] (M2). MMS-F itself is not yet implemented (open after M2); A2, A5 and the body-force Poiseuille study provide the flow order. |

- Observed orders are recorded in `VERIFICATION.md` with the grid sequence and the raw errors.
- MMS-S also covers the reaction term used in P3.

## Template ids and files

| problem | template id | file | "Verified" when |
|---|---|---|---|
| P1 | `mp-lid-driven-cavity` | `templates/workflows/mp-lid-driven-cavity.qstudio.json` | the B3 comparison passes in CI (M3: B1 replaced by B3, see P1) |
| P2 | `mp-heated-cavity` | `templates/workflows/mp-heated-cavity.qstudio.json` | Table V comparison passes in CI at all four Ra |
| P3 | `mp-channel-mixing-reaction` | `templates/workflows/mp-channel-mixing-reaction.qstudio.json` | A1, A6 and the grid study pass in CI |
| P5 | `mp-lid-driven-cavity-3d` | `templates/workflows/mp-lid-driven-cavity-3d.qstudio.json` | the vortex centre passes the policy against [B4] via [B7] |
| P6 | `mp-heated-cavity-3d` | `templates/workflows/mp-heated-cavity-3d.qstudio.json` | Nu₀ passes the policy against [B5] via [B8] |
| P4 | `mp-heater-placement` | `templates/workflows/mp-heater-placement.qstudio.json` | the end-to-end pipeline runs in CI. **Slow: nightly.** Optimality is reported, not asserted. |
