"""Device Profiles (docs/middleware/PLAN.md §6, docs/middleware/DEVICE_PROFILES.md).

A :class:`DeviceProfile` is a content-hashed snapshot of one backend's
calibration: per-qubit T1, T2, readout errors and frequency, per-gate error and
duration, the coupling map, basis gates, ``dt`` and timing constraints. Values
the source does not give are ``None`` **and** listed in ``unavailable``; they
are never guessed or defaulted.

Units (always SI):

* ``T1``, ``T2``, gate ``duration``, ``dt``: seconds
* ``frequency``: hertz
* ``error``, ``readout_error``, ``prob_meas0_prep1``, ``prob_meas1_prep0``: probabilities in [0, 1]
* ``timing_constraints``: integer multiples of ``dt``

Sources (decision C3 / Q4): ``"snapshot shipped with the SDK, not live"`` for
the SDK's fake backends, and ``"live"`` for a read of a real backend (only the
user's one read-only call with their own token). This module never opens a
network connection by itself; :func:`from_backend` reads whatever backend object
it is handed.

Qiskit and Qiskit Aer are imported lazily, inside the functions that need them,
so the rest of the middleware imports without them.
"""

from __future__ import annotations

import datetime as _dt
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from functools import cache
from typing import TYPE_CHECKING, Any, Literal, Protocol, runtime_checkable

from .stage import content_hash as _sha256_json

if TYPE_CHECKING:  # pragma: no cover
    from qiskit.providers import BackendV2
    from qiskit.transpiler import Target
    from qiskit_aer.noise import NoiseModel

SCHEMA_VERSION = 1

SOURCE_SDK_SNAPSHOT = "snapshot shipped with the SDK, not live"
SOURCE_LIVE = "live"
SOURCES = (SOURCE_SDK_SNAPSHOT, SOURCE_LIVE)
Source = Literal["snapshot shipped with the SDK, not live", "live"]

#: Default relative change past which a field is flagged as drifted
#: (``thresholds.drift_flag_rel`` in the middleware config; callers pass theirs).
DEFAULT_DRIFT_FLAG_REL = 0.25

#: What :func:`noise_model` does **not** model (ledger row 11). Shown verbatim in the UI and docs.
NOISE_MODEL_OMISSIONS: tuple[str, ...] = (
    "crosstalk and ZZ coupling between qubits",
    "coherent (unitary) errors such as over-rotation and miscalibration",
    "leakage out of the computational subspace",
    "correlated (multi-qubit) readout errors",
    "drift of the calibration over time (the model is one fixed snapshot)",
)

QUBIT_FIELDS = ("T1", "T2", "readout_error", "prob_meas0_prep1", "prob_meas1_prep0", "frequency")
GATE_FIELDS = ("error", "duration")
TIMING_KEYS = ("granularity", "min_length", "pulse_alignment", "acquire_alignment")

_CONTROL_FLOW = ("if_else", "while_loop", "for_loop", "switch_case", "box")


class ProfileError(ValueError):
    """A snapshot is malformed, its hash does not match, or two snapshots cannot be compared."""


# --------------------------------------------------------------------------- schema


@dataclass(frozen=True)
class QubitCalibration:
    """One qubit. Seconds for T1/T2, hertz for frequency, probabilities for the rest."""

    index: int
    T1: float | None
    T2: float | None
    readout_error: float | None
    prob_meas0_prep1: float | None
    prob_meas1_prep0: float | None
    frequency: float | None

    def to_dict(self) -> dict[str, Any]:
        return {"index": self.index, **{f: getattr(self, f) for f in QUBIT_FIELDS}}


@dataclass(frozen=True)
class GateCalibration:
    """One instruction on one tuple of qubits. ``error`` is a probability, ``duration`` in seconds."""

    name: str
    qubits: tuple[int, ...]
    error: float | None
    duration: float | None

    @property
    def key(self) -> str:
        return f"{self.name}({','.join(map(str, self.qubits))})"

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "qubits": list(self.qubits), "error": self.error, "duration": self.duration}


@dataclass(frozen=True)
class DeviceProfile:
    """A calibration snapshot of one backend (schema: docs/middleware/DEVICE_PROFILES.md)."""

    schema_version: int
    backend: str
    source: str
    source_detail: str
    fetched_at: str
    calibration_date: str | None
    num_qubits: int
    qubits: tuple[QubitCalibration, ...]
    gates: tuple[GateCalibration, ...]
    coupling_map: tuple[tuple[int, int], ...] | None
    basis_gates: tuple[str, ...]
    dt: float | None
    timing_constraints: Mapping[str, int] | None
    unavailable: tuple[str, ...] = field(default=())

    def body(self) -> dict[str, Any]:
        """The snapshot as a JSON-ready dict, without ``content_hash``."""
        return {
            "schema_version": self.schema_version,
            "backend": self.backend,
            "source": self.source,
            "source_detail": self.source_detail,
            "fetched_at": self.fetched_at,
            "calibration_date": self.calibration_date,
            "num_qubits": self.num_qubits,
            "qubits": [q.to_dict() for q in self.qubits],
            "gates": [g.to_dict() for g in self.gates],
            "coupling_map": None if self.coupling_map is None else [list(e) for e in self.coupling_map],
            "basis_gates": list(self.basis_gates),
            "dt": self.dt,
            "timing_constraints": None if self.timing_constraints is None else dict(self.timing_constraints),
            "unavailable": list(self.unavailable),
        }

    @property
    def content_hash(self) -> str:
        """sha256 over canonical sorted-key JSON of the snapshot, excluding ``fetched_at`` and ``content_hash``."""
        body = self.body()
        del body["fetched_at"]
        return _sha256_json(body)

    def to_dict(self) -> dict[str, Any]:
        return {**self.body(), "content_hash": self.content_hash}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, verify: bool = True) -> DeviceProfile:
        """Parse a snapshot dict. With ``verify``, a present ``content_hash`` must match the content."""
        expected = {
            "schema_version", "backend", "source", "source_detail", "fetched_at", "calibration_date",
            "num_qubits", "qubits", "gates", "coupling_map", "basis_gates", "dt", "timing_constraints",
            "unavailable",
        }  # fmt: skip
        keys = set(data) - {"content_hash"}
        if keys != expected:
            missing, extra = sorted(expected - keys), sorted(keys - expected)
            raise ProfileError(f"snapshot keys differ from the schema: missing {missing}, unknown {extra}")
        if data["schema_version"] != SCHEMA_VERSION:
            raise ProfileError(f"schema_version {data['schema_version']!r} is not {SCHEMA_VERSION}")
        if data["source"] not in SOURCES:
            raise ProfileError(f"source {data['source']!r} is not one of {SOURCES}")
        cm = data["coupling_map"]
        tc = data["timing_constraints"]
        profile = cls(
            schema_version=data["schema_version"],
            backend=data["backend"],
            source=data["source"],
            source_detail=data["source_detail"],
            fetched_at=data["fetched_at"],
            calibration_date=data["calibration_date"],
            num_qubits=int(data["num_qubits"]),
            qubits=tuple(QubitCalibration(index=int(q["index"]), **{f: q[f] for f in QUBIT_FIELDS}) for q in data["qubits"]),
            gates=tuple(
                GateCalibration(name=g["name"], qubits=tuple(g["qubits"]), error=g["error"], duration=g["duration"])
                for g in data["gates"]
            ),
            coupling_map=None if cm is None else tuple((int(a), int(b)) for a, b in cm),
            basis_gates=tuple(data["basis_gates"]),
            dt=data["dt"],
            timing_constraints=None if tc is None else dict(tc),
            unavailable=tuple(data["unavailable"]),
        )
        if verify and "content_hash" in data and data["content_hash"] != profile.content_hash:
            raise ProfileError(f"content_hash mismatch for {profile.backend}: the snapshot was changed after hashing")
        return profile

    def gate(self, name: str, qubits: Iterable[int]) -> GateCalibration | None:
        q = tuple(qubits)
        return next((g for g in self.gates if g.name == name and g.qubits == q), None)


# --------------------------------------------------------------------------- reading a backend


def _num(value: Any) -> float | None:
    if value is None:
        return None
    f = float(value)
    return None if math.isnan(f) else f


def _source_of(backend: Any) -> tuple[str, str]:
    import qiskit_ibm_runtime

    module = type(backend).__module__
    version = qiskit_ibm_runtime.__version__
    if module.startswith("qiskit_ibm_runtime.fake_provider"):
        return SOURCE_SDK_SNAPSHOT, f"qiskit_ibm_runtime.fake_provider.{type(backend).__name__}, qiskit-ibm-runtime {version}"
    if module.startswith("qiskit_ibm_runtime"):
        return SOURCE_LIVE, f"qiskit_ibm_runtime.{type(backend).__name__} {backend.name}, qiskit-ibm-runtime {version}"
    raise ProfileError(f"cannot tell where {type(backend).__qualname__} gets its data; pass source= and source_detail=")


def _properties_of(backend: Any) -> Any:
    getter = getattr(backend, "properties", None)
    if getter is None:
        return None
    try:
        return getter()
    except NotImplementedError:
        return None


def _nduv(properties: Any, qubit: int, name: str) -> float | None:
    try:
        entries = properties.qubits[qubit]
    except (IndexError, AttributeError, TypeError):
        return None
    for item in entries:
        if getattr(item, "name", None) == name:
            return _num(item.value)
    return None


def from_backend(
    backend: BackendV2,
    *,
    source: Source | None = None,
    source_detail: str | None = None,
    fetched_at: _dt.datetime | None = None,
) -> DeviceProfile:
    """A snapshot of any ``BackendV2`` read from its ``target`` (and ``properties()`` when it has one).

    * gate errors and durations: ``target[op][qargs]`` (``InstructionProperties``, seconds);
    * ``readout_error``: the ``measure`` instruction's error on that qubit;
    * ``T1``, ``T2`` (s), ``frequency`` (Hz): ``target.qubit_properties``;
    * ``prob_meas0_prep1`` / ``prob_meas1_prep0`` and ``calibration_date``: ``properties()``, else unavailable.

    The source is inferred for ``qiskit_ibm_runtime`` backends (fake provider: SDK snapshot, otherwise
    live); for any other backend pass ``source`` and ``source_detail``. For a live backend,
    ``properties()`` is one read-only call; this function starts no jobs.
    """
    if source is None or source_detail is None:
        inferred, detail = _source_of(backend)
        source = source or inferred  # type: ignore[assignment]
        source_detail = source_detail or detail
    if source not in SOURCES:
        raise ProfileError(f"source {source!r} is not one of {SOURCES}")

    target = backend.target
    n = int(target.num_qubits or backend.num_qubits)
    unavailable: list[str] = []
    props = _properties_of(backend)

    calibration_date: str | None = None
    if props is not None and getattr(props, "last_update_date", None) is not None:
        calibration_date = props.last_update_date.isoformat()
    else:
        unavailable.append("calibration_date")

    qprops = target.qubit_properties
    measure = target["measure"] if "measure" in target.operation_names else None
    qubits: list[QubitCalibration] = []
    for i in range(n):
        qp = qprops[i] if qprops else None
        mp = measure.get((i,)) if measure is not None else None
        values: dict[str, float | None] = {
            "T1": _num(getattr(qp, "t1", None)),
            "T2": _num(getattr(qp, "t2", None)),
            "readout_error": _num(getattr(mp, "error", None)),
            "prob_meas0_prep1": _nduv(props, i, "prob_meas0_prep1") if props is not None else None,
            "prob_meas1_prep0": _nduv(props, i, "prob_meas1_prep0") if props is not None else None,
            "frequency": _num(getattr(qp, "frequency", None)),
        }
        unavailable.extend(f"qubits[{i}].{k}" for k in QUBIT_FIELDS if values[k] is None)
        qubits.append(QubitCalibration(index=i, **values))

    gates: list[GateCalibration] = []
    for name in sorted(target.operation_names):
        if name in _CONTROL_FLOW:
            continue
        per_qargs = target[name]
        if not per_qargs or all(p is None for p in per_qargs.values()):
            continue  # ideal everywhere (e.g. delay): restored from basis_gates
        for qargs in sorted(q for q in per_qargs if q is not None):
            p = per_qargs[qargs]
            g = GateCalibration(name, tuple(int(x) for x in qargs), _num(getattr(p, "error", None)), _num(getattr(p, "duration", None)))
            unavailable.extend(f"gates[{g.key}].{k}" for k in GATE_FIELDS if getattr(g, k) is None)
            gates.append(g)

    cmap = target.build_coupling_map()
    coupling = None if cmap is None else tuple(sorted((int(a), int(b)) for a, b in cmap.get_edges()))
    if coupling is None:
        unavailable.append("coupling_map")

    dt = _num(getattr(target, "dt", None))
    if dt is None:
        unavailable.append("dt")
    timing = {k: int(getattr(target, k)) for k in TIMING_KEYS}

    when = (fetched_at or _dt.datetime.now(_dt.UTC)).astimezone(_dt.UTC).replace(microsecond=0)
    return DeviceProfile(
        schema_version=SCHEMA_VERSION,
        backend=str(backend.name),
        source=source,
        source_detail=source_detail,
        fetched_at=when.isoformat(),
        calibration_date=calibration_date,
        num_qubits=n,
        qubits=tuple(qubits),
        gates=tuple(gates),
        coupling_map=coupling,
        basis_gates=tuple(sorted(target.operation_names)),
        dt=dt,
        timing_constraints=timing,
        unavailable=tuple(unavailable),
    )


# --------------------------------------------------------------------------- back to Qiskit objects


def _operation(name: str) -> Any:
    from qiskit.circuit import library  # noqa: F401  (registers the standard gates)
    from qiskit.circuit.controlflow import (
        ForLoopOp,
        IfElseOp,
        SwitchCaseOp,
        WhileLoopOp,
    )
    from qiskit.circuit.library import get_standard_gate_name_mapping

    flow: dict[str, Any] = {"if_else": IfElseOp, "while_loop": WhileLoopOp, "for_loop": ForLoopOp, "switch_case": SwitchCaseOp}
    if name in flow:
        return flow[name]
    mapping = get_standard_gate_name_mapping()
    if name not in mapping:
        raise ProfileError(f"instruction {name!r} is not a standard Qiskit instruction; cannot rebuild the target")
    return mapping[name]


def to_target(profile: DeviceProfile) -> Target:
    """A Qiskit ``Target`` with exactly the snapshot's data (unavailable values stay ``None``)."""
    from qiskit.providers import QubitProperties
    from qiskit.transpiler import InstructionProperties, Target

    tc = dict(profile.timing_constraints or {})
    qprops = [QubitProperties(t1=q.T1, t2=q.T2, frequency=q.frequency) for q in profile.qubits]
    target = Target(description=f"Device Profile {profile.backend} {profile.content_hash[:12]}",
                    num_qubits=profile.num_qubits, dt=profile.dt, qubit_properties=qprops, **tc)  # fmt: skip
    by_name: dict[str, dict[tuple[int, ...], Any]] = {}
    for g in profile.gates:
        by_name.setdefault(g.name, {})[g.qubits] = InstructionProperties(duration=g.duration, error=g.error)
    for name in profile.basis_gates:
        op = _operation(name)
        if name in by_name:
            target.add_instruction(op, by_name[name], name=name)
        elif isinstance(op, type):  # control flow: global, any width
            target.add_instruction(op, name=name)
        elif op.num_qubits == 1:  # ideal on every qubit, as the source has it (e.g. delay)
            target.add_instruction(op, {(q,): None for q in range(profile.num_qubits)}, name=name)
        else:
            target.add_instruction(op, name=name)
    return target


@cache
def _backend_class() -> type:
    from qiskit.providers import BackendV2, Options

    class SnapshotBackend(BackendV2):  # type: ignore[misc]
        """A ``BackendV2`` view of a Device Profile, for transpiling and noise models. It cannot run."""

        def __init__(self, profile: DeviceProfile) -> None:
            super().__init__(name=profile.backend, description=f"Device Profile {profile.content_hash[:12]}")
            self.profile = profile
            self._target = to_target(profile)

        @property
        def target(self) -> Any:
            return self._target

        @property
        def max_circuits(self) -> None:
            return None

        @classmethod
        def _default_options(cls) -> Any:
            return Options()

        def run(self, run_input: Any, **options: Any) -> Any:
            raise NotImplementedError("a Device Profile backend only describes a device; simulate with noise_model()")

    return SnapshotBackend


def snapshot_backend(profile: DeviceProfile) -> BackendV2:
    """A ``BackendV2`` built from the snapshot (its ``target`` is :func:`to_target`). ``run`` raises."""
    return _backend_class()(profile)  # type: ignore[no-any-return]


def noise_model(
    profile: DeviceProfile,
    *,
    gate_error: bool = True,
    readout_error: bool = True,
    thermal_relaxation: bool = True,
    temperature: float = 0.0,
    asymmetric_readout: bool = False,
) -> NoiseModel:
    """A Qiskit Aer ``NoiseModel`` from the snapshot, with ``NoiseModel.from_backend`` semantics.

    The snapshot is rebuilt into a ``Target`` (:func:`to_target`) and handed to
    ``NoiseModel.from_backend``, so the model is: depolarizing plus thermal
    relaxation on each calibrated gate, thermal relaxation on delays, and a
    single-qubit readout error per qubit (symmetric, from the measure error,
    as ``from_backend`` does). With ``asymmetric_readout`` the readout matrix
    uses ``prob_meas1_prep0`` / ``prob_meas0_prep1`` where both are available.
    ``temperature`` is in millikelvin. See :data:`NOISE_MODEL_OMISSIONS` for what it leaves out.
    """
    from qiskit_aer.noise import NoiseModel, ReadoutError

    use_own_readout = readout_error and asymmetric_readout
    model = NoiseModel.from_backend(
        snapshot_backend(profile),
        gate_error=gate_error,
        readout_error=readout_error and not use_own_readout,
        thermal_relaxation=thermal_relaxation,
        temperature=temperature,
    )
    if use_own_readout:
        for q in profile.qubits:
            p01, p10 = q.prob_meas1_prep0, q.prob_meas0_prep1
            if p01 is None or p10 is None:
                if q.readout_error is None:
                    continue
                p01 = p10 = q.readout_error
            model.add_readout_error(ReadoutError([[1 - p01, p01], [p10, 1 - p10]]), [q.index])
    return model


# --------------------------------------------------------------------------- drift


ChangeKind = Literal["changed", "became_unavailable", "became_available", "added", "removed", "structure"]


@dataclass(frozen=True)
class FieldChange:
    """One field that differs between two snapshots. ``rel`` is |new - old| / |old| (``None`` if not defined)."""

    path: str
    kind: ChangeKind
    old: Any
    new: Any
    rel: float | None
    flagged: bool

    def to_dict(self) -> dict[str, Any]:
        return {"path": self.path, "kind": self.kind, "old": self.old, "new": self.new, "rel": self.rel, "flagged": self.flagged}


@dataclass(frozen=True)
class DriftReport:
    """The difference between two snapshots of one backend."""

    backend: str
    old_hash: str
    new_hash: str
    threshold_rel: float
    compared: int
    changes: tuple[FieldChange, ...]

    @property
    def flagged(self) -> tuple[str, ...]:
        """Paths past the threshold, plus every availability or structure change."""
        return tuple(c.path for c in self.changes if c.flagged)

    @property
    def drifted(self) -> bool:
        return bool(self.flagged)

    def to_dict(self) -> dict[str, Any]:
        return {
            "backend": self.backend, "old_hash": self.old_hash, "new_hash": self.new_hash,
            "threshold_rel": self.threshold_rel, "compared": self.compared,
            "changes": [c.to_dict() for c in self.changes], "flagged": list(self.flagged),
        }  # fmt: skip


def _numeric_fields(p: DeviceProfile) -> dict[str, float | None]:
    out: dict[str, float | None] = {"dt": p.dt}
    for q in p.qubits:
        for f in QUBIT_FIELDS:
            out[f"qubits[{q.index}].{f}"] = getattr(q, f)
    for g in p.gates:
        for f in GATE_FIELDS:
            out[f"gates[{g.key}].{f}"] = getattr(g, f)
    return out


def diff(old: DeviceProfile, new: DeviceProfile, threshold_rel: float = DEFAULT_DRIFT_FLAG_REL) -> DriftReport:
    """Per-field relative changes from ``old`` to ``new`` and the fields past ``threshold_rel``.

    Unchanged fields are not listed (``compared`` counts them all). A value that
    became ``None`` (``became_unavailable``) or appeared (``became_available``),
    a qubit or gate that was added or removed, and any change of
    ``num_qubits``, ``coupling_map``, ``basis_gates`` or ``timing_constraints``
    (``structure``) are always flagged. A change from exactly 0 has no relative
    size (``rel`` is ``None``) and is flagged.
    """
    if threshold_rel < 0:
        raise ProfileError("threshold_rel must be >= 0")
    if old.backend != new.backend:
        raise ProfileError(f"cannot diff {old.backend} against {new.backend}")
    changes: list[FieldChange] = []
    for name in ("num_qubits", "coupling_map", "basis_gates", "timing_constraints"):
        a, b = old.body()[name], new.body()[name]
        if a != b:
            changes.append(FieldChange(name, "structure", a, b, None, True))
    a_fields, b_fields = _numeric_fields(old), _numeric_fields(new)
    for path in sorted(set(a_fields) | set(b_fields)):
        if path not in b_fields:
            changes.append(FieldChange(path, "removed", a_fields[path], None, None, True))
            continue
        if path not in a_fields:
            changes.append(FieldChange(path, "added", None, b_fields[path], None, True))
            continue
        a, b = a_fields[path], b_fields[path]
        if a == b:
            continue
        if a is not None and b is None:
            changes.append(FieldChange(path, "became_unavailable", a, None, None, True))
        elif a is None:
            changes.append(FieldChange(path, "became_available", None, b, None, True))
        else:
            assert b is not None
            rel = abs(b - a) / abs(a) if a != 0 else None
            changes.append(FieldChange(path, "changed", a, b, rel, rel is None or rel > threshold_rel))
    return DriftReport(
        backend=new.backend,
        old_hash=old.content_hash,
        new_hash=new.content_hash,
        threshold_rel=threshold_rel,
        compared=len(set(a_fields) | set(b_fields)) + 4,
        changes=tuple(changes),
    )


# --------------------------------------------------------------------------- store


@runtime_checkable
class ProfileStore(Protocol):
    """Where snapshots are kept. The API's SQL store implements this (org-scoped where the backend is)."""

    def put(self, snapshot: DeviceProfile) -> None:
        """Keep one snapshot (every real read is kept, even when its content equals the previous one)."""

    def latest(self, backend: str) -> DeviceProfile | None:
        """The most recently stored snapshot of ``backend``, or ``None``."""

    def history(self, backend: str) -> list[DeviceProfile]:
        """Every stored snapshot of ``backend``, oldest first."""


class MemoryProfileStore:
    """An in-process :class:`ProfileStore` (tests, CLI)."""

    def __init__(self) -> None:
        self._by_backend: dict[str, list[DeviceProfile]] = {}

    def put(self, snapshot: DeviceProfile) -> None:
        self._by_backend.setdefault(snapshot.backend, []).append(snapshot)

    def latest(self, backend: str) -> DeviceProfile | None:
        items = self._by_backend.get(backend)
        return items[-1] if items else None

    def history(self, backend: str) -> list[DeviceProfile]:
        return list(self._by_backend.get(backend, ()))


# --------------------------------------------------------------------------- pulse level (not implemented)


class PulseData(Protocol):
    """Extension point for future pulse-level partners. **Not implemented.**

    Studio works at circuit level only. This interface is deliberately empty:
    nothing in Studio produces or consumes pulse data, and no method may be
    assumed. A partner integration would define its members here, behind its
    own decision and tests.
    """


PULSE_DATA_IMPLEMENTED = False
