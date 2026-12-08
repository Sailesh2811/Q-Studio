"""scripts/check_register.py: the register and the cloud checklist are checked against the repository."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("check_register", ROOT / "scripts" / "check_register.py")
assert _spec and _spec.loader
cr = importlib.util.module_from_spec(_spec)
sys.modules["check_register"] = cr
_spec.loader.exec_module(cr)

HEAD = "| ID | Item | Status | Exists | Missing | Who | Where |\n|---|---|---|---|---|---|---|\n"


def _repo(tmp_path: Path) -> Path:
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs" / "real.md").write_text("one\ntwo\nthree\n")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_x.py").write_text("def test_it():\n    pass\n")
    return tmp_path


def _check(tmp_path: Path, rows: str, *, seeds: tuple[str, ...] = ("A01",), extra: str = "", **kw: object) -> list[str]:
    docs = {cr.REGISTER: extra + HEAD + rows}
    return cr.check_documents(docs, _repo(tmp_path), seeds=seeds, **kw).problems  # type: ignore[arg-type]


def test_the_release_register_and_checklist_pass() -> None:
    docs = {name: (ROOT / name).read_text() for name in (cr.REGISTER, cr.CHECKLIST)}
    report = cr.check_documents(docs, ROOT, declared=cr.declared_settings(), cli=cr.cli_commands())
    assert report.problems == []
    assert sum(report.counts.values()) > len(cr.APPENDIX_A)


def test_a_good_row_passes(tmp_path: Path) -> None:
    assert _check(tmp_path, "| A01 | x | Done | `docs/real.md:3`, `tests/test_x.py::test_it` | — | User | `docs/` |\n") == []


def test_a_cited_file_that_does_not_exist_is_reported(tmp_path: Path) -> None:
    problems = _check(tmp_path, "| A01 | x | Partial | `docs/gone.md` | y | User | z |\n")
    assert len(problems) == 1 and "docs/gone.md does not exist" in problems[0]


def test_line_numbers_and_test_names_are_checked(tmp_path: Path) -> None:
    problems = _check(tmp_path, "| A01 | x | Partial | `docs/real.md:9`, `tests/test_x.py::test_missing` | y | User | z |\n")
    assert any("has only 3 lines" in p for p in problems)
    assert any("no test test_missing" in p for p in problems)


def test_a_done_row_must_cite_an_existing_file_or_test(tmp_path: Path) -> None:
    problems = _check(tmp_path, "| A01 | x | Done | it works, trust me | — | User | `/v1/route` |\n")
    assert problems == ["docs/release/NOT_COVERED_REGISTER.md:3: A01 is Done but cites no existing file or test"]


def test_every_seed_needs_a_row_and_ids_are_unique(tmp_path: Path) -> None:
    problems = _check(tmp_path, "| A01 | x | Partial | y | y | User | z |\n| A01, A03 | x | Not built | y | y | User | z |\n", seeds=("A01", "A02", "A03"))
    assert any("A01 has a row already" in p for p in problems)
    assert any("A02 (QPU Weather Report) has no row" in p for p in problems)
    assert not any("A03" in p for p in problems)


def test_status_must_be_one_of_the_six(tmp_path: Path) -> None:
    problems = _check(tmp_path, "| A01 | x | Mostly done | y | y | User | z |\n")
    assert len(problems) == 1 and "status 'Mostly done'" in problems[0]


def test_the_count_table_must_match_the_rows(tmp_path: Path) -> None:
    table = "## Count by status\n\n| Status | Rows |\n|---|---|\n| Partial | 2 |\n| **Total** | **2** |\n\n## Rows\n\n"
    problems = _check(tmp_path, "| A01 | x | Partial | y | y | User | z |\n", extra=table)
    assert any("says 2 Partial, the rows have 1" in p for p in problems)
    assert any("says 2 rows in total, there are 1" in p for p in problems)


def test_absent_ok_paths_and_non_paths_are_skipped(tmp_path: Path) -> None:
    extra = "<!-- check_register: absent-ok docs/SIGNED.md -->\n`docs/SIGNED.md` `/v1/x` `https://a/b` `~/.qstudio/runs.db` `docs/<name>.md` `nothere/x.py`\n\n"
    assert _check(tmp_path, "| A01 | x | Partial | y | y | User | z |\n", extra=extra) == []


def test_paths_in_code_blocks_are_checked(tmp_path: Path) -> None:
    extra = "```bash\nuv run python docs/real.md --x\ncat docs/missing.sh\n```\n\n"
    problems = _check(tmp_path, "| A01 | x | Partial | y | y | User | z |\n", extra=extra)
    assert len(problems) == 1 and "docs/missing.sh does not exist" in problems[0]


def test_variables_and_cli_commands_must_exist(tmp_path: Path) -> None:
    extra = "Set `QSTUDIO_GOOD` and `QSTUDIO_NOPE`, `QSTUDIO_S3_*`, `QSTUDIO_IT_CLOUD`; run `qstudio doctor --cloud`, `qstudio keys rotate`, `qstudio keys spin`, `qstudio fly`.\n\n"
    problems = _check(tmp_path, "| A01 | x | Partial | y | y | User | z |\n", extra=extra, declared={"QSTUDIO_GOOD"}, cli={"doctor": set(), "keys": {"rotate"}})
    assert sorted(p.split(": ", 1)[1] for p in problems) == [
        "QSTUDIO_NOPE is not declared in settings.py",
        "`qstudio fly` is not a CLI command",
        "`qstudio keys spin` is not a CLI command",
    ]
