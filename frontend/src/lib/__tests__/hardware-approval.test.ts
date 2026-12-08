import { api } from "@/lib/api/client";
import { afterEach, describe, expect, it, vi } from "vitest";

type QStudioGraph = Parameters<typeof api.startRun>[0];

/** Phase 2.5 M3: confirming a real-hardware run records the person's approval on the server first. */
describe("hardware approval on confirm", () => {
  afterEach(() => vi.restoreAllMocks());

  const ok = (body: unknown) =>
    new Response(JSON.stringify(body), {
      status: 200,
      headers: { "content-type": "application/json" },
    });

  it("a confirmed start creates an approval with the user-action header, then runs with it", async () => {
    const calls: { url: string; init: RequestInit }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      calls.push({ url: String(url), init: init ?? {} });
      return String(url).endsWith("/hardware/approvals")
        ? ok({ approval_id: "ha-1", required: true })
        : ok({ run_id: "r-1", checking: true });
    });
    const graph = { nodes: [], edges: [] } as unknown as QStudioGraph;
    await api.startRun(graph, ["ibm_runtime"], {}, undefined, false, 45_120_000);
    expect(calls).toHaveLength(2);
    expect(calls[0].url.endsWith("/hardware/approvals")).toBe(true);
    expect(calls[1].url.endsWith("/runs")).toBe(true);
    const headers = calls[0].init.headers as Record<string, string>;
    expect(headers["X-QStudio-User-Action"]).toBe("approve-hardware");
    expect(JSON.parse(String(calls[0].init.body)).confirm_drain).toBe(45_120_000);
    expect(JSON.parse(String(calls[1].init.body)).approval_id).toBe("ha-1");
  });

  it("an unconfirmed start never creates an approval", async () => {
    const urls: string[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => {
      urls.push(String(url));
      return ok({ run_id: "r-2" });
    });
    await api.startRun({ nodes: [], edges: [] } as unknown as QStudioGraph, ["menos"], {});
    expect(urls.some((u) => u.endsWith("/hardware/approvals"))).toBe(false);
  });

  it("resuming with a confirmation approves the run's remaining work, then resumes", async () => {
    const calls: { url: string; body: unknown }[] = [];
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
      calls.push({ url: String(url), body: JSON.parse(String(init?.body ?? "{}")) });
      return String(url).endsWith("/hardware/approvals")
        ? ok({ approval_id: "ha-2", required: true })
        : ok({ run_id: "r-3", status: "queued" });
    });
    await api.resumeRun("r-3", 1_000);
    expect(calls[0].body).toEqual({ run_id: "r-3", confirm_drain: 1_000 });
    expect(calls[1].url.endsWith("/runs/r-3/resume")).toBe(true);
    expect(calls[1].body).toEqual({ confirm_drain: 1_000, approval_id: "ha-2" });
  });
});
