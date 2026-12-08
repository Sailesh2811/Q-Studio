"""``extension.json``: the top level checked by schema, every contribution checked on its own.

A manifest that fails the top-level schema (id, version, engines, names) is refused as a whole: without
them nothing can be identified or checked. Below that, each contribution is checked alone: an invalid one
is refused with the reason and the others stay. Unknown keys anywhere are kept out and reported as
warnings, so a manifest written for a newer Studio still loads what this Studio understands.

Command ids, view ids, setting keys and every other contributed id must start with the extension id and a
dot (``publisher.name.something``), so two extensions can never claim the same id.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

from . import SDK_VERSION, STUDIO_VERSION
from .semver import SemverError, satisfies, valid_range

_ROOT = Path(__file__).resolve().parents[3]
_SCHEMA = _ROOT / "schemas" / "qaulium-extension-v1.json"

TOP_LEVEL = {"apiVersion", "id", "version", "engines", "displayName", "description", "publisher", "categories", "icon", "license",
             "activationEvents", "permissions", "dependencies", "python", "migrations", "contributes"}

#: What an extension may ask for; the person sees and grants these at install.
PERMISSIONS: dict[str, str] = {
    "workflow.read": "Read the open workflow and its circuits",
    "workflow.write": "Change the open workflow (as an edit you can undo)",
    "project.files.write": "Write files in the project, only under the folders it declares",
    "engine.run": "Run simulations on MENOS on this computer",
    "compiler.compile": "Compile circuits with Studio's compilers",
    "compiler.passes": "Add its own compiler passes",
    "targets.write": "Add target descriptions",
    "runs.read": "Read your runs and their results",
    "network": "Connect to the internet",
}

#: Contribution kinds: whether this Studio acts on them, and where.
KINDS: dict[str, str] = {
    "commands": "used",
    "menus": "used",
    "views": "used",
    "panels": "used",
    "settings": "used",
    "keybindings": "used",
    "statusBar": "used",
    "targets": "used",
    "walkthroughs": "used",
    "themes": "used",
    "snippets": "used",
    "formatters": "used",
    "linters": "used",
    "customEditors": "declared",
    "nodeTypes": "declared",
    "templates": "declared",
    "importers": "declared",
    "exporters": "declared",
    "noiseModels": "declared",
    "compilerPasses": "declared",
    "reportTemplates": "declared",
    "problemMatchers": "declared",
}
MENU_PLACES = ("commandPalette", "view", "sendTo", "statusBar", "viewTitle", "canvasNode", "canvasEdge", "canvasBackground", "tabContext")
SETTING_TYPES = ("boolean", "string", "integer", "enum", "url")
THEME_TOKENS = ("background", "panel", "panelRaised", "tabActive", "divider", "windowRim", "foreground", "mutedForeground",
                "faintForeground", "accent", "accentForeground", "accentRun", "danger", "statusOk", "statusWarn", "statusError",
                "codeKeyword", "codeString", "codeNumber", "codeFn", "codeType", "codeComment", "codeIdent", "codePunct")
#: Only hex colours: no url(), no CSS functions, so a theme cannot inject CSS.
_COLOUR = re.compile(r"#([0-9a-fA-F]{3}|[0-9a-fA-F]{6})")  # used with fullmatch: `$` would also accept a trailing newline
SNIPPET_LANGUAGES = ("python", "qasm", "markdown")
#: Kinds whose ``command`` must name a service command of the same extension.
SERVICE_COMMAND_KINDS = ("formatters", "linters")
_KEY = re.compile(r"^(Ctrl|Mod|Shift|Alt)(\+(Ctrl|Mod|Shift|Alt))*\+[A-Za-z0-9,./;'\[\]\\`=-]$|^F([1-9]|1[0-2])$")


class ManifestError(ValueError):
    """The manifest cannot be accepted at all; the message says why."""


@dataclass
class Manifest:
    raw: dict[str, Any]
    id: str
    version: str
    contributes: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    rejected: list[dict[str, str]] = field(default_factory=list)

    @property
    def permissions(self) -> list[str]:
        return list(self.raw.get("permissions") or [])

    @property
    def display_name(self) -> str:
        return str(self.raw.get("displayName"))

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "version": self.version,
            "displayName": self.display_name,
            "description": self.raw.get("description", ""),
            "publisher": self.raw.get("publisher"),
            "categories": self.raw.get("categories", []),
            "engines": self.raw.get("engines"),
            "permissions": [{"name": p, "meaning": PERMISSIONS[p]} for p in self.permissions],
            "activationEvents": self.raw.get("activationEvents", []),
            "dependencies": (self.raw.get("dependencies") or {}).get("extensions", {}),
            "python": bool(self.raw.get("python")),
            "contributes": {k: [c.get("id") or c.get("command") or c.get("key") or c.get("file") for c in v] for k, v in self.contributes.items()},
            "kinds": {k: KINDS[k] for k in self.contributes},
            "warnings": self.warnings,
            "rejected": self.rejected,
        }


@lru_cache(maxsize=1)
def schema() -> dict[str, Any]:
    return json.loads(_SCHEMA.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _validator() -> Any:
    import jsonschema

    return jsonschema.Draft202012Validator(schema())


def parse(raw: Any, *, studio_version: str = STUDIO_VERSION, files: set[str] | None = None, check_engines: bool = True) -> Manifest:
    """Check a manifest. ``files``: the package's file paths, to check that referenced files exist."""
    import jsonschema

    if not isinstance(raw, dict):
        raise ManifestError("extension.json must be a JSON object")
    try:
        _validator().validate(raw)
    except jsonschema.ValidationError as exc:
        where = "/".join(str(p) for p in exc.absolute_path) or "(top level)"
        raise ManifestError(f"extension.json at {where}: {exc.message}") from exc
    ext_id, version = raw["id"], raw["version"]
    m = Manifest(raw=dict(raw), id=ext_id, version=version)
    for k in sorted(set(raw) - TOP_LEVEL):
        m.warnings.append(f"unknown key {k!r} ignored")
        m.raw.pop(k)
    # Compatibility.
    for engine, have in (("qaulium-studio", studio_version), ("qaulium-sdk", SDK_VERSION)):
        want = raw["engines"].get(engine)
        if want is None:
            continue
        if not valid_range(want):
            raise ManifestError(f"engines.{engine}: {want!r} is not a version range")
        if check_engines and not satisfies(have, want):
            raise ManifestError(f"incompatible: needs {engine} {want}, this is {have}")
    for dep, rng in ((raw.get("dependencies") or {}).get("extensions") or {}).items():
        if not valid_range(rng):
            raise ManifestError(f"dependencies.extensions.{dep}: {rng!r} is not a version range")
    unknown_perms = [p for p in raw.get("permissions") or [] if p not in PERMISSIONS]
    if unknown_perms:
        raise ManifestError(f"unknown permission(s) {', '.join(unknown_perms)}; known: {', '.join(PERMISSIONS)}")
    py = raw.get("python")
    if py and files is not None and not any(f.startswith(py["path"].rstrip("/") + "/") for f in files):
        raise ManifestError(f"python.path {py['path']!r} is not in the package")
    # Contributions, one by one.
    contributes = raw.get("contributes") or {}
    if not isinstance(contributes, dict):
        raise ManifestError("contributes must be an object")
    seen: set[tuple[str, str]] = set()
    commands: set[str] = set()
    for kind, items in contributes.items():
        if kind not in KINDS:
            m.warnings.append(f"contributes.{kind}: unknown contribution kind ignored")
            continue
        if kind == "menus":
            items = [{"place": place, **entry} for place, entries in (items or {}).items() for entry in (entries if isinstance(entries, list) else [entries])] if isinstance(items, dict) else items
        if not isinstance(items, list):
            m.rejected.append({"kind": kind, "item": str(items)[:80], "reason": "must be a list"})
            continue
        kept: list[dict[str, Any]] = []
        for i, item in enumerate(items):
            try:
                c = _check(kind, item, ext_id, files, commands, py is not None)
            except ValueError as exc:
                m.rejected.append({"kind": kind, "item": f"{kind}[{i}]", "reason": str(exc)})
                continue
            ident = c.get("id") or c.get("command") or c.get("key") or c.get("file") or ""
            if kind != "menus" and (kind, ident) in seen:
                m.rejected.append({"kind": kind, "item": ident, "reason": "declared twice in this manifest"})
                continue
            seen.add((kind, ident))
            if kind == "commands":
                commands.add(c["id"])
            kept.append(c)
        if kept:
            m.contributes[kind] = kept
    # Formatters and linters run a service command of this extension.
    service = {c["id"] for c in m.contributes.get("commands", []) if c["run"]["kind"] == "service"}
    for kind in SERVICE_COMMAND_KINDS:
        keep = []
        for c in m.contributes.get(kind, []):
            if c["command"] not in commands:
                m.rejected.append({"kind": kind, "item": c["id"], "reason": f"command {c['command']!r} is not a command this extension declares (or it was refused)"})
            elif c["command"] not in service:
                m.rejected.append({"kind": kind, "item": c["id"], "reason": f"command {c['command']!r} must be a service command (run.kind \"service\")"})
            else:
                keep.append(c)
        if keep:
            m.contributes[kind] = keep
        else:
            m.contributes.pop(kind, None)
    # Menus and keybindings may only name commands that exist and were accepted.
    for kind in ("menus", "keybindings", "statusBar"):
        keep = []
        for c in m.contributes.get(kind, []):
            if c.get("command") and c["command"] not in commands:
                m.rejected.append({"kind": kind, "item": c["command"], "reason": "names a command this extension does not declare (or that was refused)"})
            else:
                keep.append(c)
        if keep:
            m.contributes[kind] = keep
        else:
            m.contributes.pop(kind, None)
    return m


def _own(ext_id: str, value: Any, what: str) -> str:
    if not isinstance(value, str) or not value.startswith(ext_id + ".") or not re.match(r"^[a-z0-9.-]+[A-Za-z0-9_.-]*$", value):
        raise ValueError(f"{what} {value!r} must start with the extension id ({ext_id}.)")
    return value


def _file(value: Any, files: set[str] | None, what: str) -> str:
    if not isinstance(value, str) or value.startswith(("/", "\\")) or ".." in value.split("/"):
        raise ValueError(f"{what} {value!r} must be a relative path inside the package")
    if files is not None and value not in files:
        raise ValueError(f"{what} {value!r} is not in the package")
    return value


def _text(item: dict[str, Any], key: str, limit: int = 120) -> str:
    v = item.get(key)
    if not isinstance(v, str) or not v.strip() or len(v) > limit:
        raise ValueError(f"needs {key!r}: text of 1 to {limit} characters")
    return v


def _check(kind: str, item: Any, ext_id: str, files: set[str] | None, commands: set[str], has_python: bool) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise ValueError("must be an object")
    if kind == "commands":
        out = {"id": _own(ext_id, item.get("id"), "command id"), "title": _text(item, "title")}
        if "category" in item:
            out["category"] = _text(item, "category", 40)
        run = item.get("run")
        if not isinstance(run, dict) or run.get("kind") not in ("openView", "service"):
            raise ValueError('needs "run": {"kind": "openView", "view": ...} or {"kind": "service", "function": "module:function"}')
        if run["kind"] == "openView":
            out["run"] = {"kind": "openView", "view": _own(ext_id, run.get("view"), "view id")}
        else:
            if not has_python:
                raise ValueError("a service command needs the extension's python package (python.path)")
            fn = run.get("function")
            if not isinstance(fn, str) or not re.match(r"^[A-Za-z_][\w.]*:[A-Za-z_]\w*$", fn):
                raise ValueError("run.function must be 'module:function'")
            out["run"] = {"kind": "service", "function": fn, "showIn": run.get("showIn") if run.get("showIn") in ("output", "view") else "output"}
            if out["run"]["showIn"] == "view":
                out["run"]["view"] = _own(ext_id, run.get("view"), "view id")
        out["input"] = item.get("input") if item.get("input") in ("none", "workflow") else "none"
        return out
    if kind == "menus":
        place = item.get("place")
        if place not in MENU_PLACES:
            raise ValueError(f"menu place {place!r} is not one of {', '.join(MENU_PLACES)}")
        cmd = item.get("command")
        if not isinstance(cmd, str):
            raise ValueError("a menu entry names a command")
        out = {"place": place, "command": cmd}
        if "group" in item:
            out["group"] = str(item["group"])[:40]
        return out
    if kind in ("views", "panels"):
        return {"id": _own(ext_id, item.get("id"), f"{kind[:-1]} id"), "title": _text(item, "title", 60), "entry": _file(item.get("entry"), files, "entry")}
    if kind == "settings":
        key = _own(ext_id, item.get("key"), "setting key")
        if item.get("type") not in SETTING_TYPES:
            raise ValueError(f"setting type must be one of {', '.join(SETTING_TYPES)}")
        out = {"key": key, "type": item["type"], "default": item.get("default"), "title": _text(item, "title", 80), "description": str(item.get("description", ""))[:500]}
        for k in ("choices", "minimum", "maximum"):
            if k in item:
                out[k] = item[k]
        return out
    if kind == "keybindings":
        key = item.get("key")
        if not isinstance(key, str) or not _KEY.match(key):
            raise ValueError(f"key {key!r} is not a chord like Mod+Shift+K or F5")
        return {"command": item.get("command"), "key": key}
    if kind == "statusBar":
        return {"id": _own(ext_id, item.get("id"), "status item id"), "text": _text(item, "text", 40), "command": item.get("command"), "tooltip": str(item.get("tooltip", ""))[:120]}
    if kind == "targets":
        return {"id": _own(ext_id, item.get("id"), "target id"), "file": _file(item.get("file"), files, "file")}
    if kind == "walkthroughs":
        return {"id": _own(ext_id, item.get("id"), "walkthrough id"), "title": _text(item, "title", 80), "file": _file(item.get("file"), files, "file")}
    if kind == "themes":
        if item.get("uiTheme") not in ("light", "dark"):
            raise ValueError('uiTheme must be "light" or "dark"')
        colors = item.get("colors")
        if not isinstance(colors, dict) or not colors:
            raise ValueError("needs 'colors': an object of token to #rgb or #rrggbb")
        if len(colors) > len(THEME_TOKENS):
            raise ValueError(f"at most {len(THEME_TOKENS)} colours")
        for token, value in colors.items():
            if token not in THEME_TOKENS:
                raise ValueError(f"unknown colour token {token!r}; known: {', '.join(THEME_TOKENS)}")
            if not isinstance(value, str) or not _COLOUR.fullmatch(value):
                raise ValueError(f"colour {token!r} must be #rgb or #rrggbb (no other CSS)")
        missing = [t for t in ("background", "foreground") if t not in colors]
        if missing:
            raise ValueError(f"colors must include {' and '.join(missing)}")
        return {"id": _own(ext_id, item.get("id"), "theme id"), "title": _text(item, "title", 60), "uiTheme": item["uiTheme"], "colors": dict(colors)}
    if kind == "snippets":
        if item.get("language") not in SNIPPET_LANGUAGES:
            raise ValueError(f"snippet language must be one of {', '.join(SNIPPET_LANGUAGES)}")
        prefix = item.get("prefix")
        if not isinstance(prefix, str) or not 1 <= len(prefix) <= 40 or re.search(r"\s", prefix):
            raise ValueError("prefix must be 1 to 40 characters without whitespace")
        out = {"id": _own(ext_id, item.get("id"), "snippet id"), "language": item["language"], "prefix": prefix, "body": _text(item, "body", 4000)}
        if "description" in item:
            out["description"] = _text(item, "description", 200)
        if "title" in item:
            out["title"] = _text(item, "title", 60)
        return out
    if kind in SERVICE_COMMAND_KINDS:
        language = item.get("language")
        if not isinstance(language, str) or not re.match(r"^[a-z][a-z0-9_-]{0,19}$", language):
            raise ValueError("needs 'language': a short lowercase name such as python or qasm")
        cmd = item.get("command")
        if not isinstance(cmd, str):
            raise ValueError(f"a {kind[:-1]} names a command")
        return {"id": _own(ext_id, item.get("id"), f"{kind[:-1]} id"), "title": _text(item, "title", 60), "language": language, "command": cmd}
    # Declared kinds this Studio does not act on yet: an own id, kept as declared.
    out = {"id": _own(ext_id, item.get("id"), f"{kind} id")}
    for k, v in item.items():
        if k != "id" and isinstance(v, (str, int, float, bool, list, dict)):
            out[k] = v
    return out


def satisfies_range(version: str, range_: str) -> bool:
    try:
        return satisfies(version, range_)
    except SemverError:
        return False
