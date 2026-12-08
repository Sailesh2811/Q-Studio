"""scripts/check_naming.py: the product and company names (docs/release/NAMING.md)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import check_naming  # noqa: E402


def tree(root: Path, files: dict[str, str | bytes]) -> Path:
    for rel, body in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(body, bytes):
            p.write_bytes(body)
        else:
            p.write_text(body, encoding="utf-8")
    return root


def check(root: Path) -> int:
    return check_naming.main(["--check", "--root", str(root)])


def test_a_file_with_the_misspelling_fails(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    tree(tmp_path, {"docs/a.md": "# Welcome\n\nSign in to Qualium Studio.\n"})
    assert check(tmp_path) == 1
    assert 'docs/a.md:3: found "Qualium"' in capsys.readouterr().out


@pytest.mark.parametrize(
    "line",
    [
        "Made by QUALIUM AI",
        "role qualium_admin_contract",
        "scripts/generate_qualium_datasets.py",
        "Quilium Admin",
        "Welcome to Quantum AI Studio",
        "Quantum AI Studio, as a model wrote it",
        "ADMIN_BOOTSTRAP_EMAIL=you@qualium.ai",
        "https://qauliumai.io/docs",
        "write to help@mail.qualium.com",
        "see https://qaulium.io and qaulium.unknown-thing (not a first-party extension id)",
    ],
)
def test_each_forbidden_form_fails(tmp_path: Path, line: str) -> None:
    tree(tmp_path, {"x.txt": line + "\n"})
    assert check(tmp_path) == 1


@pytest.mark.parametrize(
    "line",
    [
        "Qaulium Studio by Qaulium AI; Qaulium Admin; MENOS",
        "security@qauliumai.com, https://studio.qauliumai.test/x, https://qauliumai.com/schemas/graph-v0.3.json",
        "frontend/src/components/ui/qaulium-logo.tsx and .qaulium-flow and application/qaulium-node",
        "ghcr.io/qauliumai/qstudio-api and https://github.com/Qaulium-AI-Open-Source/MENOS",
        "Quantum_AI_Studio_Complete_Documentation.pdf (the legacy file name)",
        "an aqualium is not a word we check",
        "qaulium.quantum-architect, qaulium.openqasm.export and qaulium.reliability-analyzer-1.0.0.qext (extension ids)",
    ],
)
def test_the_right_forms_and_file_names_pass(tmp_path: Path, line: str) -> None:
    tree(tmp_path, {"x.txt": line + "\n"})
    assert check(tmp_path) == 0


def test_an_exempted_exact_string_passes_and_nothing_else_does(tmp_path: Path) -> None:
    tree(
        tmp_path,
        {
            "docs/history.md": "The old role was `qualium_admin_contract`.\n",
            "config/naming_exemptions.yaml": (
                "exemptions:\n  - path: docs/history.md\n    string: \"`qualium_admin_contract`\"\n    reason: history\n"
            ),
        },
    )
    assert check(tmp_path) == 0
    (tmp_path / "docs/history.md").write_text("The old role was `qualium_admin_contract`.\nQualium Studio\n", encoding="utf-8")
    assert check(tmp_path) == 1  # the same file, another string


def test_a_stale_exemption_or_one_without_a_reason_fails(tmp_path: Path) -> None:
    tree(tmp_path, {"config/naming_exemptions.yaml": "exemptions:\n  - path: gone.md\n    string: Qualium\n    reason: removed\n"})
    assert check(tmp_path) == 1
    (tmp_path / "config/naming_exemptions.yaml").write_text("exemptions:\n  - path: a.md\n    string: Qualium\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        check(tmp_path)


def test_binaries_and_dependency_folders_are_skipped_but_paths_are_checked(tmp_path: Path) -> None:
    tree(tmp_path, {"logo.png": b"\x89PNG\0\0Qualium", "node_modules/x/README.md": "Qualium", ".venv/x.py": "Qualium", "dist/a.js": "Qualium"})
    assert check(tmp_path) == 0
    tree(tmp_path, {"docs/qualium-notes.md": "fine\n"})
    assert check(tmp_path) == 1


def test_this_repository_passes() -> None:
    bad, stale = check_naming.run(ROOT)
    assert not bad and not stale, "\n".join(map(str, bad)) + "\n".join(str(e) for e in stale)
