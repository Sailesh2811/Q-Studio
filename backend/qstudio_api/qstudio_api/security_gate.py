"""The public-URL lock: nothing is exposed to the internet before a human security review.

The public tunnel stays locked until ``docs/SECURITY_SIGNOFF.md`` (or the file
named by ``QSTUDIO_SECURITY_SIGNOFF``) exists, names a reviewer and a date, and
records an approval:

    Reviewer: Jane Doe
    Date: 2026-11-30
    Decision: approved            (or: approved with conditions)

The file's presence alone is not enough; all three lines must parse, and any other
decision (rejected, an unfilled template) keeps the lock (Phase 2.5, SEC-20). The evidence
for that review is ``docs/THREAT_MODEL.md`` and the security test suite.
"""

from __future__ import annotations

import datetime as dt
import qstudio_config
import re
from pathlib import Path
from typing import Any

_REVIEWER = re.compile(r"^\s*\**reviewer\**\s*:\s*\**\s*(?P<v>\S.*?)\s*$", re.I | re.M)
_DECISION = re.compile(r"^\s*\**decision\**\s*:\s*\**\s*(?P<v>\S.*?)\s*$", re.I | re.M)
#: The only decisions that unlock (exactly, ignoring case and a trailing full stop).
APPROVED = ("approved", "approved with conditions")
_DATE = re.compile(r"^\s*\**date\**\s*:\s*\**\s*(?P<v>\d{4}-\d{2}-\d{2})\b", re.I | re.M)


def signoff_path() -> Path | None:
    if qstudio_config.environ.get("QSTUDIO_SECURITY_SIGNOFF"):
        return Path(qstudio_config.environ["QSTUDIO_SECURITY_SIGNOFF"])
    for base in (Path.cwd(), *Path(__file__).resolve().parents):
        if (base / "docs").is_dir() and (base / "pyproject.toml").is_file():
            return base / "docs" / "SECURITY_SIGNOFF.md"
    return None


def signoff() -> dict[str, Any]:
    """``{"signed": bool, "reviewer", "date", "reason"}`` for the public-URL lock."""
    path = signoff_path()
    locked = "Public URLs are locked until a human security review is signed off in docs/SECURITY_SIGNOFF.md (a named reviewer and a date)."
    if path is None or not path.is_file():
        return {"signed": False, "reviewer": None, "date": None, "reason": locked}
    text = path.read_text(errors="replace")
    reviewer, date = _REVIEWER.search(text), _DATE.search(text)
    if not reviewer or not date:
        return {"signed": False, "reviewer": None, "date": None, "reason": f"{path.name} must name a reviewer and a date (Reviewer: …, Date: YYYY-MM-DD). " + locked}
    try:
        day = dt.date.fromisoformat(date.group("v"))
    except ValueError:
        return {"signed": False, "reviewer": None, "date": None, "reason": f"{path.name} has an invalid date. " + locked}
    decision = _DECISION.search(text)
    said = decision.group("v").strip().rstrip(".").lower() if decision else None
    if said not in APPROVED:
        why = f"its Decision is {decision.group('v')!r}" if decision else "it records no Decision"
        return {"signed": False, "reviewer": None, "date": None, "reason": f"{path.name} does not approve ({why}; expected 'Decision: approved' or 'Decision: approved with conditions'). " + locked}
    return {"signed": True, "reviewer": reviewer.group("v"), "date": day.isoformat(), "reason": None}
