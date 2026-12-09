/**
 * The choice made on the start screen when Studio is used as this computer's single local user
 * ("Continue on this computer"). It is kept in this browser so the screen does not ask again;
 * signing out forgets it. A GitHub sign-in needs no entry here: its session token is the choice
 * (lib/github-session.ts).
 */

export const LOCAL_CHOICE_KEY = "qstudio.signin.local";

// Storage blocked (a private window): the choice then lasts while the page is open.
let memory = false;

export function hasLocalChoice(): boolean {
  try {
    return memory || localStorage.getItem(LOCAL_CHOICE_KEY) === "1";
  } catch {
    return memory;
  }
}

export function rememberLocalChoice(): void {
  memory = true;
  try {
    localStorage.setItem(LOCAL_CHOICE_KEY, "1");
  } catch {
    // kept in memory only
  }
}

export function clearLocalChoice(): void {
  memory = false;
  try {
    localStorage.removeItem(LOCAL_CHOICE_KEY);
  } catch {
    // nothing stored
  }
}
