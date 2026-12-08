"""Owner decision 5 (Phase 2.5, after M7): nominal load as a measured test, its numbers in config/slo.yaml.

The seeding script makes valid rows the API lists; the load driver and scripts/slo_report.py read the numbers from
the config and judge pass/fail; --quick shortens only the durations."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]


def _module(rel: str, name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_the_config_holds_the_owner_numbers() -> None:
    cfg = yaml.safe_load((ROOT / "config" / "slo.yaml").read_text())
    n, b = cfg["nominal_load"], cfg["burst"]
    assert (n["users"], n["read_rps"], n["duration_s"], n["runs_in_queue"], n["api_instances"]) == (25, 10, 600, 2, 1)
    assert n["dataset"] == {"accounts": 100, "runs": 10000, "artifacts": 50000}
    assert (b["multiplier"], b["duration_s"], b["pass"]["p95_ms"], b["pass"]["errors"]) == (3, 60, 1000, 0)
    assert cfg["targets"]["run_start_p95_s"] == 10 and cfg["targets"]["read_p95_ms"] == 300


def test_the_seed_script_makes_rows_the_api_lists(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seed = _module("scripts/seed_load_dataset.py", "seed_load_dataset")
    monkeypatch.delenv("QSTUDIO_ENV", raising=False)
    db = tmp_path / "load.db"
    monkeypatch.setenv("QSTUDIO_DB", str(db))  # seed() points QSTUDIO_DB at its file; the suite's value comes back after
    out = seed.seed(db, accounts=3, runs=30, artifacts=150)
    assert out["rows"]["runs"] == 30 and out["rows"]["artifacts"] == 150 and out["rows"]["users"] == 3 and out["rows"]["projects"] == 6
    from qstudio_api.artifacts.service import Artifacts
    from qstudio_api.auth import Accounts
    from qstudio_api.store import SqliteStore

    store = SqliteStore(str(db))
    uid = Accounts(store).user_for_subject(f"dev:{seed.email(1)}", seed.email(1), None)  # dev sign-in finds the seeded user
    org = store.query("SELECT org_id FROM memberships WHERE user_id = ?", (uid,))[0]["org_id"]
    listed = store.list(org_id=org, limit=50)
    assert len(listed) == 10 and {r["id"].split("-")[2] for r in listed} == {"001"}
    full = store.get(listed[0]["id"])
    assert full is not None and full["graph"]["nodes"] and full["backends"] == ["aer_shots"]
    arts = Artifacts(store, None, lambda org: {}).list(org, run_id=listed[0]["id"])  # type: ignore[arg-type]
    assert arts["total"] == 5 and {a["kind"] for a in arts["items"]} == {"counts", "params", "table", "plot", "report"}
    with pytest.raises(SystemExit, match="already has runs"):
        seed.seed(db, accounts=1, runs=1, artifacts=1)
    monkeypatch.setenv("QSTUDIO_ENV", "production")
    with pytest.raises(SystemExit, match="production"):
        seed.seed(tmp_path / "x.db", accounts=1, runs=1, artifacts=1)


def test_the_driver_takes_its_numbers_from_the_config() -> None:
    driver = _module("tests/load/driver.py", "load_driver")
    plan = driver.nominal_plan(ROOT / "config" / "slo.yaml", quick=False)
    assert plan["users"] == 25 and plan["read_rps"] == 10 and plan["duration_s"] == 600 and plan["runs_in_queue"] == 2
    assert plan["burst_rps"] == 30 and plan["burst_s"] == 60 and not plan["quick"]
    quick = driver.nominal_plan(ROOT / "config" / "slo.yaml", quick=True)
    assert quick["quick"] and quick["duration_s"] == 120 and quick["burst_s"] == 20 and quick["users"] == 25 and quick["read_rps"] == 10
    weights = dict((name, w) for name, w in driver.READ_MIX)
    assert sum(weights.values()) == 100 and not any("download" in n or "/export" in n for n in weights)


def _req(phase: str, ms: float, status: Any = 200, cold: bool = False, kind: str = "read", name: str = "GET /runs") -> dict[str, Any]:
    return {"type": "req", "t": 0, "user": 1, "kind": kind, "name": name, "status": status, "ms": ms, "phase": phase, "cold": cold}


def _write(tmp_path: Path, recs: list[dict[str, Any]]) -> Path:
    p = tmp_path / "n.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in recs) + "\n")
    return p


def test_the_report_judges_nominal_and_burst(tmp_path: Path) -> None:
    rep = _module("scripts/slo_report.py", "slo_report_mod")
    meta = {"type": "meta", "scenario": "nominal", "users": 25, "read_rps": 10, "quick": False}
    recs = [meta, _req("nominal", 5000, cold=True)]  # the first request after a cold start: excluded
    recs += [_req("nominal", 100 + i % 50) for i in range(200)]
    recs += [_req("burst", 400 + i % 100) for i in range(100)]
    recs += [{"type": "run", "status": "succeeded", "created": 1000, "queued": 1000.2, "started": 1000.5 + i / 100, "finished": 1002, "phase": "nominal"} for i in range(10)]
    data = rep.from_load(_write(tmp_path, recs))
    verdicts = rep.judge(data, rep.load_config(ROOT / "config" / "slo.yaml"))
    assert verdicts["nominal_read_p95"]["verdict"] == "PASS" and verdicts["nominal_read_p95"]["value"] < 300
    assert verdicts["burst_p95"]["verdict"] == "PASS" and verdicts["burst_errors"]["verdict"] == "PASS"
    assert verdicts["nominal_errors"]["verdict"] == "PASS" and verdicts["run_start_p95"]["verdict"] == "PASS"
    assert rep.overall(verdicts) == "PASS"
    recs.append(_req("burst", 50, status=500))
    recs.append(_req("burst", 1500))
    data = rep.from_load(_write(tmp_path, recs))
    verdicts = rep.judge(data, rep.load_config(ROOT / "config" / "slo.yaml"))
    assert verdicts["burst_errors"]["verdict"] == "FAIL" and rep.overall(verdicts) == "FAIL"
    md = rep.nominal_report(data, verdicts, "laptop")
    assert "FAIL" in md and "burst" in md.lower()


def test_the_report_derives_the_queue_cap_from_a_throughput_run(tmp_path: Path) -> None:
    rep = _module("scripts/slo_report.py", "slo_report_mod2")
    recs: list[dict[str, Any]] = [{"type": "meta", "scenario": "throughput"}]
    recs += [{"type": "run", "status": "succeeded", "created": 100 + i, "queued": 100 + i, "started": 100 + i, "finished": 100 + i * 0.5} for i in range(1, 121)]
    data = rep.from_load(_write(tmp_path, recs))
    thr = rep.throughput(data)
    assert thr["runs"] >= 100 and 110 <= thr["runs_per_min"] <= 130
    assert rep.derive_cap(thr["runs_per_min"], 10) == pytest.approx(-(-thr["runs_per_min"] * 10 // 60))


def test_the_seed_script_can_give_the_data_to_existing_orgs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Staging: the test accounts (signed in once, so their orgs exist) get the first accounts' data."""
    seed = _module("scripts/seed_load_dataset.py", "seed_load_dataset_2")
    monkeypatch.delenv("QSTUDIO_ENV", raising=False)
    db = tmp_path / "staging-like.db"
    monkeypatch.setenv("QSTUDIO_DB", str(db))
    from qstudio_api.auth import Accounts
    from qstudio_api.store import SqliteStore

    store = SqliteStore(str(db))
    uid = Accounts(store).user_for_subject("supabase:tester-1", "tester-1@example.com", "Tester")
    org = store.query("SELECT org_id FROM memberships WHERE user_id = ?", (uid,))[0]["org_id"]
    out = seed.seed(db, accounts=3, runs=30, artifacts=30, existing_orgs=1)
    assert out["rows"]["users"] == 3  # the tester plus two created
    assert store.query("SELECT COUNT(*) AS n FROM runs WHERE org_id = ?", (org,))[0]["n"] == 10
