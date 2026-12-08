"""Shared fixtures for the native-tooling extensions (qaulium.cpp-tools, qaulium.cpp-pack, qaulium.sdk-manager).

Every test runs with HOME, USERPROFILE, APPDATA, LOCALAPPDATA, QSTUDIO_HOME and QSTUDIO_DB pointing into a
scratch folder under the system temp directory: nothing touches the real profile or database."""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "tests" / "unit"))

from extkit import make_key  # noqa: E402

from qstudio_ext import package, trust  # noqa: E402
from qstudio_ext.manifest import parse  # noqa: E402
from qstudio_ext.service import Supervisor  # noqa: E402
from qstudio_ext.store import Activation, Store  # noqa: E402

EXTENSIONS = ROOT / "extensions"
HAS_GCC = shutil.which("gcc") is not None and shutil.which("g++") is not None
needs_gcc = pytest.mark.skipif(not HAS_GCC, reason="gcc and g++ are required on PATH")


def isolate(scratch: Path, mp: pytest.MonkeyPatch) -> dict[str, str]:
    for sub in ("AppData/Roaming", "AppData/Local", "home", "db"):
        (scratch / sub).mkdir(parents=True, exist_ok=True)
    env = {
        "QSTUDIO_HOME": str(scratch / "home"),
        "QSTUDIO_DB": str(scratch / "db" / "runs.db"),
        "HOME": str(scratch / "home"),
        "USERPROFILE": str(scratch / "home"),
        "APPDATA": str(scratch / "AppData" / "Roaming"),
        "LOCALAPPDATA": str(scratch / "AppData" / "Local"),
    }
    for k, v in env.items():
        mp.setenv(k, v)
    return env


@pytest.fixture(scope="module", autouse=True)
def _module_env(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Path]:
    mp = pytest.MonkeyPatch()
    scratch = Path(tempfile.mkdtemp(prefix="qnative-mod-"))
    isolate(scratch, mp)
    pem, key = make_key(tmp_path_factory.mktemp("key"))
    trust.use_keys([key])
    (scratch / "pem").write_bytes(pem)
    yield scratch
    trust.use_keys(None)
    mp.undo()
    shutil.rmtree(scratch, ignore_errors=True)


class Host:
    """A real Store and Supervisor with extensions installed from their folders."""

    def __init__(self, root: Path, pem: bytes) -> None:
        self.store = Store(root)
        self.sup = Supervisor(self.store)
        self.pem = pem

    def install(self, folder: str, granted: list[str] | None = None) -> dict[str, Any]:
        pkg = package.read(package.build(EXTENSIONS / folder, private_key_pem=self.pem))
        return self.store.install(pkg, granted=pkg.manifest.permissions if granted is None else granted, activation=Activation(check=lambda i, f, m: self.sup.activate_check(i, f, m, granted)))

    def call(self, ext_id: str, function: str, payload: Any = None, timeout_s: float | None = None) -> Any:
        return self.sup.call(ext_id, function, payload, timeout_s=timeout_s)["value"]

    def close(self) -> None:
        self.sup.stop_all()


@pytest.fixture(scope="module")
def make_host(_module_env: Path) -> Iterator[Callable[..., Host]]:
    hosts: list[Host] = []

    def _make(name: str = "exts") -> Host:
        h = Host(_module_env / name, (_module_env / "pem").read_bytes())
        hosts.append(h)
        return h

    yield _make
    for h in hosts:
        h.close()


def validate_manifest(folder: str):
    import json

    d = EXTENSIONS / folder
    files = {p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file() and "__pycache__" not in p.parts}
    return parse(json.loads((d / "extension.json").read_text(encoding="utf-8")), files=files), files


@pytest.fixture
def scratch(_module_env: Path, tmp_path: Path) -> Path:
    return tmp_path


def settings_file() -> Path:
    return Path(os.environ["USERPROFILE"]) / "AppData" / "Roaming" / "Qaulium Studio" / "settings.toml"


@pytest.fixture
def settings() -> Iterator[Callable[[str, dict[str, Any]], None]]:
    """Write ``[<ext id>]`` settings for the service processes to read; removed after the test."""
    path = settings_file()

    def _write(ext_table: str, values: dict[str, Any]) -> None:
        import json

        path.parent.mkdir(parents=True, exist_ok=True)
        head, _, tail = ext_table.partition(".")
        lines = [f"[{head}.{tail}]"] + [f"{k} = {json.dumps(v)}" for k, v in values.items()]
        path.write_text(chr(10).join(lines) + chr(10), encoding="utf-8")

    yield _write
    if path.exists():
        path.unlink()
