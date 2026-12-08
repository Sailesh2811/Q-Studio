/**
 * The colour theme: System (follows the OS), Light or Dark. The choice is
 * kept per user on the platform (`/v1/me/settings/theme`) and in this browser,
 * so the first paint already has the right theme. Applying it sets
 * `data-theme` on <html> (the token layer in index.css keys on it) and the
 * `dark` class for anything that still uses Tailwind's dark variant.
 */

import { activeExtensionTheme, applyOverrides } from "@/lib/extension-themes";

export type ThemeChoice = "system" | "light" | "dark";
export type Theme = "light" | "dark";

const KEY = "qstudio.theme";

export function storedChoice(): ThemeChoice {
  try {
    const v = window.localStorage.getItem(KEY);
    return v === "light" || v === "dark" || v === "system" ? v : "system";
  } catch {
    return "system";
  }
}

export function resolve(choice: ThemeChoice): Theme {
  if (choice !== "system") return choice;
  return typeof window !== "undefined" &&
    window.matchMedia?.("(prefers-color-scheme: light)").matches
    ? "light"
    : "dark";
}

export function applyTheme(choice: ThemeChoice): Theme {
  // An active extension theme picks the base; its (validated) inline overrides are set here too.
  const theme = activeExtensionTheme()?.uiTheme ?? resolve(choice);
  const root = document.documentElement;
  applyOverrides();
  root.dataset.theme = theme;
  root.classList.toggle("dark", theme === "dark");
  document.body?.classList.toggle("dark", theme === "dark");
  try {
    window.localStorage.setItem(KEY, choice);
  } catch {
    // Private mode: the platform setting still applies after sign-in.
  }
  return theme;
}

/** Re-apply when the OS switches, while the choice is System. Returns an unsubscribe. */
export function followSystem(getChoice: () => ThemeChoice): () => void {
  const mq = window.matchMedia?.("(prefers-color-scheme: light)");
  if (!mq) return () => {};
  const onChange = () => {
    if (getChoice() === "system") applyTheme("system");
  };
  mq.addEventListener("change", onChange);
  return () => mq.removeEventListener("change", onChange);
}
