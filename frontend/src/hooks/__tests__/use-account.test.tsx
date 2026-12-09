// @vitest-environment jsdom
import { useAccount } from "@/hooks/use-account";
import { ApiError, api } from "@/lib/api/client";
import { getSessionToken, setSessionToken } from "@/lib/github-session";
import {
  LOCAL_CHOICE_KEY,
  clearLocalChoice,
  hasLocalChoice,
} from "@/lib/sign-in-choice";
import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const token = (s: number) =>
  `${btoa("{}")}.${btoa(JSON.stringify({ exp: Math.floor(Date.now() / 1000) + s }))}.sig`;
const me = (provider: "local" | "github") =>
  ({
    user: { id: provider, email: null, name: provider },
    org_id: "o",
    orgs: [],
    auth: "off",
    provider,
  }) as never;

beforeEach(() => {
  localStorage.clear();
  clearLocalChoice();
  window.history.replaceState(null, "", "/");
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("useAccount with the start screen's choice and optional GitHub sign-in", () => {
  it("asks the local user to choose first, and learns from the server whether GitHub is offered", async () => {
    vi.spyOn(api, "me").mockResolvedValue(me("local"));
    vi.spyOn(api, "authConfig").mockResolvedValue({
      mode: "off",
      github: true,
    });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.status).toBe("signed-out"));
    expect(result.current.me?.provider).toBe("local");
    await waitFor(() => expect(result.current.config?.github).toBe(true));
  });

  it("still works when /auth/config cannot be read", async () => {
    vi.spyOn(api, "me").mockResolvedValue(me("local"));
    vi.spyOn(api, "authConfig").mockRejectedValue(new Error("down"));
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.status).toBe("signed-out"));
    expect(result.current.config).toEqual({ mode: "off" });
  });

  it("is past the choice when this browser remembers it", async () => {
    localStorage.setItem(LOCAL_CHOICE_KEY, "1");
    vi.spyOn(api, "me").mockResolvedValue(me("local"));
    vi.spyOn(api, "authConfig").mockResolvedValue({ mode: "off" });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.status).toBe("signed-in"));
  });

  it("re-reads /me on refresh without leaving the signed-in state, so the workspace stays mounted", async () => {
    localStorage.setItem(LOCAL_CHOICE_KEY, "1");
    let reads = 0;
    vi.spyOn(api, "me").mockImplementation(async () => {
      reads++;
      return me("local");
    });
    vi.spyOn(api, "authConfig").mockResolvedValue({ mode: "off" });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.status).toBe("signed-in"));
    act(() => result.current.refresh());
    // The re-read is in flight: still signed in, not "loading".
    expect(result.current.status).toBe("signed-in");
    await waitFor(() => expect(reads).toBe(2));
    expect(result.current.status).toBe("signed-in");
  });

  it("Continue on this computer signs in and keeps the choice", async () => {
    vi.spyOn(api, "me").mockResolvedValue(me("local"));
    vi.spyOn(api, "authConfig").mockResolvedValue({ mode: "off" });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.status).toBe("signed-out"));
    await act(() => result.current.signInLocal());
    expect(result.current.status).toBe("signed-in");
    expect(hasLocalChoice()).toBe(true);
  });

  it("a person signed in with GitHub needs no local choice", async () => {
    setSessionToken(token(3600));
    vi.spyOn(api, "me").mockResolvedValue(me("github"));
    vi.spyOn(api, "authConfig").mockResolvedValue({
      mode: "off",
      github: true,
    });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.status).toBe("signed-in"));
    expect(result.current.me?.provider).toBe("github");
  });

  it("shows a failed GitHub sign-in in words and clears the URL", async () => {
    window.history.replaceState(null, "", "/#github_error=denied");
    vi.spyOn(api, "me").mockResolvedValue(me("local"));
    vi.spyOn(api, "authConfig").mockResolvedValue({
      mode: "off",
      github: true,
    });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.error).toMatch(/cancelled/i));
    expect(window.location.hash).toBe("");
  });

  it("falls back to the choice when the GitHub session is rejected", async () => {
    setSessionToken(token(3600));
    const meSpy = vi
      .spyOn(api, "me")
      .mockRejectedValueOnce(new ApiError("expired", 401))
      .mockResolvedValue(me("local"));
    vi.spyOn(api, "authConfig").mockResolvedValue({
      mode: "off",
      github: true,
    });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.status).toBe("signed-out"));
    expect(getSessionToken()).toBeNull();
    expect(result.current.error).toMatch(/expired/i);
    expect(meSpy).toHaveBeenCalledTimes(2);
    expect(result.current.me?.provider).toBe("local");
  });

  it("does not treat a 401 without a GitHub session as a sign-in problem", async () => {
    vi.spyOn(api, "me").mockRejectedValue(new ApiError("nope", 401));
    vi.spyOn(api, "authConfig").mockResolvedValue({ mode: "off" });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.status).toBe("offline"));
  });

  it("refresh asks the server again after it could not be reached", async () => {
    const meSpy = vi
      .spyOn(api, "me")
      .mockRejectedValueOnce(new Error("connection refused"))
      .mockResolvedValue(me("local"));
    vi.spyOn(api, "authConfig").mockResolvedValue({ mode: "off" });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.status).toBe("offline"));
    act(() => result.current.refresh());
    await waitFor(() => expect(result.current.status).toBe("signed-out"));
    expect(meSpy).toHaveBeenCalledTimes(2);
  });

  it("starts the GitHub sign-in through the API", async () => {
    vi.spyOn(api, "me").mockResolvedValue(me("local"));
    vi.spyOn(api, "authConfig").mockResolvedValue({
      mode: "off",
      github: true,
    });
    const assign = vi.fn();
    vi.stubGlobal("location", {
      ...window.location,
      assign,
      hash: "",
      pathname: "/",
      search: "",
    });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.status).toBe("signed-out"));
    act(() => result.current.signInWithGitHub());
    expect(assign).toHaveBeenCalledWith("/api/auth/github/login");
  });

  it("signing out drops the GitHub session and the local choice, then reloads", async () => {
    setSessionToken(token(3600));
    localStorage.setItem(LOCAL_CHOICE_KEY, "1");
    vi.spyOn(api, "me").mockResolvedValue(me("github"));
    vi.spyOn(api, "authConfig").mockResolvedValue({
      mode: "off",
      github: true,
    });
    const reload = vi.fn();
    vi.stubGlobal("location", {
      ...window.location,
      reload,
      hash: "",
      pathname: "/",
      search: "",
    });
    const { result } = renderHook(() => useAccount());
    await waitFor(() => expect(result.current.me?.provider).toBe("github"));
    await act(() => result.current.signOut());
    expect(getSessionToken()).toBeNull();
    expect(hasLocalChoice()).toBe(false);
    expect(reload).toHaveBeenCalledOnce();
  });
});
