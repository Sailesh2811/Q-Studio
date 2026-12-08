"""Data cards of the curated catalog (templates/datasets/<id>/card.json), format ``qstudio-datacard/v2``.

A card is either **hosted** (the data ships with the release: small files, each with its sha256 and
bytes) or **link_out** (only the card ships; the data stays at its source, and a user may import a
declared, size-capped subset from it: ``fetch_subset``). One rule decides both:

* hosted only when the licence, read at the source page on the date recorded in ``license_checked``,
  is one of ``public_licenses`` (config/marketplace.yaml); missing, ambiguous, non-commercial or
  no-redistribution licences are never hosted;
* large collections are link-out only, whatever their licence.

``qubits`` is explicit and computed from the real data: the largest ``n_qubits`` value when the table
has that column (circuits, Hamiltonians, kernels); otherwise the number of numeric feature columns
(one per qubit with an angle or ZZ encoder, the rule ``fits_qubits`` searches by); 0 for a
``circuit-benchmark`` or ``hamiltonian`` table without ``n_qubits``. The catalog sync refuses a
card whose ``qubits`` differs from the computed value.
"""

from __future__ import annotations

import re
from typing import Any

CARD_FORMAT = "qstudio-datacard/v2"
KINDS = ("hosted", "link_out")
#: Formats a hosted file may have (each read by datasets/readers.py).
FORMATS = ("csv", "parquet", "npz", "json")
QUBIT_TASKS = ("circuit-benchmark", "hamiltonian")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")

COMMON = ("id", "title", "kind", "task", "summary", "intended_use", "limitations", "provenance", "source_url", "authors", "citation_bibtex", "license_spdx", "license_url", "license_checked", "version")
HOSTED = ("format", "files", "sha256", "schema", "qubits")


def problems(card: dict[str, Any], public_licenses: list[str] | tuple[str, ...]) -> list[str]:
    """What is missing or wrong on a card (empty: complete)."""
    # A generated dataset's source is its generator (the card's lineage), not a web page.
    need = [k for k in COMMON if not (k == "source_url" and card.get("generator"))]
    out = [f"missing {k}" for k in need if card.get(k) in (None, "", [])]
    if card.get("card_format") != CARD_FORMAT:
        out.append(f"card_format must be {CARD_FORMAT}")
    kind = card.get("kind")
    if kind not in KINDS:
        out.append(f"kind must be one of {KINDS}")
    checked = card.get("license_checked") or {}
    if not (isinstance(checked, dict) and checked.get("url") and _DATE.match(str(checked.get("date") or "")) and checked.get("statement")):
        out.append("license_checked needs url, date (YYYY-MM-DD) and the statement as read")
    if kind == "hosted":
        out += [f"missing {k}" for k in HOSTED if card.get(k) in (None, "", [])]
        if card.get("license_spdx") not in public_licenses:
            out.append(f"a hosted dataset needs a licence that allows redistribution; {card.get('license_spdx')} is not one")
        if card.get("format") not in FORMATS:
            out.append(f"format must be one of {FORMATS}")
        files = card.get("files") or []
        data = [f for f in files if f.get("role") == "data"]
        if len(data) != 1:
            out.append("exactly one file has role 'data'")
        elif data[0].get("sha256") != card.get("sha256"):
            out.append("the card's sha256 is the data file's")
        for f in files:
            if not (f.get("path") and _SHA.match(str(f.get("sha256") or "")) and isinstance(f.get("bytes"), int)):
                out.append(f"file entry needs path, sha256 and bytes: {f}")
        if not isinstance(card.get("qubits"), int):
            out.append("qubits must be an integer")
    elif kind == "link_out":
        sub = card.get("fetch_subset")
        if sub is not None:
            if not (sub.get("url", "").startswith("https://") and _SHA.match(str(sub.get("sha256") or "")) and isinstance(sub.get("bytes"), int) and sub.get("filename")):
                out.append("fetch_subset needs an https url, sha256, bytes and filename")
            if not isinstance(card.get("max_bytes"), int):
                out.append("a fetchable link-out declares max_bytes")
    return out


def numeric_features(meta: dict[str, Any], label: str | None) -> int:
    return sum(1 for c in meta.get("columns", []) if c.get("kind") == "number" and c["name"] != label)


def computed_qubits(task: str, meta: dict[str, Any], label: str | None) -> int:
    """The qubit count the data really needs (see the module docstring)."""
    for c in meta.get("columns", []):
        if c["name"] == "n_qubits" and c.get("max") is not None:
            return int(c["max"])
    if task in QUBIT_TASKS:
        return 0
    return numeric_features(meta, label)


def schema_of(meta: dict[str, Any]) -> list[dict[str, str]]:
    return [{"name": c["name"], "type": str(c.get("type"))} for c in meta.get("columns", [])]
