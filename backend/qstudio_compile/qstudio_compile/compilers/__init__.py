"""Swappable compilers and the compiled-circuit cache.

Every transpile in the platform goes through ``compile_circuit``. It picks
the compiler named in the options (Qiskit presets by default, or pytket; a
plugin can add more under the ``qstudio.compilers`` entry-point group) and
serves repeat compiles from a cache:

* key: sha256 of the circuit (its generated source, or its OpenQASM 3),
  compiler, level, extra options, seed, a fingerprint of the target (its
  instructions and the qubits each acts on) and the compiler versions;
* in this process: an LRU of the last ``MEMORY_ENTRIES`` compiles;
* across processes: QPY in the object store (``compile/<key>.qpy`` with a
  ``.json`` beside it), when a worker installs one with ``set_store``. The
  key is the content address, so no separate index is needed.

A hit skips the compile, and also the transpilation check when one was
recorded for that compile (``remember_check``).
"""

from __future__ import annotations

import hashlib
import io
import json
import threading
import time
from collections import OrderedDict
from functools import lru_cache
from importlib.metadata import entry_points
from typing import TYPE_CHECKING, Any, Protocol

from .approximate import approximate, spec_of
from .base import Compiled, CompileError, Compiler

if TYPE_CHECKING:
    from qiskit import QuantumCircuit

    from ..base import CompileOptions

__all__ = ["CompileError", "Compiled", "Compiler", "available_compilers", "cache_stats", "compile_circuit", "get_compiler", "remember_check", "set_store"]

MEMORY_ENTRIES = 256


@lru_cache(maxsize=1)
def _registry() -> dict[str, Compiler]:
    out: dict[str, Compiler] = {}
    for ep in entry_points(group="qstudio.compilers"):
        try:
            out[ep.name] = ep.load()()
        except Exception:  # a broken plugin must not take the platform down
            continue
    if "qiskit" not in out:  # source checkout without installed metadata
        from .qiskit import QiskitCompiler

        out["qiskit"] = QiskitCompiler()
    return out


def get_compiler(name: str) -> Compiler:
    compiler = _registry().get(name)
    if compiler is None:
        raise CompileError(f"no compiler named {name!r}; installed: {', '.join(sorted(_registry()))}")
    reason = compiler.available()
    if reason:
        raise CompileError(f"compiler {name!r} is not available: {reason}")
    return compiler


def available_compilers() -> list[dict[str, Any]]:
    return [{"name": c.name, "description": c.description, "available": c.available() is None, "reason": c.available(), "levels": [0, 1, 2, 3]} for c in _registry().values()]


class _Store(Protocol):
    def put(self, key: str, data: bytes, content_type: str = ...) -> None: ...

    def get(self, key: str) -> bytes: ...


_lock = threading.Lock()
_memory: OrderedDict[str, Compiled] = OrderedDict()
_store: _Store | None = None
_stats = {"hits": 0, "store_hits": 0, "misses": 0}


def set_store(store: _Store | None) -> None:
    """Share compiled circuits between processes through an object store."""
    global _store
    _store = store


def cache_stats() -> dict[str, int]:
    with _lock:
        return dict(_stats, entries=len(_memory))


def clear_cache() -> None:
    with _lock:
        _memory.clear()
        for k in _stats:
            _stats[k] = 0


@lru_cache(maxsize=1)
def _versions() -> tuple[tuple[str, str], ...]:
    from importlib.metadata import PackageNotFoundError, version

    out = []
    for name in ("qiskit", "pytket", "pytket-qiskit", "qstudio-compile"):
        try:
            out.append((name, version(name)))
        except PackageNotFoundError:
            continue
    return tuple(out)


_fingerprints: dict[int, tuple[Any, str]] = {}


def target_fingerprint(options: CompileOptions) -> str:
    """What the target allows: its instructions and the qubits each acts on (not its error rates)."""
    backend = options.backend
    if backend is None:
        return json.dumps(["basis", sorted(options.basis_gates or ["u", "cx", "measure", "reset"]), sorted(map(tuple, options.coupling_map or []))])
    hit = _fingerprints.get(id(backend))
    if hit is not None and hit[0] is backend:
        return hit[1]
    target = getattr(backend, "target", None)
    parts: list[Any] = [getattr(backend, "name", type(backend).__name__)]
    if target is not None:
        parts.append(target.num_qubits)
        for op in sorted(target.operation_names):
            qargs = target.qargs_for_operation_name(op)
            parts.append([op, sorted(qargs) if qargs is not None else None])
    text = hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()
    _fingerprints[id(backend)] = (backend, text)
    return text


def cache_key(circuit: QuantumCircuit, options: CompileOptions, source: str | None = None) -> str | None:
    if source is None:
        from qiskit import qasm3

        try:
            source = qasm3.dumps(circuit)
        except Exception:
            return None  # cannot name the circuit reliably: compile without caching
    parts = [source, options.compiler, options.optimization_level, options.extra or {}, options.seed, target_fingerprint(options), _versions()]
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


def compile_circuit(circuit: QuantumCircuit, options: CompileOptions, *, source: str | None = None) -> Compiled:
    """Compile ``circuit`` for the target in ``options`` with the chosen compiler, through the cache.

    ``source`` is a text that fully determines the circuit (the stage's
    generated Python); without it the circuit's OpenQASM 3 is used.
    """
    compiler = get_compiler(options.compiler)
    if options.record_passes and options.observer is None:
        from dataclasses import replace as _replace

        from .passes import PassRecorder

        options = _replace(options, observer=PassRecorder(snapshots=options.pass_snapshots))
    # Progress callbacks only fire on a real compile; they never change its result.
    key = cache_key(circuit, options, source)
    if key is not None and not options.pass_snapshots:  # snapshots are taken during a compile: compile afresh
        hit = _lookup(key)
        if hit is not None:
            return hit
    if options.observer is not None:
        options.observer.start(circuit)
    t = time.perf_counter()
    spec = spec_of(options.extra or {})
    if spec is None:
        out = compiler.compile(circuit, options)
    else:
        from dataclasses import replace

        approx, info = approximate(circuit, spec)
        out = compiler.compile(approx, replace(options, extra={k: v for k, v in options.extra.items() if k != "approximate"}))
        how = f"MPS resynthesis ({info['layers']} layer(s), target fidelity {info['target_fidelity']})" if info["method"] == "mps" else f"Qiskit approximate synthesis (approximation_degree={info['degree']})"
        out.recipe = f"{how}, then {out.recipe}"
        out.approx_source, out.approx_info = approx, info
    out.compile_ms = round((time.perf_counter() - t) * 1000, 2)
    if options.observer is not None:
        out.passes = list(options.observer.records)
    if key is not None:
        out.key = key
        _remember(key, out)
    return out


def _copy(c: Compiled, key: str) -> Compiled:
    approx = c.approx_source.copy() if c.approx_source is not None else None
    return Compiled(c.circuit.copy(), c.compiler, c.optimization_level, c.recipe, c.compile_ms, cached=True, check=c.check, key=key, approx_source=approx, approx_info=c.approx_info, passes=c.passes)


def _lookup(key: str) -> Compiled | None:
    with _lock:
        hit = _memory.get(key)
        if hit is not None:
            _memory.move_to_end(key)
            _stats["hits"] += 1
            return _copy(hit, key)
    store = _store
    if store is None:
        with _lock:
            _stats["misses"] += 1
        return None
    try:
        from qiskit import qpy

        meta = json.loads(store.get(f"compile/{key}.json"))
        circuits = qpy.load(io.BytesIO(store.get(f"compile/{key}.qpy")))
        circuit = circuits[0]
    except Exception:
        with _lock:
            _stats["misses"] += 1
        return None
    found = Compiled(circuit, meta["compiler"], meta["optimization_level"], meta["recipe"], meta["compile_ms"], check=meta.get("check"), approx_info=meta.get("approx_info"), passes=meta.get("passes"))
    if found.approx_info is not None:
        found.approx_source = circuits[1]
    with _lock:
        _stats["store_hits"] += 1
        _memory[key] = found
        _trim()
    return _copy(found, key)


def _trim() -> None:
    while len(_memory) > MEMORY_ENTRIES:
        _memory.popitem(last=False)


def _meta(c: Compiled) -> bytes:
    return json.dumps({"compiler": c.compiler, "optimization_level": c.optimization_level, "recipe": c.recipe, "compile_ms": c.compile_ms, "check": c.check, "approx_info": c.approx_info, "passes": [{k: v for k, v in p.items() if k != "snapshot"} for p in c.passes] if c.passes is not None else None}).encode()


def _remember(key: str, c: Compiled) -> None:
    with _lock:
        approx = c.approx_source.copy() if c.approx_source is not None else None
        kept = [{k: v for k, v in p.items() if k != "snapshot"} for p in c.passes] if c.passes is not None else None
        _memory[key] = Compiled(c.circuit.copy(), c.compiler, c.optimization_level, c.recipe, c.compile_ms, approx_source=approx, approx_info=c.approx_info, passes=kept)
        _trim()
    store = _store
    if store is None:
        return
    try:
        from qiskit import qpy

        buf = io.BytesIO()
        qpy.dump([c.circuit] + ([c.approx_source] if c.approx_source is not None else []), buf)
        store.put(f"compile/{key}.qpy", buf.getvalue(), "application/octet-stream")
        store.put(f"compile/{key}.json", _meta(c))
    except Exception:  # the cache is an optimisation; a failed write is not a failed compile
        return


def remember_check(key: str | None, check: dict[str, Any]) -> None:
    """Record the transpilation check of a compile, so a cache hit can skip it."""
    if key is None:
        return
    with _lock:
        entry = _memory.get(key)
        if entry is None:
            return
        entry.check = {k: v for k, v in check.items() if k != "cached"}
    store = _store
    if store is not None:
        try:
            store.put(f"compile/{key}.json", _meta(entry))
        except Exception:
            return
