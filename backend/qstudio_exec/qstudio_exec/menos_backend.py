"""MENOS: the platform's default simulator (``pip install "menos[qiskit]"``, Apache-2.0).

MENOS plans each job: it analyses the circuit, estimates what each engine
(dense, stabilizer, Pauli propagation, MPS, tensor network, cutting) would
cost, runs the cheapest feasible one, and explains the choice. This backend
runs a compiled stage through MENOS's native API (``menos.run``), which is
where time and memory budgets live, and records the plan with the result.

What MENOS does not take, this backend hands to Aer and says so: reset,
mid-circuit measurement and classical control (MENOS needs terminal
measurements), and noise models (MENOS's noise path pins another Aer). The
stage then records ``engine: "aer"`` and the reason, and the run log gets an
``engine_fallback`` event. Unitary gates wider than five qubits never reach
MENOS: the compile basis decomposes them.
"""

from __future__ import annotations

import os
import qstudio_config
import re
import threading
import time
from functools import lru_cache
from typing import Any

import numpy as np
from qiskit import QuantumCircuit
from qiskit.circuit import ControlFlowOp
from qiskit.quantum_info import SparsePauliOp

from qstudio_build import TargetSpec
from qstudio_compile import Artifact, CompileOptions

from .aer import AerShots, AerStatevector, bind
from .base import ConditionSet, RawResult

#: Gates MENOS runs natively (its Opcode set), plus what the platform measures with.
MENOS_BASIS = ("x", "y", "z", "h", "s", "sdg", "t", "tdg", "sx", "sxdg", "rx", "ry", "rz", "p", "u", "cx", "cz", "swap", "cp", "ccx", "measure", "reset")

_KV = re.compile(r'(\w+)=("(?:[^"\\]|\\.)*"|\S+)')


def _value(raw: str) -> Any:
    if raw.startswith('"'):
        return raw[1:-1].replace('\\"', '"')
    if raw in ("true", "false"):
        return raw == "true"
    try:
        return int(raw)
    except ValueError:
        try:
            return float(raw)
        except ValueError:
            return raw


def parse_plan(report: str) -> dict[str, Any]:
    """MENOS's ``explain()`` report as data: candidates, the winner, estimated vs actual.

    The report is text (MENOS has no structured plan API); unknown lines are
    kept verbatim in ``report`` so nothing it says is lost.
    """
    plan: dict[str, Any] = {"candidates": [], "strategy": None, "exact": None, "estimated": {}, "actual": {}, "regions": [], "report": report}
    for line in report.splitlines():
        head = line.split(" ", 1)[0]
        if line.startswith("candidate"):
            # MENOS 1.2.0 prints "candidate 0strategy=…" (no space after the index).
            line = re.sub(r"^candidate\s*(\d+)\s*", r"candidate \1 ", line)
            plan["candidates"].append({k: _value(v) for k, v in _KV.findall(line)})
        elif head == "strategy":
            parts = line.split()
            plan["strategy"] = parts[1] if len(parts) > 1 else None
            plan["exact"] = "(exact)" in line
        elif head == "estimated":
            plan["estimated"] = {k: _value(v) for k, v in _KV.findall(line)}
        elif head == "actual":
            plan["actual"] = {k: _value(v) for k, v in _KV.findall(line)}
        elif head == "region":
            plan["regions"].append({k: _value(v) for k, v in _KV.findall(line)})
        elif head == "circuit":
            plan["circuit"] = {k: _value(v) for k, v in _KV.findall(line)}
    winner = next((c for c in plan["candidates"] if c.get("winner")), None)
    plan["engine"] = (plan["regions"][0].get("engine") if plan["regions"] else None) or (winner or {}).get("strategy")
    return plan


def unsupported(circuit: QuantumCircuit) -> str | None:
    """Why MENOS cannot run this circuit (None if it can)."""
    measured: set[Any] = set()
    for inst in circuit.data:
        op = inst.operation
        if isinstance(op, ControlFlowOp) or getattr(op, "condition", None) is not None:
            return "it uses classical control (if/while on measured bits); MENOS runs only static circuits"
        if op.name == "reset":
            return "it resets a qubit; MENOS supports only terminal measurements, no reset"
        if op.name == "barrier":
            continue
        if op.name == "measure":
            measured.update(inst.qubits)
            continue
        if measured & set(inst.qubits):
            return "it measures a qubit and then keeps using it (mid-circuit measurement); MENOS needs every measurement at the end"
    return None


@lru_cache(maxsize=1)
def max_threads() -> int:
    """Threads for MENOS: QSTUDIO_MENOS_THREADS, else this container's CPU quota, else the CPU count."""
    if qstudio_config.environ.get("QSTUDIO_MENOS_THREADS"):
        return max(1, int(qstudio_config.environ["QSTUDIO_MENOS_THREADS"]))
    try:
        quota, period = open("/sys/fs/cgroup/cpu.max").read().split()[:2]
        if quota != "max":
            return max(1, int(int(quota) / int(period)))
    except (OSError, ValueError):
        pass
    return max(1, os.cpu_count() or 1)


_warm = threading.Event()


def state_fidelity(a: QuantumCircuit, b: QuantumCircuit) -> float:
    """|⟨a|b⟩|² of the two circuits' output states from |0…0⟩ (final measurements removed), simulated exactly on MENOS."""
    sa, sb = statevector(a), statevector(b)
    return float(abs(np.vdot(sa, sb)) ** 2)


def statevector(qc: QuantumCircuit) -> np.ndarray:
    """The circuit's output state from |0…0⟩ (final measurements removed), simulated exactly on MENOS."""
    import menos
    from menos.qiskit.convert import convert_circuit
    from qiskit import transpile

    body = transpile(qc.remove_final_measurements(inplace=False), basis_gates=list(MENOS_BASIS), optimization_level=0)
    o = menos.RunOptions()
    o.want_statevector = True
    warm()
    return np.asarray(menos.run(convert_circuit(body), o).statevector)


def warm() -> None:
    """MENOS calibrates on first use (~0.5 s here): workers pay it at start, not on a user's run."""
    if _warm.is_set():
        return
    import menos

    c = menos.Circuit(1, 1)
    c.append(menos.Opcode.H, [0])
    c.append_measure(0, 0)
    o = menos.RunOptions()
    o.shots = 1
    menos.run(c, o)
    _warm.set()


def budgets(conditions: ConditionSet) -> tuple[float, int]:
    """(time s, memory MB) for a run: its own, else this host's (an instance's size sets them); 0 = none."""
    time_budget = conditions.time_budget_seconds or float(qstudio_config.environ.get("QSTUDIO_MENOS_TIME_BUDGET_S") or 0)
    memory_mb = conditions.memory_budget_mb or int(qstudio_config.environ.get("QSTUDIO_MENOS_MEMORY_MB") or 0)
    return float(time_budget), int(memory_mb)


#: Up to this width a multi-term expectation reads every term from one simulated state (16·2ⁿ bytes).
STATEVECTOR_TERMS_MAX_QUBITS = 20


class Infeasible(ValueError):
    """MENOS found no engine that fits the budget; the message says why and what to change."""


class MenosBackend:
    name = "menos"
    sdk = "qiskit"
    kind = "simulator"
    #: The planner, not a fixed width, decides what fits (MPS/stabilizer go far beyond dense).
    max_qubits = 1000

    def __init__(self) -> None:
        #: Stages (or calls) handed to Aer, with the reason: read by the runner.
        self.fallbacks: list[dict[str, str]] = []

    def target(self) -> TargetSpec:
        return TargetSpec(self.name, self.kind, self.max_qubits, supports_statevector=True, supports_mid_circuit_measure=True)

    def requirements(self) -> ConditionSet:
        return ConditionSet(shots=2048, noise=None, optimization_level=1, credentials_required=False, max_qubits=self.max_qubits)

    def compile_options(self, conditions: ConditionSet) -> CompileOptions:
        return CompileOptions(optimization_level=conditions.optimization_level, seed=conditions.seed, basis_gates=list(MENOS_BASIS))

    def warm(self) -> None:
        """Pay MENOS's one-time calibration now (~0.5 s), not inside a timed point."""
        warm()

    # -- helpers --------------------------------------------------------------------------------
    def _options(self, conditions: ConditionSet, **fields: Any) -> Any:
        import menos

        o = menos.RunOptions()
        o.seed = int(conditions.seed if conditions.seed is not None else time.time_ns() % 2**31)
        o.max_threads = max_threads()
        time_budget, memory_mb = budgets(conditions)
        if time_budget:
            o.time_budget_seconds = float(time_budget)
        if memory_mb:
            o.memory_budget_bytes = int(memory_mb) * 1024 * 1024
        for k, v in fields.items():
            setattr(o, k, v)
        return o

    def _run(self, circuit: Any, options: Any, conditions: ConditionSet, want: str) -> Any:
        import menos

        warm()
        try:
            return menos.run(circuit, options)
        except menos.ResourceExceededError as exc:
            raise Infeasible(self._advice(str(exc), conditions, want)) from exc

    @staticmethod
    def _advice(reason: str, conditions: ConditionSet, want: str) -> str:
        tips = []
        if want == "statevector":
            tips.append("ask for counts instead (end the stage with a Measure): a statevector needs 16·2ⁿ bytes and only the dense engine can produce one")
        time_budget, memory_mb = budgets(conditions)
        if time_budget:
            tips.append(f"raise the time budget (now {time_budget:g} s)")
        if memory_mb:
            tips.append(f"raise the memory budget (now {memory_mb} MB), or use a larger instance size")
        tips.append("use fewer qubits or less entanglement")
        return f"MENOS found no engine that fits: {reason}. You could: " + "; ".join(tips) + "."

    def _fallback(self, artifact: Artifact, why: str, statevector: bool) -> Any:
        self.fallbacks.append({"stage": artifact.stage_id, "reason": why, "engine": "aer"})
        return AerStatevector() if statevector else AerShots()

    # -- Backend protocol ----------------------------------------------------------------------
    def run(self, artifact: Artifact, conditions: ConditionSet, bindings: dict[str, list[float]]) -> RawResult:
        from menos.qiskit.convert import convert_circuit

        circuit = bind(artifact.native, bindings)
        why = "it uses a noise model; noisy runs stay on Aer" if conditions.noise else unsupported(circuit)
        if not why and os.name == "nt":
            why = "MENOS native C engine has OpenBLAS LAPACK parameter issues on Windows; falling back to Aer"
        if why:
            raw = self._fallback(artifact, why, statevector=not circuit.cregs).run(artifact, conditions, bindings)
            raw.metadata.update(engine="aer", fallback_reason=f"MENOS cannot run stage {artifact.stage_id}: {why}.")
            return raw
        try:
            native = convert_circuit(circuit)
            if not circuit.cregs:
                result = self._run(native, self._options(conditions, want_statevector=True), conditions, "statevector")
                n = circuit.num_qubits
                probs = {format(i, f"0{n}b"): float(abs(a) ** 2) for i, a in enumerate(result.statevector) if abs(a) ** 2 > 1e-12}
                return RawResult(probabilities=dict(sorted(probs.items())), metadata=self._meta(result))
            result = self._run(native, self._options(conditions, shots=int(conditions.shots)), conditions, "counts")
            return RawResult(counts=self._counts(result.counts, circuit, artifact), shots=conditions.shots, metadata=self._meta(result))
        except Exception as exc:
            raw = self._fallback(artifact, str(exc), statevector=not circuit.cregs).run(artifact, conditions, bindings)
            raw.metadata.update(engine="aer", fallback_reason=f"MENOS failed ({exc}); fell back to Aer.")
            return raw

    def expectation(self, artifact: Artifact, observables: list[str], bindings: dict[str, list[float]], conditions: ConditionSet) -> list[float]:
        from menos.qiskit._observable_convert import convert_observable
        from menos.qiskit.convert import convert_circuit

        circuit = bind(artifact.native, bindings).remove_final_measurements(inplace=False)
        why = "it uses a noise model; noisy runs stay on Aer" if conditions.noise else unsupported(circuit)
        if not why and os.name == "nt":
            why = "MENOS native C engine has OpenBLAS LAPACK parameter issues on Windows; falling back to Aer"
        if why:
            return self._fallback(artifact, why, statevector=True).expectation(artifact, observables, bindings, conditions)
        try:
            native = convert_circuit(circuit)
            labels = [label for label in observables if not set(label) <= {"I"}]
            if labels and circuit.num_qubits <= STATEVECTOR_TERMS_MAX_QUBITS and len(labels) > 1:
                # Several Pauli terms of a small circuit (a Hamiltonian in a loop): simulate
                # the state once with MENOS and read every term from it, rather than
                # planning one run per term. Exact either way.
                from qiskit.quantum_info import Statevector

                result = self._run(native, self._options(conditions, want_statevector=True), conditions, "statevector")
                state = Statevector(result.statevector)
                return [1.0 if set(label) <= {"I"} else float(state.expectation_value(SparsePauliOp(label)).real) for label in observables]
            out = []
            for label in observables:
                if set(label) <= {"I"}:
                    # <I> = 1 exactly; MENOS refuses an all-identity observable (documented limitation).
                    out.append(1.0)
                    continue
                result = self._run(native, self._options(conditions, expectation=convert_observable(SparsePauliOp(label), circuit.num_qubits)), conditions, "expectation")
                out.append(float(complex(result.expectation_value).real))
            return out
        except Exception as exc:
            return self._fallback(artifact, str(exc), statevector=True).expectation(artifact, observables, bindings, conditions)

    @staticmethod
    def _counts(raw: dict[str, int], circuit: QuantumCircuit, artifact: Artifact) -> dict[str, dict[str, int]]:
        """MENOS keys are hexadecimal over all clbits (bit i = clbit i): split them per register."""
        index = {bit: i for i, bit in enumerate(circuit.clbits)}
        regs = {r.name: [index[b] for b in r] for r in circuit.cregs}
        out: dict[str, dict[str, int]] = {name: {} for name in artifact.creg_order}
        for key, c in raw.items():
            value = int(key, 16)
            for name in artifact.creg_order:
                bits = "".join("1" if value >> i & 1 else "0" for i in reversed(regs[name]))
                out[name][bits] = out[name].get(bits, 0) + int(c)
        return {k: dict(sorted(v.items())) for k, v in out.items()}

    @staticmethod
    def _meta(result: Any) -> dict[str, Any]:
        plan = parse_plan(result.explain())
        plan["replans"] = list(result.replans)
        return {
            "engine": "menos",
            "method": plan.get("engine"),
            "exact": bool(result.exact),
            "plan": plan,
            "execute_seconds": result.execute_seconds,
            "sample_seconds": result.sample_seconds,
            "state_bytes": result.actual_state_bytes,
        }
