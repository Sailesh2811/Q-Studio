// @vitest-environment jsdom
import {
  CHECK_CATALOGUE,
  ChecksPanel,
} from "@/components/workflow/checks-panel";
import type { QStudioRun } from "@/hooks/use-qstudio-run";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const ok = (body: unknown) =>
  new Response(JSON.stringify(body), {
    status: 200,
    headers: { "content-type": "application/json" },
  });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

/** An idle run (nothing has run in this session). */
function idleRun(): QStudioRun {
  return {
    state: {
      status: "idle",
      events: [],
      record: null,
      diagnostics: [],
      error: null,
      backend: null,
      runId: null,
      refusal: null,
    },
  } as unknown as QStudioRun;
}

const report = {
  version: "1",
  cached: true,
  fidelity_target: null,
  total_ms: 12,
  stages: [
    {
      stage: "checks",
      status: "warning",
      ms: 3,
      cached: true,
      items: [
        {
          check: "unused_node",
          status: "warning",
          message: "n2 is not connected to anything; it runs on its own.",
          node: "n2",
        },
      ],
    },
  ],
};

describe("the Checks panel", () => {
  it("lists the stages and the checks each can raise, and the earlier runs", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) =>
        /\/runs\/run-1(\?|$)/.test(String(url))
          ? ok({
              id: "run-1",
              status: "succeeded",
              checks: report,
              events: [],
              result: null,
              ir_hash: "x",
              error: null,
              created: 1_700_000_000,
            })
          : ok([
              {
                id: "run-1",
                status: "succeeded",
                created: 1_700_000_000,
                cached_from: "run-0",
                ir_hash: "x",
                error: null,
              },
            ]),
      ),
    );
    render(
      <ChecksPanel
        workflowId="wf"
        run={idleRun()}
        onFix={() => {}}
        onOption={() => {}}
        onInspectState={() => {}}
      />,
    );
    expect(
      screen.getByText(/Run the workflow: its checks report/),
    ).toBeTruthy();
    // The catalogue names every stage and only real checks.
    for (const entry of CHECK_CATALOGUE)
      for (const c of entry.checks) expect(screen.getByText(c.id)).toBeTruthy();
    expect(screen.getByText("transpile_equivalence")).toBeTruthy();
    expect(screen.queryByText(/placeholder|sample/i)).toBeNull();
    // An earlier run, and its report on request.
    const row = await screen.findByRole("button", { name: /succeeded/ });
    fireEvent.click(row);
    expect(
      await screen.findByText(/n2 is not connected to anything/),
    ).toBeTruthy();
    expect(screen.getByText(/run run-1/)).toBeTruthy();
  });
});
