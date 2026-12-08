from __future__ import annotations

import copy
import json
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest
import qstudio_config

# Tests set a setting for one test with monkeypatch.setenv; the application itself reads settings.toml only.
qstudio_config.use_process_environment()
# The same for the Python processes tests start (tests/subprocess_site/sitecustomize.py).
_SITE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "subprocess_site")
os.environ["PYTHONPATH"] = os.pathsep.join(p for p in (_SITE, os.environ.get("PYTHONPATH", "")) if p)

# The API's run store is a SQLite file; tests never touch the user's own.
os.environ.setdefault("QSTUDIO_DB", os.path.join(tempfile.mkdtemp(prefix="qstudio-test-"), "runs.db"))
os.environ.setdefault("QSTUDIO_OBJECTS_DIR", os.path.join(tempfile.mkdtemp(prefix="qstudio-objects-"), "objects"))
# Metering is tested on its own (test_batteries.py turns it on).
os.environ.setdefault("QSTUDIO_BATTERIES", "off")
# Where a test turns metering on, it checks the charge arithmetic: charging on. The beta default
# (config/batteries.yaml billing.charge: false) is tested on its own (test_billing_beta.py).
os.environ.setdefault("QSTUDIO_BATTERIES_CHARGE", "on")
os.environ.setdefault("QSTUDIO_SEED_CATALOG", "off")
# The background loops (hardware reconcile, ops alerts) stay stopped in the API the tests import;
# their tests drive them by hand.
os.environ.setdefault("QSTUDIO_PLATFORM_LOOPS", "off")
# Rate limits (hardening.py) count per IP, and every TestClient request comes from "testclient":
# off in the suite; test_hardening.py tests them with its own configuration.
os.environ.setdefault("QSTUDIO_RATE_LIMITS", "off")
# The platform-wide queue cap (backpressure.py) counts every org's queued runs in the one shared test database:
# off in the suite; test_queue_cap.py turns it on with its own numbers.
os.environ.setdefault("QSTUDIO_QUEUE_CAP", "off")


ROOT = Path(__file__).resolve().parent.parent
GRAPHS = Path(__file__).parent / "fixtures" / "graphs"


def load_graph(name: str) -> dict[str, Any]:
    return json.loads((GRAPHS / f"{name}.json").read_text())


@pytest.fixture
def graph() -> Any:
    def _load(name: str) -> dict[str, Any]:
        return copy.deepcopy(load_graph(name))

    return _load


# -- template verification (Phase 1.9 M8) ------------------------------------------------------------
# With TEMPLATE_VERIFICATION_OUT set (CI's acceptance step), the run writes which
# templates passed every one of their acceptance tests, for the gallery's
# Verified mark. A template with any failed or skipped test is left out.
_TEMPLATE_RESULTS: dict[str, list[str]] = {}


_COMPONENT_RESULTS: dict[str, list[str]] = {}


def pytest_runtest_logreport(report: pytest.TestReport) -> None:
    if "test_components.py::test_component[" in report.nodeid and (report.when == "call" or report.outcome != "passed"):
        component = report.nodeid.split("[", 1)[1].split("-", 1)[0]
        _COMPONENT_RESULTS.setdefault(component, []).append(report.outcome)
    if "test_templates.py::" not in report.nodeid or "[" not in report.nodeid:
        return
    if report.when == "call" or report.outcome != "passed":
        template = _template_of(report.nodeid)
        if template:
            _TEMPLATE_RESULTS.setdefault(template, []).append(report.outcome)


def _template_of(nodeid: str) -> str | None:
    params = nodeid.split("[", 1)[1].rstrip("]").split("-")
    ids = {p.name.removesuffix(".qstudio.json") for p in (ROOT / "templates" / "workflows").glob("*.qstudio.json")}
    # Parametrize ids join params with "-", and template ids contain "-": match the longest known id.
    joined = "-".join(params)
    found = [t for t in ids if joined == t or joined.endswith(f"-{t}") or joined.startswith(f"{t}-")]
    return max(found, key=len) if found else None


def _write_component_verification() -> None:
    """Phase 2.2 Part C: which components passed their acceptance check, bound to the manifest that passed."""
    out = os.environ.get("COMPONENT_VERIFICATION_OUT")
    if not out:
        return
    import datetime
    import hashlib

    manifests = ROOT / "backend" / "qstudio_nodes" / "qstudio_nodes" / "manifests"
    verified = {}
    for component, outcomes in sorted(_COMPONENT_RESULTS.items()):
        path = manifests / f"{component}.json"
        if outcomes and all(o == "passed" for o in outcomes) and path.exists():
            verified[component] = {
                "manifest_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "sha": os.environ.get("GITHUB_SHA", "local")[:12],
                "run": os.environ.get("GITHUB_RUN_ID", "local"),
                "date": datetime.date.today().isoformat(),
            }
    Path(out).write_text(json.dumps(verified, indent=2) + "\n", encoding="utf-8")


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    _write_component_verification()
    out = os.environ.get("TEMPLATE_VERIFICATION_OUT")
    if not out:
        return
    import datetime

    verified = {}
    for template, outcomes in sorted(_TEMPLATE_RESULTS.items()):
        doc = json.loads((ROOT / "templates" / "workflows" / f"{template}.qstudio.json").read_text(encoding="utf-8"))
        # Every listed backend ran (a run deselecting some verifies nothing), and nothing failed.
        if all(o == "passed" for o in outcomes) and len(outcomes) >= len(doc.get("backends") or [None]):
            verified[template] = {
                "version": doc.get("version", ""),
                "sha": os.environ.get("GITHUB_SHA", "local")[:12],
                "run": os.environ.get("GITHUB_RUN_ID", "local"),
                "date": datetime.date.today().isoformat(),
            }
    Path(out).write_text(json.dumps(verified, indent=2) + "\n", encoding="utf-8")


@pytest.fixture(autouse=True)
def _restore_process_role() -> Any:
    """``start.main`` writes ``QSTUDIO_ROLE`` into os.environ (the process's role). A test that calls it in-process
    left ``api`` behind, which changed later files' ``/healthz`` role (Phase 2.5 gate run): restore it after each test."""
    before = os.environ.get("QSTUDIO_ROLE")
    yield
    if before is None:
        os.environ.pop("QSTUDIO_ROLE", None)
    else:
        os.environ["QSTUDIO_ROLE"] = before
