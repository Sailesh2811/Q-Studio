import type { Contribution } from "@/lib/api/extensions";
import type { ContribItem, VsxContributions } from "@/lib/api/vsx";

/**
 * Bridges from what enabled VS Code extensions contribute (`/v1/vsx/contributions`) to the slots Studio
 * already has: themes (extension-themes.ts), snippets (the CodeMirror completion pipeline), commands,
 * keybindings and status-bar items. Pure functions here; the React side is use-vsx-bridge.ts.
 * Contribution kinds with no Studio equivalent are not converted: the details Compatibility tab lists
 * them as "contributed but not displayed by this Studio version" (components/extensions/vsx/model.ts).
 */

export type EditorLang = "python" | "qasm" | "markdown";

/** VS Code language ids -> the editor languages Studio has. */
export function editorLanguage(languageId: unknown): EditorLang | null {
  switch (typeof languageId === "string" ? languageId.toLowerCase() : "") {
    case "python":
      return "python";
    case "qasm":
    case "openqasm":
    case "qasm3":
      return "qasm";
    case "markdown":
      return "markdown";
    default:
      return null;
  }
}

// ---- JSONC ----

/** Parse JSON with comments and trailing commas (VS Code theme and snippet files). Throws on bad JSON. */
export function parseJsonc(text: string): unknown {
  let out = "";
  let i = 0;
  const n = text.length;
  while (i < n) {
    const c = text[i];
    if (c === '"') {
      let j = i + 1;
      while (j < n && text[j] !== '"') j += text[j] === "\\" ? 2 : 1;
      out += text.slice(i, j + 1);
      i = j + 1;
    } else if (c === "/" && text[i + 1] === "/") {
      while (i < n && text[i] !== "\n") i++;
    } else if (c === "/" && text[i + 1] === "*") {
      const end = text.indexOf("*/", i + 2);
      i = end < 0 ? n : end + 2;
    } else {
      out += c;
      i++;
    }
  }
  return JSON.parse(out.replace(/,(\s*[}\]])/g, "$1").replace(/^﻿/, ""));
}

// ---- snippets ----

const VARIABLES: Record<string, () => string> = {
  CURRENT_YEAR: () => String(new Date().getFullYear()),
  CURRENT_YEAR_SHORT: () => String(new Date().getFullYear()).slice(-2),
  CURRENT_MONTH: () => String(new Date().getMonth() + 1).padStart(2, "0"),
  CURRENT_DATE: () => String(new Date().getDate()).padStart(2, "0"),
  CURRENT_HOUR: () => String(new Date().getHours()).padStart(2, "0"),
  CURRENT_MINUTE: () => String(new Date().getMinutes()).padStart(2, "0"),
  CURRENT_SECOND: () => String(new Date().getSeconds()).padStart(2, "0"),
  TM_FILENAME: () => "file",
  TM_FILENAME_BASE: () => "file",
  TM_DIRECTORY: () => ".",
  TM_SELECTED_TEXT: () => "",
  TM_CURRENT_LINE: () => "",
  TM_CURRENT_WORD: () => "",
  CLIPBOARD: () => "",
  LINE_COMMENT: () => "#",
};

/** A literal character as a CodeMirror template reads it: braces are escaped, so `${` cannot start a field. */
const lit = (ch: string) => (ch === "{" || ch === "}" ? `\\${ch}` : ch);

/**
 * Convert a VS Code snippet body to a CodeMirror snippet template.
 * `$1`, `${1}`, `${1:text}` -> `${1}` / `${1:text}`; `$0` -> `${}` (CodeMirror puts unnumbered fields last);
 * `${1|a,b|}` -> `${1:a}` (CodeMirror has no choice lists: the first choice is the default); known variables
 * are replaced by their value, unknown ones become an editable field named after them; nested placeholders
 * keep their default text; `\$ \} \\` are literal. Regex transforms (`${1/re/x/}`) are dropped to `${1}`.
 */
export function convertSnippet(body: string | string[]): string {
  const src = Array.isArray(body) ? body.join("\n") : body;
  let i = 0;
  /** > 0 while inside a placeholder's default text: CodeMirror has no nested fields, so only text is kept. */
  let depth = 0;

  /** Parse until `stop` (a char) or the end; returns the CodeMirror text. */
  function seq(stop: string | null): string {
    let out = "";
    while (i < src.length) {
      const c = src[i];
      if (stop !== null && c === stop) return out;
      if (c === "\\" && i + 1 < src.length && "$}\\".includes(src[i + 1])) {
        out += lit(src[i + 1]);
        i += 2;
      } else if (c === "$") {
        out += dollar();
      } else {
        out += lit(c);
        i++;
      }
    }
    return out;
  }

  function dollar(): string {
    const rest = src.slice(i + 1);
    let m = /^(\d+)/.exec(rest);
    if (m) {
      i += 1 + m[1].length;
      return depth > 0 ? "" : m[1] === "0" ? "${}" : `\${${m[1]}}`;
    }
    m = /^([A-Za-z_][A-Za-z0-9_]*)/.exec(rest);
    if (m) {
      i += 1 + m[1].length;
      return variable(m[1], null);
    }
    if (rest[0] !== "{") {
      i += 1;
      return lit("$");
    }
    i += 2; // "${"
    const num = /^\d+/.exec(src.slice(i));
    if (num) {
      i += num[0].length;
      const n = num[0];
      const sep = src[i];
      if (sep === "}") {
        i++;
        return depth > 0 ? "" : n === "0" ? "${}" : `\${${n}}`;
      }
      if (sep === ":") {
        i++;
        depth++;
        const def = seq("}");
        depth--;
        i++; // "}"
        return depth > 0 ? def : n === "0" ? "${}" : `\${${n}:${def}}`;
      }
      if (sep === "|") {
        i++;
        const end = src.indexOf("|}", i);
        const choices = end < 0 ? "" : src.slice(i, end);
        i = end < 0 ? src.length : end + 2;
        const first = (choices.split(",")[0] ?? "").replace(/\\([,|\\])/g, "$1");
        const text = [...first].map(lit).join("");
        return depth > 0 ? text : n === "0" ? "${}" : `\${${n}:${text}}`;
      }
      // a transform or anything unexpected: skip to the closing brace
      skipToClose();
      return depth > 0 ? "" : n === "0" ? "${}" : `\${${n}}`;
    }
    const name = /^[A-Za-z_][A-Za-z0-9_]*/.exec(src.slice(i));
    if (name) {
      i += name[0].length;
      if (src[i] === "}") {
        i++;
        return variable(name[0], null);
      }
      if (src[i] === ":") {
        i++;
        depth++;
        const def = seq("}");
        depth--;
        i++;
        return variable(name[0], def);
      }
      skipToClose();
      return variable(name[0], null);
    }
    skipToClose();
    return "";
  }

  function skipToClose() {
    let depth = 1;
    while (i < src.length && depth > 0) {
      if (src[i] === "\\") i++;
      else if (src[i] === "{") depth++;
      else if (src[i] === "}") depth--;
      i++;
    }
  }

  function variable(name: string, def: string | null): string {
    const known = VARIABLES[name];
    if (known) return [...known()].map(lit).join("");
    // Unknown: an editable field showing its default (or its name), as VS Code does.
    if (depth > 0) return def ?? name;
    return `\${${def ?? name}}`;
  }

  return seq(null);
}

export type SnippetEntry = {
  prefix: string;
  body: string;
  description?: string;
  language: EditorLang;
  extension: string;
};

const asArray = (v: unknown): string[] =>
  typeof v === "string" ? [v] : Array.isArray(v) ? v.filter((x): x is string => typeof x === "string") : [];

/**
 * Snippets from one `snippets` contribution. A VS Code contribution is `{language, path}`; the server may
 * inline the file as `content` (an object, or JSONC text). A flat `{prefix, body}` item is accepted too.
 * Only languages Studio's editor has are returned; entries with no usable prefix are dropped.
 */
export function snippetsFromItem(item: ContribItem): SnippetEntry[] {
  const language = editorLanguage(item.language);
  if (!language) return [];
  const extension = item.extension;
  const out: SnippetEntry[] = [];
  const push = (def: Record<string, unknown>) => {
    const body = def.body;
    for (const prefix of asArray(def.prefix)) {
      if (!prefix || prefix.length > 40 || (typeof body !== "string" && !Array.isArray(body))) continue;
      out.push({
        prefix,
        body: convertSnippet(body as string | string[]),
        description: typeof def.description === "string" ? def.description : undefined,
        language,
        extension,
      });
    }
  };
  if ("prefix" in item && "body" in item) push(item);
  let content: unknown = item.content;
  if (typeof content === "string") {
    try {
      content = parseJsonc(content);
    } catch {
      content = null;
    }
  }
  if (content && typeof content === "object")
    for (const def of Object.values(content as Record<string, unknown>))
      if (def && typeof def === "object") push(def as Record<string, unknown>);
  return out;
}

// ---- themes ----

type TokenRule = { scope?: string | string[]; settings?: { foreground?: string } };
export type VsCodeTheme = {
  name?: string;
  type?: string;
  colors?: Record<string, unknown>;
  tokenColors?: TokenRule[];
};

/** "#rgb"/"#rrggbb" as is; an opaque "#rgba"/"#rrggbbaa" without its alpha; anything else null. */
export function solidHex(v: unknown): string | null {
  if (typeof v !== "string") return null;
  const m = /^#([0-9a-f]{3,8})$/i.exec(v.trim());
  if (!m) return null;
  const h = m[1];
  if (h.length === 3 || h.length === 6) return `#${h.toLowerCase()}`;
  if (h.length === 4) return h[3].toLowerCase() === "f" ? `#${h.slice(0, 3).toLowerCase()}` : null;
  if (h.length === 8) return h.slice(6).toLowerCase() === "ff" ? `#${h.slice(0, 6).toLowerCase()}` : null;
  return null;
}

/** Studio token -> the VS Code workbench colours that can fill it, best first. */
export const THEME_COLOR_MAP: Record<string, string[]> = {
  background: ["editor.background"],
  foreground: ["editor.foreground", "foreground"],
  panel: ["sideBar.background", "panel.background", "activityBar.background"],
  panelRaised: ["editorWidget.background", "dropdown.background", "list.hoverBackground"],
  tabActive: ["tab.activeBackground", "editorGroupHeader.tabsBackground"],
  divider: ["panel.border", "sideBar.border", "editorGroup.border", "contrastBorder"],
  windowRim: ["window.activeBorder", "titleBar.border"],
  mutedForeground: ["descriptionForeground", "sideBar.foreground"],
  faintForeground: ["disabledForeground", "editorLineNumber.foreground"],
  accent: ["button.background", "focusBorder", "textLink.foreground"],
  accentForeground: ["button.foreground"],
  accentRun: ["terminal.ansiGreen", "button.background"],
  danger: ["errorForeground", "editorError.foreground"],
  statusOk: ["terminal.ansiGreen", "testing.iconPassed"],
  statusWarn: ["editorWarning.foreground", "list.warningForeground"],
  statusError: ["errorForeground", "editorError.foreground"],
};

/** Studio code token -> TextMate scopes (most specific first). */
export const THEME_SCOPE_MAP: Record<string, string[]> = {
  codeKeyword: ["keyword.control", "keyword", "storage.type", "storage"],
  codeString: ["string"],
  codeNumber: ["constant.numeric", "constant"],
  codeFn: ["entity.name.function", "support.function"],
  codeType: ["entity.name.type", "entity.name.class", "support.type", "support.class"],
  codeComment: ["comment"],
  codeIdent: ["variable", "variable.other"],
  codePunct: ["punctuation", "meta.brace"],
};

function foregroundFor(rules: TokenRule[], candidates: string[]): string | null {
  for (const scope of candidates) {
    let best: { len: number; color: string } | null = null;
    for (const rule of rules) {
      const color = solidHex(rule.settings?.foreground);
      if (!color || rule.scope === undefined) continue;
      const scopes = (Array.isArray(rule.scope) ? rule.scope : rule.scope.split(",")).map((s) => s.trim());
      for (const s of scopes) {
        if (s && (s === scope || scope.startsWith(`${s}.`)) && (!best || s.length >= best.len))
          best = { len: s.length, color };
      }
    }
    if (best) return best.color;
  }
  return null;
}

/** VS Code `uiTheme` ("vs", "vs-dark", "hc-black", "hc-light") or the theme file's `type` -> light or dark. */
export function themeBase(uiTheme: unknown, type: unknown): "light" | "dark" {
  const t = typeof uiTheme === "string" ? uiTheme : typeof type === "string" ? type : "dark";
  return t === "vs" || t === "hc-light" || t === "light" ? "light" : "dark";
}

/**
 * Map a VS Code colour theme to the allow-listed Studio tokens (`colors.editor.background -> background`,
 * token colours by TextMate scope -> code tokens). Colours that are not solid hex are skipped. The result
 * still goes through `validateTheme` (contrast, allow-list) before anything is applied.
 */
export function mapVsCodeTheme(
  theme: VsCodeTheme,
  uiTheme?: unknown,
): { uiTheme: "light" | "dark"; colors: Record<string, string> } {
  const colors: Record<string, string> = {};
  const wb = theme.colors ?? {};
  for (const [token, keys] of Object.entries(THEME_COLOR_MAP)) {
    for (const k of keys) {
      const hex = solidHex(wb[k]);
      if (hex) {
        colors[token] = hex;
        break;
      }
    }
  }
  const rules = Array.isArray(theme.tokenColors) ? theme.tokenColors : [];
  for (const [token, scopes] of Object.entries(THEME_SCOPE_MAP)) {
    const hex = foregroundFor(rules, scopes);
    if (hex) colors[token] = hex;
  }
  const fallback = rules.find((r) => r.scope === undefined && solidHex(r.settings?.foreground));
  if (!colors.codeIdent && fallback) colors.codeIdent = solidHex(fallback.settings?.foreground) as string;
  return { uiTheme: themeBase(uiTheme, theme.type), colors };
}

/** A `themes` contribution as the shape `themesFrom` validates (kind "themes"), or null when its file is not inlined. */
export function themeFromItem(item: ContribItem): Contribution | null {
  let content: unknown = item.content ?? item.theme;
  if (typeof content === "string") {
    try {
      content = parseJsonc(content);
    } catch {
      return null;
    }
  }
  if (!content || typeof content !== "object") return null;
  const mapped = mapVsCodeTheme(content as VsCodeTheme, item.uiTheme);
  if (Object.keys(mapped.colors).length === 0) return null;
  const label = String(item.label ?? (content as VsCodeTheme).name ?? item.id ?? "Theme");
  return {
    kind: "themes",
    extension: item.extension,
    version: "",
    id: `vsx:${item.extension}:${String(item.id ?? label)}`,
    title: label,
    uiTheme: mapped.uiTheme,
    colors: mapped.colors,
  };
}

// ---- keybindings ----

/** "ctrl+shift+p" -> "Mod+Shift+P". Two-step chords ("ctrl+k ctrl+c") have no Studio equivalent: null. */
export function chordFromVsCode(key: string): string | null {
  if (!key || /\s/.test(key.trim())) return null;
  const parts = key.trim().split("+");
  const k = parts.pop();
  if (!k) return null;
  const mods: string[] = [];
  for (const p of parts) {
    const m = p.toLowerCase();
    if (m === "ctrl" || m === "cmd" || m === "meta" || m === "win" || m === "super") {
      if (!mods.includes("Mod")) mods.push("Mod");
    } else if (m === "alt" || m === "option") mods.push("Alt");
    else if (m === "shift") mods.push("Shift");
    else return null;
  }
  const names: Record<string, string> = {
    up: "ArrowUp", down: "ArrowDown", left: "ArrowLeft", right: "ArrowRight",
    pageup: "PageUp", pagedown: "PageDown", escape: "Escape", enter: "Enter", tab: "Tab",
    space: " ", delete: "Delete", backspace: "Backspace", home: "Home", end: "End",
  };
  const lower = k.toLowerCase();
  const key1 = names[lower] ?? (lower.length === 1 ? lower.toUpperCase() : /^f\d{1,2}$/.test(lower) ? lower.toUpperCase() : null);
  if (!key1) return null;
  return [...mods, key1].join("+");
}

// ---- the merged view ----

export type BridgedCommand = {
  id: string;
  title: string;
  category?: string;
  extension: string;
  keybinding?: string;
};

export type BridgedStatus = {
  id: string;
  text: string;
  tooltip?: string;
  command?: string;
  extension: string;
};

export type Bridged = {
  commands: BridgedCommand[];
  status: BridgedStatus[];
  /** Existing-pipeline items (themes, snippets) for `setExternalItems` in extension-host.ts. */
  hostItems: Contribution[];
  /** Themes dropped because their file is not inlined or maps to nothing, by extension. */
  skippedThemes: number;
};

const str = (v: unknown) => (typeof v === "string" ? v : undefined);

/** Everything the bridges act on, from one /contributions reply. Malformed entries are skipped. */
export function bridge(c: VsxContributions | null): Bridged {
  const out: Bridged = { commands: [], status: [], hostItems: [], skippedThemes: 0 };
  if (!c) return out;
  const keys = new Map<string, string>();
  for (const k of c.keybindings ?? []) {
    const cmd = str(k.command);
    const chord = chordFromVsCode(str(k.key) ?? "");
    if (cmd && chord && !keys.has(cmd)) keys.set(cmd, chord);
  }
  for (const k of c.commands ?? []) {
    const id = str(k.command);
    const title = str(k.title);
    if (!id || !title) continue;
    out.commands.push({
      id,
      title,
      category: str(k.category),
      extension: k.extension,
      keybinding: keys.get(id),
    });
  }
  for (const s of c.statusBar ?? []) {
    const id = str(s.id);
    if (!id) continue;
    out.status.push({
      id,
      text: str(s.text) ?? "",
      tooltip: str(s.tooltip),
      command: str(s.command),
      extension: s.extension,
    });
  }
  for (const t of c.themes ?? []) {
    const item = themeFromItem(t);
    if (item) out.hostItems.push(item);
    else out.skippedThemes++;
  }
  for (const s of c.snippets ?? [])
    for (const e of snippetsFromItem(s))
      out.hostItems.push({
        kind: "snippets",
        extension: e.extension,
        version: "",
        language: e.language,
        prefix: e.prefix,
        body: e.body,
        description: e.description,
        title: e.description,
      });
  return out;
}
