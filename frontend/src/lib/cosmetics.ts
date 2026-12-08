import type { CanvasTheme, Profile } from "@/lib/api/client";

/** The canvas themes a plan can unlock; the CSS lives in styles/index.css. */
export const CANVAS_THEMES: {
  id: CanvasTheme;
  label: string;
  /** For previews outside the canvas. */
  swatch: string;
}[] = [
  { id: "default", label: "Default", swatch: "#242424" },
  {
    id: "aurora",
    label: "Aurora",
    swatch:
      "radial-gradient(90% 70% at 20% 0%, rgba(63,193,201,0.22), transparent 60%), radial-gradient(80% 70% at 90% 100%, rgba(123,92,250,0.22), transparent 60%), #1d1f24",
  },
  { id: "graphite", label: "Graphite", swatch: "#1a1c20" },
  {
    id: "paper",
    label: "Paper",
    swatch: "linear-gradient(180deg, #2b2722, #26231f)",
  },
];

/**
 * Apply cosmetic perks to the page: the canvas theme and node tint are read
 * by CSS from attributes on <html>, so no component needs props for them.
 * `preview` temporarily overrides (the perk showcase's hover preview).
 */
export function applyCosmetics(
  profile: Pick<Profile, "canvas_theme" | "node_color"> | null,
) {
  const root = document.documentElement;
  const theme = profile?.canvas_theme ?? "default";
  if (theme === "default") root.removeAttribute("data-canvas-theme");
  else root.setAttribute("data-canvas-theme", theme);
  if (profile?.node_color) {
    root.setAttribute("data-node-tint", "");
    root.style.setProperty("--qs-node-tint", profile.node_color);
  } else {
    root.removeAttribute("data-node-tint");
    root.style.removeProperty("--qs-node-tint");
  }
}
