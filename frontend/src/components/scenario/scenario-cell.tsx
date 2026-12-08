import { ScenarioBuilder } from "@/components/scenario/scenario-builder";
import { ScenarioPreview } from "@/components/scenario/scenario-preview";
import type { Module, ScenarioRecord } from "@/lib/scenario/model";
import { useState } from "react";

/**
 * A solver node's scenario in a notebook cell (PLAN.md §15, "a Scenario cell
 * type renders the builder in a cell"): the scenario drawn with the
 * builder's tiles, and the builder inline on "Edit". Every change is
 * committed to the node, so running the cell runs what is shown.
 */
export function ScenarioCell({
  module,
  value,
  onChange,
}: {
  module: Module;
  value: ScenarioRecord | null;
  onChange: (record: ScenarioRecord) => void;
}) {
  const [editing, setEditing] = useState(false);
  return (
    <div className="flex flex-col gap-2" data-testid="scenario-cell">
      <div className="flex items-center gap-2">
        <button
          type="button"
          aria-expanded={editing}
          onClick={() => setEditing((v) => !v)}
          className="h-7 rounded-md px-2 text-caption ring-1 ring-ink/10 hover:bg-tab-active"
        >
          {editing ? "Done" : value ? "Edit scenario" : "Build a scenario"}
        </button>
        <span className="text-[11px] text-faint">
          {value
            ? "Run the cell to simulate it; its frames open in the Simulation window."
            : "This solver has no scenario yet: build one, or set it in the code."}
        </span>
      </div>
      {editing ? (
        <ScenarioBuilder
          compact
          module={module}
          value={value}
          onChange={onChange}
        />
      ) : value ? (
        <ScenarioPreview record={value} maxWidth={360} />
      ) : null}
    </div>
  );
}
