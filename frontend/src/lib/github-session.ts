/**
 * The "Sign in with GitHub" session kept in this browser.
 *
 * The server answers a GitHub sign-in by sending the browser back to the app with a Studio session token in
 * the URL *fragment* (`/#github_session=…`); it never reaches a server or a log. `consumeCallback` takes it out
 * of the address bar at once and `setSessionToken` keeps it in localStorage, where `api/client.ts` reads it.
 * The token is Studio's own (not a GitHub token) and expires on its own; signing out drops it here.
 */

const KEY = "qstudio.github.session";

/** What the server puts in the fragment when sign-in fails: a code, never free text. */
export const GITHUB_ERRORS: Record<string, string> = {
  denied: "GitHub sign-in was cancelled.",
  state:
    "The GitHub sign-in could not be verified (it may have expired). Please try again.",
  exchange: "GitHub did not complete the sign-in. Please try again.",
  profile: "GitHub did not return your profile. Please try again.",
  not_configured: "GitHub sign-in is not set up on this server.",
};

/** The `exp` (seconds) of a session token, or null when it is not a readable JWT. */
export function tokenExpiry(token: string): number | null {
  try {
    const payload = token.split(".")[1];
    if (!payload) return null;
    const json = atob(payload.replace(/-/g, "+").replace(/_/g, "/"));
    const exp = (JSON.parse(json) as { exp?: unknown }).exp;
    return typeof exp === "number" ? exp : null;
  } catch {
    return null;
  }
}

export function setSessionToken(token: string): void {
  try {
    localStorage.setItem(KEY, token);
  } catch {
    // Storage blocked (private window): the sign-in lasts until the page is closed only if we keep it in memory.
    memory = token;
  }
}

let memory: string | null = null;

export function clearSession(): void {
  memory = null;
  try {
    localStorage.removeItem(KEY);
  } catch {
    // nothing stored
  }
}

/** The session token, or null when there is none or it has expired (an expired one is removed). */
export function getSessionToken(): string | null {
  let token: string | null = memory;
  try {
    token = localStorage.getItem(KEY) ?? token;
  } catch {
    // storage blocked
  }
  if (!token) return null;
  const exp = tokenExpiry(token);
  if (exp === null || exp * 1000 <= Date.now()) {
    clearSession();
    return null;
  }
  return token;
}

export type CallbackResult = { session: string } | { error: string };

/**
 * If the address bar carries a GitHub sign-in result, remove it from the URL and return it. The token is
 * checked to be a readable, unexpired token before it is kept.
 */
export function consumeCallback(): CallbackResult | null {
  if (typeof window === "undefined") return null;
  const hash = window.location.hash;
  if (!hash.includes("github_session=") && !hash.includes("github_error="))
    return null;
  const params = new URLSearchParams(hash.replace(/^#/, ""));
  window.history.replaceState(
    null,
    "",
    window.location.pathname + window.location.search,
  );
  const session = params.get("github_session");
  if (session) {
    const exp = tokenExpiry(session);
    if (exp !== null && exp * 1000 > Date.now()) {
      setSessionToken(session);
      return { session };
    }
    return { error: "exchange" };
  }
  const code = params.get("github_error") ?? "exchange";
  return { error: code in GITHUB_ERRORS ? code : "exchange" };
}

/** The address that starts the sign-in (the server redirects on to GitHub). */
export const GITHUB_LOGIN_PATH = "/auth/github/login";
