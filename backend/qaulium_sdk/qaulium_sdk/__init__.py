"""The Qaulium Extension SDK, service side (docs/extensions/SDK.md).

Extensions use this package, never Qaulium Studio's internal modules, so that the internals can change
without breaking them. Every function works on the shared data model: the IR (``qstudio-ir/v0.4``), target
descriptions (``qaulium-qtd/v1``) and execution graphs (``qaulium-qeg/v1``); no extension keeps its own
circuit representation or engine.

Versioning (semver): ``VERSION`` is the SDK's own version (the distribution carries Qaulium Studio's release
version, like every package of this repository); ``API_VERSION`` is the version of the contract an extension
declares in ``engines.qaulium-sdk``. Within one major version, functions and fields are only
added; a removal or a change of meaning is a new major version, announced one minor release ahead.

Permissions: when an extension runs in the extension host (M3), the host hands it a context that allows only
what its manifest declared; these functions are what that context calls.
"""

from __future__ import annotations

VERSION = "0.2.0"
API_VERSION = "0.2"

from . import circuit, compiler, debugging, design, engine, interop, ir, noise, passes, profiling, qeg, qtd, reliability, report, verify, workload  # noqa: E402

__all__ = ["API_VERSION", "VERSION", "circuit", "compiler", "debugging", "design", "engine", "interop", "ir", "noise", "passes", "profiling", "qeg", "qtd", "reliability", "report", "verify", "workload"]
