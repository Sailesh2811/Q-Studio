"""Qaulium Studio's settings: one TOML file per user, never environment variables.

The settings file is ``settings.toml`` in the user's configuration folder:

* Linux: ``~/.config/qaulium-studio/settings.toml``
* Windows: ``%USERPROFILE%\\AppData\\Roaming\\Qaulium Studio\\settings.toml``
* macOS: ``~/Library/Application Support/Qaulium Studio/settings.toml``

It holds ``NAME = "value"`` pairs with the setting names the code has always used
(``QSTUDIO_MENOS_THREADS = "8"``); every one is optional, and a missing file means
every default. ``qstudio_api.settings.SETTINGS`` lists them.

Modules read a setting with ``qstudio_config.environ.get("NAME", default)`` (a
mapping, so code written against a mapping of names keeps working). Writes change
only this process.

Two settings are fixed and cannot be set in the file: ``QSTUDIO_AUTH`` is ``off``
(a single local user: Qaulium Studio has no sign-in) and ``QSTUDIO_ENV`` is
``development`` (there is no hosted production profile).

The test suite alone calls ``use_process_environment()``, which makes the mapping
read and write the process environment so tests can set a value for one test.
"""

from __future__ import annotations

import os
import sys
import tomllib
from collections.abc import Iterator, MutableMapping
from pathlib import Path

APP_DIR_NAME = "Qaulium Studio"
FILE_NAME = "settings.toml"
#: Not settings: fixed for every desktop installation.
FIXED = {"QSTUDIO_AUTH": "off", "QSTUDIO_ENV": "development"}


def config_dir() -> Path:
    """The per-user folder that holds ``settings.toml``."""
    home = Path.home()
    if sys.platform == "win32":
        return home / "AppData" / "Roaming" / APP_DIR_NAME
    if sys.platform == "darwin":
        return home / "Library" / "Application Support" / APP_DIR_NAME
    return home / ".config" / "qaulium-studio"


def settings_path() -> Path:
    return config_dir() / FILE_NAME


class SettingsFileError(ValueError):
    """``settings.toml`` exists but cannot be read; the message names the file and the problem."""


def load_file(path: Path | None = None) -> dict[str, str]:
    """The values in ``settings.toml`` (empty when there is no file), as strings."""
    path = path or settings_path()
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise SettingsFileError(f"{path}: {exc}") from exc
    try:
        doc = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise SettingsFileError(f"{path} is not valid TOML: {exc}") from exc
    out: dict[str, str] = {}
    for name, value in doc.items():
        # Settings are upper-case NAME = "value" pairs; anything else in the file (tables, other keys) is not
        # Qaulium Studio's and is left alone.
        if isinstance(value, (dict, list)) or not name.isupper() or name in FIXED:
            continue
        out[name] = "true" if value is True else "false" if value is False else str(value)
    return out


class _Settings(MutableMapping[str, str]):
    def __init__(self) -> None:
        self._values: dict[str, str] | None = None
        self._process = False

    def _data(self) -> MutableMapping[str, str]:
        if self._process:
            return os.environ  # the test suite only (use_process_environment)
        if self._values is None:
            self._values = {**load_file(), **FIXED}
        return self._values

    def __getitem__(self, name: str) -> str:
        return self._data()[name]

    def __setitem__(self, name: str, value: str) -> None:
        self._data()[name] = value

    def __delitem__(self, name: str) -> None:
        del self._data()[name]

    def __iter__(self) -> Iterator[str]:
        return iter(dict(self._data()))

    def __len__(self) -> int:
        return len(self._data())

    def __repr__(self) -> str:
        return f"<qstudio settings from {settings_path()}>"

    def reload(self, path: Path | None = None) -> None:
        """Read the file again (or another file)."""
        self._values = {**load_file(path), **FIXED}

    def update_values(self, values: dict[str, str]) -> None:
        """Set values for this process (the desktop launcher's data folder, for example)."""
        self._data().update(values)


environ = _Settings()


def get(name: str, default: str | None = None) -> str | None:
    return environ.get(name, default)


def use_process_environment() -> None:
    """Test suite only: read and write the process environment, so a test can set a value with monkeypatch."""
    environ._process = True  # noqa: SLF001
