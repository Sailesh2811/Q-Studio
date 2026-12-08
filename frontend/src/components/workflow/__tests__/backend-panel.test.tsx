// @vitest-environment jsdom
import { BackendPanel } from "@/components/workflow/backend-panel";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const ok = (body: unknown) =>
  new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });

function serve(body: unknown) {
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => ok(body)),
  );
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("the Backend panel", () => {
  it("says what is missing when no real quantum computer is configured", async () => {
    serve({
      backends: [],
      not_configured: [
        { name: "ibm_runtime", needs: ["QISKIT_IBM_TOKEN"], reason: null },
      ],
    });
    render(<BackendPanel onChoose={() => {}} />);
    expect(
      await screen.findByText(/No real quantum computer is configured/),
    ).toBeTruthy();
    expect(
      screen.getByText(/QISKIT_IBM_TOKEN \(ibm_runtime\) in Secrets/),
    ).toBeTruthy();
  });

  it("lists a configured device with the provider's status, queue and price, and chooses it", async () => {
    serve({
      backends: [
        {
          name: "ibm_runtime",
          provider: "qiskit",
          status: {
            device: "ibm_test_device",
            fake: false,
            operational: true,
            pending_jobs: 12,
            status_msg: "active",
            calibrated: "2026-11-02T06:00:00+00:00",
          },
          status_error: null,
          price: {
            basis: "per QPU second",
            vendor_usd_per_second: 1.6,
            platform_fee: 0.2,
            batteries_per_second: 19.2,
            estimate: "x",
            source: "s",
          },
          billable: true,
        },
      ],
      not_configured: [],
    });
    const choose = vi.fn();
    render(<BackendPanel onChoose={choose} />);
    expect(await screen.findByText("ibm_test_device")).toBeTruthy();
    expect(screen.getByText(/operational · 12 jobs queued/)).toBeTruthy();
    expect(screen.getByText(/19.2 batteries per QPU second;/)).toBeTruthy();
    // No money amounts while there are no payments (Phase 2.5, Q9).
    expect(screen.queryByText(/\$/)).toBeNull();
    fireEvent.click(screen.getByText("Run here"));
    expect(choose).toHaveBeenCalledWith("ibm_runtime");
  });

  it("cannot choose a device that is not operational or whose status is unknown", async () => {
    serve({
      backends: [
        {
          name: "ibm_runtime",
          provider: "qiskit",
          status: null,
          status_error:
            "the provider did not report its status (ConnectionError)",
          price: null,
          billable: true,
        },
      ],
      not_configured: [],
    });
    render(<BackendPanel onChoose={() => {}} />);
    expect(await screen.findByText(/did not report its status/)).toBeTruthy();
    expect(
      (screen.getByText("Run here").closest("button") as HTMLButtonElement)
        .disabled,
    ).toBe(true);
    expect(screen.getByText(/not priced/)).toBeTruthy();
  });
});
