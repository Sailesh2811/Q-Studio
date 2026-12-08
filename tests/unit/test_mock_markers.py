"""The mock-marker check (scripts/check_mocks.py) passes on the tree and catches what it should."""

import importlib.util
import subprocess
import sys

import pytest

from conftest import ROOT


def load_checker():
    spec = importlib.util.spec_from_file_location("check_mocks", ROOT / "scripts" / "check_mocks.py")
    module = importlib.util.module_from_spec(spec)
    # dataclasses resolve their module through sys.modules.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_tree_has_no_mock_markers() -> None:
    proc = subprocess.run([sys.executable, str(ROOT / "scripts" / "check_mocks.py"), "--check"], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout


@pytest.mark.parametrize(
    ("source", "rule"),
    [
        ("const fakeData = [1, 2, 3];", "fake-data"),
        ("// TODO_MOCK replace with the API", "todo-mock"),
        ("export const MOCK_RUNS = [];", "mock-identifier"),
        ("const id = Math.random();", "math-random"),
        ('import graph from "../../tests/fixtures/graphs/grover.json";', "fixture-import"),
        ("<p>Lorem ipsum dolor sit amet</p>", "lorem-ipsum"),
        ("// canned reply", "canned"),
        ('<Button>Ask AI</Button>', "ai-feature"),
        ("const copilot = useCopilot();", "ai-feature"),
        ('import { Orb } from "thinking-orbs";', "thinking-orbs"),
    ],
)
def test_check_catches(tmp_path, monkeypatch, source: str, rule: str) -> None:
    checker = load_checker()
    src = tmp_path / "src"
    src.mkdir()
    (src / "bad.ts").write_text(source + "\n")
    (tmp_path / "allow.txt").write_text("")
    monkeypatch.setattr(checker, "ROOT", tmp_path)
    monkeypatch.setattr(checker, "ALLOWLIST", tmp_path / "allow.txt")
    monkeypatch.setattr(checker, "SOURCES", {"frontend": (src, {".ts"})})
    errors = checker.check()
    assert any(f"[{rule}]" in e for e in errors), errors


def test_allowlist_needs_a_reason_and_goes_stale(tmp_path, monkeypatch) -> None:
    checker = load_checker()
    src = tmp_path / "src"
    src.mkdir()
    (src / "ok.ts").write_text("export const x = 1;\n")
    allow = tmp_path / "allow.txt"
    allow.write_text("src/ok.ts  stub\nsrc/gone.ts  stub  # was a stub\n")
    monkeypatch.setattr(checker, "ROOT", tmp_path)
    monkeypatch.setattr(checker, "ALLOWLIST", allow)
    monkeypatch.setattr(checker, "SOURCES", {"frontend": (src, {".ts"})})
    errors = checker.check()
    assert any("expected `path rule  # reason`" in e for e in errors)
    assert any("stale entry" in e for e in errors)


def test_a_thinking_orbs_dependency_is_caught(tmp_path, monkeypatch) -> None:
    checker = load_checker()
    (tmp_path / "frontend").mkdir()
    (tmp_path / "frontend" / "package.json").write_text('{"dependencies": {"thinking-orbs": "1.0.0"}}\n')
    (tmp_path / "allow.txt").write_text("")
    monkeypatch.setattr(checker, "ROOT", tmp_path)
    monkeypatch.setattr(checker, "ALLOWLIST", tmp_path / "allow.txt")
    monkeypatch.setattr(checker, "SOURCES", {})
    assert any("[thinking-orbs]" in e and "package.json" in e for e in checker.check())
