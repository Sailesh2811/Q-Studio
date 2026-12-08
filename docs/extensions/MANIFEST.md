# extension.json

Every extension has an `extension.json` at the top of its package (schema:
`schemas/qaulium-extension-v1.json`; checks: `backend/qstudio_ext/qstudio_ext/manifest.py`).

How the manifest is checked:
- **The top level** (id, version, engines, names) is checked as a whole. If it fails, the extension is
  refused, because without these fields it can't be identified.
- **Each contribution** is checked on its own. An invalid one is refused with the reason, and the rest of
  the extension still works. The Extensions page lists what was refused.
- **Unknown keys** are ignored with a warning, so a manifest written for a newer Qaulium Studio still loads
  what this one understands.

## Top level

| Key | Required | Meaning |
|---|---|---|
| `apiVersion` | yes | `1` |
| `id` | yes | `publisher.name`: lower case, digits and `-`, one dot. Every contributed id starts with it |
| `version` | yes | semver, e.g. `1.2.0` or `1.3.0-beta.1` |
| `engines` | yes | `{"qaulium-studio": "<range>", "qaulium-sdk": "<range>"}`; an incompatible extension is refused with the reason |
| `displayName`, `publisher` | yes | shown in the Extensions view |
| `description`, `categories`, `icon`, `license` | no | shown on the details page |
| `permissions` | no | what it may ask Studio to do (below); shown and granted at install |
| `activationEvents` | no | `onStartup`, `onCommand:<id>`, `onView:<id>`, `onSendTo`, `onFileType:<ext>` |
| `dependencies.extensions` | no | `{"publisher.other": "^1.2"}`: installed and enabled first; it can't be removed while needed |
| `dependencies.python` | no | Python packages with their sha256 hashes (installed on demand, after consent; from M8) |
| `python` | no | `{"path": "python", "activate": "module:function"}`: the service code's folder and an optional start function |
| `migrations` | no | `[{"from": "<range>", "function": "module:function"}]`: run when updating from a matching version |
| `contributes` | no | below |

**Version ranges:**
- `1.2.3` matches exactly that version.
- `>=1.2 <2` is a span.
- `^1.2.3` keeps the same major version (for `0.x`, the same minor).
- `~1.2.3` keeps the same minor version.
- `1.x` and `*` are wildcards. `*` includes pre-releases.
- `a || b` matches either.

A pre-release matches only a range that names a pre-release of the same `X.Y.Z`.

## Permissions

| Name | What it allows |
|---|---|
| `workflow.read` | Read the open workflow and its circuits |
| `workflow.write` | Change the open workflow (as an edit you can undo) |
| `project.files.write` | Write files in the project, only under the folders it declares |
| `engine.run` | Run simulations on MENOS on this computer |
| `compiler.compile` | Compile circuits with Studio's compilers |
| `compiler.passes` | Add its own compiler passes |
| `targets.write` | Add target descriptions |
| `runs.read` | Read your runs and their results |
| `network` | Connect to the internet (default: not asked for) |

What a permission does and doesn't do is in [SECURITY.md](SECURITY.md).

## Contributions

Every id is namespaced: it starts with the extension id and a dot. Two extensions can never claim the same
command, view or setting.

| Kind | Entry | Studio uses it |
|---|---|---|
| `commands` | `{id, title, category?, input?: "none" \| "workflow", run}`, where `run` is `{"kind": "openView", "view"}` or `{"kind": "service", "function": "module:function", "showIn"?: "output" \| "view", "view"?}` | yes: palette, menus, keys |
| `menus` | `{"<place>": [{command, group?}]}`, places: `view`, `sendTo`, `commandPalette`, `statusBar`, `viewTitle`, `canvasNode`, `canvasEdge`, `canvasBackground`, `tabContext` | View menu and File → Send workflow to now; the canvas places from M8 |
| `views` | `{id, title, entry}`: an HTML file under `ui/` | yes: a page tab, in a sandboxed frame |
| `panels` | `{id, title, entry}` | yes: a bottom-panel tab |
| `settings` | `{key, type: boolean \| string \| integer \| enum \| url, default, title, description?, choices?, minimum?, maximum?}` | yes: its own section in Settings |
| `keybindings` | `{command, key}`, e.g. `Mod+Shift+K`, `F5` | yes; a key already taken by another extension is refused and reported |
| `statusBar` | `{id, text, command?, tooltip?}` | yes |
| `targets` | `{id, file}`: a QTD JSON file | listed |
| `walkthroughs` | `{id, title, file}`: a plain document | listed |
| `themes` | `{id, title, uiTheme: "light" \| "dark", colors}`; `colors` maps tokens to `#rgb` or `#rrggbb` (at most 24; `background` and `foreground` required) | yes: listed under Settings, applied as the colour theme |
| `snippets` | `{id, language: "python" \| "qasm" \| "markdown", prefix, body, description?, title?}`; `prefix` is 1 to 40 characters with no whitespace, `body` 1 to 4000 characters in CodeMirror snippet syntax, e.g. `for ${1:i} in range(${2:n}):
	${}` | yes: completions in the editor |
| `formatters` | `{id, title, language, command}` | yes: a "Format" action for that language |
| `linters` | `{id, title, language, command}` | yes: diagnostics in the editor |
| `customEditors`, `nodeTypes`, `templates`, `importers`, `exporters`, `noiseModels`, `compilerPasses`, `reportTemplates`, `problemMatchers` | `{id, ...}` | declared and shown; Studio acts on them from M8, and the details page says so |

Theme colour tokens: `background`, `panel`, `panelRaised`, `tabActive`, `divider`, `windowRim`, `foreground`,
`mutedForeground`, `faintForeground`, `accent`, `accentForeground`, `accentRun`, `danger`, `statusOk`,
`statusWarn`, `statusError`, `codeKeyword`, `codeString`, `codeNumber`, `codeFn`, `codeType`, `codeComment`,
`codeIdent`, `codePunct`. A colour is only a hex value: `url(...)`, names such as `red` and CSS functions are
refused, so a theme cannot inject CSS. An unknown token refuses the theme.

A formatter or linter's `command` names a command of the same extension whose `run.kind` is `"service"`
(so the extension needs `python`); a missing, refused or non-service command refuses the item. Protocol: the
command is called with the input `{"text": str, "language": str}`. A formatter returns `{"text": str}`. A
linter returns `{"diagnostics": [{"line": int >= 1, "column": int >= 1, "endLine"?: int, "endColumn"?: int,
"severity": "error" | "warning" | "info", "message": str}]}`.

A menu entry, key or status item that names a command the extension doesn't declare, or one that was
refused, is itself refused.
