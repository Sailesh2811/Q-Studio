"""Node definitions: JSON manifest + Python implementation class.

Every node type is described by a manifest (``manifests/<id>.json``) and an
implementation class registered under the ``qstudio.nodes`` entry-point group
(or built in). The compiler never special-cases a node type: it only calls the
hooks below, so adding an algorithm needs no compiler change.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .fragment import Fragment
from .ports import PortSpec

if TYPE_CHECKING:
    from collections.abc import Callable


class NodeKind(StrEnum):
    ALGORITHM = "algorithm"
    CIRCUIT_BLOCK = "circuit_block"
    COMPOSITE = "composite"
    MEASURE = "measure"
    STATE_PREP = "state_prep"
    LOOP = "loop"
    BRIDGE = "bridge"
    SINK = "sink"


class NodeType(StrEnum):
    """The formal node type (Phase 1.5 §1).

    The three quantum types, plus the two endpoint types the edge model needs:
    ``measurement`` nodes end a coherent segment (measure edge) and
    ``classical`` nodes only consume or produce classical values.
    """

    ALGORITHM = "algorithm"  # complete algorithm with slots; never modified
    SUBROUTINE = "subroutine"  # reusable part; ctrl/inv/power only if unitary
    CIRCUIT_BLOCK = "circuit_block"  # user circuit; unitarity auto-detected
    MEASUREMENT = "measurement"
    CLASSICAL = "classical"


@dataclass(frozen=True)
class Metadata:
    author: str = "Qaulium AI"
    license: str = "LicenseRef-Proprietary"
    docs: str = ""
    tags: tuple[str, ...] = ()

    @classmethod
    def from_json(cls, d: dict[str, Any] | None) -> Metadata:
        d = d or {}
        return cls(
            author=str(d.get("author", "Qaulium AI")),
            license=str(d.get("license", "LicenseRef-Proprietary")),
            docs=str(d.get("docs", "")),
            tags=tuple(str(t) for t in d.get("tags", [])),
        )

    def to_json(self) -> dict[str, Any]:
        return {"author": self.author, "license": self.license, "docs": self.docs, "tags": list(self.tags)}


class Engine(StrEnum):
    #: Pure circuit: composed into a coherent stage.
    QUANTUM = "quantum"
    #: Runs its own stage, may execute circuits via the executor (training,
    #: classifier evaluation, ...). Outputs are classical hand-offs.
    HYBRID = "hybrid"
    #: Classical-only node (sinks, post-processing). Reserved for richer use.
    CLASSICAL = "classical"


@dataclass(frozen=True)
class Manifest:
    id: str
    version: str
    kind: NodeKind
    engine: Engine
    label: str
    description: str
    inputs: tuple[PortSpec, ...]
    outputs: tuple[PortSpec, ...]
    params_schema: dict[str, Any]
    implementations: dict[str, str]
    #: Qubits the node allocates for itself (e.g. Shor's work register).
    #: Mapping name -> int or param name.
    registers: dict[str, int | str] = field(default_factory=dict)
    category: str = "circuit"
    #: Dynamic circuits: "source" backs its Bitstrings output with a register of
    #: the same name; "sink" may consume one inside the same circuit.
    dynamic: str | None = None
    node_type: NodeType = NodeType.ALGORITHM
    #: Whether the node's circuit is unitary. ``None`` means it depends on the
    #: params (circuit blocks), decided by ``NodeImpl.is_unitary``.
    unitary: bool | None = False
    metadata: Metadata = field(default_factory=Metadata)
    #: The classical-node contract (docs/CLASSICAL_CONTRACT.md): typed inputs and
    #: outputs with units, resources, image, determinism, loop safety.
    classical: dict[str, Any] | None = None
    #: Where the component comes from (schema v0.5; Phase 2.2 Part C): citations, tier, status, reference
    #: implementation and the acceptance check that earns "Verified". None for the earlier built-in nodes.
    provenance: dict[str, Any] | None = None

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> Manifest:
        return cls(
            id=d["id"],
            version=d["version"],
            kind=NodeKind(d["kind"]),
            engine=Engine(d.get("engine", "quantum")),
            label=d.get("label", d["id"]),
            description=d.get("description", ""),
            inputs=tuple(PortSpec.from_json(p) for p in d.get("inputs", [])),
            outputs=tuple(PortSpec.from_json(p) for p in d.get("outputs", [])),
            params_schema=d.get("params", {"type": "object"}),
            implementations=dict(d.get("implementations", {})),
            registers=dict(d.get("registers", {})),
            category=d.get("category", "circuit"),
            dynamic=d.get("dynamic"),
            node_type=NodeType(d["node_type"]),
            unitary=d.get("unitary", False),
            metadata=Metadata.from_json(d.get("metadata")),
            classical=d.get("classical"),
            provenance=d.get("provenance"),
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "kind": self.kind.value,
            "node_type": self.node_type.value,
            "unitary": self.unitary,
            "metadata": self.metadata.to_json(),
            "engine": self.engine.value,
            "label": self.label,
            "description": self.description,
            "category": self.category,
            "inputs": [p.to_json() for p in self.inputs],
            "outputs": [p.to_json() for p in self.outputs],
            "params": self.params_schema,
            "registers": self.registers,
            "implementations": self.implementations,
            **({"dynamic": self.dynamic} if self.dynamic else {}),
            **({"classical": self.classical} if self.classical else {}),
            **({"provenance": self.provenance} if self.provenance else {}),
        }

    def defaults(self) -> dict[str, Any]:
        props = self.params_schema.get("properties", {})
        return {k: v["default"] for k, v in props.items() if "default" in v}


@dataclass
class ExpandContext:
    """Everything a node needs to produce its circuit."""

    node_id: str
    params: dict[str, Any]
    #: Resolved width of each QReg port of this node (input & output names).
    widths: dict[str, int]
    #: Operator slots: slot port name -> fragment of the attached subroutine.
    operands: dict[str, Fragment]
    #: Classical inputs bound from upstream stages: port name -> value.
    inputs: dict[str, Any]


@dataclass
class ClassicalContext:
    """What a classical node gets: its parameters and its decoded inputs (by port)."""

    node_id: str
    params: dict[str, Any]
    inputs: dict[str, Any]
    #: ``load_table(table_sha256) -> pyarrow.Table``: a dataset version's rows, for
    #: nodes that read Tables (passed by reference); None outside a runner with a store.
    load_table: Callable[[str], Any] | None = None
    #: Where fields and frames are stored (``qstudio_physics.frames.FieldStore``: put/get/exists by
    #: SHA-256): the artifact store's blobs in the API, a per-run memory store elsewhere; None outside a runner.
    field_store: Any = None
    #: ``on_frame(frames_kept, step, t_physical)``: the runner's rate-limited ``frame`` events (Phase 2.0 M4).
    on_frame: Callable[[int, int, float | None], None] | None = None
    #: The org's plan perks for simulations (``{"plan", "sim_grid_cells", "sim_max_steps", "sim_frames_stored"}``,
    #: PLAN.md §18): physics nodes narrow the server caps with them. None: the server caps alone (billing off).
    sim_limits: dict[str, Any] | None = None


@dataclass
class HybridContext:
    node_id: str
    params: dict[str, Any]
    operands: dict[str, Fragment]
    inputs: dict[str, Any]
    #: ``evaluate(fragment, bindings, observable)`` -> expectation values, and
    #: ``sample(fragment, bindings, shots)`` -> counts, supplied by the router so
    #: hybrid nodes run on the stage's selected backend.
    evaluate: Callable[..., list[float]]
    sample: Callable[..., dict[str, int]]
    log: Callable[[str], None]
    seed: int | None = None
    #: The runner's loop control (live iterations, pause/cancel, caps, checkpoints);
    #: see ``library.optimizers.LoopControl``. None when run outside a runner.
    control: Any = None
    #: As on ClassicalContext: reads a dataset version's rows for Table inputs.
    load_table: Callable[[str], Any] | None = None


class NodeImpl:
    """Base class for node implementations. Override the hooks you need."""

    manifest: Manifest

    def __init__(self, manifest: Manifest) -> None:
        self.manifest = manifest

    # Ports may depend on params (e.g. a circuit block's width or θ symbols).
    def ports(self, params: dict[str, Any]) -> tuple[list[PortSpec], list[PortSpec]]:
        return list(self.manifest.inputs), list(self.manifest.outputs)

    def resolve_arity(self, port: PortSpec, params: dict[str, Any]) -> int | None:
        a = port.arity
        if a is None or isinstance(a, int):
            return a
        val = params.get(a)
        return int(val) if val is not None else None

    def register_sizes(self, params: dict[str, Any]) -> dict[str, int]:
        out: dict[str, int] = {}
        for name, size in self.manifest.registers.items():
            out[name] = size if isinstance(size, int) else int(params[size])
        return out

    def validate_params(self, params: dict[str, Any]) -> list[str]:
        return []

    def connected_problems(self, params: dict[str, Any], connected: set[str]) -> list[str]:
        """Parameter problems that depend on which input ports are ``connected`` (e.g. a secret that only matters
        when no oracle fills the slot). Each message is a build error (``bad_params``) at this node."""
        return []

    def missing_inputs(self, params: dict[str, Any], connected: set[str]) -> list[str]:
        """What this node lacks given its params and its ``connected`` input ports, beyond the manifest's required
        inputs (e.g. an input that a parameter may stand in for). Each message is a build error (``missing_input``) and names the node type itself."""
        return []

    def is_unitary(self, params: dict[str, Any]) -> bool:
        """Whether this node, with these params, is a pure gate (may be modified)."""
        return bool(self.manifest.unitary)

    def non_unitary_reason(self, params: dict[str, Any]) -> str:
        """Why ``is_unitary`` is false, for error messages."""
        if self.manifest.node_type is NodeType.ALGORITHM:
            return "it is an algorithm (complete, with its own measurement or classical control)"
        return "it is not a pure gate"

    def node_type(self, params: dict[str, Any]) -> NodeType:
        return self.manifest.node_type

    def missing_port_reason(self, port: str, direction: str, params: dict[str, Any]) -> str | None:
        """A specific explanation when a connected port does not exist for these params."""
        return None

    def resource_estimate(self, ctx: ExpandContext) -> dict[str, Any]:
        """Qubits, depth, 2-qubit gates and gate counts of this node's circuit.

        Computed from the expanded fragment (before transpilation, so depth and
        gate counts are estimates in the target's basis). Hybrid and classical
        nodes report only what they know.
        """
        from .estimate import estimate_fragment

        return estimate_fragment(self.expand(ctx))

    # Quantum engine: produce the circuit on local qubits. Local qubit layout is
    # the node's QReg input ports (port order), then QReg outputs that are not
    # passthroughs (freshly allocated), then its own registers (manifest order).
    def expand(self, ctx: ExpandContext) -> Fragment:
        raise NotImplementedError(f"{self.manifest.id} does not implement expand()")

    # Quantum engine: turn this node's measured registers into output values.
    # ``counts`` maps creg name -> {bitstring: count} for the node's cregs.
    def postprocess(self, ctx: ExpandContext, counts: dict[str, dict[str, int]]) -> dict[str, Any]:
        return {}

    # Hybrid engine: run and return output port values.
    def run_hybrid(self, ctx: HybridContext) -> dict[str, Any]:
        raise NotImplementedError(f"{self.manifest.id} does not implement run_hybrid()")

    # Classical engine: compute outputs from inputs (nodes with a contract override it;
    # without one, a classical stage hands its inputs on unchanged).
    run_classical: Any = None

    # Tables: the build-time shape of each Table output, given the input Tables'
    # shapes (see library.preprocess for the schema format); None when unknown.
    def table_schema(self, params: dict[str, Any], inputs: dict[str, Any]) -> dict[str, Any] | None:
        return None

    # Tables: how many feature columns this node takes from a Table input, and
    # what decides it (e.g. "ZZ Feature Map (n=4)"); None when it takes any number.
    def table_accepts(self, params: dict[str, Any], port: str) -> tuple[int, str] | None:
        return None


MANIFEST_DIR = Path(__file__).parent / "manifests"


def load_manifest(node_id: str) -> Manifest:
    path = MANIFEST_DIR / f"{node_id}.json"
    return Manifest.from_json(json.loads(path.read_text(encoding="utf-8")))
