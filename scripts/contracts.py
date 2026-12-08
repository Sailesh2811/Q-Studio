"""Frozen contracts (Phase 1.12 M4): snapshots in ``contracts/`` and a classifier for breaking changes.

    uv run python scripts/contracts.py check                 # code vs snapshots; fails on a breaking or stale one
    uv run python scripts/contracts.py check --against REF   # also: committed snapshots vs those at git REF
    uv run python scripts/contracts.py update                # rewrite the snapshots (refuses unaccepted breaks)
    uv run python scripts/contracts.py list                  # the contracts and their files

Contracts (docs/release/COMPATIBILITY.md says what each promises):

=====================  ====================================================================
``openapi-control``    the main API's OpenAPI document (control plane included)
``routes-extra``       routes outside OpenAPI (WebSockets, internal instance callbacks)
``openapi-instance``   a deployed instance's runtime API (fixture bundle)
``schemas``            sha256 of every released ``schemas/*.json`` (IR, graph, manifests,
                       ``.qgraph.yaml``): a released schema file never changes
``port-compat``        which output port kind may connect to which input kind
``node-manifests``     every node type: ports, parameters, kind
``cli``                every ``qstudio`` command and its parameters
``db-sqlite``          tables, columns and indexes after every migration (SQLite)
``db-postgres``        the same on PostgreSQL (only with ``QSTUDIO_CONTRACTS_PG_URL``)
``migrations``         sha256 of every migration step: steps are append-only
``config-keys``        the key paths of ``config/*.yaml``
=====================  ====================================================================

A difference is classified. **Additive** ones (a new path, an optional field, a new command, an
appended migration step) only need ``update``. **Breaking** ones (something removed or renamed, a new
required request field, a narrowed type or enum, a removed status code, an edited migration step)
fail ``check`` and are refused by ``update`` unless ``contracts/accepted-breaks.yaml`` lists the
change with a reason, a reviewer and the release that ships it.

``--against REF`` compares the committed snapshots with those at a git ref (CI: the base of a pull
request, or the previous commit on main), so a snapshot edited by hand cannot hide a break either.

Everything runs on a scratch database and home directory, never the user's.
"""

from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOTS = ROOT / "contracts"
ACCEPTED = SNAPSHOTS / "accepted-breaks.yaml"

Json = Any


@dataclass(frozen=True)
class Change:
    contract: str
    where: str
    what: str
    breaking: bool

    @property
    def id(self) -> str:
        """The text an accepted-breaks entry quotes in ``change``."""
        return f"{self.where}: {self.what}"

    def __str__(self) -> str:
        return f"[{'BREAKING' if self.breaking else 'additive'}] {self.contract}: {self.id}"


# -- JSON Schema comparison (OpenAPI bodies and parameters, node parameters, deploy-file specs) ------------


class SchemaDiff:
    """Compares two JSON Schemas (with ``$ref`` into their own documents).

    ``direction`` is ``request`` (what a client sends: narrowing breaks it) or ``response`` (what a client
    reads: removing or widening breaks it). Adding an enum value to a response is additive: clients must
    tolerate values they do not know (COMPATIBILITY.md).
    """

    def __init__(self, old_doc: Json, new_doc: Json, emit: Callable[[str, str, bool], None]) -> None:
        self.old_doc, self.new_doc, self.emit = old_doc, new_doc, emit
        self._seen: set[tuple[str, str, str]] = set()

    @staticmethod
    def _resolve(doc: Json, schema: Json) -> tuple[Json, str]:
        ref = ""
        for _ in range(32):
            if not isinstance(schema, dict) or "$ref" not in schema:
                break
            ref = schema["$ref"]
            node: Json = doc
            for part in ref.lstrip("#/").split("/"):
                node = node.get(part, {}) if isinstance(node, dict) else {}
            extra = {k: v for k, v in schema.items() if k != "$ref"}
            schema = {**node, **extra} if extra else node
        return schema if isinstance(schema, dict) else {}, ref

    @staticmethod
    def _variants(schema: Json) -> list[Json]:
        for key in ("anyOf", "oneOf"):
            if key in schema:
                return list(schema[key])
        return [schema]

    def _types(self, doc: Json, schema: Json) -> set[str] | None:
        """The JSON types a schema admits; None = any."""
        out: set[str] = set()
        for v in self._variants(schema):
            v, _ = self._resolve(doc, v)
            if "anyOf" in v or "oneOf" in v:
                sub = self._types(doc, v)
                if sub is None:
                    return None
                out |= sub
                continue
            t = v.get("type")
            if t is None:
                if "const" in v or "enum" in v:
                    vals = v.get("enum", [v.get("const")])
                    out |= {_json_type(x) for x in vals}
                    continue
                if "properties" in v:
                    out.add("object")
                    continue
                if "allOf" in v:
                    return None
                return None
            out |= set(t) if isinstance(t, list) else {t}
        if "integer" in out:
            out.add("integer")
        return out

    @staticmethod
    def _enum(schema: Json) -> set[str] | None:
        if "enum" in schema:
            return {json.dumps(x, sort_keys=True) for x in schema["enum"]}
        if "const" in schema:
            return {json.dumps(schema["const"], sort_keys=True)}
        return None

    def compare(self, old: Json, new: Json, where: str, direction: str, depth: int = 0) -> None:
        o, oref = self._resolve(self.old_doc, old)
        n, nref = self._resolve(self.new_doc, new)
        key = (oref or str(id(o)), nref or str(id(n)), direction)
        if (oref or nref) and key in self._seen:
            return
        if oref or nref:
            self._seen.add(key)
        if depth > 40:
            return
        req = direction == "request"
        ot, nt = self._types(self.old_doc, o), self._types(self.new_doc, n)
        if req:
            if ot is None and nt is not None:
                self.emit(where, f"type narrowed from any to {sorted(nt)}", True)
            elif ot is not None and nt is not None:
                lost = ot - nt - ({"integer"} if "number" in nt else set())
                if lost:
                    self.emit(where, f"type narrowed: {sorted(lost)} no longer accepted", True)
                gained = nt - ot
                if gained:
                    self.emit(where, f"type widened: {sorted(gained)} also accepted", False)
        else:
            if nt is None and ot is not None:
                self.emit(where, f"type widened from {sorted(ot)} to any", True)
            elif ot is not None and nt is not None:
                gained = nt - ot - ({"integer"} if "number" in ot else set())
                if gained:
                    self.emit(where, f"type widened: may now be {sorted(gained)}", True)
                lost = ot - nt
                if lost:
                    self.emit(where, f"type narrowed: never {sorted(lost)} any more", False)
        # enums on single-variant schemas
        oe, ne = self._enum_all(self.old_doc, o), self._enum_all(self.new_doc, n)
        if oe is not None and ne is not None:
            if req and oe - ne:
                self.emit(where, f"enum values removed: {sorted(oe - ne)}", True)
            elif req and ne - oe:
                self.emit(where, f"enum values added: {sorted(ne - oe)}", False)
            elif not req and ne - oe:
                self.emit(where, f"enum values added: {sorted(ne - oe)}", False)
            elif not req and oe - ne:
                self.emit(where, f"enum values removed: {sorted(oe - ne)}", False)
        elif req and oe is None and ne is not None:
            self.emit(where, f"now limited to the values {sorted(ne)}", True)
        if req:
            self._bounds(o, n, where)
        # object properties
        op, np_ = self._props(self.old_doc, o), self._props(self.new_doc, n)
        oreq, nreq = self._required(self.old_doc, o), self._required(self.new_doc, n)
        if op is not None and np_ is not None:
            for name in sorted(set(op) - set(np_)):
                self.emit(f"{where}.{name}", "field removed", True)
            for name in sorted(set(np_) - set(op)):
                if req and name in nreq:
                    self.emit(f"{where}.{name}", "new required field", True)
                else:
                    self.emit(f"{where}.{name}", "field added", False)
            for name in sorted(set(op) & set(np_)):
                if req and name in nreq and name not in oreq:
                    self.emit(f"{where}.{name}", "field became required", True)
                if not req and name in oreq and name not in nreq:
                    self.emit(f"{where}.{name}", "field no longer always present", True)
                self.compare(op[name], np_[name], f"{where}.{name}", direction, depth + 1)
        # arrays and maps
        oi, ni = self._single(self.old_doc, o, "items"), self._single(self.new_doc, n, "items")
        if oi is not None and ni is not None:
            self.compare(oi, ni, f"{where}[]", direction, depth + 1)
        oa, na = self._single(self.old_doc, o, "additionalProperties"), self._single(self.new_doc, n, "additionalProperties")
        if isinstance(oa, dict) and isinstance(na, dict):
            self.compare(oa, na, f"{where}{{}}", direction, depth + 1)
        if req and oa is not False and na is False and op is not None:
            self.emit(where, "extra fields now refused", True)

    def _enum_all(self, doc: Json, schema: Json) -> set[str] | None:
        out: set[str] = set()
        for v in self._variants(schema):
            v, _ = self._resolve(doc, v)
            e = self._enum(v)
            if e is None:
                if v.get("type") == "null" or v == {"type": "null"}:
                    out.add("null")
                    continue
                return None
            out |= e
        return out

    def _props(self, doc: Json, schema: Json) -> dict[str, Json] | None:
        found: dict[str, Json] | None = None
        for v in self._variants(schema):
            v, _ = self._resolve(doc, v)
            if "properties" in v:
                found = {**(found or {}), **v["properties"]}
        return found

    def _required(self, doc: Json, schema: Json) -> set[str]:
        out: set[str] = set()
        for v in self._variants(schema):
            v, _ = self._resolve(doc, v)
            out |= set(v.get("required", []))
        return out

    def _single(self, doc: Json, schema: Json, key: str) -> Json:
        for v in self._variants(schema):
            v, _ = self._resolve(doc, v)
            if key in v:
                return v[key]
        return None

    def _bounds(self, o: Json, n: Json, where: str) -> None:
        for k in ("maximum", "exclusiveMaximum", "maxLength", "maxItems", "maxProperties"):
            if k in n and (k not in o or _num(n[k]) < _num(o[k])):
                self.emit(where, f"{k} lowered to {n[k]} (was {o.get(k, 'unbounded')})", True)
            elif k in o and (k not in n or _num(n[k]) > _num(o[k])):
                self.emit(where, f"{k} raised to {n.get(k, 'unbounded')} (was {o[k]})", False)
        for k in ("minimum", "exclusiveMinimum", "minLength", "minItems", "minProperties"):
            if k in n and (k not in o or _num(n[k]) > _num(o[k])):
                self.emit(where, f"{k} raised to {n[k]} (was {o.get(k, 'none')})", True)
            elif k in o and (k not in n or _num(n[k]) < _num(o[k])):
                self.emit(where, f"{k} lowered to {n.get(k, 'none')} (was {o[k]})", False)
        if "pattern" in n and o.get("pattern") != n["pattern"]:
            self.emit(where, f"pattern changed to {n['pattern']!r}", True)


def _num(v: Any) -> float:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def _json_type(x: Any) -> str:
    if x is None:
        return "null"
    if isinstance(x, bool):
        return "boolean"
    if isinstance(x, int):
        return "integer"
    if isinstance(x, float):
        return "number"
    if isinstance(x, str):
        return "string"
    if isinstance(x, list):
        return "array"
    return "object"


# -- classifiers -------------------------------------------------------------------------------------------

METHODS = ("get", "put", "post", "delete", "patch", "head", "options", "trace")


def classify_openapi(name: str, old: Json, new: Json) -> list[Change]:
    out: list[Change] = []

    def emit(where: str, what: str, breaking: bool) -> None:
        out.append(Change(name, where, what, breaking))

    sd = SchemaDiff(old, new, emit)
    opaths, npaths = old.get("paths", {}), new.get("paths", {})
    for path in sorted(set(opaths) - set(npaths)):
        emit(path, "path removed", True)
    for path in sorted(set(npaths) - set(opaths)):
        emit(path, "path added", False)
    for path in sorted(set(opaths) & set(npaths)):
        for method in METHODS:
            o, n = opaths[path].get(method), npaths[path].get(method)
            where = f"{method.upper()} {path}"
            if o and not n:
                emit(where, "operation removed", True)
            elif n and not o:
                emit(where, "operation added", False)
            elif o and n:
                _classify_operation(sd, emit, where, o, n)
    return out


def _classify_operation(sd: SchemaDiff, emit: Callable[[str, str, bool], None], where: str, o: Json, n: Json) -> None:
    if not o.get("security") and n.get("security"):
        emit(where, "authentication now required", True)

    def params(op: Json, doc: Json) -> dict[tuple[str, str], Json]:
        res = {}
        for p in op.get("parameters", []):
            p, _ = SchemaDiff._resolve(doc, p)
            res[(p.get("in", ""), p.get("name", ""))] = p
        return res

    op_, np_ = params(o, sd.old_doc), params(n, sd.new_doc)
    for k in sorted(set(op_) - set(np_)):
        emit(f"{where} {k[0]} parameter {k[1]}", "parameter removed", True)
    for k in sorted(set(np_) - set(op_)):
        required = np_[k].get("required", False)
        emit(f"{where} {k[0]} parameter {k[1]}", "new required parameter" if required else "optional parameter added", bool(required))
    for k in sorted(set(op_) & set(np_)):
        if np_[k].get("required") and not op_[k].get("required"):
            emit(f"{where} {k[0]} parameter {k[1]}", "parameter became required", True)
        sd.compare(op_[k].get("schema", {}), np_[k].get("schema", {}), f"{where} {k[0]} parameter {k[1]}", "request")
    ob, nb = o.get("requestBody"), n.get("requestBody")
    if nb and not ob:
        emit(f"{where} body", "request body added" + (" (required)" if nb.get("required") else ""), bool(nb.get("required")))
    elif ob and not nb:
        emit(f"{where} body", "request body removed", True)
    elif ob and nb:
        if nb.get("required") and not ob.get("required"):
            emit(f"{where} body", "request body became required", True)
        oc, nc = ob.get("content", {}), nb.get("content", {})
        for media in sorted(set(oc) - set(nc)):
            emit(f"{where} body {media}", "request media type removed", True)
        for media in sorted(set(oc) & set(nc)):
            sd.compare(oc[media].get("schema", {}), nc[media].get("schema", {}), f"{where} body", "request")
    ores, nres = o.get("responses", {}), n.get("responses", {})
    for code in sorted(set(ores) - set(nres)):
        emit(f"{where} -> {code}", "response status removed", True)
    for code in sorted(set(nres) - set(ores)):
        emit(f"{where} -> {code}", "response status added", False)
    for code in sorted(set(ores) & set(nres)):
        oc, nc = ores[code].get("content", {}) or {}, nres[code].get("content", {}) or {}
        for media in sorted(set(oc) - set(nc)):
            emit(f"{where} -> {code} {media}", "response media type removed", True)
        for media in sorted(set(oc) & set(nc)):
            sd.compare(oc[media].get("schema", {}), nc[media].get("schema", {}), f"{where} -> {code}", "response")


def classify_sets(name: str, old: Json, new: Json, noun: str) -> list[Change]:
    """Lists of names (routes, config keys): a removal breaks."""
    o, n = set(old), set(new)
    return [Change(name, x, f"{noun} removed", True) for x in sorted(o - n)] + [Change(name, x, f"{noun} added", False) for x in sorted(n - o)]


def classify_hashes(name: str, old: Json, new: Json) -> list[Change]:
    """{file: sha256}: a released file never changes."""
    out = []
    for k in sorted(set(old) - set(new)):
        out.append(Change(name, k, "removed", True))
    for k in sorted(set(new) - set(old)):
        out.append(Change(name, k, "added", False))
    for k in sorted(set(old) & set(new)):
        if old[k] != new[k]:
            out.append(Change(name, k, "content changed (a released schema is immutable: add a new version)", True))
    return out


def classify_migrations(name: str, old: Json, new: Json) -> list[Change]:
    """{namespace: [sha256 per step]}: steps are append-only."""
    out = []
    for ns in sorted(set(old) - set(new)):
        out.append(Change(name, ns, "migration namespace removed", True))
    for ns in sorted(set(new) - set(old)):
        out.append(Change(name, ns, f"migration namespace added ({len(new[ns])} steps)", False))
    for ns in sorted(set(old) & set(new)):
        o, n = old[ns], new[ns]
        for i, h in enumerate(o, start=1):
            if i > len(n):
                out.append(Change(name, f"{ns} step {i}", "migration step removed", True))
            elif n[i - 1] != h:
                out.append(Change(name, f"{ns} step {i}", "released migration step edited (steps are append-only)", True))
        for i in range(len(o) + 1, len(n) + 1):
            out.append(Change(name, f"{ns} step {i}", "migration step appended", False))
    return out


def classify_db(name: str, old: Json, new: Json) -> list[Change]:
    """{table: {columns: {name: {type, notnull, default, pk}}, indexes: {name: {...}}}}."""
    out = []
    for t in sorted(set(old) - set(new)):
        out.append(Change(name, t, "table dropped", True))
    for t in sorted(set(new) - set(old)):
        out.append(Change(name, t, "table added", False))
    for t in sorted(set(old) & set(new)):
        oc, nc = old[t]["columns"], new[t]["columns"]
        for c in sorted(set(oc) - set(nc)):
            out.append(Change(name, f"{t}.{c}", "column dropped", True))
        for c in sorted(set(nc) - set(oc)):
            col = nc[c]
            if col.get("notnull") and col.get("default") is None and not col.get("pk"):
                out.append(Change(name, f"{t}.{c}", "NOT NULL column without a default added (old code cannot insert)", True))
            else:
                out.append(Change(name, f"{t}.{c}", "column added", False))
        for c in sorted(set(oc) & set(nc)):
            if oc[c].get("type") != nc[c].get("type"):
                out.append(Change(name, f"{t}.{c}", f"column type changed {oc[c].get('type')} -> {nc[c].get('type')}", True))
            if nc[c].get("notnull") and not oc[c].get("notnull"):
                out.append(Change(name, f"{t}.{c}", "column became NOT NULL", True))
        oi, ni = old[t].get("indexes", {}), new[t].get("indexes", {})
        for i in sorted(set(oi) - set(ni)):
            # A dropped unique index changes what the database guarantees; a plain one only speed.
            out.append(Change(name, f"{t} index {i}", "unique index dropped" if oi[i].get("unique") else "index dropped", bool(oi[i].get("unique"))))
        for i in sorted(set(ni) - set(oi)):
            out.append(Change(name, f"{t} index {i}", "unique index added" if ni[i].get("unique") else "index added", bool(ni[i].get("unique"))))
        for i in sorted(set(oi) & set(ni)):
            if oi[i] != ni[i]:
                out.append(Change(name, f"{t} index {i}", "index definition changed", bool(ni[i].get("unique"))))
    return out


def classify_cli(name: str, old: Json, new: Json) -> list[Change]:
    """{"qstudio a b": {"params": {name: {...}}}}."""
    out = []
    for cmd in sorted(set(old) - set(new)):
        out.append(Change(name, cmd, "command removed", True))
    for cmd in sorted(set(new) - set(old)):
        out.append(Change(name, cmd, "command added", False))
    for cmd in sorted(set(old) & set(new)):
        op, np_ = old[cmd]["params"], new[cmd]["params"]
        for p in sorted(set(op) - set(np_)):
            out.append(Change(name, f"{cmd} {p}", f"{op[p]['kind']} removed", True))
        for p in sorted(set(np_) - set(op)):
            req = np_[p]["required"]
            out.append(Change(name, f"{cmd} {p}", f"new required {np_[p]['kind']}" if req else f"{np_[p]['kind']} added", bool(req)))
        for p in sorted(set(op) & set(np_)):
            o, n = op[p], np_[p]
            where = f"{cmd} {p}"
            lost = set(o["opts"]) - set(n["opts"])
            if lost:
                out.append(Change(name, where, f"option spelling removed: {sorted(lost)}", True))
            if n["required"] and not o["required"]:
                out.append(Change(name, where, "became required", True))
            if o["type"] != n["type"]:
                out.append(Change(name, where, f"type changed {o['type']} -> {n['type']}", True))
            if o["default"] != n["default"]:
                out.append(Change(name, where, f"default changed {o['default']!r} -> {n['default']!r}", True))
            if o.get("choices") and n.get("choices") and set(o["choices"]) - set(n["choices"]):
                out.append(Change(name, where, f"choices removed: {sorted(set(o['choices']) - set(n['choices']))}", True))
            if o["is_flag"] != n["is_flag"] or o["multiple"] != n["multiple"] or o["nargs"] != n["nargs"]:
                out.append(Change(name, where, "flag/multiple/nargs changed", True))
    return out


def classify_manifests(name: str, old: Json, new: Json) -> list[Change]:
    """{node id: manifest}: ports by name, parameters as a request schema."""
    out: list[Change] = []

    def emit(where: str, what: str, breaking: bool) -> None:
        out.append(Change(name, where, what, breaking))

    for nid in sorted(set(old) - set(new)):
        emit(nid, "node type removed", True)
    for nid in sorted(set(new) - set(old)):
        emit(nid, "node type added", False)
    for nid in sorted(set(old) & set(new)):
        o, n = old[nid], new[nid]
        for field in ("kind", "node_type", "engine", "unitary"):
            if o.get(field) != n.get(field):
                emit(f"{nid}.{field}", f"changed {o.get(field)!r} -> {n.get(field)!r}", True)
        for side in ("inputs", "outputs"):
            op = {p["name"]: p for p in o.get(side, [])}
            np_ = {p["name"]: p for p in n.get(side, [])}
            for p in sorted(set(op) - set(np_)):
                emit(f"{nid} {side[:-1]} {p}", "port removed", True)
            for p in sorted(set(np_) - set(op)):
                emit(f"{nid} {side[:-1]} {p}", "port added", False)
            for p in sorted(set(op) & set(np_)):
                for field in ("kind", "arity", "slot"):
                    if op[p].get(field) != np_[p].get(field):
                        emit(f"{nid} {side[:-1]} {p}", f"port {field} changed {op[p].get(field)!r} -> {np_[p].get(field)!r}", True)
        SchemaDiff(o.get("params", {}), n.get("params", {}), emit).compare(o.get("params", {}), n.get("params", {}), f"{nid} params", "request")
    return out


def classify_port_compat(name: str, old: Json, new: Json) -> list[Change]:
    """Which output kind may feed which input kind: a connection that was allowed must stay allowed."""
    out = [Change(name, f"port kind {k}", "port kind removed", True) for k in sorted(set(old["families"]) - set(new["families"]))]
    out += [Change(name, f"port kind {k}", "port kind added", False) for k in sorted(set(new["families"]) - set(old["families"]))]
    for src, row in old["matrix"].items():
        for dst, cell in row.items():
            now = new["matrix"].get(src, {}).get(dst)
            if cell.get("ok") and now is not None and not now.get("ok"):
                out.append(Change(name, f"{src} -> {dst}", "connection no longer allowed", True))
            elif cell.get("ok") and now is not None and now.get("edge") != cell.get("edge"):
                out.append(Change(name, f"{src} -> {dst}", f"edge kind changed {cell.get('edge')} -> {now.get('edge')}", True))
            elif not cell.get("ok") and now is not None and now.get("ok"):
                out.append(Change(name, f"{src} -> {dst}", "connection now allowed", False))
    out += [Change(name, "edge kinds", f"removed {sorted(set(old['edge_kinds']) - set(new['edge_kinds']))}", True)] if set(old["edge_kinds"]) - set(new["edge_kinds"]) else []
    return out


def classify_routes(name: str, old: Json, new: Json) -> list[Change]:
    return classify_sets(name, old, new, "route")


def classify_config(name: str, old: Json, new: Json) -> list[Change]:
    return classify_sets(name, old, new, "config key")


# -- producers (each runs on scratch state) ----------------------------------------------------------------

_SCRATCH: Path | None = None


def scratch() -> Path:
    """A scratch HOME/DB for importing the app; never the user's ~/.qstudio, Postgres, Redis or bucket."""
    global _SCRATCH
    if _SCRATCH is None:
        _SCRATCH = Path(tempfile.mkdtemp(prefix="qstudio-contracts-"))
        atexit.register(shutil.rmtree, _SCRATCH, True)
        for var in ("QSTUDIO_DATABASE_URL", "DATABASE_URL", "QSTUDIO_REDIS_URL", "REDIS_URL", "QSTUDIO_S3_ENDPOINT", "QISKIT_IBM_TOKEN",
                    "QSTUDIO_IBM_FAKE_BACKEND", "QISKIT_IBM_BACKEND", "QISKIT_IBM_INSTANCE", "QSTUDIO_ENV", "QSTUDIO_ROLE"):
            os.environ.pop(var, None)
        os.environ.update(
            HOME=str(_SCRATCH / "home"),
            QSTUDIO_DB=str(_SCRATCH / "runs.db"),
            QSTUDIO_OBJECTS_DIR=str(_SCRATCH / "objects"),
            QSTUDIO_BLOB_CACHE=str(_SCRATCH / "blobs"),
            QSTUDIO_CLI_CONFIG=str(_SCRATCH / "cli.json"),
            QSTUDIO_SEED_CATALOG="off",
            QSTUDIO_PLATFORM_LOOPS="off",
            QSTUDIO_REAP_ORPHANS="off",
        )
        (_SCRATCH / "home").mkdir()
    return _SCRATCH


def produce_openapi_control() -> Json:
    scratch()
    from qstudio_api.main import app

    doc = app.openapi()
    return {k: v for k, v in doc.items() if k != "info"} | {"info": {"title": doc["info"]["title"]}}


def _api_routes() -> list[Any]:
    scratch()
    from qstudio_api.main import app

    return list(app.routes)


def produce_routes_extra() -> Json:
    from fastapi.routing import APIRoute, APIWebSocketRoute

    out = set()

    def add(route: Any, path: str, in_schema: bool) -> None:
        if isinstance(route, APIWebSocketRoute):
            out.add(f"WS {path}")
        elif isinstance(route, APIRoute) and not (in_schema and route.include_in_schema):
            for m in sorted(route.methods or ()):
                out.add(f"{m} {path}")

    for r in _api_routes():
        contexts = getattr(r, "effective_route_contexts", None)
        if callable(contexts):  # FastAPI >= 0.15x: an included router keeps its routes behind contexts
            for ctx in contexts():
                inc = getattr(getattr(r, "include_context", None), "include_in_schema", True)
                prefix = getattr(getattr(r, "include_context", None), "prefix", "") or ""
                add(ctx.original_route, ctx.path or prefix + getattr(ctx.original_route, "path", ""), bool(inc))
        else:
            add(r, getattr(r, "path", ""), True)
    return sorted(out)


def fixture_bundle() -> Json:
    """A deployed instance's bundle, built from a committed graph with fixed ids (the API's envelope is what is frozen)."""
    from qstudio_build import get_build_factory

    graph = json.loads((ROOT / "tests" / "fixtures" / "graphs" / "grover_builtin.json").read_text())
    ir = get_build_factory().build(graph)
    return {
        "instance_id": "inst-contract",
        "name": "contract",
        "environment": "production",
        "version": 1,
        "deployment_id": "dep-contract",
        "graph": graph,
        "ir": dict(ir.data),
        "ir_hash": ir.content_hash,
        "backend": "menos",
        "conditions": {},
        "max_jobs": 1,
        "sync_timeout_s": 30,
    }


def produce_openapi_instance() -> Json:
    scratch()
    from qstudio_api.instances.runtime import create_app

    app = create_app(fixture_bundle(), env={"QSTUDIO_INSTANCE_TOKEN": "contract"}, http=object())
    doc = app.openapi()
    # The workflow's own inputs/outputs depend on the graph deployed; the envelope is the contract.
    comps = doc.get("components", {}).get("schemas", {})
    for name in list(comps):
        if name.startswith(("WorkflowInputs", "WorkflowOutputs")):
            comps[name] = {"title": name, "type": "object", "description": "per workflow (GET /v1/schema)"}
    return {k: v for k, v in doc.items() if k != "info"}


def produce_schemas() -> Json:
    # port-compat.json is generated from the code (export_schemas.py) and has its own contract below.
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((ROOT / "schemas").glob("*.json")) if p.name != "port-compat.json"}


def produce_port_compat() -> Json:
    from qstudio_nodes import compat_table

    return compat_table()


def produce_node_manifests() -> Json:
    from qstudio_nodes import default_registry

    return {m.id: m.to_json() for m in default_registry().manifests()}


def produce_cli() -> Json:
    scratch()
    import click
    import typer

    from qstudio_cli.main import app  # type: ignore[import-untyped]

    root = typer.main.get_command(app)
    out: dict[str, Json] = {}

    def type_name(p: Any) -> str:
        t = p.type
        return str(getattr(t, "name", type(t).__name__)).lower()

    def default(p: Any) -> Json:
        d = p.default
        if callable(d):
            return "<dynamic>"
        if isinstance(d, (str, int, float, bool)) or d is None:
            return d
        if isinstance(d, (list, tuple)):
            return [str(x) for x in d]
        return str(d)

    def walk(cmd: Any, path: list[str]) -> None:
        if isinstance(cmd, click.Group) or hasattr(cmd, "commands"):
            for name in sorted(cmd.commands):
                walk(cmd.commands[name], [*path, name])
            return
        params = {}
        for p in cmd.params:
            if p.name == "help":
                continue
            params[p.name] = {
                "kind": "argument" if isinstance(p, click.Argument) else "option",
                "opts": sorted([*p.opts, *getattr(p, "secondary_opts", [])]),
                "type": type_name(p),
                "required": bool(p.required),
                "default": default(p),
                "is_flag": bool(getattr(p, "is_flag", False)),
                "multiple": bool(p.multiple),
                "nargs": p.nargs,
                "choices": sorted(map(str, getattr(p.type, "choices", []) or [])),
            }
        out[" ".join(["qstudio", *path])] = {"params": params, "extra_args": bool(cmd.context_settings.get("allow_extra_args"))}

    walk(root, [])
    return out


def _sqlite_schema(path: str) -> Json:
    import sqlite3

    db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    out: dict[str, Json] = {}
    tables = [r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
    for t in tables:
        cols = {r[1]: {"type": (r[2] or "").upper(), "notnull": bool(r[3]), "default": r[4], "pk": bool(r[5])} for r in db.execute(f"PRAGMA table_info('{t}')")}
        idx = {}
        for r in db.execute(f"PRAGMA index_list('{t}')"):
            name, unique, origin = r[1], bool(r[2]), r[3]
            if name.startswith("sqlite_autoindex"):
                name = f"auto:{origin}:" + ",".join(c[2] for c in db.execute(f"PRAGMA index_info('{name}')"))
            idx[name] = {"unique": unique, "columns": [c[2] for c in db.execute(f"PRAGMA index_info('{r[1]}')")]}
        out[t] = {"columns": cols, "indexes": idx}
    db.close()
    return out


def migrated_sqlite(path: str) -> str:
    """An empty SQLite database at ``path`` brought to head by ``qstudio migrate``'s own code."""
    from qstudio_api import migrate
    from qstudio_api import store as store_mod

    previous = store_mod._mode_override
    store_mod.set_migration_mode("none")
    try:
        st = store_mod.SqliteStore(path)
    finally:
        store_mod.set_migration_mode(previous)
    migrate.migrate_all(st)
    return path


def sqlite_schema_of(path: str) -> Json:
    return _sqlite_schema(path)


def produce_db_sqlite() -> Json:
    path = str(scratch() / "schema.db")
    if os.path.exists(path):
        os.remove(path)
    return _sqlite_schema(migrated_sqlite(path))


def pg_url() -> str | None:
    return os.environ.get("QSTUDIO_CONTRACTS_PG_URL") or None


def produce_db_postgres() -> Json:
    """Migrate a fresh database on the server named by QSTUDIO_CONTRACTS_PG_URL (created and dropped here)."""
    import psycopg

    from qstudio_api import migrate
    from qstudio_api import store as store_mod

    base = pg_url()
    assert base
    name = f"qstudio_contracts_{os.getpid()}"
    with psycopg.connect(base, autocommit=True) as admin:
        admin.execute(f'DROP DATABASE IF EXISTS "{name}"')
        admin.execute(f'CREATE DATABASE "{name}"')
    url = psycopg.conninfo.make_conninfo(base, dbname=name)
    try:
        previous = store_mod._mode_override
        store_mod.set_migration_mode("none")
        try:
            st = store_mod.PostgresStore(url)
        finally:
            store_mod.set_migration_mode(previous)
        migrate.migrate_all(st)
        out: dict[str, Json] = {}
        with psycopg.connect(url) as conn:
            for t, c, typ, nullable, dflt in conn.execute(
                "SELECT table_name, column_name, data_type, is_nullable, column_default FROM information_schema.columns "
                "WHERE table_schema = 'public' ORDER BY table_name, ordinal_position"
            ).fetchall():
                out.setdefault(t, {"columns": {}, "indexes": {}})["columns"][c] = {"type": typ.upper(), "notnull": nullable == "NO", "default": dflt, "pk": False}
            for t, c in conn.execute(
                "SELECT tc.table_name, kcu.column_name FROM information_schema.table_constraints tc JOIN information_schema.key_column_usage kcu "
                "ON tc.constraint_name = kcu.constraint_name AND tc.table_schema = kcu.table_schema WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = 'public'"
            ).fetchall():
                out[t]["columns"][c]["pk"] = True
            for t, i, d in conn.execute("SELECT tablename, indexname, indexdef FROM pg_indexes WHERE schemaname = 'public' ORDER BY 1, 2").fetchall():
                if t in out:
                    out[t]["indexes"][i] = {"unique": " UNIQUE " in d, "definition": d}
        st_conn = getattr(st._local, "conn", None)
        if st_conn is not None:
            st_conn.close()
        return out
    finally:
        with psycopg.connect(base, autocommit=True) as admin:
            admin.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')


def _step_hash(statements: Iterable[str]) -> str:
    return hashlib.sha256(json.dumps(list(statements)).encode()).hexdigest()


def produce_migrations() -> Json:
    from qstudio_api import migrate
    from qstudio_api.store import MIGRATIONS

    out = {"core": [_step_hash(s) for s in MIGRATIONS]}
    for ns, steps in migrate.namespaces():
        out[ns] = [_step_hash(s) for s in steps]
    return out


def produce_config_keys() -> Json:
    import yaml  # type: ignore[import-untyped]

    keys: set[str] = set()

    def walk(prefix: str, value: Any, depth: int) -> None:
        if isinstance(value, dict) and depth < 6:
            for k, v in value.items():
                path = f"{prefix}.{k}"
                keys.add(path)
                walk(path, v, depth + 1)

    for p in sorted((ROOT / "config").glob("*.yaml")):
        if p.name == "security-accepted.yaml":
            continue  # a dated allowlist, not configuration
        walk(p.name, yaml.safe_load(p.read_text()) or {}, 0)
    return sorted(keys)


@dataclass(frozen=True)
class Contract:
    name: str
    file: str
    produce: Callable[[], Json]
    classify: Callable[[str, Json, Json], list[Change]]
    optional: Callable[[], str | None] = lambda: None  # a reason to skip, or None


CONTRACTS = [
    Contract("openapi-control", "openapi-control.json", produce_openapi_control, classify_openapi),
    Contract("routes-extra", "routes-extra.json", produce_routes_extra, classify_routes),
    Contract("openapi-instance", "openapi-instance.json", produce_openapi_instance, classify_openapi),
    Contract("schemas", "schema-hashes.json", produce_schemas, classify_hashes),
    Contract("port-compat", "port-compat.json", produce_port_compat, classify_port_compat),
    Contract("node-manifests", "node-manifests.json", produce_node_manifests, classify_manifests),
    Contract("cli", "cli.json", produce_cli, classify_cli),
    Contract("db-sqlite", "db-schema.sqlite.json", produce_db_sqlite, classify_db),
    Contract("db-postgres", "db-schema.postgres.json", produce_db_postgres, classify_db,
             lambda: None if pg_url() else "QSTUDIO_CONTRACTS_PG_URL is not set (CI sets it)"),
    Contract("migrations", "migrations.json", produce_migrations, classify_migrations),
    Contract("config-keys", "config-keys.json", produce_config_keys, classify_config),
]


# -- accepted breaks ---------------------------------------------------------------------------------------

REQUIRED_FIELDS = ("contract", "change", "reason", "reviewer", "release")


def load_accepted(path: Path = ACCEPTED) -> tuple[list[dict[str, Any]], list[str]]:
    """The entries and the problems with them (an incomplete entry accepts nothing)."""
    import yaml  # type: ignore[import-untyped]

    if not path.is_file():
        return [], []
    doc = yaml.safe_load(path.read_text()) or {}
    entries = doc.get("accepted", []) or []
    good, problems = [], []
    for i, e in enumerate(entries, start=1):
        missing = [f for f in REQUIRED_FIELDS if not str((e or {}).get(f) or "").strip()]
        if missing:
            problems.append(f"accepted-breaks entry {i}: missing {', '.join(missing)}")
            continue
        good.append(e)
    return good, problems


def unaccepted(changes: list[Change], accepted: list[dict[str, Any]]) -> list[Change]:
    ok = {(e["contract"], str(e["change"]).strip()) for e in accepted}
    return [c for c in changes if c.breaking and (c.contract, c.id) not in ok]


# -- commands ----------------------------------------------------------------------------------------------


def dump(value: Json) -> str:
    return json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def compare(c: Contract, old: Json, new: Json) -> list[Change]:
    if dump(old) == dump(new):
        return []
    changes = c.classify(c.name, old, new)
    if not changes:
        changes = [Change(c.name, c.file, "snapshot differs (no classified change: formatting or documentation)", False)]
    return changes


def git_show(ref: str, rel: str) -> str | None:
    res = subprocess.run(["git", "show", f"{ref}:{rel}"], cwd=ROOT, capture_output=True, text=True)
    return res.stdout if res.returncode == 0 else None


def run(argv: list[str] | None = None, snapshots: Path = SNAPSHOTS, accepted_path: Path | None = None, contracts: list[Contract] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="contracts.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("command", choices=("check", "update", "list"))
    ap.add_argument("--only", action="append", default=[], help="limit to these contracts")
    ap.add_argument("--against", help="check: also compare the committed snapshots with those at this git ref")
    ap.add_argument("--require", action="append", default=[], help="fail instead of skipping these optional contracts")
    args = ap.parse_args(argv)
    todo = [c for c in (contracts or CONTRACTS) if not args.only or c.name in args.only]
    if args.command == "list":
        for c in todo:
            print(f"{c.name:18} contracts/{c.file}")
        return 0
    accepted, problems = load_accepted(accepted_path or snapshots / "accepted-breaks.yaml")
    for p in problems:
        print(p)
    failed = bool(problems)
    snapshots.mkdir(parents=True, exist_ok=True)
    for c in todo:
        skip = c.optional()
        if skip:
            if c.name in args.require:
                print(f"FAIL {c.name}: required but {skip}")
                failed = True
            else:
                print(f"skip {c.name}: {skip}")
            continue
        path = snapshots / c.file
        new = c.produce()
        old = json.loads(path.read_text()) if path.is_file() else None
        changes = [] if old is None else compare(c, old, new)
        bad = unaccepted(changes, accepted)
        for ch in changes:
            mark = "  ACCEPTED" if ch.breaking and ch not in bad else ""
            print(f"  {ch}{mark}")
        if args.command == "update":
            if bad:
                print(f"REFUSED {c.name}: {len(bad)} breaking change(s) not in contracts/accepted-breaks.yaml (see COMPATIBILITY.md)")
                failed = True
                continue
            if old is None or changes:
                path.write_text(dump(new), encoding="utf-8")
                print(f"wrote contracts/{c.file}")
            continue
        if old is None:
            print(f"FAIL {c.name}: no snapshot (run: uv run python scripts/contracts.py update)")
            failed = True
        elif bad:
            print(f"FAIL {c.name}: {len(bad)} unaccepted breaking change(s)")
            failed = True
        elif changes:
            print(f"FAIL {c.name}: snapshot is stale (additive or accepted changes; run: uv run python scripts/contracts.py update)")
            failed = True
        else:
            print(f"ok   {c.name}")
        if args.against and path.is_file():
            prev = git_show(args.against, f"contracts/{c.file}")
            if prev is not None:
                hist = compare(c, json.loads(prev), json.loads(path.read_text()))
                hbad = unaccepted(hist, accepted)
                for ch in hbad:
                    print(f"  since {args.against}: {ch}")
                if hbad:
                    print(f"FAIL {c.name}: the committed snapshot has {len(hbad)} unaccepted breaking change(s) since {args.against}")
                    failed = True
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run())
