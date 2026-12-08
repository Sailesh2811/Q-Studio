"""BT-08 / MON-13: the release docs state the billing the configuration really has.

Charging has been on since 2026-11-06 (``config/batteries.yaml`` ``billing.charge: true``): usage takes batteries at
the beta prices, and no money is charged (there is no payment provider). IBM's QPU price is set. The operator and
customer-facing release docs must not say otherwise while the configuration says so.
"""

from __future__ import annotations

import re

import yaml

from conftest import ROOT

#: Docs that state the current billing to operators, reviewers or customers.
DOCS = (
    "docs/release/KNOWN_ISSUES.md",
    "docs/release/HARDENING.md",
    "docs/release/CLOUD_CONFIG_CHECKLIST.md",
    "docs/release/UPGRADE.md",
    "docs/release/NOT_COVERED_REGISTER.md",
    "docs/release/FEATURE_FLAGS.md",
    "docs/release/FEATURE_DISPOSITION.md",
    "docs/release/RISK_REGISTER.md",
    # Phase 2.5 M8: the user pages that state billing.
    "docs/guide/batteries.md",
    "docs/guide/hardware.md",
    "docs/guide/faq.md",
    "docs/guide/status.md",
    "docs/project/limits.md",
    "docs/release/RELEASE_NOTES_rc1_DRAFT.md",
)
#: Ways the docs have said "charging is off" as a current fact.
CHARGING_OFF = re.compile(
    r"charges nothing|charging is off|nothing is charged anywhere|"
    r"`billing\.charge: false`\s*\(beta|`billing\.charge: false`\)[,;]? (so|prices)|charge: false`, so|"
    r"metered, \*\*not charged\*\*|metered but not charged|beta: metered, not charged|"
    r"With charging off, budgets|(spending limits|budgets)[^.|]*never (trigger|fire)",
    re.I,
)
#: Ways the docs have said the vendor QPU prices are unset.
QPU_UNPRICED = re.compile(r"vendor prices (are )?`null`", re.I)


def _config() -> dict:
    return yaml.safe_load((ROOT / "config" / "batteries.yaml").read_text(encoding="utf-8"))


def _offending(pattern: re.Pattern[str]) -> list[str]:
    out = []
    for rel in DOCS:
        for n, line in enumerate((ROOT / rel).read_text(encoding="utf-8").splitlines(), start=1):
            # Lines that report the old wording as fixed (the bug's own rows) are history, not a claim.
            if "BT-08" in line or "MON-13" in line or "superseded" in line.lower():
                continue
            if pattern.search(line):
                out.append(f"{rel}:{n}: {line.strip()[:160]}")
    return out


def test_release_docs_do_not_say_charging_is_off_while_it_is_on() -> None:
    if not _config()["billing"]["charge"]:
        return  # charging off: the statements would be true
    assert _offending(CHARGING_OFF) == []


def test_release_docs_do_not_say_qpu_prices_are_unset_while_ibm_is_priced() -> None:
    ibm = _config()["qpu"]["vendors"]["ibm_runtime"]
    if not (ibm.get("price_per_second_usd") or ibm.get("price_per_shot_usd") or ibm.get("price_per_task_usd")):
        return
    assert _offending(QPU_UNPRICED) == []
