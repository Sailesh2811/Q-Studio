"""Honesty checks (extension spec §9): the capability matrix is complete and every non-implemented row says
why; every estimate is marked as one and rendered with the word "estimate"; nothing shipped in the
extensions carries demo data."""

from __future__ import annotations

import importlib.util
import json
import re
import types
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
MATRIX = ROOT / "docs" / "extensions" / "CAPABILITY_MATRIX.md"
REQUESTS = ROOT / "docs" / "MENOS_REQUESTS.md"
GHZ = json.loads((ROOT / "templates" / "workflows" / "ghz-state.qstudio.json").read_text())["graph"]
WF = {"workflow": {"id": "w1", "name": "GHZ state", "graph": GHZ}, "target": "sdk:fake_manila"}


def rows() -> list[tuple[str, list[str]]]:
    """(section heading, cells) of every table row of the matrix."""
    out, section = [], ""
    for line in MATRIX.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            section = line[3:]
        elif line.startswith("|") and not set(line) <= set("|-: ") and "Status" not in line:
            out.append((section, [c.strip() for c in line.strip("|").split("|")]))
    return out


def test_the_capability_matrix_covers_every_extension_and_each_row_has_a_status_and_reason() -> None:
    sections = {s for s, _ in rows()}
    for want in ("7.1 Quantum Architect", "7.2 Compiler Observatory", "7.3 Quantum Profiler", "7.4 Quantum Debugger", "7.5 Reliability Analyzer", "Interoperability"):
        assert any(s.startswith(want) for s in sections), want
    for section, cells in rows():
        status, notes = (cells[2], cells[3]) if section == "Interoperability" else (cells[1], cells[2])
        assert status in ("Implemented", "Partial", "Blocked"), (section, cells)
        if status != "Implemented":
            assert len(notes) > 15, f"{section}: {cells[0]} is {status} without a reason"


def test_every_menos_request_the_matrix_cites_exists() -> None:
    have = {int(m) for m in re.findall(r"^## (\d+)\.", REQUESTS.read_text(encoding="utf-8"), re.M)}
    cited = {int(n) for n in re.findall(r"MENOS_REQUESTS\.md §(\d+)", MATRIX.read_text(encoding="utf-8"))}
    assert cited and cited <= have, cited - have


def _load(name: str, module: str) -> Any:
    path = ROOT / "extensions" / name / "python" / module.replace(".", "/")
    spec = importlib.util.spec_from_file_location(f"honesty_{name}", path.with_suffix(".py"))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def ctx(tmp_path_factory: pytest.TempPathFactory) -> Any:
    import qaulium_sdk

    return types.SimpleNamespace(sdk=qaulium_sdk, data=tmp_path_factory.mktemp("data"), log=lambda *a, **k: None)


def test_every_estimate_is_marked_as_one(ctx: Any) -> None:
    """Error budgets, recommendations from them, fault-tolerant estimates, the Profiler's hardware-aware
    error figures and its resource-efficiency model are estimates; exact counts and simulations are not."""
    rel = _load("reliability-analyzer", "reliability.main")
    prof = _load("quantum-profiler", "profiler.main")
    consts = {"p": 1e-3, "p_th": 1e-2, "A": 0.1, "eps_L": 1e-9, "cycle_s": 1e-6}
    budget = rel.budget(ctx, WF)
    assert budget["sections"] and all(s.get("estimate") is True for s in budget["sections"]), [s["title"] for s in budget["sections"] if not s.get("estimate")]
    rec = rel.recommend(ctx, WF)
    assert all(s.get("estimate") is True for s in rec["sections"])
    res = {s["title"]: s for s in rel.resources(ctx, {**WF, **consts})["sections"]}
    assert res["Fault-tolerant estimate"].get("estimate") is True
    assert not res["Near-term (this circuit, as compiled for the target)"].get("estimate")  # exact counts
    prof_rep = {s["title"]: s for s in prof.profile(ctx, {**WF, "level": "1"})["sections"]}
    assert prof_rep["Stage s0: hardware-aware figures"].get("estimate") is True
    assert prof_rep["Stage s0: resource-efficiency view"].get("estimate") is True
    assert not prof_rep["Stage s0: circuit metrics (compiled)"].get("estimate")


def test_estimates_are_rendered_with_the_word_estimate() -> None:
    from qaulium_sdk import report

    html = report.to_html(report.report("t", [report.kv("Totals", [("x", 0.1)], estimate=True)]))
    assert ">estimate<" in html
    kit = (ROOT / "extensions" / "_shared" / "ui" / "kit.js").read_text(encoding="utf-8")
    assert re.search(r"estimate", kit) and "s.estimate" in kit, "the shared kit must label sections marked estimate"


DEMO = re.compile(r"\b(lorem ipsum|demo data|dummy data|sample data|fake (result|data|calibration|benchmark)|placeholder (value|number)s?|mock(ed)? (result|data))\b", re.I)


def test_no_demo_data_in_the_shipped_extensions() -> None:
    offenders = []
    for p in (ROOT / "extensions").rglob("*"):
        if p.is_file() and p.suffix in (".py", ".js", ".json", ".md", ".html") and "__pycache__" not in p.parts:
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
                if DEMO.search(line):
                    offenders.append(f"{p.relative_to(ROOT)}:{n}: {line.strip()[:120]}")
    assert not offenders, "\n".join(offenders)


def test_technology_templates_carry_no_values() -> None:
    """The computational-model profiles are words only, labelled templates (spec §7.1)."""
    doc = json.loads((ROOT / "extensions" / "quantum-architect" / "python" / "architect" / "templates.json").read_text(encoding="utf-8"))
    items = list(doc.values()) if isinstance(doc, dict) else doc
    assert len(items) == 8
    for t in items:
        text = json.dumps(t)
        assert "template" in text.lower()
        assert not re.search(r"\d+(\.\d+)?\s*(ns|us|µs|ms|s|%|Hz|GHz|MHz)\b", text), t.get("name")
