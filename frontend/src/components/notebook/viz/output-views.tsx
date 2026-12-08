import { type LogFix, LogView } from "@/components/notebook/log-view";
import { CircuitView } from "@/components/notebook/viz/circuit-view";
import { CountsChart, Segmented } from "@/components/notebook/viz/counts-chart";
import { LineChart, ParamBars } from "@/components/notebook/viz/line-chart";
import {
  type Metrics,
  MetricsView,
  type ModelValue,
  ModelView,
  type Predictions,
  PredictionsView,
  isMetrics,
  isModel,
  isPredictions,
} from "@/components/notebook/viz/qml-views";
import { StateView } from "@/components/notebook/viz/state-view";
import { SimulationLaunch } from "@/components/simulation/simulation-launch";
import {
  ScenarioPreview,
  isScenarioRecord,
} from "@/components/scenario/scenario-preview";
import type { ScenarioRecord } from "@/lib/scenario/model";
import {
  type StepStats,
  StepStatsView,
  type TableDescriptor,
  TableView,
  isStepStats,
  isTable,
} from "@/components/notebook/viz/table-view";
import {
  formatValue,
  isCounts,
} from "@/components/workflow/workflow-live-results-view";
import type { RunEvent } from "@/lib/api/client";
import type { Op } from "@/lib/circuit-model";
import type { CellOutput } from "@/lib/notebook/run-state";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { type FieldRef, isFieldRef } from "@/lib/simulation";
import { useState } from "react";

/** What a value looks like, and so how it is drawn. */
export type Detected =
  | { view: "simulation"; ref: FieldRef }
  | { view: "scenario"; record: ScenarioRecord }
  | { view: "table"; table: TableDescriptor }
  | { view: "step"; stats: StepStats }
  | { view: "metrics"; metrics: Metrics }
  | { view: "model"; model: ModelValue }
  | { view: "predictions"; predictions: Predictions }
  | { view: "counts"; counts: Record<string, number> }
  | { view: "training"; history: number[]; scalars: [string, unknown][] }
  | { view: "params"; values: number[] }
  | { view: "bitstrings"; values: string[] }
  | { view: "scalars"; scalars: [string, unknown][] }
  | { view: "value"; value: unknown }
  | { view: "json"; value: unknown };

const isNumbers = (v: unknown): v is number[] =>
  Array.isArray(v) &&
  v.length > 0 &&
  v.every((x) => typeof x === "number" && Number.isFinite(x));

/** Detected from the value itself (and its port kind, when known). */
export function detect(value: unknown, kind = ""): Detected {
  // A solver's stored fields (qstudio.field-ref/v1): played in the Simulation window.
  if (isFieldRef(value)) return { view: "simulation", ref: value };
  // A scenario record (Phase 2.0 M6): drawn with the builder's tiles.
  if (isScenarioRecord(value)) return { view: "scenario", record: value };
  if (isTable(value)) return { view: "table", table: value };
  if (isStepStats(value)) return { view: "step", stats: value };
  if (isMetrics(value)) return { view: "metrics", metrics: value };
  if (isModel(value)) return { view: "model", model: value };
  if (isPredictions(value)) return { view: "predictions", predictions: value };
  if (isCounts(value) && Object.keys(value).length)
    return { view: "counts", counts: value };
  if (value && typeof value === "object" && !Array.isArray(value)) {
    const record = value as Record<string, unknown>;
    if (isNumbers(record.history) && record.history.length > 1) {
      const scalars = Object.entries(record).filter(
        ([k, v]) => k !== "history" && (typeof v !== "object" || v === null),
      );
      return { view: "training", history: record.history, scalars };
    }
    if (
      isNumbers(record.values) &&
      (kind === "Params" || Object.keys(record).length <= 2)
    )
      return { view: "params", values: record.values };
    const scalars = Object.entries(record).filter(
      ([, v]) => typeof v !== "object" || v === null,
    );
    if (scalars.length && scalars.length === Object.keys(record).length)
      return { view: "scalars", scalars };
    return { view: "json", value };
  }
  if (isNumbers(value) && (kind === "Params" || value.length > 1))
    return { view: "params", values: value };
  if (Array.isArray(value) && value.every((x) => typeof x === "string"))
    return { view: "bitstrings", values: value as string[] };
  if (typeof value !== "object" || value === null)
    return { view: "value", value };
  return { view: "json", value };
}

type Tab = "results" | "state" | "circuit";

/**
 * A cell's output, drawn by what it is: counts as an interactive histogram,
 * training as a curve, parameters as bars, values as tiles. State and
 * Circuit tabs show the exact state after the node and its gate diagram.
 */
export function OutputViews({
  outputs,
  from,
  messages,
  graph,
  path,
  stage,
  quantum,
  ownCircuit,
  portKind,
  onArtifacts,
  fixFor,
  runId,
}: {
  outputs: CellOutput[];
  /** Outputs belong to another node of the stage (e.g. the Measure after it). */
  from?: string;
  messages: RunEvent[];
  graph: QStudioGraph;
  path: string;
  stage?: string;
  /** The node acts on qubits: State and Circuit apply. */
  quantum: boolean;
  ownCircuit?: { ops: Op[]; numQubits: number };
  portKind: (port: string) => string;
  /** Open what this run saved for the node (its artifacts). */
  onArtifacts?: () => void;
  /** The action that fixes a warning or error line, when there is one. */
  fixFor?: (m: RunEvent) => LogFix | null;
  /** The run these outputs came from (opens stored simulations). */
  runId?: string;
}) {
  const [tab, setTab] = useState<Tab>("results");
  const tabs: (readonly [Tab, string])[] = [
    ["results", "Results"],
    ...(quantum
      ? ([
          ["state", "State"],
          ["circuit", "Circuit"],
        ] as const)
      : []),
  ];
  return (
    <div className="flex flex-col gap-3">
      {tabs.length > 1 ? (
        <Segmented
          value={tab}
          options={tabs}
          onChange={setTab}
          label="Output view"
        />
      ) : null}
      {tab === "results" ? (
        <div className="flex flex-col gap-5">
          {from ? (
            <p className="text-[11.5px] text-faint">
              Measured by {from}, in the same stage.
            </p>
          ) : null}
          {outputs.length === 0 ? (
            <p className="text-caption text-muted-foreground">
              This node ran as part of its stage; it has no outputs of its own.
              {quantum ? " Open State to see the qubits right after it." : ""}
            </p>
          ) : null}
          {outputs.map((o) => (
            <OutputBlock
              key={`${o.stage}:${o.port}`}
              output={o}
              kind={portKind(o.port)}
              runId={runId}
              node={path}
            />
          ))}
          {onArtifacts && outputs.length ? (
            <button
              type="button"
              onClick={onArtifacts}
              className="w-fit text-[11.5px] text-faint underline-offset-2 hover:text-foreground hover:underline"
            >
              Saved as artifacts · open
            </button>
          ) : null}
          <LogView messages={messages} fixFor={fixFor} />
        </div>
      ) : tab === "state" ? (
        <StateView graph={graph} path={path} stage={stage} />
      ) : (
        <CircuitView graph={graph} path={path} own={ownCircuit} />
      )}
    </div>
  );
}

function OutputBlock({
  output,
  kind,
  runId,
  node,
}: {
  output: CellOutput;
  kind: string;
  runId?: string;
  node?: string;
}) {
  const d = detect(output.value, kind);
  const title = output.port.replaceAll("_", " ");
  return (
    <section className="flex flex-col gap-2">
      <h4 className="flex items-baseline gap-2 text-[12.5px] font-semibold text-foreground">
        {title}
        <span className="font-mono text-[10.5px] font-normal text-faint">
          {kind ? `${kind} · ` : ""}stage {output.stage}
          {output.cached ? " · reused" : ""}
        </span>
      </h4>
      {d.view === "simulation" ? (
        d.ref.stored ? (
          <SimulationLaunch runId={runId} node={node} summary={d.ref} />
        ) : (
          <p className="text-caption text-muted-foreground">
            Fields not stored: {d.ref.reason ?? "no reason given"}.
          </p>
        )
      ) : d.view === "scenario" ? (
        <ScenarioPreview record={d.record} />
      ) : d.view === "table" ? (
        <TableView table={d.table} />
      ) : d.view === "step" ? (
        <StepStatsView stats={d.stats} />
      ) : d.view === "metrics" ? (
        <MetricsView m={d.metrics} />
      ) : d.view === "model" ? (
        <ModelView m={d.model} />
      ) : d.view === "predictions" ? (
        <PredictionsView p={d.predictions} />
      ) : d.view === "counts" ? (
        <CountsChart counts={d.counts} label={title} />
      ) : d.view === "training" ? (
        <>
          <Tiles scalars={d.scalars} />
          <LineChart values={d.history} label={title} />
        </>
      ) : d.view === "params" ? (
        <ParamBars values={d.values} label={title} />
      ) : d.view === "bitstrings" ? (
        <div className="flex flex-wrap gap-1.5">
          {d.values.length ? (
            d.values.map((b) => (
              <span
                key={b}
                className="rounded-md bg-background/60 px-2 py-0.5 font-mono text-[12px] text-foreground"
              >
                {b}
              </span>
            ))
          ) : (
            <span className="text-caption text-faint">none</span>
          )}
        </div>
      ) : d.view === "scalars" ? (
        <Tiles scalars={d.scalars} />
      ) : d.view === "value" ? (
        <div className="font-mono text-[18px] text-foreground">
          {formatValue(d.value)}
        </div>
      ) : (
        <pre className="custom-scroll max-h-64 overflow-auto rounded-lg bg-background/60 p-3 font-mono text-caption text-foreground">
          {JSON.stringify(d.value, null, 2)}
        </pre>
      )}
    </section>
  );
}

function Tiles({ scalars }: { scalars: [string, unknown][] }) {
  if (!scalars.length) return null;
  return (
    <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
      {scalars.map(([k, v]) => (
        <div key={k} className="min-w-0 rounded-lg bg-background/60 px-3 py-2">
          <div className="text-[11px] text-faint">{k.replaceAll("_", " ")}</div>
          <div
            className="truncate pt-0.5 font-mono text-[15px] text-foreground"
            title={String(v)}
          >
            {formatValue(v)}
          </div>
        </div>
      ))}
    </div>
  );
}
