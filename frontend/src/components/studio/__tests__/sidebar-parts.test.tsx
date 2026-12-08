// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { SessionRun } from "@/hooks/use-workspace";
import type { Workflow } from "@/types";
import { api } from "@/lib/api/client";
import { RecentRunsFooter, recentRuns, stopAllText } from "../recent-runs";
import { workflowCategory } from "../workflow-tile";

const wf = (id: string, extra: Partial<Workflow> = {}): Workflow =>
  ({
    id,
    name: `W ${id}`,
    updatedAt: "2026-11-06T00:00:00.000Z",
    ...extra,
  }) as Workflow;

describe("recentRuns", () => {
  it("lists the newest last runs, with the backend from this session when known", () => {
    const ws = [
      wf("a", { lastRun: { status: "succeeded", at: 1_800_000_000 } }),
      wf("b", { lastRun: { status: "failed", at: 1_800_000_100 } }),
      wf("c"),
      wf("d", { lastRun: { status: "succeeded", at: 1_700_000_000 } }),
      wf("e", { lastRun: { status: "succeeded", at: 1_800_000_050 } }),
    ];
    const session: SessionRun[] = [
      {
        id: "r1",
        workflowId: "a",
        workflowName: "W a",
        status: "succeeded",
        backend: "menos",
        startedAt: "2027-01-15T08:00:00.000Z",
      },
    ];
    const out = recentRuns(ws, session);
    expect(out.map((r) => r.workflowId)).toEqual(["b", "e", "a"]); // newest first; c never ran, d is older
    expect(out[0]).toMatchObject({ status: "failed", backend: null });
    expect(out[2].backend).toBe("menos");
  });
});

describe("RecentRunsFooter", () => {
  it("opens a run's workflow, and says when there are none", () => {
    const onOpen = vi.fn();
    const { rerender } = render(
      <RecentRunsFooter
        runs={[
          {
            workflowId: "a",
            name: "GHZ state",
            status: "succeeded",
            at: "2026-11-06T00:00:00.000Z",
            backend: "ibm_runtime",
          },
        ]}
        onOpen={onOpen}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /GHZ state/ }));
    expect(onOpen).toHaveBeenCalledWith("a");
    rerender(<RecentRunsFooter runs={[]} onOpen={onOpen} />);
    expect(screen.getByText(/No runs yet/)).toBeTruthy();
  });
});

describe("workflowCategory", () => {
  it("is the template's category, or null for the user's own workflow", () => {
    expect(
      workflowCategory(
        wf("x", {
          template: {
            id: "mp-lid-driven-cavity",
            version: "1.0.0",
            title: "t",
          },
        }),
      ),
    ).toBe("Physics");
    expect(
      workflowCategory(
        wf("y", { template: { id: "vqe-demo", version: "1", title: "t" } }),
      ),
    ).toBe("Chemistry and simulation");
    expect(workflowCategory(wf("z"))).toBeNull();
  });
});

describe("Stop all simulations", () => {
  // Earlier tests in this file leave their renders mounted.
  beforeEach(cleanup);
  afterEach(cleanup);
  it("stops my simulations and says what happened", async () => {
    const stop = vi.spyOn(api, "stopAllSimulations").mockResolvedValue({
      stopped: ["r1", "r2"],
      stopping: [],
      skipped_hardware: 1,
    });
    render(<RecentRunsFooter runs={[]} onOpen={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: /stop all/i }));
    expect(stop).toHaveBeenCalledOnce();
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toBe(
        "Stopped 2 simulations. 1 real-hardware run was left running.",
      ),
    );
    stop.mockRestore();
  });

  it("reports a failure instead of hiding it", async () => {
    const stop = vi
      .spyOn(api, "stopAllSimulations")
      .mockRejectedValue(new Error("The service is not answering."));
    render(<RecentRunsFooter runs={[]} onOpen={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: /stop all/i }));
    await waitFor(() =>
      expect(screen.getByRole("status").textContent).toContain(
        "Could not stop the simulations",
      ),
    );
    stop.mockRestore();
  });

  it("words every outcome", () => {
    expect(
      stopAllText({ stopped: [], stopping: [], skipped_hardware: 0 }),
    ).toBe("No simulations were queued or running.");
    expect(
      stopAllText({ stopped: ["a"], stopping: ["b"], skipped_hardware: 0 }),
    ).toBe("Stopped 1 simulation. 1 running one stops at the next step.");
  });
});
