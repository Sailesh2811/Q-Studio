"""Phase 2.3 M3: every injected fault is caught, and VERIFICATION.md reports the measured catch rates."""

from __future__ import annotations

import importlib.util
import sys

from conftest import ROOT

_spec = importlib.util.spec_from_file_location("drift_injection", ROOT / "scripts" / "drift_injection.py")
assert _spec and _spec.loader
drift = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = drift
_spec.loader.exec_module(drift)


def test_every_fault_class_is_injected_and_caught_and_the_page_is_current() -> None:
    rows = drift.run_suite()
    assert set(rows) == set(drift.CLASSES)
    assert all(r["variants"] > 0 for r in rows.values()), {k: r["variants"] for k, r in rows.items()}
    misses = [m for r in rows.values() for m in r["misses"]]
    assert misses == []
    assert (ROOT / "docs" / "middleware" / "VERIFICATION.md").read_text() == drift.write_doc(rows)
