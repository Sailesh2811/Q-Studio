"""Isolation first: nothing in these tests may touch the real user profile, AppData, or Studio database."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

_SCRATCH = Path(tempfile.mkdtemp(prefix="qstudio-ext-tests-"))
# Windows resolves AppData through USERPROFILE (e.g. PennyLane's config lookup at import), so the folders must also
# exist INSIDE the fake profile, not only where APPDATA points.
for _sub in ("AppData/Roaming", "AppData/Local", "home", "db", "home/AppData/Roaming", "home/AppData/Local"):
    (_SCRATCH / _sub).mkdir(parents=True, exist_ok=True)
os.environ.update({
    "QSTUDIO_HOME": str(_SCRATCH / "home"), "QSTUDIO_DB": str(_SCRATCH / "db" / "runs.db"),
    "HOME": str(_SCRATCH / "home"), "USERPROFILE": str(_SCRATCH / "home"),
    "APPDATA": str(_SCRATCH / "AppData" / "Roaming"), "LOCALAPPDATA": str(_SCRATCH / "AppData" / "Local"),
})
sys.path.insert(0, str(Path(__file__).parent))

import pytest  # noqa: E402
from vsxkit import LocalRegistry  # noqa: E402

REPO = Path(__file__).resolve().parents[2]


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "network: calls the real open-vsx.org (skipped when offline)")


@pytest.fixture
def cfg(tmp_path: Path) -> Path:
    d = tmp_path / "config"
    d.mkdir()
    return d


@pytest.fixture
def registry():
    r = LocalRegistry()
    yield r
    r.close()


@pytest.fixture
def client(registry):
    from qstudio_ext.vsx.openvsx import OpenVsxClient
    c = OpenVsxClient(registry.base, allow_insecure_loopback=True, backoff=0.01, retries=3)
    yield c
    c.close()


@pytest.fixture
def store(cfg, client):
    from qstudio_ext.vsx.store import VsxStore
    return VsxStore(cfg, client=client)
