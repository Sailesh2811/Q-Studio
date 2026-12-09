import {
  type AuthConfig,
  type AuthMode,
  type Me,
  api,
  BASE,
} from "@/lib/api/client";
import {
  GITHUB_ERRORS,
  GITHUB_LOGIN_PATH,
  clearSession,
  consumeCallback,
  getSessionToken,
} from "@/lib/github-session";
import {
  clearLocalChoice,
  hasLocalChoice,
  rememberLocalChoice,
} from "@/lib/sign-in-choice";
import { useCallback, useEffect, useState } from "react";

/**
 * Why a person cannot use Studio yet. Nobody is blocked today (the local user,
 * or a person signed in with GitHub), so this stays null; the type is kept for callers.
 */
export type Blocked =
  | "unverified"
  | "consent"
  | "closed"
  | "pending"
  | "suspended"
  | "deleted";

export type Account = {
  /**
   * "loading" until the backend answers; "offline" if it cannot be reached; "signed-out" when it
   * answered but nobody has chosen yet whose projects this window shows (the start screen asks);
   * "signed-in" after that choice, or for a person signed in with GitHub.
   */
  status: "loading" | "offline" | "signed-out" | "signed-in" | "blocked";
  mode: AuthMode | null;
  config: AuthConfig | null;
  blocked: Blocked | null;
  blockedDetail: string | null;
  me: Me | null;
  error: string | null;
  /** The dev and token sign-ins are no-ops: Studio is the local user unless signed in with GitHub. */
  signInDev: (email: string, name?: string) => Promise<void>;
  signInWithToken: (token: string) => Promise<void>;
  /** Continue as this computer's single local user. The choice is kept in this browser until Sign out. */
  signInLocal: () => Promise<void>;
  /** Start "Sign in with GitHub" (leaves the page for github.com and comes back signed in). */
  signInWithGitHub: () => void;
  /** Forgets the GitHub session and the local choice: the start screen asks again. */
  signOut: () => Promise<void>;
  switchOrg: (orgId: string) => void;
  /** Re-read /me (after a profile or plan change, or to retry an unreachable server). */
  refresh: () => void;
};

const nothing = async () => {};

/** Past the start screen's choice: a GitHub session, a server-side sign-in, or the remembered local choice. */
function chosen(who: Me): boolean {
  return who.provider === "github" || who.auth !== "off" || hasLocalChoice();
}

/**
 * The account: the backend's single local user, or (optionally) a person signed in with GitHub. The
 * server treats both as signed in; the start screen asks the person once which it is (status
 * "signed-out" until then), and GitHub changes whose data is shown.
 */
export function useAccount(): Account {
  const [me, setMe] = useState<Me | null>(null);
  const [status, setStatus] = useState<Account["status"]>("loading");
  const [version, setVersion] = useState(0);
  const [config, setConfig] = useState<AuthConfig>({ mode: "off" });
  const [error, setError] = useState<string | null>(null);

  // A GitHub sign-in returns here with its result in the address bar: take it out and show a failure.
  useEffect(() => {
    const result = consumeCallback();
    if (result && "error" in result)
      setError(GITHUB_ERRORS[result.error] ?? GITHUB_ERRORS.exchange ?? null);
  }, []);

  useEffect(() => {
    let live = true;
    api
      .authConfig()
      .then((c) => live && setConfig(c))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, []);

  // biome-ignore lint/correctness/useExhaustiveDependencies: re-read on refresh
  useEffect(() => {
    let live = true;
    // "loading" only until the first answer: a refresh (a plan change seen by the workspace, a
    // profile edit) re-reads /me behind the screen that asked. Dropping to "loading" here unmounted
    // the whole studio and put the person back on the start screen.
    setStatus((s) => (s === "signed-in" || s === "signed-out" ? s : "loading"));
    api
      .me()
      .then((who) => {
        if (!live) return;
        setMe(who);
        setStatus(chosen(who) ? "signed-in" : "signed-out");
      })
      .catch((e: unknown) => {
        if (!live) return;
        // A GitHub session the server no longer accepts (expired): fall back to the local user.
        if ((e as { status?: number }).status === 401 && getSessionToken()) {
          clearSession();
          setError("Your GitHub sign-in expired. Sign in again to continue.");
          setVersion((v) => v + 1);
          return;
        }
        setStatus("offline");
      });
    return () => {
      live = false;
    };
  }, [version]);

  const switchOrg = useCallback((_orgId: string) => {}, []);
  const refresh = useCallback(() => setVersion((v) => v + 1), []);
  const signInWithGitHub = useCallback(() => {
    setError(null);
    window.location.assign(`${BASE}${GITHUB_LOGIN_PATH}`);
  }, []);
  const signInLocal = useCallback(async () => {
    rememberLocalChoice();
    setError(null);
    setStatus((s) => (s === "signed-out" ? "signed-in" : s));
  }, []);
  const signOut = useCallback(async () => {
    clearSession();
    clearLocalChoice();
    // Everything on screen belongs to the person who signed out: start again from the choice.
    window.location.reload();
  }, []);

  return {
    status,
    mode: "off",
    config,
    blocked: null,
    blockedDetail: null,
    me,
    error,
    signInDev: nothing,
    signInLocal,
    signInWithToken: nothing,
    signInWithGitHub,
    signOut,
    switchOrg,
    refresh,
  };
}
