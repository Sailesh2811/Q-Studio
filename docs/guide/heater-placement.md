# Heater placement: simulations, a QUBO and QAOA

> **Status: Not in this release** on hosted (production) Studio: `mp-heater-placement` is an **Experimental** template, never marked Verified, and production does not list it. It stays in a laptop install with its label. See [Multiphysics](/guide/multiphysics).

The template **`mp-heater-placement`** couples the heat-transfer solver to a quantum optimiser, and then checks the answer against every possible placement. It is **Experimental**; the card gives the reason.

> **Brute force wins at this size.** There are 220 placements. Searching the QUBO's 4,096 bitstrings takes about a millisecond, and simulating all 220 placements gives the exact best one. The template shows a measured, coupled pipeline. It makes **no quantum-advantage claim**.

## The problem
A closed square box of air is cooled along its right wall (θ = 0). Twelve wall segments, each 1/8 of the side, can hold a heater (θ = 1): six on the floor and six on the left wall. Exactly three are switched on.

The goal is to keep the central square `[¼, ¾]²` close to θ = ½. The objective is the mean of `(θ − ½)²` over the cells there, **J**; smaller is better. Ra = 10⁴ and Pr = 0.71. The definitions are in [PROBLEMS.md, P4](/multiphysics/PROBLEMS).

## What the graph does
| node | does |
|---|---|
| `model_sweep` (`field_metrics` with a `sweep`) | simulates every single heater and every pair: 12 + 66 = 78 runs (with no heater, J = 0.25 exactly, so that point is not simulated) |
| `qubo` (`qubo_builder`) | fits `Ĵ = J₀ + Σ aᵢxᵢ + Σ bᵢⱼxᵢxⱼ`, adds the penalty `A(Σx − 3)²`, checks all 4,096 bitstrings, and maps it to Ising form |
| `qaoa` (`qaoa_qubo`) | QAOA on MENOS, in the variational loop: p layers, then samples |
| `classical` (`qubo_classical`) | brute force over the 4,096 bitstrings, and seeded simulated annealing |
| `truth_sweep` (`field_metrics` with a `sweep`) | simulates all 220 three-heater placements |
| `rank` (`placement_rank`) | each pick's **true rank** among the 220, the model's error, the runtimes, and the statement above |

Every simulation is kept in your org's **point cache**, keyed by its content. Running the template again, or with other QAOA settings, simulates nothing new. See [Sweeping a physics node](/guide/sweeps#sweeping-a-physics-node).

## Reading the report
`rank.report` holds:
- **`candidates`**, one entry per pick, each with its sites, its simulated J, its **true rank** (1 is best) and its distance from the best:
  - `qaoa.most_frequent_feasible`: **QAOA's pick**, the three-heater placement it sampled most often;
  - `qaoa.best_feasible`: the sampled three-heater placement with the smallest model value. This is a classical choice among QAOA's samples;
  - `classical.brute_force` and `classical.simulated_annealing`.
- **`model_error`**: how far the pairwise model is from the 220 simulations: the largest and RMS error, and the rank agreement (Kendall τ and Spearman ρ). The model omits three-heater interactions, so it is not exact.
- **`truth_sweep`** and **`model_sweep`**: how many runs were computed or cached, and their time.

`qaoa.result` adds the depth p, the shots, the optimiser iterations, the seed and the **feasible fraction** (the share of samples with exactly three heaters).

## Options
On the `qaoa` node:
- **`mixer: x`** (default): the penalised QUBO from |+⟩ⁿ. Many samples have the wrong number of heaters.
- **`mixer: xy`**: the ring XY mixer keeps exactly three heaters, so every sample is a valid placement. It starts from a uniform superposition of all placements (`init: dicke`) or from sites 0, 1, 2 (`init: basis`).
- `p`, `shots`, `optimizer`, `max_iters`; the seed is the run's seed.

On the sweeps: `case.n` sets the grid (a multiple of 8). The template uses n = 16 (each site two cells). A finer grid costs much more; see the measured figures below.

## Measured results
Measured with the template as shipped (n = 16, QAOA x mixer, p = 2, seed 11) on an AMD Ryzen 7 170 (16 logical CPUs), one simulation at a time. The full record, with nine more QAOA settings, is [VERIFICATION.md, M7](/multiphysics/VERIFICATION#m7-heater-placement).

| approach | pick | true rank of 220 | cost |
|---|---|---|---|
| simulate all 220 placements | {0, 1, 5} | 1 (exact) | 4116 s, 41.2 Batteries |
| brute force on the QUBO | {0, 5, 11} | 5 | 1 ms, after 78 model runs (1668 s, 16.7 Batteries) |
| simulated annealing on the QUBO | {0, 5, 11} | 5 | 46 ms |
| QAOA (its most frequent valid sample) | {1, 10, 11} | 202 | 3.4 s, 0.03 Batteries |

- **The pairwise model is a poor fit here.** Its ranking of the 220 placements is uncorrelated with the simulations (Kendall τ = −0.02). Its best placement happens to be 5th of the 220; the true best is 117th by the model.
- **QAOA did not find the model's best placement** at p = 1–3 with either mixer: over ten runs its pick ranked between 18th and 211th.
- **The grid:** 29 of the placements simulated again on n = 32 nearly keep their order (Kendall τ = 0.95) and the same best; J itself changes by up to 9 %.
- The first run takes about 97 minutes; a rerun with other QAOA settings takes 3–33 s, because every simulation comes from the point cache.

## Limits
- 2D, laminar, steady natural convection only (Boussinesq), as in the heated-cavity template.
- The pairwise model omits three-body effects; `model_error` measures them.
- Twelve qubits and small p: QAOA is not guaranteed to find the best placement, and here it is cheaper and exact to search.
