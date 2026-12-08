"""Heuristics for personal data in a table, run before a dataset is published.

They flag what looks like personal data (by column name, and by matching a
sample of each text column's values) for the publisher to confirm or fix.
They are heuristics: a finding is a question, not a verdict, and no finding
does not prove a dataset holds none.
"""

from __future__ import annotations

import re
from typing import Any

import pyarrow as pa

NAME_HINTS = re.compile(
    r"(^|_)(e-?mail|phone|mobile|ssn|social_security|passport|national_id|nin|tax_id|iban|credit_card|card_number|"
    r"first_name|last_name|full_name|surname|address|street|postcode|zip_code|birth|dob|ip_address|patient_name)(_|$)",
    re.I,
)

PATTERNS: dict[str, re.Pattern[str]] = {
    "email address": re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
    "phone number": re.compile(r"(?<!\d)\+?\d[\d\s().-]{8,}\d(?!\d)"),
    "US social security number": re.compile(r"\b\d{3}-\d{2}-\d{4}\b"),
    "IPv4 address": re.compile(r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b"),
    "IBAN": re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"),
}
CARD = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def luhn(digits: str) -> bool:
    d = [int(c) for c in digits if c.isdigit()]
    if not 13 <= len(d) <= 19:
        return False
    total = 0
    for i, n in enumerate(reversed(d)):
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def scan(table: pa.Table, sample: int = 500) -> list[dict[str, Any]]:
    """Findings: {column, kind, reason, examples (masked)} for the publisher to review."""
    out: list[dict[str, Any]] = []
    for name in table.column_names:
        if NAME_HINTS.search(name):
            out.append({"column": name, "kind": "column name", "reason": f"the column is called “{name}”"})
        col = table.column(name)
        if not (pa.types.is_string(col.type) or pa.types.is_large_string(col.type)):
            continue
        values = [v for v in col.slice(0, sample).to_pylist() if isinstance(v, str)]
        if not values:
            continue
        for kind, pat in PATTERNS.items():
            hits = [v for v in values if pat.search(v)]
            if len(hits) >= max(2, len(values) // 50):
                out.append({"column": name, "kind": kind, "reason": f"{len(hits)} of the first {len(values)} values look like {kind}s", "examples": [mask(h) for h in hits[:3]]})
        cards = [v for v in values if (m := CARD.search(v)) and luhn(m.group(0))]
        if len(cards) >= 2:
            out.append({"column": name, "kind": "payment card number", "reason": f"{len(cards)} values pass the Luhn check of card numbers", "examples": [mask(c) for c in cards[:3]]})
    return out


def mask(value: str) -> str:
    """A finding's example with most characters hidden (the report is not a leak)."""
    v = value.strip()
    if len(v) <= 4:
        return "•" * len(v)
    return v[:2] + "•" * (len(v) - 4) + v[-2:]
