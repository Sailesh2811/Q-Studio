"""mypyc-compiled Build Factory. Selected with ``QSTUDIO_BUILD_FACTORY=native``.

Same source as :mod:`qstudio_build` (copied and compiled at build time); must
produce byte-identical IR — enforced by the conformance suite.
"""

from __future__ import annotations

from typing import Any

from .factory import PythonBuildFactory as _CompiledFactory


def NativeBuildFactory(registry: Any = None) -> _CompiledFactory:  # noqa: N802 - entry-point name
    """Compiled classes cannot be subclassed from Python, so this is a factory function."""
    return _CompiledFactory(registry, name="native")


__all__ = ["NativeBuildFactory"]
