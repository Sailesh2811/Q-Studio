import { useExtensionHost } from "@/lib/extension-host";
import { appendOutput } from "@/lib/output";
import { applyTheme, storedChoice } from "@/lib/theme";
import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";

/**
 * Colour themes contributed by extensions. A theme names a base (`uiTheme`) and overrides allowlisted
 * design tokens with inline custom properties on <html>. Nothing from an extension is trusted: tokens
 * outside the allowlist are ignored, non-hex colours refuse the whole theme, and so does a
 * foreground/background contrast under 4.5:1 (WCAG AA). The same checks run on what is read back
 * from localStorage at first paint.
 */

const KEY = "qstudio.extensionTheme";

/** camelCase token -> CSS variable and the value format index.css uses for it. */
const TOKENS: Record<string, { css: string; kind: "hsl" | "rgb" }> = {
  background: { css: "--background", kind: "hsl" },
  panel: { css: "--panel", kind: "hsl" },
  panelRaised: { css: "--panel-raised", kind: "hsl" },
  tabActive: { css: "--tab-active", kind: "hsl" },
  divider: { css: "--divider", kind: "hsl" },
  windowRim: { css: "--window-rim", kind: "hsl" },
  foreground: { css: "--foreground", kind: "hsl" },
  mutedForeground: { css: "--muted-foreground", kind: "hsl" },
  faintForeground: { css: "--faint-foreground", kind: "hsl" },
  accent: { css: "--accent", kind: "hsl" },
  accentForeground: { css: "--accent-foreground", kind: "hsl" },
  accentRun: { css: "--accent-run", kind: "hsl" },
  danger: { css: "--danger", kind: "hsl" },
  statusOk: { css: "--status-ok", kind: "hsl" },
  statusWarn: { css: "--status-warn", kind: "hsl" },
  statusError: { css: "--status-error", kind: "hsl" },
  codeKeyword: { css: "--code-keyword", kind: "rgb" },
  codeString: { css: "--code-string", kind: "rgb" },
  codeNumber: { css: "--code-number", kind: "rgb" },
  codeFn: { css: "--code-fn", kind: "rgb" },
  codeType: { css: "--code-type", kind: "rgb" },
  codeComment: { css: "--code-comment", kind: "rgb" },
  codeIdent: { css: "--code-ident", kind: "rgb" },
  codePunct: { css: "--code-punct", kind: "rgb" },
};
export const THEME_TOKENS = Object.keys(TOKENS);

/** What --background / --foreground are in the built-in themes, for when a theme sets only one. */
const BASE_PAIR = {
  dark: { background: "#242424", foreground: "#dedede" },
  light: { background: "#fafafa", foreground: "#1c1c1c" },
};

const HEX = /^#(?:[0-9a-f]{3}|[0-9a-f]{6})$/i;

export function hexToRgb(hex: string): [number, number, number] | null {
  if (typeof hex !== "string" || !HEX.test(hex)) return null;
  let h = hex.slice(1);
  if (h.length === 3) h = [...h].map((c) => c + c).join("");
  const n = Number.parseInt(h, 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

const round1 = (x: number) => Math.round(x * 10) / 10;

/** "#rrggbb" -> "H S% L%" (the UI tokens' format). */
export function hexToHslTriplet(hex: string): string | null {
  const rgb = hexToRgb(hex);
  if (!rgb) return null;
  const [r, g, b] = rgb.map((v) => v / 255) as [number, number, number];
  const max = Math.max(r, g, b);
  const min = Math.min(r, g, b);
  const l = (max + min) / 2;
  const d = max - min;
  let h = 0;
  let s = 0;
  if (d !== 0) {
    s = d / (1 - Math.abs(2 * l - 1));
    if (max === r) h = ((g - b) / d) % 6;
    else if (max === g) h = (b - r) / d + 2;
    else h = (r - g) / d + 4;
    h *= 60;
    if (h < 0) h += 360;
  }
  return `${round1(h)} ${round1(s * 100)}% ${round1(l * 100)}%`;
}

/** "#rrggbb" -> "R G B" (the code tokens' format). */
export function hexToRgbTriplet(hex: string): string | null {
  const rgb = hexToRgb(hex);
  return rgb ? rgb.join(" ") : null;
}

function luminance([r, g, b]: [number, number, number]) {
  const f = (v: number) => {
    const c = v / 255;
    return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
}

/** WCAG contrast ratio of two hex colours (1 to 21); 0 if either is not a hex colour. */
export function contrastRatio(a: string, b: string): number {
  const x = hexToRgb(a);
  const y = hexToRgb(b);
  if (!x || !y) return 0;
  const [hi, lo] = [luminance(x), luminance(y)].sort((p, q) => q - p) as [
    number,
    number,
  ];
  return (hi + 0.05) / (lo + 0.05);
}

export type ValidTheme = {
  id: string;
  title: string;
  extension: string;
  uiTheme: "light" | "dark";
  /** CSS custom property -> value, ready to set. */
  vars: Record<string, string>;
  /** The accepted source colours, kept so first paint can re-validate them. */
  colors: Record<string, string>;
};
export type ThemeResult =
  | { ok: true; theme: ValidTheme }
  | { ok: false; reason: string };

export const MIN_CONTRAST = 4.5;

/** Validate one contributed theme (never trust items). */
export function validateTheme(item: {
  id?: unknown;
  title?: unknown;
  extension?: unknown;
  uiTheme?: unknown;
  colors?: unknown;
}): ThemeResult {
  const id = typeof item.id === "string" ? item.id : "";
  if (!id) return { ok: false, reason: "theme has no id" };
  if (item.uiTheme !== "light" && item.uiTheme !== "dark")
    return { ok: false, reason: `${id}: uiTheme must be "light" or "dark"` };
  const raw = item.colors;
  if (!raw || typeof raw !== "object" || Array.isArray(raw))
    return { ok: false, reason: `${id}: colors must be an object` };
  const colors: Record<string, string> = {};
  const vars: Record<string, string> = {};
  for (const [name, value] of Object.entries(raw as Record<string, unknown>)) {
    if (!Object.hasOwn(TOKENS, name)) continue; // unknown tokens are ignored
    const tok = TOKENS[name];
    const v = typeof value === "string" ? value : "";
    const triplet =
      tok.kind === "hsl" ? hexToHslTriplet(v) : hexToRgbTriplet(v);
    if (!triplet)
      return {
        ok: false,
        reason: `${id}: ${name} is not a hex colour (${JSON.stringify(value)})`,
      };
    colors[name] = v;
    vars[tok.css] = triplet;
  }
  if (Object.keys(vars).length === 0)
    return { ok: false, reason: `${id}: no recognised colour tokens` };
  const base = BASE_PAIR[item.uiTheme];
  const fg = colors.foreground ?? base.foreground;
  const bg = colors.background ?? base.background;
  const ratio = contrastRatio(fg, bg);
  if (ratio < MIN_CONTRAST)
    return {
      ok: false,
      reason: `${id}: foreground/background contrast is ${ratio.toFixed(2)}:1, below the ${MIN_CONTRAST}:1 minimum`,
    };
  return {
    ok: true,
    theme: {
      id,
      title: typeof item.title === "string" && item.title ? item.title : id,
      extension: typeof item.extension === "string" ? item.extension : "",
      uiTheme: item.uiTheme,
      vars,
      colors,
    },
  };
}

// ---- the applied override (DOM + persistence) ----

let active: ValidTheme | null | undefined; // undefined: not read yet
const listeners = new Set<() => void>();
const emit = () => {
  for (const l of listeners) l();
};

function readStored(): ValidTheme | null {
  try {
    const raw = window.localStorage.getItem(KEY);
    if (!raw) return null;
    const r = validateTheme(JSON.parse(raw) as Record<string, unknown>);
    return r.ok ? r.theme : null;
  } catch {
    return null;
  }
}

/** The active extension theme (validated on first read), or null. */
export function activeExtensionTheme(): ValidTheme | null {
  if (active === undefined) active = readStored();
  return active;
}

let appliedVars: string[] = [];

/** Set the inline overrides for the active theme and remove every previous one. */
export function applyOverrides(): void {
  const root = document.documentElement;
  for (const k of appliedVars) root.style.removeProperty(k);
  appliedVars = [];
  const t = activeExtensionTheme();
  if (!t) return;
  for (const [k, v] of Object.entries(t.vars)) {
    root.style.setProperty(k, v);
    appliedVars.push(k);
  }
}

/** Activate a (validated) theme: overrides, base, persistence. */
export function setExtensionTheme(t: ValidTheme): void {
  active = t;
  try {
    window.localStorage.setItem(
      KEY,
      JSON.stringify({
        id: t.id,
        title: t.title,
        extension: t.extension,
        uiTheme: t.uiTheme,
        colors: t.colors,
      }),
    );
  } catch {
    // Private mode: it applies for this session.
  }
  applyTheme(storedChoice());
  emit();
}

/** Drop the extension theme: no inline overrides remain, the base choice applies. */
export function clearExtensionTheme(): void {
  active = null;
  try {
    window.localStorage.removeItem(KEY);
  } catch {
    // ignore
  }
  applyTheme(storedChoice());
  emit();
}

const refusedSeen = new Set<string>();

/** Tests only. */
export function resetExtensionThemes() {
  active = undefined;
  appliedVars = [];
  refusedSeen.clear();
}

/** Valid themes among contributed items; refusals are reported once on the Extensions channel. */
export function themesFrom(
  items: { kind: string }[],
  report = true,
): ValidTheme[] {
  const out: ValidTheme[] = [];
  for (const c of items) {
    if (c.kind !== "themes") continue;
    const r = validateTheme(c as Parameters<typeof validateTheme>[0]);
    if (r.ok) out.push(r.theme);
    else if (report && !refusedSeen.has(r.reason)) {
      refusedSeen.add(r.reason);
      appendOutput("Extensions", `Theme refused: ${r.reason}`, "warn");
    }
  }
  return out;
}

/**
 * The themes extensions offer, the active one, and a chooser. Once the extension list has loaded, an
 * active theme that is no longer offered (disabled, removed, refused) is dropped and the base applies.
 */
export function useExtensionThemes() {
  const host = useExtensionHost();
  const current = useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    activeExtensionTheme,
    activeExtensionTheme,
  );
  const themes = useMemo(() => themesFrom(host.items), [host.items]);
  const loaded = host.revision !== null;
  useEffect(() => {
    if (!loaded) return;
    const cur = activeExtensionTheme();
    if (!cur) return;
    const fresh = themes.find((t) => t.id === cur.id);
    if (!fresh) clearExtensionTheme();
    else if (
      JSON.stringify(fresh.vars) !== JSON.stringify(cur.vars) ||
      fresh.uiTheme !== cur.uiTheme
    )
      setExtensionTheme(fresh);
  }, [loaded, themes]);
  const choose = useCallback(
    (id: string | null) => {
      const t = id ? themes.find((x) => x.id === id) : null;
      if (t) setExtensionTheme(t);
      else clearExtensionTheme();
    },
    [themes],
  );
  return { themes, activeId: current?.id ?? null, choose };
}
