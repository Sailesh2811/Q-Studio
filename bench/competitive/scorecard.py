#!/usr/bin/env python3
"""Writes the measured tables of docs/COMPETITIVE_SCORECARD.md from results/*.json.

    uv run python bench/competitive/scorecard.py

Only the block between the BEGIN/END markers is replaced; the rest of the
scorecard (the comparison, the public sources) is written by hand.
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).parent
DOC = HERE.parents[1] / "docs" / "COMPETITIVE_SCORECARD.md"
BEGIN, END = "<!-- BEGIN measured -->", "<!-- END measured -->"


def fmt(v: object, digits: int = 4) -> str:
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.{digits}f}"
    return f"{v:,}" if isinstance(v, int) else str(v)


def table(rows: list[dict], cols: list[tuple[str, str, int]]) -> list[str]:
    out = ["| " + " | ".join(h for h, _, _ in cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(fmt(r.get(k), d) if k in r else "—" for _, k, d in cols) + " |")
    return out


def main() -> None:
    lines = [BEGIN, ""]
    ising = json.loads((HERE / "results" / "ising.json").read_text())
    m = ising["machine"]
    lines += [f"Measured {m['date']} on this laptop ({m['machine']}, Python {m['python']}), MENOS 1.2.0; battery cost at 0.01 per simulator second.", ""]
    lines += [f"### {ising['workload']} ({ising['rows'][0].get('steps', '?')} kicks, {ising['observable']})", ""]
    rows = [{**r, "where": f"{r['qubits']} qubits"} for r in ising["rows"]]
    lines += table(rows, [("size", "where", 0), ("compile", "compile", 0), ("2-qubit gates", "two_qubit_gates", 0), ("depth", "depth", 0), ("⟨Z⟩", "z_mid", 5), ("error vs exact", "abs_error", 6), ("simulate (s)", "run_s", 4), ("batteries", "batteries", 6), ("note", "error", 0)])
    qaoa = json.loads((HERE / "results" / "qaoa.json").read_text())
    lines += ["", f"### {qaoa['workload']}", ""]
    rows = [{**r, "where": f"{r['nodes']} nodes"} for r in qaoa["rows"]]
    lines += table(rows, [("size", "where", 0), ("compile", "compile", 0), ("2-qubit gates", "two_qubit_gates", 0), ("depth", "depth", 0), ("expected cut", "expected_cut", 4), ("ratio to max cut", "ratio", 4), ("error vs exact", "abs_error", 6), ("simulate (s)", "run_s", 4), ("batteries", "batteries", 6), ("note", "error", 0)])
    loading = json.loads((HERE / "results" / "loading.json").read_text())
    lines += ["", f"### {loading['workload']}", ""]
    rows = [{**r, "where": f"{r['qubits']} qubits, {r['density']}"} for r in loading["rows"]]
    lines += table(rows, [("data", "where", 0), ("loading", "compile", 0), ("2-qubit gates", "two_qubit_gates", 0), ("depth", "depth", 0), ("fidelity", "fidelity", 6), ("simulate (s)", "run_s", 4), ("batteries", "batteries", 6)])
    lines += ["", END]
    text = DOC.read_text()
    start, end = text.index(BEGIN), text.index(END) + len(END)
    DOC.write_text(text[:start] + "\n".join(lines) + text[end:])
    print(f"wrote the measured tables into {DOC}")


if __name__ == "__main__":
    main()
