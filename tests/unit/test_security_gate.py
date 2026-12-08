"""The public-URL lock reads the reviewer's decision, not only that a file was signed (Phase 2.5, SEC-20)."""

from __future__ import annotations

from pathlib import Path

import pytest

from qstudio_api.security_gate import signoff

HEAD = "# Security sign-off\n\nReviewer: Jane Reviewer\nOrganisation: Example Security Ltd\nDate: 2026-12-01\n"


@pytest.mark.parametrize(
    ("decision", "signed"),
    [
        ("Decision: approved\n", True),
        ("Decision: Approved with conditions\n", True),
        ("**Decision:** approved\n", True),
        ("Decision: rejected\n", False),
        ("Decision: not approved\n", False),
        ("Decision: <approved | approved with conditions>\n", False),  # the unfilled template
        ("", False),  # no decision at all
    ],
)
def test_only_an_approval_unlocks(decision: str, signed: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    f = tmp_path / "SECURITY_SIGNOFF.md"
    f.write_text(HEAD + decision)
    monkeypatch.setenv("QSTUDIO_SECURITY_SIGNOFF", str(f))
    got = signoff()
    assert got["signed"] is signed, got
    if not signed:
        assert "Decision" in got["reason"]
