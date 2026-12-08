// @vitest-environment jsdom
import { ProvenancePanel } from "@/components/middleware/provenance-panel";
import { SpecPanel } from "@/components/middleware/spec-panel";
import { StageDetails } from "@/components/middleware/stage-details";
import { ApiError, type RunRecord } from "@/lib/api/client";
import { middlewareApi } from "@/lib/api/middleware";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const stage = (id: string, extra: Record<string, unknown> = {}) => ({
  id,
  group: "prepare",
  title: id,
  status: "passed",
  reason: null,
  mode: "observe",
  ms: 1,
  cached: false,
  blocking: false,
  items: [],
  ...extra,
});

describe("StageDetails", () => {
  it("shows tiers with the exact field, the band with its assumption, and raw vs mitigated", () => {
    const record = {
      middleware: {
        version: 1,
        kind: "checked",
        hardware: false,
        policy: "p".repeat(64),
        blocked: null,
        route: null,
        stages: [
          stage("s0_spec", {
            status: "failed",
            reason: "1 locked field",
            items: [
              {
                check: "spec_lock",
                tier: 1,
                status: "error",
                node: "ans",
                field: "system.electrons",
                expected: 2,
                actual: 1,
                message: "ans: electrons differ",
              },
            ],
          }),
          stage("s6_bounds", {
            items: [
              {
                check: "predicted_fidelity",
                status: "info",
                message: "P̂",
                estimate: {
                  p_hat: 0.9,
                  assumption: "independent, Markovian errors",
                },
                interval: { low: 0.91, high: 1, method: "empirical" },
              },
            ],
          }),
          stage("s8_post", {
            status: "skipped",
            reason: "runs when the run ends",
          }),
        ],
      },
      middleware_post: {
        status: "passed",
        items: [
          {
            check: "readout_mitigation",
            tier: 4,
            status: "passed",
            message: "m.counts: mitigated",
            raw: { "11": 0.93 },
            mitigated: { "11": 0.99 },
            stddev: { "11": 0.002 },
          },
        ],
      },
    } as unknown as RunRecord;
    const onShowNode = vi.fn();
    const { container } = render(
      <StageDetails record={record} onShowNode={onShowNode} />,
    );
    expect(
      screen.getByText(/system.electrons: expected 2, actual 1/),
    ).toBeTruthy();
    expect(container.querySelector("[data-band]")?.textContent).toMatch(
      /independent, Markovian/,
    );
    expect(container.querySelector("[data-mitigation]")?.textContent).toMatch(
      /0\.9300.*0\.9900/,
    );
    fireEvent.click(screen.getByText("Show ans"));
    expect(onShowNode).toHaveBeenCalledWith("ans");
  });
});

describe("ProvenancePanel", () => {
  it("never calls an unsigned bundle verified, and says when checks were off", async () => {
    vi.spyOn(middlewareApi, "provenance").mockResolvedValue({
      manifest: {
        format: "qstudio.provenance",
        version: 1,
        run_id: "r",
        created: "",
        meta: { checks_off: true },
        entries: {
          "ir.json": {
            sha256: "a".repeat(64),
            bytes: 10,
            media_type: "application/json",
          },
        },
        manifest_hash: "h",
        signature: null,
      },
      verification: {
        status: "unsigned",
        reason: "no signature",
        key_id: null,
      },
    });
    render(<ProvenancePanel runId="r" />);
    fireEvent.click(screen.getByText("Show provenance"));
    await waitFor(() =>
      expect(screen.getByText("Unsigned (hashes intact)")).toBeTruthy(),
    );
    expect(screen.queryByText(/Signature verified/)).toBeNull();
    expect(screen.getByText(/not verified by checks/)).toBeTruthy();
  });
});

describe("SpecPanel", () => {
  it("drafts from the workflow when there is no spec", async () => {
    vi.spyOn(middlewareApi, "spec").mockRejectedValue(
      new ApiError("no spec", 404),
    );
    const draft = vi
      .spyOn(middlewareApi, "draftSpec")
      .mockResolvedValue({
        draft: { pack: "chemistry", pack_version: "1.0", locked: [] },
        hash: "h",
        lock_check: [],
      });
    render(<SpecPanel workflowId="w" graph={{ nodes: [] }} />);
    fireEvent.click(await screen.findByText("Draft from this workflow"));
    await waitFor(() => expect(draft).toHaveBeenCalled());
    expect(await screen.findByText("Save and lock")).toBeTruthy();
  });

  it("cannot save a locked change until a person approves it", async () => {
    const doc = {
      pack: "chemistry",
      pack_version: "1.0",
      system: { electrons: 2 },
      locked: ["system.electrons"],
    };
    vi.spyOn(middlewareApi, "spec").mockResolvedValue({
      current: {
        spec_id: "s",
        version: 1,
        doc,
        hash: "h",
        actor: "user",
        created_by: null,
        approved_by: null,
        reason: null,
        locked_changes: [],
        created: 0,
      },
      history: [],
    });
    vi.spyOn(middlewareApi, "invalidation").mockResolvedValue({
      locked_changes: ["system.electrons"],
      changes: [{ field: "system.electrons", old: 2, new: 4 }],
      runs: 3,
      artifacts: 1,
      tree: [],
    });
    render(<SpecPanel workflowId="w" graph={{}} />);
    fireEvent.click(await screen.findByText("Preview the change"));
    expect(await screen.findByText(/marks 3 run\(s\)/)).toBeTruthy();
    const save = screen.getByText("Save as a new version") as HTMLButtonElement;
    expect(save.disabled).toBe(true);
    fireEvent.click(
      screen.getByLabelText(/I approve changing these locked fields/),
    );
    expect(save.disabled).toBe(false);
  });
});
