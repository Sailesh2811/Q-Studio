# Multiphysics

> **Status: one template Shipped; the others are not in this release.** Qaulium Studio ships one verified
> physics template, `mp-heated-cavity-3d`. Other physics templates are still being verified and are not listed.
> Simulations run on CPU; there is no GPU simulation in this release.

## What ships

**Physics · Differentially heated cube (3D)** (`mp-heated-cavity-3d`). Air fills a closed cube with a hot left
face and a cold right face. The template computes the steady flow and temperature at Ra = 10⁴ (Prandtl number
0.71) on three grids (16, 24 and 36 cells per side) and compares the hot face's mean Nusselt number with a
published spectral solution.

Measured result (3D benchmarks): Nu₀ = 2.0490 ± 0.0079 against the
reference 2.0542, observed order p = 2.18. It is **Verified on that one quantity**. Its acceptance test took
1,651 s on a shared CPU. The finest grid has 38³ cells, more than the Free plan allows.

Open it from the [Templates](/guide/templates) gallery. The **Simulation** window plays the frames, probes fields,
shows them in 3D and exports them (npz, CSV, VTI).

## Not in this release (Experimental)

These templates are present in the code, labelled *Experimental*, and not listed on hosted Studio:

| Template | Why it is experimental (from the template file) |
|---|---|
| `mp-heated-cavity` (2D) | All 7 values within the reference's uncertainty, but two observed orders of convergence are outside the frozen band |
| `mp-lid-driven-cavity` (2D) | 31 of 39 values within tolerance of the reference, but 19 fail the convergence policy |
| `mp-lid-driven-cavity-3d` | The vortex centre converges, but one coordinate is outside the reference's tolerance |
| `mp-channel-mixing-reaction` | No external benchmark; the mixing index's observed order is outside the frozen band |
| `mp-heater-placement` | Optimality is reported, not asserted: QAOA's pick ranked 202nd of 220; brute force finds the best exactly |

## Scenarios

The solver nodes take a **scenario**: the physics, geometry, boundary conditions, grid and stopping rule. Each
scenario is validated before it runs (units and guards); a guard that refuses says why and how to fix it.
Simulator time drains Batteries like any other
run ([Batteries](/guide/batteries)).

## Limits

- 2D lattice-Boltzmann flow, heat and species, and the 3D solver behind the shipped template. No turbulence model,
  no compressible flow; the guards refuse Re > 1000 and Ra > 10⁶.
- Grid size, solver steps and frames kept per run are limited by your plan ([Limits and quotas](/reference/limits)).
- WebM video export is not available.
