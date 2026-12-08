// @vitest-environment jsdom
import { NoticeHost } from "@/components/ui/notices";
import type { RunState } from "@/hooks/use-qstudio-run";
import { useSimulationAutoOpen } from "@/hooks/use-simulation-auto-open";
import type { RunRecord } from "@/lib/api/client";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import {
  FIELD_REF_KIND,
  closeSimulation,
  useSimulationTarget,
} from "@/lib/simulation";
import {
  autoOpenTarget,
  finishedLabel,
  hasSimulationNode,
  mayTakeFocus,
} from "@/lib/simulation-auto-open";
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const graph = (...types: string[]): QStudioGraph => ({
  schema: "qstudio-graph/v0.3",
  nodes: types.map((type, i) => ({ id: `n${i}`, type, params: {} })),
  edges: [],
});

const ref = (extra: Record<string, unknown> = {}) => ({
  kind: FIELD_REF_KIND,
  stored: true,
  frames: 12,
  ...extra,
});

function record(
  status: RunRecord["status"],
  outputs: Record<string, unknown> = {},
  error: string | null = null,
): RunRecord {
  return {
    id: "run-1",
    ir_hash: "sha256:x",
    status,
    error,
    events: [],
    result: {
      ir_hash: "sha256:x",
      routes: {},
      stages: [{ outputs } as never],
      results: [],
    },
  };
}

describe("which workflows are simulations", () => {
  it("finds a solver node, also inside a composite", () => {
    expect(hasSimulationNode(graph("lbm_flow"))).toBe(true);
    expect(hasSimulationNode(graph("lbm_thermal_flow"))).toBe(true);
    expect(hasSimulationNode(graph("lbm_species"))).toBe(true);
    expect(hasSimulationNode(graph("field_metrics"))).toBe(true);
    expect(hasSimulationNode(graph("hadamard", "measure"))).toBe(false);
    expect(
      hasSimulationNode({
        nodes: [
          {
            type: "composite",
            params: { graph: { nodes: [{ type: "lbm_species" }] } },
          },
        ],
      }),
    ).toBe(true);
    expect(hasSimulationNode(null)).toBe(false);
  });
});

describe("where a finished run opens", () => {
  it("opens nothing for other workflows, cancelled or blocked runs", () => {
    expect(autoOpenTarget(record("succeeded"), false)).toBeNull();
    expect(autoOpenTarget(record("cancelled"), true)).toBeNull();
    expect(autoOpenTarget(record("blocked"), true)).toBeNull();
    expect(autoOpenTarget(record("running"), true)).toBeNull();
  });

  it("opens the Simulation window when frames were stored", () => {
    const t = autoOpenTarget(
      record("succeeded", { "flow.field_ref": ref() }),
      true,
    );
    expect(t).toMatchObject({
      kind: "simulation",
      outcome: "succeeded",
      sim: { runId: "run-1", node: "flow", title: "flow · simulation" },
    });
  });

  it("opens Results when no frames were stored (a heater sweep)", () => {
    const t = autoOpenTarget(
      record("succeeded", { "flow.field_ref": ref({ stored: false }) }),
      true,
    );
    expect(t).toMatchObject({ kind: "results", outcome: "succeeded" });
  });

  it("a failed run opens Results with its error", () => {
    const t = autoOpenTarget(record("failed", {}, "out of memory"), true);
    expect(t).toMatchObject({ kind: "results", outcome: "failed" });
    expect(t?.message).toBe("Simulation failed: out of memory");
    if (t) expect(finishedLabel(t)).toBe("Simulation failed");
  });

  it("a diverged run with frames opens the window on the diverged set", () => {
    const t = autoOpenTarget(
      record(
        "failed",
        {
          "other.field_ref": ref(),
          "flow.field_ref": ref({
            diverged: { step: 840, field: "ux", cell: [0, 1, 2], message: "" },
          }),
        },
        "diverged",
      ),
      true,
    );
    expect(t).toMatchObject({
      kind: "simulation",
      outcome: "diverged",
      sim: { node: "flow" },
    });
    expect(t?.message).toContain("at step 840");
    if (t) expect(finishedLabel(t)).toBe("Simulation diverged");
  });
});

describe("taking focus", () => {
  afterEach(() => {
    document.body.innerHTML = "";
  });
  it("only where the person still is, with no dialog or menu open", () => {
    expect(mayTakeFocus("Build:flow", "Build:flow")).toBe(true);
    expect(mayTakeFocus("Build:flow", "History:flow")).toBe(false);
    document.body.innerHTML = '<div role="dialog"></div>';
    expect(mayTakeFocus("Build:flow", "Build:flow")).toBe(false);
    document.body.innerHTML = '<div role="menu"></div>';
    expect(mayTakeFocus("Build:flow", "Build:flow")).toBe(false);
  });
  it("not while the tab is in the background", () => {
    const spy = vi
      .spyOn(document, "visibilityState", "get")
      .mockReturnValue("hidden");
    expect(mayTakeFocus("Run:flow", "Run:flow")).toBe(false);
    spy.mockRestore();
  });
});

// -- the hook ---------------------------------------------------------------------------------------

type Props = {
  state: Pick<RunState, "status" | "record">;
  graph: QStudioGraph;
  place: string;
  inline?: boolean;
  onShowResults: () => void;
};

let shown: ReturnType<typeof useSimulationTarget> = null;
function Probe(p: Props) {
  useSimulationAutoOpen({
    state: p.state,
    graph: p.graph,
    place: p.place,
    inlineResults: !!p.inline,
    onShowResults: p.onShowResults,
  });
  shown = useSimulationTarget();
  return null;
}

function harness(initial: Omit<Props, "onShowResults">) {
  const onShowResults = vi.fn();
  let props: Props = { ...initial, onShowResults };
  const view = render(
    <NoticeHost>
      <Probe {...props} />
    </NoticeHost>,
  );
  const update = (patch: Partial<Props>) => {
    props = { ...props, ...patch };
    view.rerender(
      <NoticeHost>
        <Probe {...props} />
      </NoticeHost>,
    );
  };
  /** Run from idle to this finished record. */
  const finish = (rec: RunRecord, during?: Partial<Props>) => {
    update({ state: { status: "checking", record: null } });
    update({ state: { status: "running", record: null }, ...during });
    act(() => update({ state: { status: rec.status, record: rec } }));
  };
  return { update, finish, onShowResults };
}

describe("useSimulationAutoOpen", () => {
  afterEach(() => {
    cleanup();
    act(() => closeSimulation());
    document.body.innerHTML = "";
  });
  const idle = { status: "idle", record: null } as const;

  it("opens the Simulation window for a run with frames, with a polite note", () => {
    const h = harness({
      state: idle,
      graph: graph("lbm_flow"),
      place: "Build:flow",
    });
    h.finish(record("succeeded", { "flow.field_ref": ref() }));
    expect(shown).toMatchObject({ runId: "run-1", node: "flow" });
    expect(shown?.note).toBe("Simulation finished: its frames are open");
    expect(h.onShowResults).not.toHaveBeenCalled();
  });

  it("opens Results (and says so) when there are no frames", () => {
    const h = harness({
      state: idle,
      graph: graph("field_metrics"),
      place: "Run:flow",
    });
    h.finish(record("failed", {}, "boom"));
    expect(h.onShowResults).toHaveBeenCalledTimes(1);
    expect(screen.getByRole("status").textContent).toContain(
      "Simulation failed: boom",
    );
    expect(shown).toBeNull();
  });

  it("leaves other workflows alone", () => {
    const h = harness({
      state: idle,
      graph: graph("hadamard"),
      place: "Build:flow",
    });
    h.finish(record("succeeded", { "flow.field_ref": ref() }));
    expect(shown).toBeNull();
    expect(h.onShowResults).not.toHaveBeenCalled();
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("offers a notice instead when the person moved to another view", () => {
    const h = harness({
      state: idle,
      graph: graph("lbm_flow"),
      place: "Build:flow",
    });
    h.finish(record("succeeded", { "flow.field_ref": ref() }), {
      place: "History:flow",
    });
    expect(shown).toBeNull();
    const note = screen.getByRole("status");
    expect(note.textContent).toContain("Simulation finished");
    const button = screen.getByRole("button", { name: "Open results" });
    act(() => button.click());
    expect(shown).toMatchObject({ runId: "run-1", node: "flow" });
  });

  it("does not open over another dialog", () => {
    const h = harness({
      state: idle,
      graph: graph("lbm_flow"),
      place: "Build:flow",
    });
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    document.body.appendChild(dialog);
    h.finish(record("succeeded", {}));
    expect(h.onShowResults).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: "Open results" })).toBeTruthy();
  });

  it("a notebook cell keeps its output in place, but frames still open", () => {
    const h = harness({
      state: idle,
      graph: graph("lbm_flow"),
      place: "Build:code",
      inline: true,
    });
    h.finish(record("succeeded", {}));
    expect(h.onShowResults).not.toHaveBeenCalled();
    expect(screen.getByRole("status").textContent).toContain(
      "in the cell's output",
    );
    h.finish({
      ...record("succeeded", { "flow.field_ref": ref() }),
      id: "run-2",
    });
    expect(shown).toMatchObject({ runId: "run-2" });
  });

  it("does nothing for a record it did not see start (opened from History)", () => {
    const h = harness({
      state: idle,
      graph: graph("lbm_flow"),
      place: "Build:flow",
    });
    act(() =>
      h.update({
        state: {
          status: "succeeded",
          record: record("succeeded", { "flow.field_ref": ref() }),
        },
      }),
    );
    expect(shown).toBeNull();
  });
});
