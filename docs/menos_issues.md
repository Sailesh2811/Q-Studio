# MENOS: issues found while integrating

Found while making MENOS 1.2.0 (`menos[qiskit]==1.2.0`, PyPI, Linux x86-64, Python 3.12, Qiskit 2.5.2) the platform's default simulator. Each item has a minimal reproduction and what the platform does about it. MENOS itself is not patched in this repository.

| # | issue | severity | platform workaround |
|---|---|---|---|
| 1 | `twine` is declared as a runtime dependency | low | none needed; it is installed but unused |
| 2 | the docs say there is no SamplerV2, but `MENOSSampler` exists and works | docs | the platform uses it where useful |
| 3 | an all-identity observable fails with an unclear internal message | low | ⟨I…I⟩ = 1 is answered without running |
| 4 | `explain()` prints `candidate 0strategy=…`, with no space after the index | low | the parser tolerates both forms |
| 5 | reset gives a misleading "Try transpile(qc, backend) first" hint | low | reset is detected before MENOS is called |
| 6 | a dense candidate on 60 qubits is rejected with an integer-overflow text instead of a byte count | low | shown verbatim |
| 7 | the first call in a process takes ~0.5 s of setup | info | workers warm MENOS at start |
| 8 | a CUDA build without a visible GPU says the build "has no CUDA support" | low | the GPU image checks for `libcudart` instead |

## 1. `twine` is a runtime dependency

```console
$ curl -s https://pypi.org/pypi/menos/1.2.0/json | jq -r '.info.requires_dist[]' | head -2
numpy
twine>=7.0.0
```

`pip install "menos[qiskit]"` installs twine and its dependencies:
- `readme-renderer`
- `requests-toolbelt`
- `rfc3986`
- `secretstorage`
- …

Twine is a publishing tool, so it belongs in a dev or build dependency group, not in `requires_dist`.

## 2. SamplerV2 exists, but the Limitations page says it doesn't
The *Reference → Limitations* page says "No SamplerV2 primitive and no provider class", and *Compatibility* lists `BaseSamplerV2: No`. Yet:

```python
from menos.qiskit import MENOSSampler
from qiskit import QuantumCircuit
qc = QuantumCircuit(2); qc.h(0); qc.cx(0, 1); qc.measure_all()
MENOSSampler().run([qc], shots=500).result()[0].data.meas.get_counts()   # {'00': 248, '11': 252}
```

## 3. An all-identity observable fails with an internal message
The limitation itself is documented: "An observable whose terms are all the identity raises InternalError". The message, though, doesn't say what is wrong:

```python
import menos
from menos.qiskit.convert import convert_circuit
from menos.qiskit._observable_convert import convert_observable
from qiskit import QuantumCircuit
from qiskit.quantum_info import SparsePauliOp
qc = QuantumCircuit(2); qc.h(0); qc.cx(0, 1)
o = menos.RunOptions(); o.expectation = convert_observable(SparsePauliOp("II"), 2)
menos.run(convert_circuit(qc), o)
# InternalError: Tableau: num_qubits must be at least 1
```

Hamiltonians routinely carry a constant term (QAOA MaxCut is `Σ w/2 (ZᵢZⱼ − 1)`). Two fixes would help: returning the trivial value, or at least naming the cause.

## 4. `explain()` runs the candidate index into the first key

```text
candidate 0strategy=direct_dense feasible=false winner=false reason="…"
candidate 1strategy=direct_stabilizer feasible=true …
```

There is no separator after the index, so a `key=value` reader sees the key as `0strategy`. A space (or `index=0`) would make the report parseable without special-casing. A structured plan API would be better still; the Limitations page notes there isn't one.

## 5. Reset: the hint suggests transpiling, which can't help

```python
from menos.qiskit import MENOSBackend
from qiskit import QuantumCircuit
qc = QuantumCircuit(1, 1); qc.h(0); qc.measure(0, 0); qc.reset(0); qc.measure(0, 0)
MENOSBackend().run(qc, shots=10).result()
# UnsupportedFeatureError: operation 2 (reset): not a MENOS-supported named gate and has no
# matrix representation; unsupported. Try transpile(qc, backend) first.
```

Reset and mid-circuit measurement are unsupported by design, so transpiling can't remove them. Saying "reset is not supported (MENOS needs terminal measurements)" would avoid the detour.

## 6. Dense infeasibility on 60 qubits is reported as an integer overflow

```python
# a 60-qubit circuit with counts requested (see bench/state/menos_probe.py, "brickwork-60")
candidate 0strategy=direct_dense feasible=false winner=false reason="checked_add: 17293822569102704640 + 2305843009213693952 overflows uint64_t"
```

On 50 qubits the same candidate gives a readable reason: "direct dense simulation requires 18014398509481984 bytes, budget is …". On 60 qubits the byte count itself overflows, and the arithmetic error surfaces instead. Something like "requires more than 2⁶⁴ bytes" would read the same way as the smaller case.

## 7. First-call setup cost
In a fresh process, the first `menos.run` of GHZ-50 took **0.57 s** of wall time against **0.3 ms** of execution (`bench/state/results/menos_probe.json`). The documented automatic calibration accounts for it.

It isn't a bug. But a service that starts many short-lived processes pays this on every start, so a documented way to calibrate ahead of time (or to persist calibration) would help.

**Platform workaround:** `qstudio_exec.menos_backend.warm()` runs once when a worker starts.

## 8. A CUDA build with no visible GPU says it was built without CUDA
The image is `deploy/worker-gpu.Dockerfile`: MENOS built from commit `bd7d17a` with `-DMENOS_ENABLE_CUDA=ON -DCMAKE_CUDA_ARCHITECTURES=86`. Its extension links the CUDA runtime:

```console
$ ldd …/menos/_core.cpython-312-x86_64-linux-gnu.so | grep cuda
libcudart.so.12 => /usr/local/cuda/targets/x86_64-linux/lib/libcudart.so.12
```

Started without GPU access (no NVIDIA container runtime on the host), it does this:

```python
o = menos.RunOptions(); o.shots = 10; o.backend = menos.Backend.Cuda
menos.run(circuit, o)
# UnsupportedFeatureError: backend=cuda was requested, but this build of MENOS has no CUDA support
```

The build does have CUDA; it's the device that's missing. Telling the two apart ("no CUDA device is visible" vs "built without CUDA") would save a rebuild when debugging a container setup.

## 9. `run_batch` results depend on a circuit's position in the batch
With one `RunOptions` (`seed=7`, `shots=1000`) and three different 3-qubit circuits:

```python
b  = menos.run_batch(cs, o)                 # reproducible: the same list gives the same counts
r  = menos.run_batch(cs[::-1], o)[::-1]     # same circuits, reversed order
b1 = [menos.run_batch([c], o)[0] for c in cs]
s  = [menos.run(c, o) for c in cs]

[x.counts == y.counts for x, y in zip(b, r)]    # [False, True, False]
[x.counts == y.counts for x, y in zip(b, b1)]   # [True, False, False]
[x.counts == y.counts for x, y in zip(b, s)]    # [False, False, False]
```

So a circuit's counts depend on which other circuits share its batch and where it sits in it. A batch of one also differs from `run()` with the same seed. Nothing in the docs says how per-circuit seeds are derived.

This matters for anything that caches per circuit. A parameter-sweep point cached from one batch would not equal the same point recomputed in another. Separately, `run_batch` was not faster here: 200 runs of one 6-qubit circuit took **0.111 s** batched and **0.098 s** as single `run` calls (one measurement on this laptop).

**Platform workaround:** sweeps run each point with `menos.run` and the run's own seed. A point then gives exactly what a single run with those values gives, and the per-point cache is consistent. A documented per-circuit seed (for example `seed + index`, or a `seeds` list) would make `run_batch` usable for this.
