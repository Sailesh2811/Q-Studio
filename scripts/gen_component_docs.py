"""The component pages (docs/components/<id>.md) and the catalog (docs/components/CATALOG.md), from the manifests.

Run:    uv run python scripts/gen_component_docs.py
Check:  uv run python scripts/gen_component_docs.py --check   (exit 1 if any page is stale)

Everything factual on a page comes from the component's manifest: parameters, ports, provenance (citations with
the date each was checked at its source), tier, status, the acceptance check and its tolerance, and the limits.
The explanation is in EXPLAIN below: original text, written for Studio; no book or paper text is copied.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "components"

#: id -> (what it solves, how it works). Original explanations; equations in plain text.
EXPLAIN: dict[str, tuple[str, str]] = {
    "simon": (
        "A black box computes f on n-bit strings and promises that f(x) = f(y) exactly when y = x or y = x XOR s, "
        "for a hidden non-zero string s. The task is to find s.",
        "Put the input register in an equal superposition, query f once into a second register, and apply "
        "Hadamards to the input again. Every measured string y satisfies y . s = 0 (mod 2): the interference "
        "cancels every other outcome. About n shots give n - 1 independent equations, and Gaussian elimination "
        "over GF(2) leaves s as the one non-zero solution. The built-in oracle copies x into the second register "
        "and then folds it along s, which makes f two-to-one with exactly that period.",
    ),
    "quantum_counting": (
        "How many of the N = 2^n basis states does an oracle mark? Classical counting needs about N queries.",
        "The Grover iterate G = D O (the oracle's phase flip, then reflection about the uniform state) rotates "
        "by 2 theta in a two-dimensional plane, with sin^2(theta) = M/N. Its eigenvalues there are exp(+2i theta) "
        "and exp(-2i theta). Phase estimation with t counting qubits reads y, and M = N sin^2(pi y / 2^t) "
        "(both eigenvalues give the same value). The iterate includes its exact global sign, because a controlled "
        "G would turn that sign into a relative phase.",
    ),
    "teleportation": (
        "Move an unknown qubit state from a sender to a receiver who share one entangled pair, using only two "
        "classical bits.",
        "The sender entangles her qubit with her half of a Bell pair and measures both in the Bell basis. Each of "
        "the four results leaves the receiver's qubit equal to the original state up to a known Pauli: X if the "
        "second bit is 1, Z if the first is. The corrections are applied with real classical feed-forward "
        "(dynamic circuits). To check itself, the receiver undoes the preparation and measures: every shot "
        "reads 0 exactly when the transfer is perfect.",
    ),
    "superdense_coding": (
        "Send two classical bits by transmitting a single qubit, given a Bell pair shared beforehand.",
        "The sender applies I, X, Z or ZX to her half of the pair, which moves it to one of the four Bell states. "
        "Those are orthogonal, so after receiving that qubit the receiver tells them apart perfectly with a CNOT, "
        "a Hadamard and a measurement of both qubits.",
    ),
    "entanglement_swapping": (
        "Create entanglement between two qubits that never interacted: the basic step of a quantum repeater.",
        "Two Bell pairs (0, 1) and (2, 3). A Bell measurement on the middle qubits 1 and 2 projects the outer "
        "qubits 0 and 3 onto a Bell state determined by the two outcomes; Pauli corrections on qubit 3, applied by "
        "feed-forward, bring it to |Phi+>. To check, the pair is mapped back to |00>.",
    ),
    "swap_test": (
        "Estimate how similar two quantum states are, |<a|b>|^2, without learning either state.",
        "An ancilla in |+> controls a swap of the two registers and is measured in the X basis. "
        "P(0) = (1 + |<a|b>|^2) / 2, so the overlap is 2 P(0) - 1. Identical states always give 0, and "
        "orthogonal ones give 0 or 1 equally often. Each shot is one sample: the error falls as 1/sqrt(shots).",
    ),
    "ghz": (
        "Prepare the n-qubit GHZ state (|0...0> + |1...1>)/sqrt(2), the standard example of multipartite "
        "entanglement and a common benchmark.",
        "A Hadamard on qubit 0 makes (|0> + |1>)/sqrt(2); a chain of CNOTs copies that bit down the register. "
        "Depth grows linearly with n in this form.",
    ),
    "graph_state": (
        "Prepare the stabilizer state of a graph, the resource of measurement-based computing and a family "
        "of benchmark circuits.",
        "Put every qubit in |+>, then apply CZ along every edge (the CZs commute, so their order does not "
        "matter). The state is the unique +1 eigenstate of K_v = X_v times the Z of each neighbour of v, for every "
        "vertex v. The check measures exactly those stabilizers.",
    ),
    "draper_adder": (
        "Add one n-bit register into another, b <- a + b mod 2^n, without extra qubits.",
        "In the Fourier basis, adding a constant is a pure phase: the QFT maps |b> to the sum over y of "
        "exp(2 pi i b y / 2^n)|y>, and adding a multiplies each term by exp(2 pi i a y / 2^n). That phase "
        "factors into one controlled-phase gate for each pair of bits (a_i, y_j) with i + j < n. "
        "QFT, the phases, and the inverse QFT give the sum, with no carry qubits.",
    ),
    "trotter_evolution": (
        "Approximate time evolution exp(-iHt) under a Hamiltonian H = sum_k c_k P_k of weighted Pauli strings, "
        "the core of quantum simulation.",
        "Each exp(-i c P dt) is easy: a basis change to Z, a CNOT ladder, one Rz, and the reverse. Products of these "
        "approximate the full evolution when the terms do not commute. The first-order (Lie–Trotter) formula has "
        "error O(t^2/r) for r steps; the symmetric second-order (Strang) formula O(t^3/r^2); and Suzuki's "
        "fourth-order recursion O(t^5/r^4), at five second-order sub-steps per step. The check measures "
        "exactly these slopes against the exact matrix exponential.",
    ),
    "quantum_walk_cycle": (
        "Simulate a discrete-time quantum walk, the quantum counterpart of a random walk and a building block "
        "of several search algorithms.",
        "A coin qubit is flipped by a Hadamard, then the position (a register of m qubits, a cycle of 2^m sites) "
        "moves +1 or -1 controlled by the coin. Unlike a classical random walk, the amplitudes interfere: the "
        "walk spreads ballistically (standard deviation grows with the number of steps, not its square root). "
        "The symmetric coin start (|0> + i|1>)/sqrt(2) gives a distribution symmetric about the start.",
    ),
    # Tier 2 (library/advanced.py)
    "hhl": (
        "Solve a linear system A x = b for a Hermitian matrix A, producing a quantum state proportional to x rather "
        "than the numbers themselves. It is the standard example of an exponential speed-up that holds only under "
        "strict conditions.",
        "Write |b> in A's eigenbasis as sum_j beta_j |u_j>. Phase estimation of exp(i A t) records each eigenvalue "
        "lambda_j in a clock register, read as a signed number so negative eigenvalues work. A rotation of one flag "
        "qubit, controlled by the clock (a uniformly controlled RY), puts amplitude C / lambda_j on the flag's |1>. "
        "Running phase estimation backwards clears the clock. Keeping only the shots where the flag reads 1 leaves "
        "sum_j beta_j (C / lambda_j)|u_j>, which is A^-1 |b> up to normalisation. Here exp(i A t) is a Trotter "
        "circuit built from A's Pauli decomposition, and |b> is prepared exactly with uniformly controlled rotations.",
    ),
    "block_encoding": (
        "Put a matrix that is not unitary inside a unitary circuit, so that later algorithms (QSVT, qubitisation, "
        "linear solvers) can use it: the top-left block of the circuit's matrix is A / alpha.",
        "LCU: write A = sum_k c_k P_k over Pauli strings. PREP loads sqrt(|c_k| / alpha) into an index register "
        "(alpha = sum_k |c_k|); SELECT applies P_k, with the sign of c_k, when the index holds k; then PREP is "
        "undone. Projecting the index register back onto |0> leaves sum_k (c_k / alpha) P_k = A / alpha. FABLE: "
        "for a real matrix with entries a_ij, Hadamards spread a row register, one uniformly controlled RY over all "
        "(row, column) pairs writes a_ij / max|a| into a rotation qubit's |0> amplitude, a swap exchanges the row and "
        "column registers, and Hadamards finish it, giving A / (2^n max|a|). Its rotations are synthesised by a "
        "Walsh–Gray transform, where small transformed angles can be dropped to shorten the circuit at a bounded cost.",
    ),
    "qsvt": (
        "Apply a polynomial to the singular values of a block-encoded matrix: inverses, filters, sign functions and "
        "Hamiltonian simulation are all instances of this one construction.",
        "Alternate the block encoding U and its inverse, d times, with phase rotations e^{i phi (2 Pi - I)} about "
        "the projector Pi onto the ancillas' |0>. Inside each two-dimensional subspace belonging to one singular "
        "value sigma, U acts as a reflection, so the sequence is a product of 2x2 matrices whose top-left entry is a "
        "degree-d polynomial in sigma of parity d. An extra signal qubit in |+>, which flips the sign of every phase, "
        "keeps only the real part. The phases are found by least squares at Chebyshev nodes, using the same 2x2 model "
        "the circuit implements; the page's check compares the circuit's block with numpy's SVD.",
    ),
    "hamiltonian_phase_estimation": (
        "Find energies of a Hamiltonian given as weighted Pauli strings: the eigenvalues of exp(-iHt) are phases, "
        "and phase estimation reads them.",
        "A Trotter circuit approximates U = exp(-iHt) (identity terms included as an exact phase, which matters once "
        "U is controlled). Phase estimation with t counting qubits applied to an input state returns a phase phi with "
        "probability equal to the input's weight on the matching eigenvector; the energy is E = -2 pi phi / t_evol, "
        "with phi read as a signed number. The automatic time keeps every eigenvalue inside the signed range, using "
        "only the bound sum_k |c_k| from the coefficients.",
    ),
    "qdrift_evolution": (
        "Approximate exp(-iHt) with a cost set by the total weight lambda = sum_k |c_k| of the Hamiltonian, not by "
        "its number of terms: useful when there are many small terms.",
        "Draw N terms at random, each with probability |c_k| / lambda, and apply exp(-i tau P_k) for each draw with "
        "the same step tau = lambda t / N (the sign of c_k folded in). Averaged over the draws, one step reproduces "
        "exp(-iH t / N) to second order, so the averaged evolution is within about 2 lambda^2 t^2 / N of the exact "
        "one. A single circuit is one random draw; observables are averaged over several seeds.",
    ),
    "commuting_evolution": (
        "Evolve exactly under a Hamiltonian whose Pauli terms all commute, such as a diagonal (Ising) Hamiltonian "
        "or a sum of stabilizers.",
        "When the terms commute, exp(-iHt) factors into the product of exp(-i c_k P_k t), in any order and with no "
        "approximation. Each factor is a basis change, a CNOT ladder and one RZ. The node checks that every pair of "
        "terms commutes (two Pauli strings commute when they differ on an even number of non-identity positions) "
        "and refuses otherwise.",
    ),
    "monte_carlo_estimation": (
        "Estimate an expected value E[f(X)] over a discrete distribution with error falling as 1/M in the number of "
        "oracle calls M, against 1/sqrt(M) for classical sampling.",
        "A operator: load sqrt(p(x)) into a register, then rotate an objective qubit so its |1> amplitude is "
        "sqrt(f(x)) (f rescaled to [0, 1]). The probability of the objective being 1 is then exactly E[f]. "
        "Amplitude estimation applies phase estimation to the Grover iterate built from A; only the reflections need "
        "the control, which keeps A itself uncontrolled. The reported interval is the standard bound for canonical "
        "amplitude estimation, which holds with probability at least 8/pi^2.",
    ),
    "partition_function": (
        "Estimate the partition function Z = sum_x exp(-beta E(x)) of a classical Ising model, the normalising "
        "constant behind thermal averages and free energies.",
        "Every energy is at least E_lb = -sum|h_i| - sum|J_ij|, so f(x) = exp(-beta (E(x) - E_lb)) lies in [0, 1]. "
        "Over the uniform distribution, the mean of f is Z exp(beta E_lb) / 2^n, which is estimated with the Monte "
        "Carlo amplitude estimator and scaled back. The interval comes from the same amplitude-estimation bound.",
    ),
    "quantum_bayesian_inference": (
        "Compute posterior probabilities in a Bayesian network of binary variables, given observed evidence.",
        "Each variable is a qubit, in topological order. A rotation of each qubit, controlled by its parents' "
        "values, sets the amplitude of every full assignment to the square root of its probability, so measuring "
        "samples the joint distribution. Rejection sampling keeps the shots that agree with the evidence; the "
        "kept shots are samples of the posterior. Optionally, Grover iterations that reflect about the evidence and "
        "about the prepared state raise the acceptance from P(e) towards 1 without changing the posterior.",
    ),
    "quantum_pca": (
        "Find the principal components of a data set (the eigenvalues and eigenvectors of its covariance) with "
        "phase estimation.",
        "Load the data matrix X as the amplitudes of a two-register state; the reduced state of the feature register "
        "is then rho = X^T X / ||X||^2, the covariance normalised to trace one. Phase estimation of exp(i rho tau) on "
        "the feature register returns each eigenvalue lambda with probability lambda, which is the fraction of "
        "variance its component explains, and leaves the features in that eigenvector. In the original proposal "
        "exp(i rho tau) comes from many copies of rho; this build constructs it from rho's Pauli decomposition, "
        "which is why it is marked experimental.",
    ),
    "qrom": (
        "Load classical data into a quantum register indexed by a quantum address, in superposition: the access "
        "pattern behind block encodings of data and many chemistry algorithms.",
        "For every address l whose entry d_l is non-zero, flip each output bit that is 1 in d_l, controlled on the "
        "address register holding l (X gates select the pattern). Applied to a superposition of addresses, this "
        "gives sum_l a_l |l>|d_l> exactly. The State Prep node's rotations mode builds arbitrary amplitudes as "
        "uniformly controlled RY and RZ rotations, a pure gate circuit that can be inverted and controlled.",
    ),
    "variational_time_evolution": (
        "Follow imaginary-time evolution (towards the ground state) or real-time evolution of a state that stays "
        "inside a fixed parameterised circuit.",
        "McLachlan's principle chooses the parameter velocity that keeps the circuit's state as close as possible to "
        "the true evolution: solve g theta_dot = V, with g the quantum geometric metric and V the force. Here g is "
        "measured from fidelities between shifted circuits (second-order parameter shifts), V for imaginary time "
        "from energy gradients, and V for real time from one Hadamard test per parameter. Steps use Heun's method. "
        "p-VQD instead fits, at every step, the new parameters that maximise the overlap with the old state evolved "
        "by one Trotter step, measured on a compute-uncompute circuit.",
    ),
    "adapt_vqe": (
        "Find a ground-state energy with an ansatz grown to suit the problem, instead of a fixed circuit chosen in "
        "advance.",
        "Start from a reference basis state. In each round, measure the energy gradient of every operator in a pool "
        "of Pauli generators (two energy evaluations each, by the parameter shift), append the one with the largest "
        "gradient as exp(-i theta P / 2), and re-optimise all parameters. Stop when every gradient is below the "
        "tolerance. The default pool holds the single-qubit Y and two-qubit strings with one Y, which keep real "
        "states real.",
    ),
    "durr_hoyer_minimum": (
        "Find the position of the smallest value in an unsorted table of N entries with about sqrt(N) oracle "
        "calls, against N classically.",
        "Pick a random threshold index y. Repeatedly run Grover search for the entries smaller than f(y), with a "
        "random number of iterations from a range that grows by 6/5 after each failure (the exponential search of "
        "Boyer, Brassard, Høyer and Tapp, which needs no count of the marked entries). When the measured index is "
        "better, it becomes the new threshold. Dürr and Høyer show the minimum is found with probability at least "
        "1/2 within 22.5 sqrt(N) + 1.4 log2(N)^2 calls; the output reports the query count and the history.",
    ),
    "adiabatic_evolution": (
        "Look for the ground state of an Ising problem by slowly changing the Hamiltonian, and measure how often "
        "the slow change succeeds.",
        "Start in |+...+>, the ground state of -sum X_i, and evolve under H(s) = -(1 - s) sum X_i + s H_P while "
        "s grows from 0 to 1 over a time T. If T is long compared with 1/gap^2, the state follows the instantaneous "
        "ground state and ends in a ground state of H_P. The circuit splits T into slices with a second-order "
        "product formula at each slice's midpoint. Running several values of T gives the success curve.",
    ),
    "qpe": (
        "Find the eigenphase phi of a unitary U, U|u> = exp(2 pi i phi)|u>, to t binary digits, given a register "
        "holding the eigenvector |u>.",
        "Textbook mode: t counting qubits in superposition each control U^(2^j), which writes phi into their "
        "relative phases; an inverse QFT turns those phases into the binary digits of phi. Iterative mode reads "
        "the same digits one at a time with a single ancilla, least significant first. In round k the ancilla "
        "controls U^(2^(k-1)), which leaves the phase 2 pi times 0.phi_k phi_(k+1)...; the digits already "
        "measured are known, so a phase gate conditioned on them (feed-forward) removes their share, and a "
        "Hadamard then turns the remaining half turn or zero into the bit phi_k. The ancilla is measured, reset "
        "and reused. Both modes write the digits to the same register in the same order, so their outputs read "
        "alike. Exact for phases with t binary digits; otherwise the most likely reading is one of the two "
        "nearest t-digit values.",
    ),
    "amplitude_amplification": (
        "Boost the probability of the good outcomes of any state preparation A, not only of a uniform "
        "superposition: the generalisation of Grover search.",
        "Write A|0> as sin(theta)|good> + cos(theta)|bad>. The iterate Q = A S_0 A^dagger S_chi first flips the "
        "sign of the good part (the oracle S_chi), then reflects about A|0> (A^dagger, a reflection about "
        "|0...0>, and A). The two reflections make a rotation by 2 theta in the plane of |good> and |bad>, so "
        "after k iterates the good probability is sin^2((2k + 1) theta). Choosing k near pi/(4 theta) - 1/2 "
        "brings it close to 1; going further rotates past the target. The good states come from the oracle slot, "
        "or are those with chosen qubits all at 1.",
    ),
    "amplitude_estimation_qpe_free": (
        "Estimate the probability a = sin^2(theta) that a state preparation A yields a good outcome, with fewer "
        "qubits and shallower circuits than phase-estimation-based amplitude estimation, and with a confidence "
        "interval.",
        "All three methods run the circuits Q^k A|0> for a few powers k and measure the good flag, whose "
        "probability is sin^2((2k + 1) theta): larger k makes that probability swing faster with theta, which "
        "sharpens the estimate, but repeats theta's ambiguity. Iterative AE keeps an interval for theta and picks"
        " each next k as large as the interval allows while the angle (4k + 2) theta stays in one known "
        "half-turn, so the measured frequency inverts uniquely; a binomial confidence interval then narrows "
        "theta. Maximum-likelihood AE uses a fixed schedule k = 0, 1, 2, 4, ... and maximises the joint "
        "likelihood of all the counts; its interval comes from the Fisher information. Faster AE doubles k each "
        "round and inverts the cosine directly while that is unambiguous; once it could wrap, it adds a second "
        "circuit per round whose result reveals which half-turn the angle is in. The node reports the estimate, "
        "the interval, the circuits run and the number of oracle calls (applications of Q, summed over shots).",
    ),
    "iqp_embedding": (
        "Turn a feature vector x into a quantum state whose overlaps are believed hard to compute classically, "
        "for quantum kernels and classifiers.",
        "Each layer puts every qubit in |+> with a Hadamard, rotates qubit i about Z by x_i, and then couples "
        "pairs with exp(-i x_i x_j Z_i Z_j / 2). All the rotations are diagonal, so the layer is an instantaneous"
        " quantum polynomial (IQP) circuit sandwiched by Hadamards; repeating it makes the map more expressive. "
        "The products x_i x_j are not affine in x, so they enter as a second symbol (xp) that every Studio model "
        "computes from the row.",
    ),
    "qaoa_embedding": (
        "Encode features with a trainable circuit, so the embedding itself can be learned (for instance to "
        "separate classes in Hilbert space) rather than fixed in advance.",
        "Layers alternate a feature part, RX(x_i) on the qubits that carry features (H on any others), with a "
        "trainable part shaped like a QAOA cost and mixer: ZZ couplings around a ring (one coupling for two "
        "qubits) and single-qubit local fields. The feature part is applied once more at the end. With the "
        "weights left free they are trained like an ansatz; set them to use the embedding as a fixed map.",
    ),
    "pauli_feature_map": (
        "A configurable family of feature maps: choose which Pauli interactions encode the data, from the simple "
        "Z map to the ZZ map of Havlíček et al. and mixed words such as XY.",
        "After a Hadamard layer, each Pauli word P on a qubit or a pair is applied as exp(-i alpha phi P / 2), "
        "with phi = x_i for one qubit and (pi - x_i)(pi - x_j) for a pair. Each term is a basis change into Z, a "
        "CNOT ladder, one Z rotation by the data-dependent angle, and the reverse. The whole block repeats reps "
        "times. With the word list ['Z'] it is the Z feature map; with ['Z', 'ZZ'] the ZZ feature map.",
    ),
    "state_prep": (
        "Put a register into a chosen starting state: all zeros, the uniform superposition, one basis state, or a"
        " given real amplitude vector (amplitude encoding).",
        "Zero does nothing; uniform applies a Hadamard to each qubit; basis flips the qubits that should read 1. "
        "Amplitude mode pads the vector to 2^n entries if asked, normalises it, and prepares exactly that state "
        "with a state-preparation circuit (uniformly controlled rotations): 2^n numbers fit in n qubits, but the "
        "circuit needs on the order of 2^n gates, which is the usual price of loading arbitrary data.",
    ),
    "integer_comparator": (
        "Mark whether the number held in a register is at least (or below) a fixed value, the building block of "
        "thresholds in option pricing and of oracles that test inequalities.",
        "x >= v holds exactly when x equals v, or when, reading from the top bit down, x first differs from v at "
        "a bit where x has 1 and v has 0. Those cases exclude each other, so the target is flipped once for each "
        "with one multi-controlled X whose controls require the matching bit values. No work qubits are used; the"
        " price is multi-controlled gates, which grow when compiled to one- and two-qubit gates.",
    ),
    "phase_adder": (
        "Add a known integer k to a quantum register, x <- x + k mod 2^n, without carry qubits.",
        "In the Fourier basis an integer becomes a set of phases: the QFT maps |x> to a sum over y of exp(2 pi i "
        "x y / 2^n)|y>. Adding k multiplies each term by exp(2 pi i k y / 2^n), which factors into one phase gate"
        " per qubit of y. A QFT, n phase gates and an inverse QFT therefore add the constant; negative k "
        "subtracts.",
    ),
    "qft_multiplier": (
        "Multiply two quantum registers, accumulating a times b into a third register, as needed in arithmetic "
        "oracles.",
        "The product a b is the sum of 2^(i+j) over the pairs of set bits a_i and b_j. In the Fourier basis of "
        "the result register each such term is a phase, so for every pair (a_i, b_j) and every result qubit a "
        "phase gate controlled by both a_i and b_j adds 2^(i+j); the inverse QFT then reads out r + a b mod 2^m. "
        "With m = 2n the full product fits.",
    ),
    "hilbert_schmidt_test": (
        "Measure how close two unitaries are as gates, |Tr(V^dagger U)|^2 / d^2, which is 1 exactly when they "
        "agree up to a global phase: the cost function of variational compiling.",
        "Two n-qubit registers are paired into maximally entangled states. U acts on the first register and the "
        "complex conjugate of V on the second; undoing the entangling and measuring gives all zeros with "
        "probability |Tr(V^dagger U)|^2 / d^2. Studio builds the conjugate of V gate by gate (for example, the "
        "angles of X and Z rotations change sign), so V must be a circuit.",
    ),
    "state_fidelity": (
        "Estimate the overlap |<b|a>|^2 of two states that you can prepare, A|0> and B|0>, as used by fidelity "
        "kernels and state-learning tasks.",
        "Prepare a with A, then run B backwards (B^dagger). If the states are equal the register returns to "
        "|0...0>; in general the probability of reading all zeros is exactly |<b|a>|^2. It needs only one copy of"
        " the register, unlike the swap test, but it needs B as a circuit.",
    ),
    "benchmark_circuit": (
        "Standard circuit families used to benchmark devices and to probe classical simulability: quantum-volume "
        "model circuits, IQP circuits, the hidden linear function circuit and Fourier checking.",
        "Quantum volume: each of n layers permutes the qubits at random and applies a random two-qubit unitary "
        "(drawn uniformly) to each neighbouring pair; ideal outputs above the median probability, the heavy "
        "outputs, carry most of the weight, and a device passes when it hits them often enough. IQP: Hadamards "
        "around a diagonal of controlled phases. Hidden linear function: Hadamards around CZ gates on a graph's "
        "edges and S on marked vertices; every output solves a linear problem hidden in the graph's quadratic "
        "form, which shallow classical circuits cannot. Fourier checking: two +-1 functions f and g as phase "
        "oracles between Hadamard layers; P(0...0) measures how well g correlates with the Fourier transform of "
        "f.",
    ),
    "vqd": (
        "Find not only the lowest energy of a Hamiltonian but the next few as well (excited states), for spectra,"
        " band gaps and photochemistry.",
        "Run VQE once for the ground state. For each further state, minimise the energy plus a penalty beta times"
        " the squared overlap with every state already found. If beta exceeds the gap to the state sought, the "
        "lowest point of the penalised landscape is the next eigenstate, because overlapping an earlier state "
        "costs more than it saves. Overlaps are measured by compute-uncompute: the trial circuit, then the "
        "inverse of an earlier state's circuit, and the probability of returning to all zeros. Each state is "
        "optimised from a few seeded starts and the best is kept.",
    ),
    "qaoa_problem": (
        "Approximate the optimum of a combinatorial problem (MaxCut, maximum satisfiability, a small "
        "travelling-salesman tour, or any QUBO) with the quantum approximate optimisation algorithm, and try "
        "mixers beyond the standard one.",
        "Each problem builder writes its objective as a diagonal Hamiltonian over Z operators: a cut edge, an "
        "unsatisfied clause (the product of one projector per literal) or a QUBO term with x = (1 - Z)/2. The TSP"
        " builder fixes the first city, uses one qubit per (city, step) and adds a penalty for any assignment "
        "that is not a tour. The circuit alternates the cost evolution exp(-i gamma C) with a mixer exp(-i beta "
        "B): the X mixer explores every bitstring; the XY mixer and custom mixers given as Pauli terms can keep a"
        " constraint such as the number of ones, when started from a state that meets it. The angles are "
        "optimised against the measured cost and the final circuit is sampled; the node reports the best sample.",
    ),
    "chemistry_ansatz": (
        "Trial states for molecular ground and excited states that respect the physics: they keep the number of "
        "electrons, and start from the Hartree–Fock state.",
        "UCCSD applies the exponential of every spin-conserving single and double excitation (minus its adjoint);"
        " under the Jordan–Wigner mapping each becomes two or eight commuting Pauli exponentials, built from "
        "basis changes, CNOT ladders and a Z rotation. The all-singles-and-doubles ansatz uses Givens rotations "
        "instead, which mix only the two (or two pairs of) orbitals involved. The excitation-preserving ansatz "
        "alternates single-qubit Z rotations with XX + YY rotations on every pair, which also conserve the number"
        " of ones. The molecular Hamiltonian itself is computed where it is needed, for instance with PennyLane's"
        " qchem module, and VQE or VQD then optimise the angles.",
    ),
    "quantum_kernel": (
        "Compute the similarity matrix of a dataset under a quantum feature map, the input of kernel methods such"
        " as support-vector machines.",
        "Each entry K(x, y) = |<phi(y)|phi(x)>|^2 is estimated by running the feature map for x, then the inverse"
        " map for y, and counting how often the register returns to all zeros. The true matrix is a Gram matrix "
        "of states, so it is symmetric with ones on the diagonal and has no negative eigenvalues. Shot noise can "
        "break the last property slightly; enforce_psd replaces the estimate by the nearest positive semidefinite"
        " matrix by clipping negative eigenvalues to zero.",
    ),
    "trainable_kernel": (
        "Adapt a quantum kernel to the data instead of fixing it in advance, so that points of the same class "
        "look similar and points of different classes do not.",
        "The feature map has trainable angles next to the data. Kernel-target alignment measures how well the "
        "kernel matrix matches the ideal one built from the labels (the normalised inner product of K with y "
        "y^T). The node computes the kernel of a subsample of the training rows exactly, adjusts the angles to "
        "raise the alignment, then freezes them: the trained map is an ordinary fidelity kernel, on which a "
        "support-vector machine is fitted. The default map re-uploads the features in two layers with trainable "
        "rotations and CZ couplings between them.",
    ),
    "pegasos_qsvc": (
        "Train a support-vector classifier on a quantum kernel without solving a quadratic program, by cheap "
        "randomised steps.",
        "Pegasos keeps a count alpha_i for each training row. At step t it picks a row at random and asks whether"
        " the current decision value, a weighted sum of kernel entries scaled by C / t, classifies it with a "
        "margin of at least 1; if not, that row's count goes up by one. The rows with non-zero counts are the "
        "support vectors, and the classifier is the sign of sum_j alpha_j y_j K(x_j, x). The quantum kernel "
        "enters only through its entries, estimated as for the fidelity kernel.",
    ),
    "qnn_classifier": (
        "Classify data with a parameterised quantum circuit whose outputs are read either as expectation values "
        "or as measured probabilities, the two standard kinds of quantum neural network.",
        "A feature map loads the row, a trainable ansatz follows. In estimator mode the score of class c is the "
        "expectation <Z_c> of qubit c, turned into probabilities by a softmax of -scale <Z_c>. In sampler mode "
        "the circuit's output distribution over bitstrings is folded into classes (bitstring b goes to class b "
        "mod C). Training minimises the cross-entropy over the training rows. Because the outputs are expectation"
        " values, their exact derivatives follow from the parameter-shift rule: two evaluations at theta plus and"
        " minus pi/2 per parameter. The node checks that rule against central finite differences on its own "
        "circuit.",
    ),
    "qnn_regressor": (
        "Predict a continuous value, such as a measurement or a price, with a variational quantum circuit (a "
        "variational quantum regressor).",
        "The row is encoded by a feature map and processed by a trainable ansatz; the prediction is read from one"
        " qubit's expectation <Z>, which lies in [-1, 1] and is mapped linearly onto the target's training range."
        " The angles minimise the mean squared error on the training rows. Because <Z> is bounded, predictions "
        "saturate at the ends of the training range.",
    ),
}


def esc(text: str) -> str:
    """Prose for VitePress: a bra like <a| or <Phi would parse as an HTML tag."""
    return text.replace("<", "&lt;")


def manifests() -> list[dict[str, Any]]:
    out = []
    for p in sorted((ROOT / "backend" / "qstudio_nodes" / "qstudio_nodes" / "manifests").glob("*.json")):
        m = json.loads(p.read_text(encoding="utf-8"))
        if m.get("provenance"):
            out.append(m)
    return out


def cite(c: dict[str, Any]) -> str:
    links = []
    if c.get("doi"):
        links.append(f"[doi:{c['doi']}](https://doi.org/{c['doi']})")
    if c.get("arxiv"):
        links.append(f"[arXiv:{c['arxiv']}](https://arxiv.org/abs/{c['arxiv']})")
    if c.get("url"):
        links.append(f"<{c['url']}>")
    checked = f" (checked at the source {c['verified_on']})" if c.get("verified_on") else ""
    return f"- {esc(c['text'])}. {' · '.join(links)}{checked}"


def page(m: dict[str, Any]) -> str:
    p = m["provenance"]
    what, how = EXPLAIN[m["id"]]
    status = "Verified when its check passes in CI" if p["status"] == "verified" else f"Experimental: {p.get('experimental_reason', '')}"
    rows = []
    for name, spec in (m["params"].get("properties") or {}).items():
        rng = ""
        if "minimum" in spec or "maximum" in spec:
            rng = f"{spec.get('minimum', '')}–{spec.get('maximum', '')}"
        elif "enum" in spec:
            rng = ", ".join(str(v) for v in spec["enum"])
        rows.append(f"| `{name}` | {spec.get('type', '')} | {rng} | `{json.dumps(spec.get('default'))}` | {esc(spec.get('description', ''))} |")
    ports_in = ", ".join(f"`{x['name']}` ({x['kind']})" for x in m["inputs"]) or "none (self-contained)"
    ports_out = ", ".join(f"`{x['name']}` ({x['kind']})" for x in m["outputs"])
    example = {"nodes": [{"id": "c", "type": m["id"], "params": {k: v.get("default") for k, v in (m["params"].get("properties") or {}).items() if "default" in v}}], "edges": []}
    return "\n".join(
        [
            f"# {m['label']}",
            "",
            f"<!-- Generated by scripts/gen_component_docs.py from manifests/{m['id']}.json. Do not edit. -->",
            "",
            f"**Node** `{m['id']}` · {m['node_type'].replace('_', ' ')} · Tier {p['tier']} · {status}",
            "",
            "## What it solves",
            "",
            esc(what),
            "",
            "## How it works",
            "",
            esc(how),
            "",
            "## Limits",
            "",
            esc(p.get("limits", "")),
            "",
            "## Parameters",
            "",
            "| Name | Type | Range | Default | Meaning |",
            "|---|---|---|---|---|",
            *rows,
            "",
            f"Inputs: {ports_in}. Outputs: {ports_out}.",
            "",
            "## Example workflow",
            "",
            "```json",
            json.dumps(example, indent=2),
            "```",
            "",
            "## Verification",
            "",
            f"Check `{p['check']}` in `tests/acceptance/test_components.py`: {esc(p.get('tolerance', ''))}."
            + (f" Independent reference: {p['reference']}." if p.get("reference") else ""),
            "",
            "## Sources",
            "",
            *[cite(c) for c in p["citations"]],
            "",
        ]
    )


def catalog(ms: list[dict[str, Any]]) -> str:
    lines = [
        "# Component catalog",
        "",
        "<!-- Generated by scripts/gen_component_docs.py. Do not edit. -->",
        "",
        "Components added in Phase 2.2 (Part C). Each is verified against an analytic result, an exact simulation or",
        "an independent implementation by `tests/acceptance/test_components.py`. Studio shows the **Verified** mark",
        "only for a component whose check passed in CI against its current manifest (`component-verification.json`).",
        "Sources were checked at their origin.",
        "",
        "| Component | Type | Tier | Status | Check | Sources |",
        "|---|---|---|---|---|---|",
    ]
    for m in ms:
        p = m["provenance"]
        status = "verified (acceptance tests)" if p["status"] == "verified" else f"experimental: {p.get('experimental_reason', '')}"
        srcs = "; ".join(c["text"].split(",")[0] for c in p["citations"])
        lines.append(f"| [{m['label']}]({m['id']}.md) | {m['node_type'].replace('_', ' ')} | {p['tier']} | {status} | `{p['check']}` | {srcs} |")
    return "\n".join(lines) + "\n"


def render() -> dict[Path, str]:
    ms = manifests()
    missing = [m["id"] for m in ms if m["id"] not in EXPLAIN]
    if missing:
        raise SystemExit(f"no explanation in scripts/gen_component_docs.py for: {', '.join(missing)}")
    out = {OUT / f"{m['id']}.md": page(m) for m in ms}
    out[OUT / "CATALOG.md"] = catalog(ms)
    return out


def main(argv: list[str]) -> int:
    files = render()
    if "--check" in argv:
        stale = [p for p, t in files.items() if not p.exists() or p.read_text(encoding="utf-8") != t]
        for p in stale:
            print(f"stale: {p.relative_to(ROOT)} (run: uv run python scripts/gen_component_docs.py)")
        return 1 if stale else 0
    for p, t in files.items():
        p.write_text(t, encoding="utf-8")
    print(f"wrote {len(files)} pages")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
