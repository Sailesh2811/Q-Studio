"""What each compiler pass did: one record per pass, measured while it runs.

Qiskit's ``transpile`` calls ``callback(pass_=, dag=, time=, property_set=, count=)`` after every pass of the
pass manager (its documented hook); TKET's passes are applied one by one here, so each is timed and counted
the same way. A record holds only measured values:

``{"stage", "index", "pass", "kind", "ms", "ops", "two_qubit", "depth", "swaps", "gate_counts", "added", "removed"}``

* ``kind``: ``analysis`` (reads the circuit, writes the property set) or ``transformation``;
* ``depth``: ``None`` above :data:`DEPTH_MAX_OPS` operations (measuring it would cost more than the pass) and
  for circuits with control flow (Qiskit gives no single depth for them);
* ``added`` / ``removed``: gate counts that changed against the previous record;
* ``snapshot``: the circuit after the pass as OpenQASM 3, only when asked for (``CompileOptions.pass_snapshots``),
  only for transformation passes that changed something, and only up to :data:`SNAPSHOT_MAX_OPS` operations.

Timings are wall-clock milliseconds of this process on this machine; they are evidence for this compile,
not a benchmark.
"""

from __future__ import annotations

import time
from typing import Any

DEPTH_MAX_OPS = 20_000
SNAPSHOT_MAX_OPS = 2_000
#: The most records kept for one compile (a deep pass manager on a huge circuit).
MAX_RECORDS = 400

_NOT_GATES = {"barrier", "delay"}


class PassRecorder:
    def __init__(self, *, snapshots: bool = False) -> None:
        self.snapshots = snapshots
        self.records: list[dict[str, Any]] = []
        self._previous: dict[str, int] | None = None
        self.truncated = False

    def start(self, circuit: Any) -> None:
        """The circuit going in: the first pass's ``added``/``removed`` are measured against it."""
        try:
            self._previous = {str(k): int(v) for k, v in circuit.count_ops().items()}
        except Exception:  # noqa: BLE001 - without a baseline the first record compares against nothing
            self._previous = None

    # -- Qiskit ------------------------------------------------------------------------------------------

    def qiskit(self, stage: str = "qiskit") -> Any:
        """A ``transpile(callback=...)`` function that records into this recorder."""

        def callback(**kw: Any) -> None:
            pass_, dag = kw.get("pass_"), kw.get("dag")
            if pass_ is None or dag is None:
                return
            counts = {str(k): int(v) for k, v in dag.count_ops().items()}
            size = sum(v for k, v in counts.items() if k not in _NOT_GATES)
            multi = len(dag.two_qubit_ops()) + len(dag.multi_qubit_ops())
            transformation = bool(getattr(pass_, "is_transformation_pass", False))
            snap = None
            if self.snapshots and transformation and size <= SNAPSHOT_MAX_OPS and counts != self._previous:
                snap = _qasm_of_dag(dag)
            self._add(
                stage=stage,
                name=type(pass_).__name__,
                kind="transformation" if transformation else "analysis",
                ms=float(kw.get("time") or 0.0) * 1000,
                counts=counts,
                size=size,
                two_qubit=multi,
                depth=(lambda: int(dag.depth())) if size <= DEPTH_MAX_OPS else None,
                snapshot=snap,
            )

        return callback

    # -- TKET --------------------------------------------------------------------------------------------

    def tket(self, name: str, tk: Any, apply: Any) -> None:
        """Apply one TKET pass to ``tk`` (``apply()``), timed, and record the circuit after it."""
        t = time.perf_counter()
        apply()
        ms = (time.perf_counter() - t) * 1000
        counts: dict[str, int] = {}
        for cmd in tk.get_commands():
            op = str(cmd.op.type.name).lower()
            counts[op] = counts.get(op, 0) + 1
        size = sum(v for k, v in counts.items() if k not in _NOT_GATES)
        snap = None
        if self.snapshots and size <= SNAPSHOT_MAX_OPS and counts != self._previous:
            snap = _qasm_of_tket(tk)
        self._add(
            stage="tket",
            name=name,
            kind="transformation",
            ms=ms,
            counts=counts,
            size=size,
            two_qubit=int(tk.n_2qb_gates()) + sum(1 for c in tk.get_commands() if len(c.qubits) > 2),
            depth=(lambda: int(tk.depth())) if size <= DEPTH_MAX_OPS else None,
            snapshot=snap,
        )

    def note(self, stage: str, name: str, ms: float, why: str) -> None:
        """A step whose passes could not be observed one by one (e.g. TKET in a child process)."""
        self.records.append({"stage": stage, "index": len(self.records), "pass": name, "kind": "unobserved", "ms": round(ms, 3), "note": why})

    # -- common ------------------------------------------------------------------------------------------

    def _add(self, *, stage: str, name: str, kind: str, ms: float, counts: dict[str, int], size: int, two_qubit: int, depth: Any, snapshot: str | None) -> None:
        if len(self.records) >= MAX_RECORDS:
            self.truncated = True
            return
        prev = self._previous or {}
        added = {k: v - prev.get(k, 0) for k, v in counts.items() if v > prev.get(k, 0)}
        removed = {k: prev[k] - counts.get(k, 0) for k in prev if counts.get(k, 0) < prev[k]}
        rec: dict[str, Any] = {
            "stage": stage,
            "index": len(self.records),
            "pass": name,
            "kind": kind,
            "ms": round(ms, 3),
            "ops": size,
            "two_qubit": two_qubit,
            "depth": _measure(depth),
            "swaps": int(counts.get("swap", 0)),
            "gate_counts": dict(sorted(counts.items())),
            "added": added,
            "removed": removed,
        }
        if snapshot is not None:
            rec["snapshot"] = snapshot
        self.records.append(rec)
        self._previous = counts

    def summary(self) -> dict[str, Any]:
        return {"count": len(self.records), "truncated": self.truncated, "snapshots": self.snapshots}


def _measure(depth: Any) -> int | None:
    """The depth, or None where it has no single value (control flow: Qiskit refuses one) or is too costly."""
    if not callable(depth):
        return depth
    try:
        return int(depth())
    except Exception:  # noqa: BLE001 - e.g. DAGCircuitError "Depth with control flow is ambiguous"
        return None


def _qasm_of_dag(dag: Any) -> str | None:
    try:
        from qiskit import qasm3
        from qiskit.converters import dag_to_circuit

        return str(qasm3.dumps(dag_to_circuit(dag)))
    except Exception:  # noqa: BLE001 - a snapshot is extra evidence; its absence is recorded by omission
        return None


def _qasm_of_tket(tk: Any) -> str | None:
    try:
        from pytket.extensions.qiskit import tk_to_qiskit
        from qiskit import qasm3

        return str(qasm3.dumps(tk_to_qiskit(tk)))
    except Exception:  # noqa: BLE001
        return None
