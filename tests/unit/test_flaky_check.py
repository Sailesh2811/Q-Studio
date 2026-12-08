"""scripts/flaky_check.py: reading pytest's JUnit XML and telling flaky tests from broken ones."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import Any

import pytest

from conftest import ROOT

_spec = importlib.util.spec_from_file_location("flaky_check", ROOT / "scripts" / "flaky_check.py")
assert _spec and _spec.loader
flaky_check: Any = importlib.util.module_from_spec(_spec)
sys.modules["flaky_check"] = flaky_check
_spec.loader.exec_module(flaky_check)

REPORT = """<?xml version="1.0" encoding="utf-8"?>
<testsuites><testsuite name="pytest" errors="1" failures="1" skipped="1" tests="5">
  <testcase classname="tests.unit.test_a" name="test_passes" time="0.01"/>
  <testcase classname="tests.unit.test_a" name="test_fails" time="0.01"><failure message="assert 1 == 2">trace</failure></testcase>
  <testcase classname="tests.unit.test_a" name="test_param[x-1]" time="0.01"><skipped type="pytest.skip" message="no docker">skip</skipped></testcase>
  <testcase classname="tests.unit.test_b.TestGroup" name="test_in_a_class" time="0.01"/>
  <testcase classname="tests.unit.test_b" name="test_teardown_breaks" time="0.01"><failure message="x">f</failure><error message="teardown">e</error></testcase>
  <testcase classname="tests.unit.test_b" name="test_twice" time="0.01"/>
  <testcase classname="tests.unit.test_b" name="test_twice" time="0.01"><error message="error at teardown">e</error></testcase>
</testsuite></testsuites>"""


def test_outcomes_are_read_from_junit_xml() -> None:
    assert flaky_check.outcomes(REPORT) == {
        "tests.unit.test_a::test_passes": "passed",
        "tests.unit.test_a::test_fails": "failed",
        "tests.unit.test_a::test_param[x-1]": "skipped",
        "tests.unit.test_b.TestGroup::test_in_a_class": "passed",
        "tests.unit.test_b::test_teardown_breaks": "error",
        "tests.unit.test_b::test_twice": "error",  # a pass, then an error at teardown: the error counts
    }


def test_compare_finds_changed_outcomes_and_missing_tests_but_not_steady_failures() -> None:
    runs = [
        {"a::ok": "passed", "a::flip": "passed", "a::broken": "failed", "a::gone": "passed", "a::skip": "skipped"},
        {"a::ok": "passed", "a::flip": "failed", "a::broken": "failed", "a::skip": "skipped"},
        {"a::ok": "passed", "a::flip": "passed", "a::broken": "failed", "a::gone": "passed", "a::skip": "skipped"},
    ]
    res = flaky_check.compare(runs)
    assert res["runs"] == 3 and res["tests"] == 5
    assert res["flaky"] == {"a::flip": ["passed", "failed", "passed"], "a::gone": ["passed", "missing", "passed"]}
    assert res["consistently_failing"] == ["a::broken"]
    text = flaky_check.render(res)
    assert "2 flaky" in text and "FLAKY  a::flip: passed / failed / passed" in text and "FAILS  a::broken" in text


def test_identical_runs_are_not_flaky() -> None:
    run = {"a::x": "passed", "a::y": "skipped"}
    assert flaky_check.compare([run, dict(run)])["flaky"] == {}


def test_main_exits_one_on_a_flaky_test_and_gives_each_run_fresh_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    seen: list[dict[str, str]] = []

    def fake_run(argv: list[str], cwd: Any, env: dict[str, str], **kw: Any) -> None:
        seen.append({k: env[k] for k in ("QSTUDIO_DB", "QSTUDIO_HOME", "QSTUDIO_OBJECTS_DIR", "TMPDIR")})
        report = next(a.split("=", 1)[1] for a in argv if a.startswith("--junitxml="))
        assert "-p" in argv and "no:cacheprovider" in argv and "tests/unit/test_x.py" in argv and "-k" in argv
        outcome = "<failure message='x'/>" if len(seen) == 2 else ""
        Path(report).write_text(f"<testsuites><testsuite><testcase classname='t' name='x'>{outcome}</testcase></testsuite></testsuites>")

    monkeypatch.setattr(flaky_check.subprocess, "run", fake_run)
    code = flaky_check.main(["-n", "3", "--keep", str(tmp_path), "tests/unit/test_x.py", "--", "-k", "x"])
    assert code == 1 and "FLAKY  t::x: passed / failed / passed" in capsys.readouterr().out
    assert len(seen) == 3 and len({s["QSTUDIO_DB"] for s in seen}) == 3  # a fresh database per run
    assert all(str(tmp_path) in v for s in seen for v in s.values())  # never the user's ~/.qstudio


def test_main_exits_two_when_a_run_writes_no_report(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(flaky_check.subprocess, "run", lambda *a, **k: None)
    assert flaky_check.main(["-n", "2", "tests/unit/test_x.py"]) == 2
    with pytest.raises(SystemExit):
        flaky_check.main(["-n", "1", "tests/unit/test_x.py"])
