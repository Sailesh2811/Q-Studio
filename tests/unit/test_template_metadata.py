"""Template gallery metadata (Phase 1.9 M8): current, and derived from what CI runs."""

from __future__ import annotations

import importlib.util
import json
import re

from conftest import ROOT

spec = importlib.util.spec_from_file_location("template_metadata", ROOT / "scripts" / "template_metadata.py")
assert spec and spec.loader
tm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tm)


def test_every_template_has_current_metadata() -> None:
    for path in sorted(tm.DIR.glob("*.qstudio.json")):
        doc = json.loads(path.read_text(encoding="utf-8"))
        want = tm.expected(path)
        assert {k: doc.get(k) for k in want} == want, f"{path.name}: run scripts/template_metadata.py --write"
        assert re.fullmatch(r"\d+\.\d+\.\d+", doc["version"])


def test_backends_are_the_ones_the_acceptance_tests_run() -> None:
    from acceptance import test_templates as acceptance

    assert tm.CIRCUIT_BACKENDS == acceptance.BACKENDS
    assert tm.REFUSED == set(acceptance.REFUSED)
    assert set(tm.META) == set(acceptance.CHECKS)
