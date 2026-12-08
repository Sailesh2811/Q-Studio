"""scripts/live_smoke_ibm.py refuses to run without the owner's approval and caps (offline: nothing is ever sent).

The live part is never run in tests or CI; only its refusal logic and its redaction are tested here.
"""

from __future__ import annotations

import importlib.util
import sys
from typing import Any

import pytest

from conftest import ROOT
from hwkit import fake_ibm  # noqa: F401  (a fixture)

spec = importlib.util.spec_from_file_location("live_smoke_ibm", ROOT / "scripts" / "live_smoke_ibm.py")
assert spec is not None and spec.loader is not None
smoke = importlib.util.module_from_spec(spec)
sys.modules["live_smoke_ibm"] = smoke
spec.loader.exec_module(smoke)

TOKEN = "ibm-key-that-must-never-be-printed-0123456789"
GOOD = {
    "QSTUDIO_LIVE_SMOKE_APPROVED": "yes",
    "QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS": "1",
    "QSTUDIO_LIVE_SMOKE_MAX_SHOTS": "100",
    "QSTUDIO_LIVE_SMOKE_MAX_SECONDS": "60",
    "QISKIT_IBM_TOKEN": TOKEN,
}


def test_the_approved_settings_pass_preflight() -> None:
    problems, caps = smoke.preflight(GOOD)
    assert problems == [] and caps == {"QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS": 1, "QSTUDIO_LIVE_SMOKE_MAX_SHOTS": 100, "QSTUDIO_LIVE_SMOKE_MAX_SECONDS": 60}
    assert smoke.preflight({**GOOD, "QSTUDIO_LIVE_SMOKE_MAX_SHOTS": "10"})[0] == []  # smaller caps are fine


@pytest.mark.parametrize(
    ("change", "expect"),
    [
        ({"QSTUDIO_LIVE_SMOKE_APPROVED": None}, "QSTUDIO_LIVE_SMOKE_APPROVED"),
        ({"QSTUDIO_LIVE_SMOKE_APPROVED": "y"}, "QSTUDIO_LIVE_SMOKE_APPROVED"),
        ({"QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS": None}, "QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS is not set"),
        ({"QSTUDIO_LIVE_SMOKE_MAX_SHOTS": None}, "QSTUDIO_LIVE_SMOKE_MAX_SHOTS is not set"),
        ({"QSTUDIO_LIVE_SMOKE_MAX_SECONDS": None}, "QSTUDIO_LIVE_SMOKE_MAX_SECONDS is not set"),
        ({"QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS": "2"}, "over the approved cap of 1"),
        ({"QSTUDIO_LIVE_SMOKE_MAX_SHOTS": "101"}, "over the approved cap of 100"),
        ({"QSTUDIO_LIVE_SMOKE_MAX_SECONDS": "61"}, "over the approved cap of 60"),
        ({"QSTUDIO_LIVE_SMOKE_MAX_SHOTS": "1e2"}, "not a whole number"),
        ({"QSTUDIO_LIVE_SMOKE_MAX_SHOTS": "0"}, "over the approved cap"),
        ({"QISKIT_IBM_TOKEN": None}, "no IBM key"),
        ({"QSTUDIO_ENV": "production"}, "never against a deployment"),
        ({"QSTUDIO_IBM_FAKE_BACKEND": "FakeManilaV2"}, "real hardware"),
        ({"QSTUDIO_DATABASE_URL": "postgresql://x"}, "throwaway"),
        ({"QSTUDIO_REDIS_URL": "redis://x"}, "throwaway"),
    ],
)
def test_it_refuses_without_approval_or_caps(change: dict[str, Any], expect: str) -> None:
    env = {k: v for k, v in {**GOOD, **change}.items() if v is not None}
    problems, _ = smoke.preflight(env)
    assert any(expect in p for p in problems), problems


def test_a_refusal_sends_nothing_and_never_prints_the_key(monkeypatch: pytest.MonkeyPatch) -> None:
    lines: list[str] = []
    monkeypatch.setattr(smoke, "run", lambda *a, **k: pytest.fail("the live part must not start"))
    code = smoke.main([], env={**GOOD, "QSTUDIO_LIVE_SMOKE_MAX_SHOTS": "1000", "QSTUDIO_LIVE_SMOKE_APPROVED": TOKEN}, out=lines.append)
    assert code == 2 and lines and lines[0].startswith("live_smoke_ibm: REFUSED")
    assert not any(TOKEN in line for line in lines)


def test_output_is_redacted() -> None:
    lines: list[str] = []
    say = smoke.Redacted(TOKEN, lines.append)
    say(f"an error that echoed the key {TOKEN} back")
    assert lines == ["an error that echoed the key [redacted] back"]


def test_the_bell_graph_builds() -> None:
    from qstudio_build import get_build_factory

    ir = get_build_factory().build(smoke.BELL)
    assert [s["engine"] for s in ir.stages] == ["quantum"]


def test_a_dry_run_of_the_checks_on_recorded_jobs(fake_ibm: Any, tmp_path: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The checks themselves, offline: IBM is the recorded-job fake (never the network), so the script's logic is
    known to work before the owner spends anything. (Run in this test process, the API is the suite's, not a
    throwaway one; the environment is restored afterwards.)"""
    import os

    from qstudio_api import batteries as bat
    from qstudio_api import hardware as hw

    from qstudio_api.main import runs

    # The platform-wide daily cap is the smoke test's own 60 s; here the store is the suite's, where other tests have
    # already used QPU seconds today, so the platform total is counted over the smoke test's own organization only.
    original = hw.HardwareGate.used_today

    def own_org_only(self: Any, *, org_id: str | None = None, user_id: str | None = None) -> float:
        if org_id is None:
            rows = runs.store.query("SELECT m.org_id FROM memberships m JOIN users u ON u.id = m.user_id WHERE u.email = ?", ("owner@live-smoke.local",))
            org_id = rows[0]["org_id"] if rows else "-"
        return original(self, org_id=org_id, user_id=user_id)

    monkeypatch.setattr(hw.HardwareGate, "used_today", own_org_only)
    saved = dict(os.environ)
    lines: list[str] = []
    try:
        results = smoke.run({"QSTUDIO_LIVE_SMOKE_MAX_CIRCUITS": 1, "QSTUDIO_LIVE_SMOKE_MAX_SHOTS": 100, "QSTUDIO_LIVE_SMOKE_MAX_SECONDS": 60}, TOKEN, smoke.Redacted(TOKEN, lines.append), 60, tmp_path)
    finally:
        os.environ.clear()
        os.environ.update(saved)
        hw.config.cache_clear()
        bat.config.cache_clear()
    failed = [r for r in results if not r[1]]
    assert results and not failed, failed
    assert len(fake_ibm.jobs) == 1 and fake_ibm.jobs[0].shots == 100
    assert not any(TOKEN in line for line in lines)
