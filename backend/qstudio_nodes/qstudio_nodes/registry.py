"""Node registry: discovers manifests and binds them to implementation classes.

Built-in nodes live in ``manifests/*.json`` and name their class in
``implementations.python`` (``"module:Class"``). Third-party packages register
extra nodes through the ``qstudio.nodes`` entry-point group; each entry point
resolves to a callable returning an iterable of manifest dicts.
"""

from __future__ import annotations

import importlib
import json
from functools import cache
from importlib.metadata import entry_points
from typing import Any

from .base import MANIFEST_DIR, Manifest, NodeImpl


class UnknownNodeType(KeyError):
    pass


def _load_class(ref: str) -> type[NodeImpl]:
    module, _, attr = ref.partition(":")
    cls = getattr(importlib.import_module(module), attr)
    if not (isinstance(cls, type) and issubclass(cls, NodeImpl)):
        raise TypeError(f"{ref} is not a NodeImpl subclass")
    return cls


class Registry:
    def __init__(self, manifests: list[dict[str, Any]]) -> None:
        self._impls: dict[str, NodeImpl] = {}
        for raw in manifests:
            m = Manifest.from_json(raw)
            ref = m.implementations.get("python")
            if not ref:
                raise ValueError(f"manifest {m.id} has no implementations.python")
            self._impls[m.id] = _load_class(ref)(m)

    def get(self, node_type: str) -> NodeImpl:
        try:
            return self._impls[node_type]
        except KeyError:
            raise UnknownNodeType(node_type) from None

    def __contains__(self, node_type: str) -> bool:
        return node_type in self._impls

    def ids(self) -> list[str]:
        return sorted(self._impls)

    def manifests(self) -> list[Manifest]:
        return [self._impls[i].manifest for i in self.ids()]


def builtin_manifests() -> list[dict[str, Any]]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in sorted(MANIFEST_DIR.glob("*.json"))]


def plugin_manifests() -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for ep in entry_points(group="qstudio.nodes"):
        out.extend(ep.load()())
    return out


@cache
def default_registry() -> Registry:
    return Registry(builtin_manifests() + plugin_manifests())
