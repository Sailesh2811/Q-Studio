"""Select the Build Factory implementation from configuration."""

from __future__ import annotations

import qstudio_config
import tomllib
from functools import lru_cache
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

from .types import BuildFactory

ENV_VAR = "QSTUDIO_BUILD_FACTORY"
CONFIG_FILE = "qstudio.toml"


def configured_name(config_path: Path | None = None) -> str:
    if qstudio_config.environ.get(ENV_VAR):
        return qstudio_config.environ[ENV_VAR]
    path = config_path or Path.cwd() / CONFIG_FILE
    if path.is_file():
        data = tomllib.loads(path.read_text(encoding="utf-8"))
        name = data.get("qstudio", {}).get("build_factory")
        if name:
            return str(name)
    return "python"


@lru_cache(maxsize=None)
def _factory_class(name: str) -> Any:
    # Scanning installed metadata costs milliseconds; it cannot change while running.
    for ep in entry_points(group="qstudio.build_factory"):
        if ep.name == name:
            return ep.load()
    return None


def get_build_factory(name: str | None = None) -> BuildFactory:
    name = name or configured_name()
    cls = _factory_class(name)
    if cls is not None:
        factory: BuildFactory = cls()
        return factory
    if name == "python":  # always available, even without installed metadata
        from .factory import PythonBuildFactory

        return PythonBuildFactory()
    raise LookupError(f"No build factory named {name!r} is installed (entry-point group 'qstudio.build_factory').")
