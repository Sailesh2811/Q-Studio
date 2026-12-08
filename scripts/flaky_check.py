#!/usr/bin/env python3
"""Find flaky tests: run one pytest selection several times, each in a fresh process with a fresh database.

    uv run python scripts/flaky_check.py tests/unit/test_batteries.py                  # 3 runs
    uv run python scripts/flaky_check.py -n 5 tests/unit -- -m "not slow" -k admission  # pytest options after --
    uv run python scripts/flaky_check.py --json tests/unit/test_pipeline.py

Each run is ``python -m pytest <selection> -q -p no:cacheprovider --junitxml=<file>`` in its own process,
with its own empty ``QSTUDIO_DB``, ``QSTUDIO_HOME``, ``QSTUDIO_OBJECTS_DIR`` and ``TMPDIR`` (the user's
``~/.qstudio`` is never touched). The outcome of every test (passed, failed, error, skipped) is read from
the JUnit XML report. A test is **flaky** when its outcome differs between runs, including a test that is
missing from some run. A test that fails every time is reported as consistently failing, not as flaky.

Exit codes: 0 no flaky test; 1 at least one flaky test; 2 a run produced no report (pytest could not
start or collect). Runs niced, with OMP_NUM_THREADS=2. ``scripts/release_check.sh --flaky`` runs it
over the unit suite (an optional gate, not part of the default run).
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
#: When one test case is reported twice (a teardown error after a pass), the higher rank wins.
RANK = {"skipped": 0, "passed": 1, "failed": 2, "error": 3}


def outcomes(junit_xml: str) -> dict[str, str]:
    """{test id: outcome} from one JUnit XML report (pytest's ``--junitxml``).

    The id is ``<classname>::<name>`` (stable between runs of the same selection). A test case with an
    ``<error>`` (a fixture or teardown error) is ``error`` even when it also has a ``<failure>``.
    """
    root = ET.fromstring(junit_xml)
    out: dict[str, str] = {}
    for case in root.iter("testcase"):
        test_id = f"{case.get('classname', '')}::{case.get('name', '')}"
        tags = {child.tag for child in case}
        if "error" in tags:
            outcome = "error"
        elif "failure" in tags:
            outcome = "failed"
        elif "skipped" in tags:
            outcome = "skipped"
        else:
            outcome = "passed"
        if RANK[outcome] > RANK.get(out.get(test_id, ""), -1):
            out[test_id] = outcome
    return out


def compare(runs: Sequence[dict[str, str]]) -> dict[str, Any]:
    """Which tests changed outcome between runs (flaky), and which failed in every run."""
    ids = sorted({t for run in runs for t in run})
    flaky, failing = {}, []
    for t in ids:
        seen = [run.get(t, "missing") for run in runs]
        if len(set(seen)) > 1:
            flaky[t] = seen
        elif seen[0] in ("failed", "error"):
            failing.append(t)
    return {"runs": len(runs), "tests": len(ids), "flaky": flaky, "consistently_failing": failing}


def run_once(selection: Sequence[str], index: int, work: Path, python: str = sys.executable) -> dict[str, str] | None:
    """One pytest run in a fresh process with fresh state; its outcomes, or None when it wrote no report."""
    here = work / f"run-{index}"
    for sub in ("home", "objects", "tmp"):
        (here / sub).mkdir(parents=True, exist_ok=True)
    report = here / "junit.xml"
    env = dict(os.environ)
    env.update(
        QSTUDIO_DB=str(here / "runs.db"), QSTUDIO_HOME=str(here / "home"), QSTUDIO_OBJECTS_DIR=str(here / "objects"),
        TMPDIR=str(here / "tmp"), OMP_NUM_THREADS=env.get("OMP_NUM_THREADS", "2"),
    )
    argv = [python, "-m", "pytest", *selection, "-q", "-p", "no:cacheprovider", f"--junitxml={report}"]
    if shutil.which("nice"):
        argv = ["nice", "-n", "10", *argv]
    with (here / "pytest.log").open("w", encoding="utf-8") as log:
        subprocess.run(argv, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, check=False)
    if not report.exists():
        return None
    return outcomes(report.read_text(encoding="utf-8"))


def render(res: dict[str, Any]) -> str:
    lines = [f"{res['tests']} tests, {res['runs']} runs: {len(res['flaky'])} flaky, {len(res['consistently_failing'])} failing every run"]
    for t, seen in res["flaky"].items():
        lines.append(f"  FLAKY  {t}: {' / '.join(seen)}")
    for t in res["consistently_failing"]:
        lines.append(f"  FAILS  {t} (every run: not flaky, broken)")
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run a pytest selection N times in fresh processes and report tests whose outcome changes.")
    ap.add_argument("-n", "--runs", type=int, default=3, help="how many runs (default 3; at least 2)")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    ap.add_argument("--keep", type=Path, default=None, help="keep each run's report and log under this directory")
    ap.add_argument("selection", nargs="*", default=["tests/unit"], help="test paths or node ids; pytest options after --")
    args = ap.parse_args(argv)
    if args.runs < 2:
        ap.error("--runs must be at least 2")
    with tempfile.TemporaryDirectory(prefix="qstudio-flaky-") as tmp:
        work = args.keep or Path(tmp)
        runs = []
        for i in range(args.runs):
            print(f"run {i + 1}/{args.runs}: pytest {' '.join(args.selection)}", file=sys.stderr)
            got = run_once(args.selection, i, work)
            if got is None:
                print(f"flaky_check: run {i + 1} produced no report (see {work / f'run-{i}' / 'pytest.log'} with --keep)", file=sys.stderr)
                return 2
            runs.append(got)
        res = compare(runs)
    print(json.dumps(res, indent=2) if args.json else render(res))
    return 1 if res["flaky"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
