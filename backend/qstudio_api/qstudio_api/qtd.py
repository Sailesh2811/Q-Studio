"""Qaulium Quantum Target Descriptions (QTD v1, ``schemas/qaulium-qtd-v1.json``): one view of every target.

A QTD is built from what Qaulium Studio already knows; nothing is filled in by hand:

* ``backend:<name>``: an execution backend of this install (``qstudio_exec``): its ``TargetSpec`` and the
  instruction set its compile options target (MENOS: ``MENOS_BASIS``). Instruction meanings are the Qiskit
  standard gates of the same name (arity and parameter count read from Qiskit).
* ``sdk:<name>``: a device snapshot shipped with an SDK (``qiskit_ibm_runtime``'s fake provider, when it is
  installed), read through ``qstudio_middleware.profiles.from_backend``: qubits, directed coupling, per-qubit
  and per-instruction calibration, ``dt``, and the snapshot's content hash as the calibration reference.
  These are recorded snapshots of real devices at one date, not live devices.
* ``user:<name>``: a QTD file the person imported (validated against the schema, kept in the data folder).

Facts a source does not give stay ``null`` and are named in ``unavailable``.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import qstudio_config

SCHEMA_ID = "qaulium-qtd/v1"
ROOT = Path(__file__).resolve().parents[3]
_SCHEMA = ROOT / "schemas" / "qaulium-qtd-v1.json"
_NAME = re.compile(r"^[A-Za-z0-9_.-]{1,80}$")
#: Instructions that are not gates, by Qiskit name.
_KINDS = {"measure": "measure", "reset": "reset", "delay": "delay", "barrier": "other", "if_else": "control-flow", "while_loop": "control-flow", "for_loop": "control-flow", "switch_case": "control-flow", "box": "control-flow"}


class QTDError(ValueError):
    """A QTD that does not validate, or a target that does not exist; the message says which."""


@lru_cache(maxsize=1)
def schema() -> dict[str, Any]:
    return json.loads(_SCHEMA.read_text(encoding="utf-8"))


def validate(doc: dict[str, Any]) -> None:
    import jsonschema

    try:
        jsonschema.validate(doc, schema())
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path) or "(top level)"
        raise QTDError(f"not a valid QTD v1 at {where}: {exc.message}") from exc


@lru_cache(maxsize=1)
def _standard_gates() -> dict[str, Any]:
    from qiskit.circuit.library import get_standard_gate_name_mapping

    return get_standard_gate_name_mapping()


def instruction(name: str, per_qubits: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """One instruction's description: arity and parameters from Qiskit's standard gate of that name."""
    std = _standard_gates().get(name)
    return {
        "name": name,
        "type": _KINDS.get(name, "gate"),
        "arity": int(std.num_qubits) if std is not None else None,
        "parameters": len(std.params) if std is not None else None,
        "definition": f"Qiskit standard instruction '{name}'" if std is not None else None,
        "classical": name == "measure" or _KINDS.get(name) == "control-flow",
        "decomposition": None,
        "dependencies": None,
        "per_qubits": per_qubits,
    }


def _data_dir() -> Path:
    db = qstudio_config.environ.get("QSTUDIO_DB")
    base = Path(db).expanduser().parent if db else Path.home() / ".qstudio"
    return base / "targets"


# -- sources ---------------------------------------------------------------------------------------------------


def _from_backend(name: str) -> dict[str, Any]:
    from qstudio_exec import get_backend

    b = get_backend(name)
    spec = b.target()
    basis: list[str] | None = None
    unavailable: list[str] = ["per-qubit calibration: a simulator has none", "measurement groups: not reported", "simultaneity constraints: not reported", "instruction durations and errors: not reported (an ideal simulator)"]
    try:
        opts = b.compile_options(b.requirements())
        basis = list(opts.basis_gates) if opts.basis_gates else None
    except Exception:  # noqa: BLE001 - a backend without compile options (unavailable SDK): no native set known
        basis = None
    if basis is None and spec.basis_gates:
        basis = list(spec.basis_gates)
    if basis is None:
        unavailable.append("native instruction set: the target takes any instruction its SDK can express")
    edges = [list(e) for e in spec.coupling_map] if spec.coupling_map else None
    is_menos = name == "menos"
    capabilities = {"statevector": bool(spec.supports_statevector), "mid_circuit_measure": bool(spec.supports_mid_circuit_measure), "available": bool(spec.available), "unavailable_reason": spec.unavailable_reason}
    notes: list[str] = []
    if is_menos:
        # What MENOS itself runs (qstudio_exec.menos_backend.unsupported): static circuits, measurements at the end.
        # The Studio route "menos" hands other stages to Aer and records it as a fallback; that is not MENOS.
        capabilities["mid_circuit_measure"] = False
        notes.append("MENOS runs static circuits with terminal measurements: classical control, reset and mid-circuit measurement are not run by MENOS (Studio's menos route runs such stages on Aer and records the fallback)")
    return {
        "qtd": SCHEMA_ID,
        "id": f"backend:{name}",
        "name": name,
        "kind": "simulator" if spec.kind == "simulator" else "hardware",
        "technology": None,
        "source": {"kind": "menos" if is_menos else "simulator" if spec.kind == "simulator" else "provider", "detail": f"qstudio_exec backend {name!r} ({getattr(b, 'sdk', '?')}) on this install", "calibration_ref": None, "calibration_date": None, "fetched_at": None},
        "qubits": {"count": None, "max": int(spec.max_qubits), "properties": None},
        "connectivity": {"all_to_all": edges is None, "directed_edges": edges},
        "instructions": [instruction(g) for g in basis] if basis else None,
        "measurement_groups": None,
        "simultaneity": None,
        "dt_s": None,
        "timing_constraints": None,
        "capabilities": capabilities,
        "notes": notes,
        "unavailable": unavailable,
    }


@lru_cache(maxsize=1)
def _sdk_provider() -> Any:
    try:
        import warnings

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            from qiskit_ibm_runtime.fake_provider import FakeProviderForBackendV2

        return FakeProviderForBackendV2()
    except Exception:  # noqa: BLE001 - not installed (an optional SDK): no SDK snapshots
        return None


def _sdk_names() -> list[str]:
    p = _sdk_provider()
    if p is None:
        return []
    import warnings

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return sorted(b.name for b in p.backends())


def from_profile(profile: Any, *, id_: str, name: str, source_kind: str) -> dict[str, Any]:
    """A QTD from a ``DeviceProfile`` (calibration snapshot)."""
    by_name: dict[str, list[dict[str, Any]]] = {}
    for g in profile.gates:
        by_name.setdefault(g.name, []).append({"qubits": list(g.qubits), "duration_s": g.duration, "error": g.error})
    names = list(dict.fromkeys([*profile.basis_gates, *by_name]))
    edges = [list(e) for e in profile.coupling_map] if profile.coupling_map is not None else None
    unavailable = ["measurement groups: not in the snapshot", "simultaneity constraints: not in the snapshot", "decompositions: not in the snapshot", "mid-circuit measurement support: not in the snapshot"]
    unavailable += [f"{u}: not in the snapshot" for u in profile.unavailable]
    return {
        "qtd": SCHEMA_ID,
        "id": id_,
        "name": name,
        "kind": "hardware",
        "technology": None,
        "source": {"kind": source_kind, "detail": profile.source_detail, "calibration_ref": profile.content_hash, "calibration_date": profile.calibration_date, "fetched_at": profile.fetched_at},
        "qubits": {
            "count": int(profile.num_qubits),
            "max": int(profile.num_qubits),
            "properties": [
                {"index": q.index, "t1_s": q.T1, "t2_s": q.T2, "readout_error": q.readout_error, "prob_meas0_prep1": q.prob_meas0_prep1, "prob_meas1_prep0": q.prob_meas1_prep0, "frequency_hz": q.frequency}
                for q in profile.qubits
            ],
        },
        "connectivity": {"all_to_all": edges is None, "directed_edges": edges},
        "instructions": [instruction(n, by_name.get(n)) for n in names],
        "measurement_groups": None,
        "simultaneity": None,
        "dt_s": profile.dt,
        "timing_constraints": dict(profile.timing_constraints) if profile.timing_constraints else None,
        "capabilities": {"statevector": False, "mid_circuit_measure": None, "available": False, "unavailable_reason": "a recorded snapshot of a device: inspect and compile against it; it does not run jobs"},
        "unavailable": unavailable,
    }


def _from_sdk(name: str) -> dict[str, Any]:
    import warnings

    from qstudio_middleware.profiles import from_backend

    p = _sdk_provider()
    if p is None:
        raise QTDError("no SDK snapshots here: qiskit-ibm-runtime is not installed")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        backend = p.backend(name)
        profile = from_backend(backend)
    return from_profile(profile, id_=f"sdk:{name}", name=name, source_kind="sdk-snapshot")


def _user_path(name: str) -> Path:
    if not _NAME.match(name):
        raise QTDError(f"{name!r}: a target name is 1-80 letters, digits, '.', '_' or '-'")
    return _data_dir() / f"{name}.qtd.json"


def _from_user(name: str) -> dict[str, Any]:
    path = _user_path(name)
    if not path.is_file():
        raise QTDError(f"no imported target {name!r}")
    doc = json.loads(path.read_text(encoding="utf-8"))
    validate(doc)
    return doc


# -- the API the SDK and the routes use ------------------------------------------------------------------------


def _backend_source(name: str) -> str:
    from qstudio_exec import get_backend

    if name == "menos":
        return "menos"
    return "simulator" if getattr(get_backend(name), "kind", "simulator") == "simulator" else "provider"


def list_targets() -> list[dict[str, Any]]:
    """Every target, briefly: id, name, kind and source kind (the full QTD from ``get``)."""
    from qstudio_exec import backend_names

    from qstudio_exec import get_backend

    out = [{"id": f"backend:{n}", "name": n, "kind": "simulator" if getattr(get_backend(n), "kind", "simulator") == "simulator" else "hardware", "source": _backend_source(n)} for n in backend_names()]
    out += [{"id": f"sdk:{n}", "name": n, "kind": "hardware", "source": "sdk-snapshot"} for n in _sdk_names()]
    d = _data_dir()
    if d.is_dir():
        for f in sorted(d.glob("*.qtd.json")):
            out.append({"id": f"user:{f.name[: -len('.qtd.json')]}", "name": f.name[: -len(".qtd.json")], "kind": "imported", "source": "user-imported"})
    return out


def get(target_id: str) -> dict[str, Any]:
    kind, _, name = target_id.partition(":")
    if kind == "backend":
        from qstudio_exec import backend_names

        if name not in backend_names():
            raise QTDError(f"no backend {name!r} on this install")
        doc = _from_backend(name)
    elif kind == "sdk":
        if name not in _sdk_names():
            raise QTDError(f"no SDK snapshot {name!r}")
        doc = _from_sdk(name)
    elif kind == "user":
        doc = _from_user(name)
    else:
        raise QTDError(f"{target_id!r}: a target id is backend:<name>, sdk:<name> or user:<name>")
    validate(doc)
    return doc


def register(doc: dict[str, Any]) -> dict[str, Any]:
    """Import a QTD file the person supplies: validated, its id rewritten to ``user:<name>``, kept as a file."""
    if not isinstance(doc, dict):
        raise QTDError("a QTD is a JSON object")
    name = str(doc.get("name") or "")
    path = _user_path(name)
    doc = {**doc, "id": f"user:{name}"}
    src = dict(doc.get("source") or {})
    if src.get("kind") not in ("user-imported", "user-authored-template"):
        src["kind"] = "user-imported"
    src.setdefault("detail", "imported by the user")
    doc["source"] = src
    if doc.get("kind") == "template":
        doc["source"]["kind"] = "user-authored-template"
    validate(doc)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(doc, indent=2, sort_keys=True), encoding="utf-8")
    tmp.replace(path)
    return doc


def remove(name: str) -> bool:
    path = _user_path(name)
    if path.is_file():
        path.unlink()
        return True
    return False
