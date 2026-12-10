// @vitest-environment jsdom
import { FirstRunExtensions } from "@/components/extensions/bundled-extensions";
import type { BundledEntry } from "@/lib/api/extensions";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("@/lib/extension-host", () => ({ invalidateExtensions: async () => {} }));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const entry = (id: string, name: string, preselected: boolean): BundledEntry => ({
  id,
  version: "1.0.0",
  displayName: name,
  description: `${name} does things`,
  permissions: [{ name: "workflow.read", meaning: "Read the open workflow and its circuits" }],
  adds: [`Open ${name}`],
  size: 2048,
  sha256: "0".repeat(64),
  preselected,
  present: true,
  installed: null,
});

function server(firstRunDone: boolean) {
  const calls: { url: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      if (url.endsWith("/v1/extensions/bundled"))
        return Response.json({
          extensions: [entry("qaulium.architect", "Quantum Architect", true), entry("qaulium.profiler", "Quantum Profiler", false)],
          reason: null,
          first_run_done: firstRunDone,
        });
      if (url.includes("/install")) return Response.json({ id: "x", state: {} });
      return Response.json({ first_run_done: true });
    }),
  );
  return calls;
}

describe("the first-run Extensions step", () => {
  it("pre-selects Quantum Architect, installs with the permissions shown, and is marked done", async () => {
    const calls = server(false);
    render(<FirstRunExtensions />);
    const arch = await screen.findByLabelText(/Quantum Architect/);
    expect((arch as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText(/Quantum Profiler/) as HTMLInputElement).checked).toBe(false);
    expect(screen.getByText(/KB · adds: Open Quantum Architect/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Install 1/ }));
    await screen.findByRole("button", { name: "Done" });
    const install = calls.find((c) => c.url.includes("/install"));
    expect(install?.url).toContain("/v1/extensions/bundled/qaulium.architect/install");
    expect(install?.body).toEqual({ granted: ["workflow.read"] });
    expect(calls.some((c) => c.url.includes("/profiler/"))).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Done" }));
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("/first-run-done"))).toBe(true));
  });

  it("is not offered again once done", async () => {
    server(true);
    render(<FirstRunExtensions />);
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
