"""Typed ports and the connection-compatibility table.

The table defined here is the single source of truth for which port kinds may
be connected. It is exported to ``schemas/port-compat.json`` and consumed by the
frontend so that the canvas and the API reject connections with the same text.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Family(StrEnum):
    """Colour family on the canvas (matches the existing UI port colours)."""

    QUBITS = "qubits"
    OPERATOR = "operator"
    PARAMS = "params"
    CLASSICAL = "classical"
    RESULT = "result"
    ANY = "any"


class Kind(StrEnum):
    QREG = "QReg"
    ORACLE = "Oracle"
    UNITARY = "Unitary"
    PARAMS = "Params"
    BITSTRINGS = "Bitstrings"
    COUNTS = "Counts"
    EXPECTATION = "Expectation"
    VALUES = "Values"
    #: A dataset split bundle (train / validation / test), passed by reference.
    TABLE = "Table"
    #: A trained model: parameters, circuit structure and preprocessing to replay.
    MODEL = "Model"
    ANY = "Any"


FAMILY_OF: dict[Kind, Family] = {
    Kind.QREG: Family.QUBITS,
    Kind.ORACLE: Family.OPERATOR,
    Kind.UNITARY: Family.OPERATOR,
    Kind.PARAMS: Family.PARAMS,
    Kind.BITSTRINGS: Family.CLASSICAL,
    Kind.COUNTS: Family.CLASSICAL,
    Kind.EXPECTATION: Family.RESULT,
    Kind.VALUES: Family.RESULT,
    Kind.TABLE: Family.CLASSICAL,
    Kind.MODEL: Family.PARAMS,
    Kind.ANY: Family.ANY,
}

#: Kinds whose arity is meaningful (``QReg[n]``, ``Params[k]``, ...).
SIZED_KINDS = {Kind.QREG, Kind.ORACLE, Kind.UNITARY, Kind.PARAMS}


class EdgeClass(StrEnum):
    COHERENT = "coherent"  # circuits composed on the same qubits
    SUBROUTINE = "subroutine"  # circuit used as a gate inside another
    CLASSICAL = "classical"  # execution boundary, data handed off


class EdgeKind(StrEnum):
    """The four edge types of the formal model (recorded in the IR).

    * ``dataflow`` — a classical value hands off between stages (boundary).
    * ``compose`` — the same qubits continue into the next circuit
      (``qubit_map`` when the widths differ).
    * ``invoke`` — a subroutine/block is called as a gate, optionally with
      ``ctrl``/``inv``/``power``/``repeat`` modifiers.
    * ``measure`` — qubits enter a measurement node, ending the segment.
    """

    DATAFLOW = "dataflow"
    COMPOSE = "compose"
    INVOKE = "invoke"
    MEASURE = "measure"


def edge_kind_for(src: Kind, dst_is_measurement: bool) -> EdgeKind:
    """The edge kind implied by the source port and the target node."""
    if src is Kind.QREG:
        return EdgeKind.MEASURE if dst_is_measurement else EdgeKind.COMPOSE
    if src in (Kind.ORACLE, Kind.UNITARY):
        return EdgeKind.INVOKE
    return EdgeKind.DATAFLOW


@dataclass(frozen=True)
class PortSpec:
    name: str
    kind: Kind
    #: int, a parameter name resolved from node params (e.g. ``"n"``), or None.
    arity: int | str | None = None
    label: str | None = None
    optional: bool = False
    #: Operator input ports that act as algorithm slots (oracle, ansatz, ...).
    slot: bool = False
    #: For QReg outputs: the input port whose qubits flow through.
    passthrough: str | None = None

    @property
    def family(self) -> Family:
        return FAMILY_OF[self.kind]

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "kind": self.kind.value}
        if self.arity is not None:
            out["arity"] = self.arity
        if self.label:
            out["label"] = self.label
        if self.optional:
            out["optional"] = True
        if self.slot:
            out["slot"] = True
        if self.passthrough:
            out["passthrough"] = self.passthrough
        return out

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> PortSpec:
        return cls(
            name=d["name"],
            kind=Kind(d["kind"]),
            arity=d.get("arity"),
            label=d.get("label"),
            optional=bool(d.get("optional", False)),
            slot=bool(d.get("slot", False)),
            passthrough=d.get("passthrough"),
        )


# --- compatibility --------------------------------------------------------------

_CLASSICAL_KINDS = {
    Kind.PARAMS,
    Kind.BITSTRINGS,
    Kind.COUNTS,
    Kind.EXPECTATION,
    Kind.VALUES,
}
#: Classical kinds that only connect to their own kind (or a result sink).
_DATA_KINDS = {Kind.TABLE, Kind.MODEL}

#: Explicit rejections with a reason. Anything not listed and not allowed below
#: falls through to a generic message.
_REJECT: dict[tuple[Kind, Kind], str] = {
    (Kind.COUNTS, Kind.QREG): (
        "Counts is a measured classical result; it cannot feed live qubits "
        "(QReg). Insert a StatePrep node to re-encode it."
    ),
    (Kind.BITSTRINGS, Kind.QREG): (
        "Bitstrings are measured classical results; they cannot feed live "
        "qubits (QReg). Insert a StatePrep node to re-encode them."
    ),
    (Kind.PARAMS, Kind.QREG): (
        "Params are classical numbers; they cannot become qubits (QReg). "
        "Connect them to a Params input, or encode them with a StatePrep node."
    ),
    (Kind.EXPECTATION, Kind.QREG): (
        "An Expectation is a classical value; it cannot feed live qubits "
        "(QReg). Encode it with a StatePrep node."
    ),
    (Kind.VALUES, Kind.QREG): (
        "Values are classical data; they cannot feed live qubits (QReg)."
    ),
    (Kind.ORACLE, Kind.QREG): (
        "An Oracle is a gate, not qubits. Connect it to an algorithm's "
        "operator slot (e.g. Grover.oracle)."
    ),
    (Kind.UNITARY, Kind.QREG): (
        "A Unitary is a gate, not qubits. Connect it to an algorithm's "
        "operator slot, or wire the block's QReg output instead."
    ),
    (Kind.QREG, Kind.ORACLE): (
        "Live qubits cannot become a gate. Connect the circuit block's "
        "Unitary output to this slot instead."
    ),
    (Kind.QREG, Kind.UNITARY): (
        "Live qubits cannot become a gate. Connect the circuit block's "
        "Unitary output to this slot instead."
    ),
    (Kind.COUNTS, Kind.ORACLE): (
        "Counts cannot be used as an oracle directly. Insert a "
        "BitstringsToOracle bridge to mark the measured states."
    ),
    (Kind.BITSTRINGS, Kind.ORACLE): (
        "Bitstrings cannot be used as an oracle directly. Insert a "
        "BitstringsToOracle bridge to mark them."
    ),
    (Kind.PARAMS, Kind.ORACLE): (
        "Trained parameters cannot be used as an oracle directly. Insert a "
        "ClassifierToOracle bridge to turn a classifier into an oracle."
    ),
    (Kind.QREG, Kind.PARAMS): (
        "Live qubits cannot become classical parameters. Insert a Measure "
        "node first."
    ),
    (Kind.QREG, Kind.COUNTS): (
        "Live qubits must be measured first. Insert a Measure node."
    ),
    (Kind.QREG, Kind.BITSTRINGS): (
        "Live qubits must be measured first. Insert a Measure node."
    ),
    (Kind.QREG, Kind.EXPECTATION): (
        "Live qubits must be measured first. Insert a Measure or "
        "Expectation node."
    ),
    (Kind.QREG, Kind.VALUES): (
        "Live qubits must be measured first. Insert a Measure node."
    ),
    (Kind.QREG, Kind.ANY): (
        "Live qubits must be measured before they reach a classical sink. "
        "Insert a Measure node."
    ),
    (Kind.COUNTS, Kind.PARAMS): (
        "Counts are a histogram, not real-valued parameters."
    ),
    (Kind.BITSTRINGS, Kind.COUNTS): (
        "Bitstrings carry no frequencies; they cannot stand in for Counts."
    ),
    (Kind.TABLE, Kind.QREG): (
        "A Table is classical data; it cannot feed live qubits (QReg). Connect "
        "it to a model's data input: its feature map encodes each row."
    ),
    (Kind.TABLE, Kind.UNITARY): (
        "A Table is classical data, not a gate. Connect it to a model's data "
        "input and the feature map to the model's feature_map slot."
    ),
    (Kind.TABLE, Kind.ORACLE): (
        "A Table is classical data, not an oracle. Train a classifier on it and "
        "turn that into an oracle with ClassifierToOracle."
    ),
    (Kind.TABLE, Kind.VALUES): (
        "A Table holds many rows with named columns; this input takes one list "
        "of numbers. Connect the Table to a model's data input instead."
    ),
    (Kind.TABLE, Kind.PARAMS): (
        "A Table is data, not trained parameters."
    ),
    (Kind.MODEL, Kind.QREG): (
        "A Model is classical (trained parameters and structure); it cannot "
        "feed live qubits (QReg)."
    ),
    (Kind.MODEL, Kind.UNITARY): (
        "A Model is not a gate. Use Predict or Evaluate to apply it to data."
    ),
    (Kind.MODEL, Kind.ORACLE): (
        "A Model is not an oracle. Insert a ClassifierToOracle bridge."
    ),
    (Kind.MODEL, Kind.TABLE): (
        "A Model is not data. Use Predict to apply it to a Table."
    ),
    (Kind.QREG, Kind.TABLE): (
        "Live qubits must be measured first, and measurements are not a "
        "dataset. Tables come from Dataset nodes."
    ),
    (Kind.QREG, Kind.MODEL): (
        "Live qubits cannot become a model. Models come from training nodes."
    ),
}

#: Allowed cross-kind connections (beyond identical kinds).
_ALLOW: dict[tuple[Kind, Kind], EdgeClass] = {
    (Kind.ORACLE, Kind.UNITARY): EdgeClass.SUBROUTINE,
    (Kind.UNITARY, Kind.ORACLE): EdgeClass.SUBROUTINE,
    (Kind.COUNTS, Kind.BITSTRINGS): EdgeClass.CLASSICAL,
    (Kind.EXPECTATION, Kind.PARAMS): EdgeClass.CLASSICAL,
}


@dataclass(frozen=True)
class Compat:
    ok: bool
    edge_class: EdgeClass | None = None
    reason: str | None = None


def edge_class_for(kind: Kind) -> EdgeClass:
    if kind is Kind.QREG:
        return EdgeClass.COHERENT
    if kind in (Kind.ORACLE, Kind.UNITARY):
        return EdgeClass.SUBROUTINE
    return EdgeClass.CLASSICAL


def compat(src: Kind, dst: Kind) -> Compat:
    """Kind-level compatibility (arity is checked separately)."""
    if src == dst:
        return Compat(True, edge_class_for(src))
    if (src, dst) in _ALLOW:
        return Compat(True, _ALLOW[(src, dst)])
    if dst is Kind.ANY and (src in _CLASSICAL_KINDS or src in _DATA_KINDS):
        return Compat(True, EdgeClass.CLASSICAL)
    if dst is Kind.VALUES and src in _CLASSICAL_KINDS:
        return Compat(True, EdgeClass.CLASSICAL)
    if (src, dst) in _REJECT:
        return Compat(False, reason=_REJECT[(src, dst)])
    return Compat(
        False,
        reason=f"{src.value} output cannot connect to a {dst.value} input.",
    )


def arity_reason(src: PortSpec, src_n: int | None, dst: PortSpec, dst_n: int | None) -> str | None:
    """Return a rejection reason if resolved arities disagree."""
    if src.kind not in SIZED_KINDS or dst.kind not in SIZED_KINDS:
        return None
    if src_n is None or dst_n is None or src_n == dst_n:
        return None
    return (
        f"Width mismatch: {src.kind.value}[{src_n}] cannot connect to "
        f"{dst.kind.value}[{dst_n}]."
    )


def compat_table() -> dict[str, Any]:
    """Full matrix exported for the frontend (schemas/port-compat.json)."""
    kinds = list(Kind)
    matrix: dict[str, dict[str, Any]] = {}
    for s in kinds:
        row: dict[str, Any] = {}
        for d in kinds:
            c = compat(s, d)
            row[d.value] = (
                {"ok": True, "edge": c.edge_class.value if c.edge_class else None}
                if c.ok
                else {"ok": False, "reason": c.reason}
            )
        matrix[s.value] = row
    return {
        "version": "0.2",
        "edge_kinds": [k.value for k in EdgeKind],
        "families": {k.value: FAMILY_OF[k].value for k in kinds},
        "sized": sorted(k.value for k in SIZED_KINDS),
        "matrix": matrix,
    }
