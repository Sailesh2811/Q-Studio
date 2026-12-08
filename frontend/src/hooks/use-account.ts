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
  /** "loading" until the backend answers; "offline" if it cannot be reached. */
  status: "loading" | "offline" | "signed-out" | "signed-in" | "blocked";
  mode: AuthMode | null;
  config: AuthConfig | null;
  blocked: Blocked | null;
  blockedDetail: string | null;
  me: Me | null;
  error: string | null;
  /** The dev, local and token sign-ins are no-ops: Studio is the local user unless signed in with GitHub. */
  signInDev: (email: string, name?: string) => Promise<void>;
  signInLocal: () => Promise<void>;
  signInWithToken: (token: string) => Promise<void>;
  /** Start "Sign in with GitHub" (leaves the page for github.com and comes back signed in). */
  signInWithGitHub: () => void;
  /** Signing out of GitHub returns to the local user. */
  signOut: () => Promise<void>;
  switchOrg: (orgId: string) => void;
  /** Re-read /me (after a profile or plan change). */
  refresh: () => void;
};

const nothing = async () => {};

/**
 * The account: the backend's single local user, or (optionally) a person signed in with GitHub. Both are
 * always "signed-in" as far as the app is concerned; GitHub only changes whose data is shown.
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
    api
      .me()
      .then((who) => {
        if (!live) return;
        setMe(who);
        setStatus("signed-in");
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
  const signOut = useCallback(async () => {
    clearSession();
    // Everything on screen belongs to the person who signed out: start again as the local user.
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
    signInLocal: nothing,
    signInWithToken: nothing,
    signInWithGitHub,
    signOut,
    switchOrg,
    refresh,
  };
}
