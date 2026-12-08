"""Phase 2.3 (PLAN.md §15 Q8): the competitor-name check catches every name, everywhere users look."""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import yaml

from conftest import ROOT

_spec = importlib.util.spec_from_file_location("check_banned_names", ROOT / "scripts" / "check_banned_names.py")
assert _spec and _spec.loader
cbn = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = cbn  # dataclasses look their module up
_spec.loader.exec_module(cbn)

NAMES = yaml.safe_load((ROOT / "config" / "banned_names.yaml").read_text())["banned"]
#: Names are taken from the config, never written here: this file must pass the check itself.
TWO_WORDS = next(n for n in NAMES if " " in n)
ONE_WORD = next(n for n in NAMES if " " not in n and "-" not in n)


def test_the_repository_is_clean() -> None:
    assert cbn.check(ROOT) == []


def test_every_name_in_the_fixture_is_caught() -> None:
    text = (ROOT / "tests" / "fixtures" / "banned_names" / "every_name.txt").read_text()
    found = cbn.scan_text("frontend/src/x.tsx", text, NAMES)
    assert len(found) == len(NAMES)


def test_matching_is_case_insensitive_and_whole_words() -> None:
    for name in NAMES:
        assert cbn.scan_text("a.ts", f"see {name.upper()}!", NAMES), name
        assert cbn.scan_text("a.ts", f'"{name.lower()}"', NAMES), name
    assert cbn.scan_text("a.ts", "   ".join(TWO_WORDS.split()), NAMES)  # any whitespace between the words
    assert not cbn.scan_text("a.ts", f"{ONE_WORD}x {ONE_WORD}2 x{ONE_WORD} {TWO_WORDS.replace(' ', '')}", NAMES)


def test_citations_are_allowed_only_in_a_reference_list() -> None:
    doc = f"# Guide\nWe beat {TWO_WORDS}.\n## References\n1. A. B., *{TWO_WORDS} paper*, arXiv:2209.06864\n2. {TWO_WORDS} blog post\n"
    lines = [f.line for f in cbn.scan_text("docs/guide/x.md", doc, NAMES)]
    assert lines == [2, 5]


def _repo(tmp: Path, files: dict[str, str]) -> Path:
    (tmp / "config").mkdir()
    shutil.copy(ROOT / "config" / "banned_names.yaml", tmp / "config")
    (tmp / "docs" / ".vitepress").mkdir(parents=True)
    (tmp / "docs" / ".vitepress" / "config.mts").write_text('export default { srcExclude: ["research/**"] }\n')
    for p, text in files.items():
        (tmp / p).parent.mkdir(parents=True, exist_ok=True)
        (tmp / p).write_text(text)
    subprocess.run(["git", "init", "-q"], cwd=tmp, check=True)
    return tmp


def test_exemptions_need_a_reason_and_must_stay_off_the_docs_site(tmp_path: Path) -> None:
    ex = {"exemptions": [{"path": "config/banned_names.yaml", "why": "the list"}, {"path": "docs/research/**", "why": "dossiers"}, {"path": "docs/internal.md", "why": "notes"}]}
    repo = _repo(tmp_path, {"config/banned_names_exemptions.yaml": yaml.safe_dump(ex), "docs/research/d.md": ONE_WORD, "docs/internal.md": ONE_WORD, "frontend/src/a.tsx": f"const s = '{ONE_WORD}';\n"})
    problems = cbn.check(repo)
    assert any(p.startswith("docs/internal.md: exempt") for p in problems)
    assert any(p.startswith("frontend/src/a.tsx:1:") for p in problems)
    assert not any(p.startswith("docs/research/") for p in problems)
