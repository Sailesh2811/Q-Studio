// @vitest-environment jsdom
import { ScenarioBuilder } from "@/components/scenario/scenario-builder";
import type { Catalog, Template, Validation } from "@/lib/scenario/api";
import { type ScenarioRecord, cellAt, fromRecord } from "@/lib/scenario/model";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const CATALOG: Catalog = {
  modules: ["flow", "thermal_flow", "species"],
  node_of: {
    flow: "lbm_flow",
    thermal_flow: "lbm_thermal_flow",
    species: "lbm_species",
  },
  block_types: {
    flow: ["solid", "inlet", "outlet", "moving_wall"],
    thermal_flow: ["solid", "heater", "cooler"],
    species: ["solid", "inlet", "outlet", "moving_wall", "emitter"],
  },
  block_properties: {
    solid: [],
    inlet: [
      {
        name: "velocity",
        kind: "velocity",
        unit: "m/s",
        units: ["m/s", "cm/s", "mm/s"],
      },
      { name: "direction", kind: "choice", options: ["+x", "-x", "+y", "-y"] },
    ],
    outlet: [],
    moving_wall: [],
    heater: [],
    cooler: [],
    emitter: [],
  },
  parameters: {
    flow: [
      { name: "Re", kind: "number" },
      { name: "max_steps", kind: "integer" },
    ],
    thermal_flow: [],
    species: [],
  },
  limits: {
    max_grid_cells: 262144,
    max_steps: 5000000,
    max_frames: 1000,
    grid: { min: 8, max: 1024 },
  },
  capabilities: { supported: {}, not_supported: [] },
};

const SMALL: ScenarioRecord = {
  module: "flow",
  grid: { nx: 10, ny: 8, length: { value: 0.1, unit: "m" } },
  map: {
    legend: { "#": { type: "solid" } },
    rows: [
      "##########",
      "#........#",
      "#........#",
      "#........#",
      "#........#",
      "#........#",
      "#........#",
      "##########",
    ],
  },
  parameters: { Re: 20, max_steps: 1000 },
};

const TEMPLATE: Template = {
  id: "box",
  title: "A box",
  statement: "",
  module: "flow",
  status: "experimental",
  scenario: { ...SMALL, parameters: { Re: 5, max_steps: 10 } },
};

function api(validation?: Partial<Validation>) {
  const ok: Validation = {
    valid: true,
    module: "flow",
    errors: [],
    warnings: [],
    guards: [
      {
        name: "mach",
        level: "ok",
        value: 0.087,
        limit: "<= 0.1",
        source: "chosen",
        reason: "",
        fix: "",
      },
    ],
    mapping: {
      rows: [
        {
          symbol: "tau",
          value: 0.56,
          unit: null,
          relation: "tau = 3 nu + 1/2",
          source: "L1",
        },
      ],
    },
    fields: [{ name: "ux", unit: "m/s" }],
    sha256: "x",
    node: "lbm_flow",
    ...validation,
  };
  return {
    catalog: vi.fn(async () => CATALOG),
    templates: vi.fn(async () => ({ templates: [TEMPLATE] })),
    validate: vi.fn(async () => ok),
    estimate: vi.fn(async () => ({
      kind: "estimate" as const,
      valid: true,
      cpu_seconds: 1.25,
      steps: 1000,
      cells: 80,
      steps_note: "an upper bound",
      basis: { seconds_per_cell_step: 1e-6, measured_on: "test" },
    })),
  };
}

afterEach(cleanup);

async function setup(
  opts: {
    validation?: Partial<Validation>;
    remote?: boolean;
    value?: ScenarioRecord;
  } = {},
) {
  const onChange = vi.fn();
  const a = api(opts.validation);
  render(
    <ScenarioBuilder
      value={opts.value ?? SMALL}
      onChange={onChange}
      api={a}
      remote={opts.remote ?? false}
      module="flow"
    />,
  );
  await waitFor(() => expect(a.catalog).toHaveBeenCalled());
  const grid = screen.getByTestId("scenario-grid");
  grid.focus();
  return { onChange, a, grid };
}

const announced = async (text: string | RegExp) =>
  waitFor(() =>
    expect(screen.getByTestId("builder-announcer").textContent).toMatch(text),
  );

const last = (fn: ReturnType<typeof vi.fn>) =>
  fn.mock.calls[fn.mock.calls.length - 1][0] as ScenarioRecord;

describe("the scenario builder", () => {
  it("places blocks from the keyboard and announces each action", async () => {
    const { onChange, grid } = await setup();
    fireEvent.keyDown(grid, { key: "2" }); // inlet
    await announced(/Inlet selected/);
    fireEvent.keyDown(grid, { key: "ArrowUp" });
    await announced("Column 0, row 1: wall (block #)");
    fireEvent.keyDown(grid, { key: "Enter" });
    await announced("Inlet placed at column 0, row 1");
    fireEvent.keyDown(grid, { key: "ArrowUp" });
    fireEvent.keyDown(grid, { key: " " });
    await waitFor(() => expect(onChange).toHaveBeenCalled());
    const rec = last(onChange);
    const s = fromRecord(rec);
    expect(cellAt(s, 0, 1)).toBe(cellAt(s, 0, 2)); // the same inlet block, extended
    const key = cellAt(s, 0, 1);
    expect(rec.map?.legend[key]).toMatchObject({
      type: "inlet",
      direction: "+x",
      velocity: { value: 0.01, unit: "m/s" },
    });
    expect(grid.getAttribute("data-cursor")).toBe("0,2");
  });

  it("undo, redo and erase", async () => {
    const { onChange, grid } = await setup();
    fireEvent.keyDown(grid, { key: "ArrowRight" });
    fireEvent.keyDown(grid, { key: "ArrowUp" });
    fireEvent.keyDown(grid, { key: "1" }); // wall
    fireEvent.keyDown(grid, { key: "Enter" });
    await waitFor(() =>
      expect(cellAt(fromRecord(last(onChange)), 1, 1)).toBe("#"),
    );
    fireEvent.keyDown(grid, { key: "z", ctrlKey: true });
    await announced("Undone");
    await waitFor(() =>
      expect(cellAt(fromRecord(last(onChange)), 1, 1)).toBe("."),
    );
    fireEvent.keyDown(grid, { key: "y", ctrlKey: true });
    await announced("Redone");
    await waitFor(() =>
      expect(cellAt(fromRecord(last(onChange)), 1, 1)).toBe("#"),
    );
    fireEvent.keyDown(grid, { key: "Delete" });
    await announced("Erased column 1, row 1");
    await waitFor(() =>
      expect(cellAt(fromRecord(last(onChange)), 1, 1)).toBe("."),
    );
    fireEvent.keyDown(grid, { key: "Z", ctrlKey: true, shiftKey: true }); // redo with nothing to redo
    await announced("Nothing to redo");
  });

  it("shows the geometry check at once, with the cells it is about", async () => {
    const { grid } = await setup();
    fireEvent.keyDown(grid, { key: "ArrowUp" }); // (0, 1): a wall cell of the left edge
    fireEvent.keyDown(grid, { key: "Delete" });
    await waitFor(() =>
      expect(screen.getByTestId("verdict").textContent).toMatch(
        /Refused: 1 problem/,
      ),
    );
    const list = screen.getByTestId("problems");
    expect(list.textContent).toMatch(/left edge has cells in no block/);
    expect(list.textContent).toMatch(/Fix: add a wall along the left edge/);
    expect(list.textContent).toMatch(/1 cell outlined/);
    fireEvent.keyDown(grid, { key: "z", ctrlKey: true });
    await waitFor(() => expect(screen.queryByTestId("problems")).toBeNull());
  });

  it("shows the server's guards: a refusal with its reason and fix", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      await setup({
        remote: true,
        validation: {
          valid: false,
          errors: [
            {
              code: "guard_refused",
              path: "guards.reynolds_supported",
              guard: "reynolds_supported",
              message: "Re = 5000 is not supported (laminar only).",
              fix: "lower Re to 1000 or less",
            },
          ],
        },
      });
      await act(async () => {
        vi.advanceTimersByTime(500);
      });
      await waitFor(() =>
        expect(screen.getByTestId("problems").textContent).toMatch(
          /reynolds_supported: Re = 5000 is not supported/,
        ),
      );
      expect(screen.getByTestId("problems").textContent).toMatch(
        /Fix: lower Re to 1000 or less/,
      );
      expect(screen.getByTestId("verdict").textContent).toMatch(/Refused/);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a valid scenario shows its mapping, guards and stored fields with units", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const { a } = await setup({ remote: true });
      await act(async () => {
        vi.advanceTimersByTime(500);
      });
      await waitFor(() =>
        expect(screen.getByTestId("mapping").textContent).toMatch(/tau = 0.56/),
      );
      expect(screen.getByTestId("mapping").textContent).toMatch(
        /stores ux \[m\/s\]/,
      );
      expect(screen.getByTestId("verdict").textContent).toMatch(
        /Valid: every guard passed/,
      );
      fireEvent.click(screen.getByRole("button", { name: "Estimate cost" }));
      await waitFor(() =>
        expect(screen.getByTestId("estimate").textContent).toMatch(
          /at most 1.25 CPU s for 1000 steps/,
        ),
      );
      expect(a.estimate).toHaveBeenCalled();
    } finally {
      vi.useRealTimers();
    }
  });

  it("edits a block's units in the inspector and loads a template (undoable)", async () => {
    const { onChange, grid } = await setup();
    fireEvent.keyDown(grid, { key: "2" });
    fireEvent.keyDown(grid, { key: "ArrowUp" });
    fireEvent.keyDown(grid, { key: "Enter" });
    const unit = await screen.findByLabelText("velocity unit");
    fireEvent.change(unit, { target: { value: "cm/s" } });
    await waitFor(() => {
      const rec = last(onChange);
      const key = cellAt(fromRecord(rec), 0, 1);
      expect(rec.map?.legend[key].velocity).toEqual({
        value: 0.01,
        unit: "cm/s",
      });
    });
    fireEvent.keyDown(grid, { key: "r" });
    await announced("Inlet direction +y");
    fireEvent.change(screen.getByLabelText("Start from a template"), {
      target: { value: "box" },
    });
    await announced(/Template A box loaded/);
    await waitFor(() =>
      expect(last(onChange).parameters).toEqual({ Re: 5, max_steps: 10 }),
    );
    fireEvent.keyDown(grid, { key: "z", ctrlKey: true });
    await waitFor(() =>
      expect(last(onChange).parameters).toEqual({ Re: 20, max_steps: 1000 }),
    );
  });

  it("B walls the open edges; Apply hands over the record", async () => {
    const onApply = vi.fn();
    const a = api();
    const empty: ScenarioRecord = {
      ...SMALL,
      map: { legend: {}, rows: Array.from({ length: 8 }, () => "..........") },
    };
    render(
      <ScenarioBuilder
        value={empty}
        onApply={onApply}
        api={a}
        remote={false}
      />,
    );
    const grid = screen.getByTestId("scenario-grid");
    fireEvent.keyDown(grid, { key: "b" });
    await announced("Walls placed along the open edges");
    fireEvent.click(screen.getByRole("button", { name: "Apply to node" }));
    const rec = onApply.mock.calls[0][0] as ScenarioRecord;
    expect(rec.map?.rows[0]).toBe("##########");
    expect(rec.map?.rows[4]).toBe("#........#");
  });
});

describe("opening, the notebook cell and the output view", () => {
  it("opening the builder writes nothing until an edit", async () => {
    const blocksForm: ScenarioRecord = {
      module: "flow",
      grid: { nx: 10, ny: 8, length: { value: 0.1, unit: "m" } },
      blocks: [{ type: "solid", rect: [0, 0, 9, 7] }],
      parameters: { Re: 20, max_steps: 10 },
    };
    const { onChange } = await setup({ value: blocksForm });
    await new Promise((r) => setTimeout(r, 50));
    expect(onChange).not.toHaveBeenCalled();
  });

  it("a scenario record is detected and drawn; the cell shows it and edits it", async () => {
    const { detect } = await import("@/components/notebook/viz/output-views");
    const { ScenarioPreview } = await import(
      "@/components/scenario/scenario-preview"
    );
    const { ScenarioCell } = await import(
      "@/components/scenario/scenario-cell"
    );
    expect(detect(SMALL).view).toBe("scenario");
    expect(detect({ module: "flow" }).view).not.toBe("scenario");
    render(<ScenarioPreview record={SMALL} />);
    expect(
      screen.getByRole("img", {
        name: "Scenario: flow, 10 by 8 cells, 1 blocks",
      }),
    ).toBeTruthy();
    cleanup();
    const onChange = vi.fn();
    render(<ScenarioCell module="flow" value={SMALL} onChange={onChange} />);
    expect(screen.getByTestId("scenario-preview")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Edit scenario" }));
    expect(screen.getByTestId("scenario-builder")).toBeTruthy();
    expect(screen.queryByTestId("scenario-preview")).toBeNull();
  });
});

describe("changing the module", () => {
  it("drops blocks the new module cannot use and resets the brush to a wall", async () => {
    const onChange = vi.fn();
    const a = api();
    render(
      <ScenarioBuilder
        value={SMALL}
        onChange={onChange}
        api={a}
        remote={false}
      />,
    );
    const grid = screen.getByTestId("scenario-grid");
    fireEvent.keyDown(grid, { key: "2" }); // inlet
    fireEvent.keyDown(grid, { key: "ArrowUp" });
    fireEvent.keyDown(grid, { key: "Enter" });
    await waitFor(() =>
      expect(
        Object.values(last(onChange).map?.legend ?? {}).some(
          (b) => b.type === "inlet",
        ),
      ).toBe(true),
    );
    fireEvent.change(screen.getByDisplayValue("flow"), {
      target: { value: "thermal_flow" },
    });
    await waitFor(() => expect(last(onChange).module).toBe("thermal_flow"));
    const rec = last(onChange);
    expect(Object.values(rec.map?.legend ?? {}).map((b) => b.type)).toEqual([
      "solid",
    ]);
    expect(cellAt(fromRecord(rec), 0, 1)).toBe(".");
    fireEvent.keyDown(grid, { key: "Enter" });
    await waitFor(() =>
      expect(cellAt(fromRecord(last(onChange)), 0, 1)).toBe("#"),
    );
  });
});
