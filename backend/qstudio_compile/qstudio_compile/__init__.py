"""Compiler / transpiler: lower IR stages to SDK code (Qiskit primary; PennyLane, Cirq adapters)."""

# Import Qiskit (and the primary adapter) eagerly, on the importing thread.
# Qiskit 2.6 segfaults if it is first imported inside a short-lived worker
# thread and then used from another thread — exactly what happens when the
# adapter is loaded lazily inside a FastAPI/run-pool worker. Reproducer and
# details: docs/AUDIT.md (Aer / threading).
from . import qiskit_adapter as _qiskit_adapter  # noqa: F401

from .base import Artifact, CompileOptions, SdkAdapter, available_adapters, get_adapter
from .compiler import compile_stage, lower_assembled
from .compilers import CompileError, available_compilers, compile_circuit

__all__ = [
    "Artifact",
    "CompileError",
    "CompileOptions",
    "SdkAdapter",
    "available_adapters",
    "available_compilers",
    "compile_circuit",
    "compile_stage",
    "get_adapter",
    "lower_assembled",
]
