"""Build Factory: canvas graph -> DAG -> JSON IR (qstudio-ir/v0.1) -> validate/route.

The implementation is chosen by config: env ``QSTUDIO_BUILD_FACTORY`` or the
``build_factory`` key in ``qstudio.toml`` (``"python"`` | ``"native"``). Both
resolve through the ``qstudio.build_factory`` entry-point group.
"""

from .config import get_build_factory
from .factory import PythonBuildFactory, normalise_graph
from .types import (
    GRAPH_SCHEMA,
    IR_SCHEMA,
    BuildError,
    BuildFactory,
    Diagnostic,
    IRDocument,
    TargetSpec,
    ValidationReport,
)

__all__ = [
    "GRAPH_SCHEMA",
    "IR_SCHEMA",
    "BuildError",
    "BuildFactory",
    "Diagnostic",
    "IRDocument",
    "PythonBuildFactory",
    "TargetSpec",
    "ValidationReport",
    "get_build_factory",
    "normalise_graph",
]
