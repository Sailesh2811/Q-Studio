/**
 * Orb colours come from the page, never from the orb: `--orb-ink` (the dots)
 * and `--orb-accent` (the one accent dot) on the orb's element or an
 * ancestor. Without them, ink follows `prefers-color-scheme`. Changes to the
 * page's theme (class, style or data-* on <html>/<body>, or the OS scheme)
 * reach every orb at once.
 */

export type Palette = { ink: string; accent: string };

const listeners = new Set<() => void>();

export function onThemeChange(fn: () => void): () => void {
  listeners.add(fn);
  return () => {
    listeners.delete(fn);
  };
}

function changed(): void {
  for (const fn of listeners) fn();
}

if (typeof window !== "undefined" && typeof MutationObserver !== "undefined") {
  window
    .matchMedia?.("(prefers-color-scheme: dark)")
    .addEventListener?.("change", changed);
  const watch = new MutationObserver(changed);
  const opts = {
    attributes: true,
    attributeFilter: ["class", "style", "data-theme", "data-canvas-theme"],
  };
  watch.observe(document.documentElement, opts);
  if (document.body) watch.observe(document.body, opts);
}

const DARK: Palette = { ink: "#e4e4e4", accent: "#3fc1c9" };
const LIGHT: Palette = { ink: "#1f1f1f", accent: "#0f8a92" };

export function palette(el: Element): Palette {
  const style = getComputedStyle(el);
  const fallback = window.matchMedia?.("(prefers-color-scheme: light)").matches
    ? LIGHT
    : DARK;
  const ink = style.getPropertyValue("--orb-ink").trim();
  const accent = style.getPropertyValue("--orb-accent").trim();
  return { ink: ink || fallback.ink, accent: accent || fallback.accent };
}

export function prefersReducedMotion(): boolean {
  return (
    typeof window !== "undefined" &&
    !!window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
  );
}

export function onReducedMotionChange(fn: () => void): () => void {
  const q =
    typeof window !== "undefined"
      ? window.matchMedia?.("(prefers-reduced-motion: reduce)")
      : undefined;
  q?.addEventListener?.("change", fn);
  return () => q?.removeEventListener?.("change", fn);
}
