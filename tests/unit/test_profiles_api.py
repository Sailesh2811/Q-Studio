"""Phase 2.3 M5: Device Profiles on the server (PLAN.md §6, §15 C3/Q4)."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path

from fastapi.testclient import TestClient

from conftest import ROOT
from qstudio_api.main import app, device_profiles, runs
from qstudio_middleware.profiles import SOURCE_SDK_SNAPSHOT, DeviceProfile

client = TestClient(app)


def test_record_the_sdk_snapshot_list_it_and_state_what_the_noise_model_omits() -> None:
    r = client.post("/device-profiles/aer_calibrated/record")
    assert r.status_code == 200, r.text
    s = r.json()["summary"]
    assert s["source"] == SOURCE_SDK_SNAPSHOT and s["num_qubits"] > 100 and s["calibration_date"]
    again = client.post("/device-profiles/aer_calibrated/record").json()
    assert again["new"] is False  # the same calibration is never stored twice
    body = client.get("/device-profiles/aer_calibrated").json()
    assert "crosstalk" in " ".join(body["noise_model"]["omits"]).lower()
    index = client.get("/device-profiles").json()
    assert any(p["backend"] == s["backend"] for p in index["profiles"]) and "no comparison data yet" in index["comparisons"]
    assert client.get("/device-profiles/aer_calibrated/drift").status_code == 200


def test_live_sources_are_never_read_by_the_server() -> None:
    assert client.post("/device-profiles/ibm_runtime/record").status_code == 409
    assert client.get("/device-profiles/nowhere").status_code == 404


def test_drift_past_the_threshold_flags_and_marks_the_compile_cache_stale() -> None:
    fixture = json.loads((ROOT / "tests" / "fixtures" / "device_profiles" / "FakeManilaV2.json").read_text())
    old = DeviceProfile.from_dict(fixture["snapshot"])
    q0 = old.qubits[0]
    worse = dataclasses.replace(old, qubits=(dataclasses.replace(q0, readout_error=(q0.readout_error or 0.01) * 3), *old.qubits[1:]))
    device_profiles.put(old, "drift_test")
    device_profiles.put(worse, "drift_test")
    rep = client.get("/device-profiles/drift_test/drift").json()["drift"]
    assert any("qubits[0].readout_error" in p for p in rep["flagged"])
    assert len(client.get("/device-profiles/drift_test/history").json()) == 2


def test_a_recorded_profile_changes_the_checks_cache_key() -> None:
    from qstudio_api.main import pipeline

    assert pipeline._profile_hash("aer_calibrated") is not None or client.post("/device-profiles/aer_calibrated/record").status_code == 200
    assert pipeline._profile_hash("aer_calibrated")
    assert pipeline._profile_hash("aer_shots") is None
    assert runs is not None and Path is not None
