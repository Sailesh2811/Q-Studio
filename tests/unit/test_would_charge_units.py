"""``meta.would_charge`` is in millionths of a battery everywhere (batteries.py ``charging``).

Found 2026-11-10: Aiden's metered usage wrote batteries as a decimal ("0.000664"), the admin contract's
``battery_usage_daily_v1`` cast it to bigint and failed (the admin dashboard answered 500), the integer readers
counted it as 0, and ``_aiden_actual_cost`` read run rows (micro) as batteries. The ledger is append-only, so rows
already written stay as they are: every reader accepts both forms, and new rows are micro integers."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest

from qstudio_api import batteries as bat
from qstudio_api.admin_contract import pg
from qstudio_api.batteries import would_charge_micro

ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize(
    ("value", "micro"),
    [
        (664, 664),  # the documented form: millionths
        ("664", 664),
        (0.000664, 664),  # a legacy Aiden row: batteries as a decimal
        ("0.000664", 664),
        (1e-05, 10),
        (2.0, 2_000_000),  # a decimal is batteries even when it is whole
        (None, 0),
        ("", 0),
        ("abc", 0),
        (True, 0),
    ],
)
def test_would_charge_is_read_as_millionths_whatever_form_it_was_written_in(value: Any, micro: int) -> None:
    assert would_charge_micro({"would_charge": value}) == micro
    assert would_charge_micro({}) == 0 and would_charge_micro(None) == 0






# -- the admin contract view (PostgreSQL), checked without a database ------------------------------------------------

_INT = re.compile(r"^-?[0-9]+$")
_DEC = re.compile(r"^-?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][-+]?[0-9]+)?$")


def test_step_4_redefines_the_usage_view_to_accept_both_forms() -> None:
    assert len(pg.STEPS) == 4
    step = "\n".join(pg.STEPS[3])
    assert "CREATE OR REPLACE VIEW admin_contract.battery_usage_daily_v1" in step
    assert "::bigint, 0))" not in step  # the unguarded cast is gone
    assert "~ '^-{0,1}[0-9]+$'" in step and "* 1000000" in step
    # A fresh database gets the fixed view after the original one (CREATE OR REPLACE: the last one wins).
    stmts = pg.current_statements()
    views = [i for i, s in enumerate(stmts) if "VIEW admin_contract.battery_usage_daily_v1" in s]
    assert stmts[views[-1]] == pg.STEPS[3][0]
    # The patterns the view uses classify the stored texts the way would_charge_micro does.
    for text, micro in (("664", 664), ("0.000664", 664), ("1e-05", 10), ("2.0", 2_000_000), ("abc", 0)):
        sql_micro = int(text) if _INT.match(text) else round(float(text) * 1_000_000) if _DEC.match(text) else 0
        assert sql_micro == micro == would_charge_micro({"would_charge": text if not _INT.match(text) else int(text)})


def test_the_vendored_contract_sql_is_current() -> None:
    assert (ROOT / "contracts" / "admin_contract_v2.sql").read_text(encoding="utf-8") == pg.sql_text()


def test_no_contract_statement_has_a_literal_question_mark() -> None:
    # PostgresStore._sql turns every ? into a parameter; step 4's regexes once held five, and production's
    # pre-deploy migration failed with "the query has 5 placeholders but 0 parameters were passed".
    for n, step in enumerate(pg.STEPS, start=1):
        for stmt in step:
            assert "?" not in stmt, (n, stmt[:120])
