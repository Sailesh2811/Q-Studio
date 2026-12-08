"""Canonical JSON serialisation and content hashing.

The same document must always serialise to the same bytes: keys are sorted,
separators are fixed, non-ASCII is escaped and floats use Python's shortest
round-trip repr. NaN/Infinity are rejected because they are not JSON.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def content_hash(obj: Any) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(obj).encode("ascii")).hexdigest()
