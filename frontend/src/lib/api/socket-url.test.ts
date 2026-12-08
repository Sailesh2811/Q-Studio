// @vitest-environment jsdom
// WebSocket addresses: always the page's origin, through /api.
import { describe, expect, it } from "vitest";
import { socketUrl } from "./client";

describe("socketUrl", () => {
  it("uses the page's origin and /api", () => {
    const url = socketUrl("/runs/r1/log");
    expect(url.pathname).toBe("/api/runs/r1/log");
    expect(url.host).toBe(window.location.host);
    expect(url.protocol).toBe(
      window.location.protocol === "https:" ? "wss:" : "ws:",
    );
  });
});
