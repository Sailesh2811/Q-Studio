"""Parse and validate a VS Code extension ``package.json``.

Every error names the offending field (``ManifestError.field``).  Unknown ``contributes`` keys are kept and
reported (``unknown_contributes``); unknown activation events are kept and reported as warnings, because
VS Code keeps adding new ones.  ``dependencies`` (npm) are recorded and never installed.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from qstudio_ext.semver import SemverError, Version, satisfies

DEFAULT_HOST_VERSION = "1.100.0"

STUDIO_CATEGORIES: tuple[str, ...] = (
    "Programming Languages", "Debuggers", "Linters", "Formatters", "Themes", "AI Development Tools",
    "Code Intelligence", "Testing Tools", "Git and Version Control", "Cloud and Remote Development",
    "Database Tools", "Container Development", "Web Development", "Mobile Development", "Documentation",
    "Markdown", "Productivity", "Security", "Quantum Computing", "Developer Utilities",
)

KNOWN_CONTRIBUTES = frozenset({
    "authentication", "breakpoints", "colors", "commands", "configuration", "configurationDefaults",
    "customEditors", "debuggers", "grammars", "iconThemes", "jsonValidation", "keybindings", "languages",
    "menus", "notebooks", "notebookRenderer", "problemMatchers", "problemPatterns", "productIconThemes",
    "resourceLabelFormatters", "semanticTokenModifiers", "semanticTokenScopes", "semanticTokenTypes",
    "snippets", "submenus", "taskDefinitions", "terminal", "themes", "typescriptServerPlugins", "views",
    "viewsContainers", "viewsWelcome", "walkthroughs", "localizations", "chatParticipants",
    "languageModelTools", "mcpServerDefinitionProviders", "icons", "statusBarItems", "remoteHelp",
})

_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
_PUBLISHER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]*$")
_EXT_ID = re.compile(r"^[a-z0-9][a-z0-9-]*\.[a-z0-9][a-z0-9._-]*$")

# kind -> whether the event carries an argument ("onCommand:x").
_EVENTS_WITH_ARG = {
    "onCommand", "onLanguage", "workspaceContains", "onView", "onDebugResolve", "onDebugDynamicConfigurations",
    "onFileSystem", "onCustomEditor", "onAuthenticationRequest", "onTerminalProfile", "onWebviewPanel",
    "onNotebook", "onTaskType", "onEditSession", "onOpenExternalUri", "onRenderer", "onSearch",
    "onNotebookSerializer", "onChatParticipant", "onLanguageModelTool", "onIssueReporterOpened",
    "onTerminalQuickFixRequest", "onStartupFinished_",
}
_EVENTS_BARE = {
    "*", "onStartupFinished", "onUri", "onDebug", "onDebugInitialConfigurations",
    "onDebugAdapterProtocolTracker", "onTerminalShellIntegration", "onWalkthrough_",
}


class ManifestError(ValueError):
    """A package.json problem; ``field`` is the dotted name of the offending field."""

    def __init__(self, field_name: str, message: str) -> None:
        super().__init__(f"{field_name}: {message}")
        self.field = field_name
        self.message = message


@dataclass(frozen=True)
class ActivationEvent:
    raw: str
    kind: str
    arg: str | None = None
    known: bool = True


@dataclass
class VsxManifest:
    raw: dict[str, Any]
    publisher: str
    name: str
    version: str
    display_name: str
    description: str
    engines_vscode: str
    main: str | None
    browser: str | None
    activation_events: list[ActivationEvent]
    contributes: dict[str, Any]
    unknown_contributes: list[str]
    dependencies: dict[str, str]
    extension_dependencies: list[str]
    extension_pack: list[str]
    categories: list[str]
    keywords: list[str]
    repository: str | None
    license: str | None
    untrusted_workspaces: dict[str, Any] | None
    extension_kind: list[str]
    icon: str | None
    warnings: list[str] = field(default_factory=list)
    engine_compatible: bool = True

    @property
    def id(self) -> str:
        return f"{self.publisher}.{self.name}".lower()

    @property
    def studio_categories(self) -> list[str]:
        return map_studio_categories(self.categories, self.keywords, self.contributes,
                                     f"{self.name} {self.display_name} {self.description}")

    @property
    def effective_activation_events(self) -> list[str]:
        """Declared events plus those VS Code derives from contributions when ``activationEvents`` is absent."""
        events = [e.raw for e in self.activation_events]
        if "activationEvents" in self.raw and self.raw["activationEvents"]:
            return events
        derived = list(events)
        for c in _as_list(self.contributes.get("commands")):
            if isinstance(c, dict) and isinstance(c.get("command"), str):
                derived.append(f"onCommand:{c['command']}")
        for lang in _as_list(self.contributes.get("languages")):
            if isinstance(lang, dict) and isinstance(lang.get("id"), str):
                derived.append(f"onLanguage:{lang['id']}")
        views = self.contributes.get("views")
        if isinstance(views, dict):
            for vs in views.values():
                for v in _as_list(vs):
                    if isinstance(v, dict) and isinstance(v.get("id"), str):
                        derived.append(f"onView:{v['id']}")
        return list(dict.fromkeys(derived))

    def summary(self) -> dict[str, Any]:
        return {
            "id": self.id, "publisher": self.publisher, "name": self.name, "version": self.version,
            "displayName": self.display_name, "description": self.description,
            "engines": {"vscode": self.engines_vscode}, "categories": self.categories,
            "studioCategories": self.studio_categories, "tags": self.keywords, "license": self.license,
            "repository": self.repository, "main": self.main, "browser": self.browser,
            "dependencies": self.extension_dependencies, "extensionPack": self.extension_pack,
            "activationEvents": self.effective_activation_events,
            "contributes": sorted(self.contributes), "unknownContributes": self.unknown_contributes,
            "warnings": self.warnings, "engineCompatible": self.engine_compatible,
        }


def _as_list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def engine_satisfied(range_: str, host_version: str = DEFAULT_HOST_VERSION) -> bool:
    """Whether ``engines.vscode`` (``^1.80.0``, ``~1.80``, ``>=1.50 <2``, ``*`` ...) accepts the host version."""
    r = range_.strip()
    if r in ("*", ""):
        return True
    return satisfies(host_version, r)


def parse_activation_event(raw: str) -> ActivationEvent:
    if raw in _EVENTS_BARE:
        return ActivationEvent(raw, raw)
    if ":" in raw:
        kind, arg = raw.split(":", 1)
        if kind in _EVENTS_WITH_ARG and arg:
            return ActivationEvent(raw, kind, arg)
        if kind in _EVENTS_WITH_ARG:
            return ActivationEvent(raw, kind, "", known=False)
    if raw.startswith("onDebug"):
        return ActivationEvent(raw, "onDebug", raw[len("onDebug"):] or None)
    return ActivationEvent(raw, raw.split(":", 1)[0], None, known=False)


def _req_str(data: dict, key: str, label: str | None = None) -> str:
    label = label or key
    v = data.get(key)
    if v is None:
        raise ManifestError(label, "is required")
    if not isinstance(v, str):
        raise ManifestError(label, f"must be a string, not {type(v).__name__}")
    if not v.strip():
        raise ManifestError(label, "must not be empty")
    return v.strip()


def _opt_str(data: dict, key: str) -> str | None:
    v = data.get(key)
    if v is None:
        return None
    if not isinstance(v, str):
        raise ManifestError(key, f"must be a string, not {type(v).__name__}")
    return v


def _str_list(data: dict, key: str, *, pattern: re.Pattern | None = None, lower: bool = False) -> list[str]:
    v = data.get(key)
    if v is None:
        return []
    if not isinstance(v, list):
        raise ManifestError(key, f"must be an array, not {type(v).__name__}")
    out: list[str] = []
    for i, item in enumerate(v):
        if not isinstance(item, str) or not item.strip():
            raise ManifestError(f"{key}[{i}]", "must be a non-empty string")
        item = item.strip()
        if lower:
            item = item.lower()
        if pattern and not pattern.match(item):
            raise ManifestError(f"{key}[{i}]", f"{item!r} is not a valid extension id (publisher.name)")
        out.append(item)
    return out


def _rel_path(value: str, label: str) -> str:
    norm = value.replace("\\", "/")
    parts = [p for p in norm.split("/") if p not in ("", ".")]
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm) or ".." in parts or "\x00" in value:
        raise ManifestError(label, f"{value!r} must be a relative path inside the extension")
    return norm


def parse_manifest(data: dict[str, Any] | str | bytes, host_version: str = DEFAULT_HOST_VERSION) -> VsxManifest:
    """Validate ``package.json``; raise :class:`ManifestError` naming the field."""
    if isinstance(data, (str, bytes)):
        try:
            text = data.decode("utf-8-sig") if isinstance(data, bytes) else data.lstrip("﻿")
            data = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ManifestError("package.json", f"is not valid JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ManifestError("package.json", "must be a JSON object")
    warnings: list[str] = []

    name = _req_str(data, "name")
    if not _NAME.match(name):
        raise ManifestError("name", f"{name!r} may only contain letters, digits, '.', '_' and '-'")
    publisher = _req_str(data, "publisher")
    if not _PUBLISHER.match(publisher):
        raise ManifestError("publisher", f"{publisher!r} may only contain letters, digits and '-'")
    version = _req_str(data, "version")
    try:
        Version(version)
    except SemverError as exc:
        raise ManifestError("version", str(exc)) from exc

    engines = data.get("engines")
    if not isinstance(engines, dict):
        raise ManifestError("engines", "is required and must be an object")
    vs_range = engines.get("vscode")
    if not isinstance(vs_range, str) or not vs_range.strip():
        raise ManifestError("engines.vscode", "is required and must be a version range string")
    vs_range = vs_range.strip()
    try:
        compatible = engine_satisfied(vs_range, host_version)
    except SemverError as exc:
        raise ManifestError("engines.vscode", f"{vs_range!r} is not a valid version range: {exc}") from exc

    main = _opt_str(data, "main")
    browser = _opt_str(data, "browser")
    if main is not None:
        main = _rel_path(main, "main")
    if browser is not None:
        browser = _rel_path(browser, "browser")
    if main is not None and not main.strip("/"):
        raise ManifestError("main", "must not be empty")

    events_raw = data.get("activationEvents")
    events: list[ActivationEvent] = []
    if events_raw is not None:
        if not isinstance(events_raw, list):
            raise ManifestError("activationEvents", "must be an array")
        for i, e in enumerate(events_raw):
            if not isinstance(e, str) or not e.strip():
                raise ManifestError(f"activationEvents[{i}]", "must be a non-empty string")
            ev = parse_activation_event(e.strip())
            if not ev.known:
                warnings.append(f"activationEvents[{i}]: unrecognised event {e!r}")
            events.append(ev)

    contributes = data.get("contributes", {})
    if contributes is None:
        contributes = {}
    if not isinstance(contributes, dict):
        raise ManifestError("contributes", "must be an object")
    unknown = sorted(k for k in contributes if k not in KNOWN_CONTRIBUTES)
    if unknown:
        warnings.append(f"contributes: unknown keys kept as-is: {', '.join(unknown)}")
    _check_configuration(contributes.get("configuration"))

    deps = data.get("dependencies", {})
    if deps is None:
        deps = {}
    if not isinstance(deps, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in deps.items()):
        raise ManifestError("dependencies", "must be an object of name -> version string")

    ext_deps = _str_list(data, "extensionDependencies", pattern=_EXT_ID, lower=True)
    pack = _str_list(data, "extensionPack", pattern=_EXT_ID, lower=True)
    own = f"{publisher}.{name}".lower()
    if own in ext_deps:
        raise ManifestError("extensionDependencies", "an extension cannot depend on itself")
    if own in pack:
        raise ManifestError("extensionPack", "an extension pack cannot contain itself")

    categories = _str_list(data, "categories")
    keywords = _str_list(data, "keywords")

    repo = data.get("repository")
    if isinstance(repo, dict):
        repo = repo.get("url")
        if repo is not None and not isinstance(repo, str):
            raise ManifestError("repository.url", "must be a string")
    elif repo is not None and not isinstance(repo, str):
        raise ManifestError("repository", "must be a string or an object with a url")

    lic = data.get("license")
    if lic is not None and not isinstance(lic, str):
        raise ManifestError("license", "must be a string")

    caps = data.get("capabilities")
    untrusted = None
    if caps is not None:
        if not isinstance(caps, dict):
            raise ManifestError("capabilities", "must be an object")
        uw = caps.get("untrustedWorkspaces")
        if uw is not None:
            if not isinstance(uw, dict):
                raise ManifestError("capabilities.untrustedWorkspaces", "must be an object")
            sup = uw.get("supported")
            if sup is not None and not (isinstance(sup, bool) or sup == "limited"):
                raise ManifestError("capabilities.untrustedWorkspaces.supported", "must be true, false or \"limited\"")
            untrusted = uw

    kind = data.get("extensionKind", [])
    if isinstance(kind, str):
        kind = [kind]
    if not isinstance(kind, list) or not all(k in ("ui", "workspace", "web") for k in kind):
        raise ManifestError("extensionKind", "must be a list drawn from ui, workspace, web")

    display = data.get("displayName") or name
    if not isinstance(display, str):
        raise ManifestError("displayName", "must be a string")
    desc = data.get("description") or ""
    if not isinstance(desc, str):
        raise ManifestError("description", "must be a string")
    icon = _opt_str(data, "icon")

    return VsxManifest(
        raw=data, publisher=publisher, name=name, version=version, display_name=display, description=desc,
        engines_vscode=vs_range, main=main, browser=browser, activation_events=events, contributes=contributes,
        unknown_contributes=unknown, dependencies=dict(deps), extension_dependencies=ext_deps, extension_pack=pack,
        categories=categories, keywords=keywords, repository=repo, license=lic, untrusted_workspaces=untrusted,
        extension_kind=list(kind), icon=icon, warnings=warnings, engine_compatible=compatible,
    )


def _check_configuration(cfg: Any) -> None:
    if cfg is None:
        return
    blocks = cfg if isinstance(cfg, list) else [cfg]
    for i, b in enumerate(blocks):
        where = f"contributes.configuration[{i}]" if isinstance(cfg, list) else "contributes.configuration"
        if not isinstance(b, dict):
            raise ManifestError(where, "must be an object")
        props = b.get("properties", {})
        if not isinstance(props, dict):
            raise ManifestError(f"{where}.properties", "must be an object")
        for key, spec in props.items():
            if not isinstance(spec, dict):
                raise ManifestError(f"{where}.properties.{key}", "must be an object")


def load_manifest_file(path: Path, host_version: str = DEFAULT_HOST_VERSION) -> VsxManifest:
    try:
        return parse_manifest(Path(path).read_bytes(), host_version)
    except OSError as exc:
        raise ManifestError("package.json", f"cannot be read: {exc}") from exc


def npm_dependencies_missing(manifest: VsxManifest, extension_dir: Path) -> list[str]:
    """Names in ``dependencies`` that are not present under ``node_modules`` (we never run npm install)."""
    nm = Path(extension_dir) / "node_modules"
    return sorted(d for d in manifest.dependencies if not (nm / d / "package.json").is_file())


# ---------------------------------------------------------------- Studio category mapping

_VSC_TO_STUDIO = {
    "programming languages": "Programming Languages", "debuggers": "Debuggers", "linters": "Linters",
    "formatters": "Formatters", "themes": "Themes", "testing": "Testing Tools",
    "scm providers": "Git and Version Control", "ai": "AI Development Tools", "chat": "AI Development Tools",
    "machine learning": "AI Development Tools", "azure": "Cloud and Remote Development",
    "education": "Documentation", "snippets": "Productivity", "keymaps": "Productivity",
    "data science": "Developer Utilities", "notebooks": "Developer Utilities",
    "visualization": "Developer Utilities", "language packs": "Developer Utilities",
    "extension packs": "Developer Utilities", "other": "",
}

_KEYWORD_RULES: tuple[tuple[str, str], ...] = (
    (r"\b(quantum|qiskit|qasm|openqasm|cirq|braket|qubit)\b", "Quantum Computing"),
    (r"\b(docker|dockerfile|container|containers|podman|kubernetes|k8s|helm)\b", "Container Development"),
    (r"\b(git|github|gitlab|bitbucket|scm|version control|merge)\b", "Git and Version Control"),
    (r"\b(sql|database|postgres|postgresql|mysql|mongodb|redis|sqlite|mariadb)\b", "Database Tools"),
    (r"\b(aws|azure|gcp|cloud|remote|ssh|devcontainer|terraform)\b", "Cloud and Remote Development"),
    (r"\b(markdown|commonmark)\b", "Markdown"),
    (r"\b(documentation|docs|jsdoc|docstring|readme)\b", "Documentation"),
    (r"\b(security|vulnerability|vulnerabilities|secrets?|snyk|audit)\b", "Security"),
    (r"\b(android|ios|flutter|react native|swift|kotlin|mobile)\b", "Mobile Development"),
    (r"\b(html|css|react|vue|angular|svelte|tailwind|web|http|rest api)\b", "Web Development"),
    (r"\b(ai|llm|gpt|copilot|chatbot|assistant|claude|openai)\b", "AI Development Tools"),
    (r"\b(intellisense|language server|lsp|autocomplete|completion|refactor|code navigation)\b", "Code Intelligence"),
    (r"\b(test|tests|testing|jest|pytest|mocha|junit)\b", "Testing Tools"),
    (r"\b(lint|linter|linting|eslint|flake8|pylint)\b", "Linters"),
    (r"\b(format|formatter|formatting|prettier|beautify)\b", "Formatters"),
    (r"\b(theme|themes|icon theme|colour|color theme)\b", "Themes"),
    (r"\b(debug|debugger|debugging)\b", "Debuggers"),
)
_KEYWORD_RULES_C = tuple((re.compile(p, re.I), c) for p, c in _KEYWORD_RULES)


def map_studio_categories(categories: list[str], tags: list[str], contributes: dict[str, Any] | None = None,
                          text: str = "", limit: int = 3) -> list[str]:
    """Map VS Code ``categories`` + keywords/tags (+ contributions, + name/description) to Studio categories.

    Order: explicit VS Code categories, then keyword matches over tags (most reliable) and text, then
    contributions.  Falls back to ``Developer Utilities``.  At most ``limit`` categories.
    """
    out: list[str] = []

    def add(c: str) -> None:
        if c and c in STUDIO_CATEGORIES and c not in out:
            out.append(c)

    for c in categories or []:
        add(_VSC_TO_STUDIO.get(str(c).strip().lower(), ""))
    tag_text = " ".join(t.lower() for t in (tags or []) if isinstance(t, str) and not t.startswith("__"))
    for blob in (tag_text, text or ""):
        for rx, cat in _KEYWORD_RULES_C:
            if rx.search(blob):
                add(cat)
    contributes = contributes or {}
    if contributes.get("themes") or contributes.get("iconThemes") or contributes.get("productIconThemes"):
        add("Themes")
    if contributes.get("debuggers"):
        add("Debuggers")
    if contributes.get("grammars") and contributes.get("languages"):
        add("Programming Languages")
    if not out:
        out.append("Developer Utilities")
    return out[:limit]
