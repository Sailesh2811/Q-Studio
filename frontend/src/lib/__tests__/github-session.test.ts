// @vitest-environment jsdom
import { apiFetch, openSocket } from "@/lib/api/client";
import {
  clearSession,
  consumeCallback,
  getSessionToken,
  setSessionToken,
  tokenExpiry,
} from "@/lib/github-session";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const b64 = (o: object) =>
  btoa(JSON.stringify(o))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
/** An unsigned JWT-shaped string: the browser only reads `exp`; the server checks the signature. */
const jwt = (expInSeconds: number) =>
  `${b64({ alg: "HS256" })}.${b64({ sub: "u-1", exp: Math.floor(Date.now() / 1000) + expInSeconds })}.sig`;

beforeEach(() => {
  localStorage.clear();
  window.history.replaceState(null, "", "/");
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe("the GitHub session in this browser", () => {
  it("reads the expiry of a token and refuses what is not a token", () => {
    expect(tokenExpiry(jwt(60))).toBeGreaterThan(Date.now() / 1000);
    expect(tokenExpiry("nonsense")).toBeNull();
    expect(tokenExpiry("a.%%%.c")).toBeNull();
    expect(tokenExpiry(`a.${b64({ exp: "soon" })}.c`)).toBeNull();
  });

  it("keeps a live token and drops an expired one", () => {
    setSessionToken(jwt(3600));
    expect(getSessionToken()).not.toBeNull();
    setSessionToken(jwt(-5));
    expect(getSessionToken()).toBeNull();
    expect(localStorage.length).toBe(0); // the expired one was removed
    setSessionToken("garbage");
    expect(getSessionToken()).toBeNull();
  });

  it("clearSession signs out", () => {
    setSessionToken(jwt(3600));
    clearSession();
    expect(getSessionToken()).toBeNull();
  });
});

describe("the sign-in result in the address bar", () => {
  it("takes a session out of the URL and keeps it", () => {
    const token = jwt(3600);
    window.history.replaceState(null, "", `/?x=1#github_session=${token}`);
    expect(consumeCallback()).toEqual({ session: token });
    expect(window.location.hash).toBe("");
    expect(window.location.search).toBe("?x=1");
    expect(getSessionToken()).toBe(token);
  });

  it("reports a failure code and keeps nothing", () => {
    window.history.replaceState(null, "", "/#github_error=denied");
    expect(consumeCallback()).toEqual({ error: "denied" });
    expect(window.location.hash).toBe("");
    expect(getSessionToken()).toBeNull();
  });

  it("treats an unknown code or an expired token as a failed exchange, never as a sign-in", () => {
    window.history.replaceState(null, "", "/#github_error=<script>");
    expect(consumeCallback()).toEqual({ error: "exchange" });
    window.history.replaceState(null, "", `/#github_session=${jwt(-60)}`);
    expect(consumeCallback()).toEqual({ error: "exchange" });
    window.history.replaceState(null, "", "/#github_session=junk");
    expect(consumeCallback()).toEqual({ error: "exchange" });
    expect(getSessionToken()).toBeNull();
  });

  it("ignores any other fragment", () => {
    window.history.replaceState(null, "", "/#section-2");
    expect(consumeCallback()).toBeNull();
    expect(window.location.hash).toBe("#section-2");
  });
});

describe("API calls carry the session", () => {
  it("sends no Authorization header when signed out (the local user)", async () => {
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}"));
    vi.stubGlobal("fetch", fetchMock);
    await apiFetch("/api/me");
    expect(fetchMock.mock.calls[0]?.[1]).toBeUndefined();
  });

  it("sends the bearer token when signed in, keeping the caller's own headers", async () => {
    const token = jwt(3600);
    setSessionToken(token);
    const fetchMock = vi.fn().mockResolvedValue(new Response("{}"));
    vi.stubGlobal("fetch", fetchMock);
    await apiFetch("/api/x", {
      headers: { "x-qstudio-org": "o-1" },
      method: "POST",
    });
    const init = fetchMock.mock.calls[0]?.[1] as RequestInit;
    const h = new Headers(init.headers);
    expect(h.get("authorization")).toBe(`Bearer ${token}`);
    expect(h.get("x-qstudio-org")).toBe("o-1");
    expect(init.method).toBe("POST");
  });
});

describe("sockets", () => {
  class FakeSocket {
    static last: FakeSocket | null = null;
    closed = false;
    constructor(readonly url: URL) {
      FakeSocket.last = this;
    }
    close() {
      this.closed = true;
    }
  }

  it("opens straight away when signed out, with no ticket", () => {
    vi.stubGlobal("WebSocket", FakeSocket);
    const onOpen = vi.fn();
    openSocket("/runs/r1/log", onOpen);
    expect(onOpen).toHaveBeenCalledOnce();
    expect(FakeSocket.last?.url.search).toBe("");
  });

  it("asks for a single-use ticket when signed in, and never puts the session token in the URL", async () => {
    const token = jwt(3600);
    setSessionToken(token);
    vi.stubGlobal("WebSocket", FakeSocket);
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({ ticket: "t-123", expires_in: 30, path: "/runs/r1/log" }),
        { headers: { "content-type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const onOpen = vi.fn();
    openSocket("/runs/r1/log?from=5", onOpen);
    await vi.waitFor(() => expect(onOpen).toHaveBeenCalledOnce());
    const [url, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(url).toBe("/api/auth/ws-ticket");
    expect(JSON.parse(init.body as string)).toEqual({ path: "/runs/r1/log" });
    expect(FakeSocket.last?.url.searchParams.get("ticket")).toBe("t-123");
    expect(FakeSocket.last?.url.toString()).not.toContain(token);
  });

  it("does not open a socket closed before its ticket arrived, and reports a failed ticket", async () => {
    setSessionToken(jwt(3600));
    vi.stubGlobal("WebSocket", FakeSocket);
    FakeSocket.last = null;
    let release: (r: Response) => void = () => {};
    const pending = new Promise<Response>((resolve) => {
      release = resolve;
    });
    vi.stubGlobal("fetch", vi.fn().mockReturnValue(pending));
    const onOpen = vi.fn();
    const close = openSocket("/runs/r1/log", onOpen);
    close();
    release(new Response(JSON.stringify({ ticket: "late" })));
    await new Promise((r) => setTimeout(r, 10));
    expect(onOpen).not.toHaveBeenCalled();
    expect(FakeSocket.last).toBeNull();

    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(new Response("{}", { status: 401 })),
    );
    const onError = vi.fn();
    openSocket("/runs/r1/log", onOpen, onError);
    await vi.waitFor(() => expect(onError).toHaveBeenCalledOnce());
    expect(onOpen).not.toHaveBeenCalled();
  });
});
