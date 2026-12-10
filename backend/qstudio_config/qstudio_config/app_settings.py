"""The settings a person changes in Settings: typed, validated, written back to ``settings.toml``.

``settings.toml`` holds two kinds of entries:

* upper-case ``QSTUDIO_*`` pairs at the top (read through :data:`qstudio_config.environ`, unchanged);
* lower-case tables (``[network]``, ``[updates]``, ``[extensions]``, and one per extension), which are the
  settings this module describes. Each field has a type, a default, a description and, where it matters,
  the values it may take. Extensions add their own tables with :func:`register` (``contributes.settings``).

Writing replaces the file atomically (a temporary file in the same folder, then ``os.replace``), so a
crash leaves either the old file or the new one. The writer keeps every key it does not own; comments in
the file are not kept (the file says so in its first line).
"""

from __future__ import annotations

import math
import os
import re
import tempfile
import threading
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import qstudio_config as _pkg

from . import SettingsFileError


def settings_path() -> Path:
    return _pkg.settings_path()

HEADER = "# Qaulium Studio settings. Edited by the app (Settings); comments in this file are not kept.\n"

#: Field types: what a value must be.
TYPES = ("boolean", "string", "integer", "enum", "url")


@dataclass(frozen=True)
class Field:
    key: str  # "section.name"
    type: str
    default: Any
    title: str
    description: str
    choices: tuple[str, ...] = ()
    minimum: int | None = None
    maximum: int | None = None
    #: Who declared it: "core" or an extension id.
    owner: str = "core"
    #: "url": the schemes it may use.
    schemes: tuple[str, ...] = ()

    def to_json(self) -> dict[str, Any]:
        out: dict[str, Any] = {"key": self.key, "type": self.type, "default": self.default, "title": self.title, "description": self.description, "owner": self.owner}
        if self.choices:
            out["choices"] = list(self.choices)
        if self.minimum is not None:
            out["minimum"] = self.minimum
        if self.maximum is not None:
            out["maximum"] = self.maximum
        if self.schemes:
            out["schemes"] = list(self.schemes)
        return out


class SettingError(ValueError):
    """A value a field does not accept; the message says why."""


_KEY = re.compile(r"^[a-z][a-z0-9_-]*(\.[a-z][a-z0-9_-]*)+$")
_LOOPBACK = re.compile(r"^http://(127\.0\.0\.1|localhost|\[::1\])(:\d+)?(/|$)")

#: The core's settings. No URL is ever filled in: with none, update checks and registry browsing stay off.
CORE: tuple[Field, ...] = (
    Field("network.update_url", "url", "", "Update and extension registry address",
          "Where the update manifest and the extension registry are published: an https:// address, a file:// folder, "
          "or http:// on this computer (127.0.0.1) for a test registry. Empty: no update checks and no registry browsing.",
          schemes=("https", "file", "http-loopback")),
    Field("network.update_checks", "boolean", True, "Check for updates",
          "Fetch the signed update manifest for Qaulium Studio and installed extensions (a plain GET with nothing that "
          "identifies you or this computer). Only with an update address set."),
    Field("network.registry_browsing", "boolean", True, "Browse and download extensions",
          "Read the extension registry and download extensions when you ask. Only with an update address set."),
    Field("network.component_downloads", "boolean", True, "Component downloads",
          "Download optional components (simulators, SDKs) when you ask for them in the installer or in Components."),
    Field("updates.channel", "enum", "stable", "Update channel", "Which releases to be offered: stable, or preview as well.",
          choices=("stable", "preview")),
    Field("updates.check_interval_hours", "integer", 24, "Check every (hours)", "How often to check while the app is open, besides at start.",
          minimum=1, maximum=24 * 30),
    Field("updates.skipped_version", "string", "", "Skipped version", "A Studio version you chose to skip: it is not offered again."),
    Field("extensions.auto_update", "enum", "notify", "Extension updates",
          "notify: show that an update is available and wait for you. install: install compatible updates by themselves.",
          choices=("notify", "install")),
    Field("extensions.developer_mode", "boolean", False, "Developer mode",
          "Load unpacked extensions from a folder, with live reload. Unsigned extensions run only in developer mode, under a banner."),
)

_lock = threading.Lock()
_registry: dict[str, Field] = {f.key: f for f in CORE}


def fields() -> list[Field]:
    with _lock:
        return list(_registry.values())


def register(owner: str, new: list[Field]) -> list[str]:
    """Add an extension's fields. Each key must start with ``<owner>.``; returns the problems (one per refused field)."""
    problems: list[str] = []
    with _lock:
        for f in new:
            if not _KEY.match(f.key) or f.type not in TYPES:
                problems.append(f"{f.key}: not a valid setting (key a.b, type one of {', '.join(TYPES)})")
            elif not f.key.startswith(owner + "."):
                problems.append(f"{f.key}: an extension's settings start with its id ({owner}.)")
            elif f.key in _registry and _registry[f.key].owner != owner:
                problems.append(f"{f.key}: already declared by {_registry[f.key].owner}")
            else:
                try:
                    check(f, f.default)
                except SettingError as exc:
                    problems.append(f"{f.key}: default {exc}")
                    continue
                _registry[f.key] = Field(**{**f.__dict__, "owner": owner})
    return problems


def unregister(owner: str) -> None:
    """Forget an extension's fields (its values stay in the file)."""
    with _lock:
        for key in [k for k, f in _registry.items() if f.owner == owner and owner != "core"]:
            del _registry[key]


def check(f: Field, value: Any) -> Any:
    """``value`` as the field stores it, or :class:`SettingError`."""
    if f.type == "boolean":
        if not isinstance(value, bool):
            raise SettingError("must be true or false")
        return value
    if f.type == "integer":
        if isinstance(value, bool) or not isinstance(value, int):
            raise SettingError("must be a whole number")
        if f.minimum is not None and value < f.minimum:
            raise SettingError(f"must be at least {f.minimum}")
        if f.maximum is not None and value > f.maximum:
            raise SettingError(f"must be at most {f.maximum}")
        return value
    if not isinstance(value, str):
        raise SettingError("must be text")
    if len(value) > 2048 or any(ord(c) < 32 for c in value):
        raise SettingError("must be one line of at most 2048 characters")
    if f.type == "enum" and value not in f.choices:
        raise SettingError(f"must be one of {', '.join(f.choices)}")
    if f.type == "url" and value:
        ok = (value.startswith("https://") and "https" in f.schemes) or (value.startswith("file://") and "file" in f.schemes) or (
            "http-loopback" in f.schemes and bool(_LOOPBACK.match(value))
        )
        if not ok:
            raise SettingError("must be an https:// address, a file:// folder, or http://127.0.0.1 for a local test registry")
    return value


# -- the file ---------------------------------------------------------------------------------------------------


def _read(path: Path) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    except OSError as exc:
        raise SettingsFileError(f"{path}: {exc}") from exc
    try:
        return tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise SettingsFileError(f"{path} is not valid TOML: {exc}") from exc


def _lookup(doc: Mapping[str, Any], key: str) -> Any:
    node: Any = doc
    for part in key.split("."):
        if not isinstance(node, Mapping) or part not in node:
            return None
        node = node[part]
    return node


def values(path: Path | None = None) -> tuple[dict[str, Any], dict[str, str]]:
    """Every declared field's value (the default where the file has none or a bad one), and the problems."""
    doc = _read(path or settings_path())
    out: dict[str, Any] = {}
    problems: dict[str, str] = {}
    for f in fields():
        raw = _lookup(doc, f.key)
        if raw is None:
            out[f.key] = f.default
            continue
        try:
            out[f.key] = check(f, raw)
        except SettingError as exc:
            out[f.key] = f.default
            problems[f.key] = f"the file's value {raw!r} {exc}; the default is used"
    return out, problems


def get(key: str, path: Path | None = None) -> Any:
    return values(path)[0][key]


def set_values(changes: Mapping[str, Any], path: Path | None = None) -> dict[str, Any]:
    """Validate every change (all or nothing), write the file atomically, return the new values.

    ``None`` resets a field to its default (removes it from the file).
    """
    path = path or settings_path()
    known = {f.key: f for f in fields()}
    clean: dict[str, Any] = {}
    for key, value in changes.items():
        if key not in known:
            raise SettingError(f"{key}: no such setting")
        clean[key] = None if value is None else check(known[key], value)
    with _lock:
        doc = _read(path)
        for key, value in clean.items():
            *sections, name = key.split(".")
            node = doc
            for s in sections:
                nxt = node.get(s)
                if not isinstance(nxt, dict):
                    nxt = {}
                    node[s] = nxt
                node = nxt
            if value is None:
                node.pop(name, None)
            else:
                node[name] = value
        _write(path, doc)
    return values(path)[0]


def purge_sections(parent: str, names: list[str], path: Path | None = None) -> list[str]:
    """Remove the sections ``<parent>.<name>`` from the settings file (extension clean-up); returns the names removed."""
    path = path or settings_path()
    with _lock:
        doc = _read(path)
        node = doc.get(parent)
        if not isinstance(node, dict):
            return []
        gone = [n for n in names if n in node]
        for n in gone:
            del node[n]
        if gone:
            if not node:
                del doc[parent]
            _write(path, doc)
        return gone


def _write(path: Path, doc: Mapping[str, Any]) -> None:
    text = HEADER + dumps(doc)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".settings-", suffix=".toml", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


# -- a small TOML writer (tomllib reads; the standard library has no writer) -------------------------------------

_BARE = re.compile(r"^[A-Za-z0-9_-]+$")


def _key(k: str) -> str:
    return k if _BARE.match(k) else _string(k)


def _string(s: str) -> str:
    out = []
    for c in s:
        if c == "\\":
            out.append("\\\\")
        elif c == '"':
            out.append('\\"')
        elif ord(c) < 32 or ord(c) == 127:
            out.append(f"\\u{ord(c):04x}")
        else:
            out.append(c)
    return '"' + "".join(out) + '"'


def _value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if math.isnan(v):
            return "nan"
        if math.isinf(v):
            return "inf" if v > 0 else "-inf"
        return repr(v)
    if isinstance(v, str):
        return _string(v)
    if isinstance(v, list):
        return "[" + ", ".join(_value(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{_key(k)} = {_value(x)}" for k, x in v.items()) + "}"
    raise TypeError(f"cannot write {type(v).__name__} to TOML")  # dates are not used in this file


def dumps(doc: Mapping[str, Any]) -> str:
    """TOML for ``doc``: scalars first, then one ``[table]`` per nested mapping (recursively)."""
    lines: list[str] = []

    def table(node: Mapping[str, Any], prefix: list[str]) -> None:
        scalars = [(k, v) for k, v in node.items() if not isinstance(v, dict)]
        tables = [(k, v) for k, v in node.items() if isinstance(v, dict)]
        if prefix and (scalars or not tables):
            lines.append("")
            lines.append("[" + ".".join(_key(p) for p in prefix) + "]")
        for k, v in scalars:
            lines.append(f"{_key(k)} = {_value(v)}")
        for k, v in tables:
            table(v, [*prefix, k])

    table(doc, [])
    return "\n".join(lines).lstrip("\n") + "\n"


__all__ = ["CORE", "Field", "SettingError", "check", "dumps", "fields", "get", "register", "set_values", "unregister", "values"]
