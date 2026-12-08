import { cn } from "@/lib/cn";

/** An Evaluate node's metrics (classification or regression), optionally with a baseline. */
export type Metrics = {
  task: "classification" | "regression";
  split?: string;
  model?: string;
  rows: number;
  accuracy?: number;
  precision_macro?: number;
  recall_macro?: number;
  f1_macro?: number;
  auc?: number | null;
  mse?: number;
  mae?: number;
  r2?: number | null;
  confusion_matrix?: { labels: string[]; matrix: number[][] };
  per_class?: {
    class: unknown;
    precision: number;
    recall: number;
    f1: number;
    support: number;
  }[];
  baseline?: Metrics;
  comparison?: {
    metric: string;
    quantum: number;
    classical: number;
    winner: "quantum" | "classical" | "tie";
    note: string;
  };
};

export const isMetrics = (v: unknown): v is Metrics =>
  !!v &&
  typeof v === "object" &&
  ((v as Metrics).task === "classification" ||
    (v as Metrics).task === "regression") &&
  typeof (v as Metrics).rows === "number";

export type ModelValue = {
  type: string;
  n?: number;
  classes?: unknown[] | null;
  features?: string[];
  strategy?: string;
  thetas?: number[][];
  theta?: number[];
  estimator?: string;
  target_range?: [number, number];
  decision?: string;
};

const MODEL_TYPES = new Set([
  "vqc",
  "qnn_regressor",
  "qsvm",
  "hybrid_head",
  "classical_baseline",
]);
export const isModel = (v: unknown): v is ModelValue =>
  !!v &&
  typeof v === "object" &&
  MODEL_TYPES.has(String((v as ModelValue).type));

export type Predictions = {
  split: string;
  rows: number;
  labels?: unknown[];
  scores?: number[][];
  classes?: unknown[];
  values?: number[];
};
export const isPredictions = (v: unknown): v is Predictions =>
  !!v &&
  typeof v === "object" &&
  typeof (v as Predictions).split === "string" &&
  typeof (v as Predictions).rows === "number" &&
  ("labels" in (v as object) || "values" in (v as object));

const pct = (v?: number | null) =>
  v === undefined || v === null ? "–" : `${(v * 100).toFixed(1)}%`;
const num = (v?: number | null) =>
  v === undefined || v === null
    ? "–"
    : Math.abs(v) >= 1e4 || (v !== 0 && Math.abs(v) < 1e-3)
      ? v.toExponential(3)
      : Number(v.toPrecision(5)).toString();

function Tile({
  label,
  value,
  hint,
}: { label: string; value: string; hint?: string }) {
  return (
    <div className="min-w-0 rounded-lg bg-background/60 px-3 py-2" title={hint}>
      <div className="text-[11px] text-faint">{label}</div>
      <div className="truncate pt-0.5 font-mono text-[15px] text-foreground">
        {value}
      </div>
    </div>
  );
}

/** Real metrics on a held-out split, the confusion matrix, and the honest comparison with a baseline. */
export function MetricsView({ m }: { m: Metrics }) {
  const cm = m.confusion_matrix;
  const peak = cm ? Math.max(1, ...cm.matrix.flat()) : 1;
  return (
    <div className="flex flex-col gap-3">
      <p className="text-[11.5px] text-faint">
        {m.model} on the {m.split ?? "test"} split · {m.rows} rows · predictions
        computed now, not estimated
      </p>
      {m.comparison ? (
        <p
          className={cn(
            "rounded-lg px-3 py-2 text-[12.5px]",
            m.comparison.winner === "quantum"
              ? "bg-port-qubits/10 text-foreground"
              : "bg-ink/[0.05] text-foreground",
          )}
        >
          {m.comparison.winner === "tie"
            ? "A tie"
            : m.comparison.winner === "quantum"
              ? "The quantum model does better"
              : "The classical baseline does better"}{" "}
          on {m.comparison.metric}: quantum {num(m.comparison.quantum)},
          classical ({m.baseline?.model}) {num(m.comparison.classical)},{" "}
          {m.comparison.note}.
        </p>
      ) : null}
      {m.task === "classification" ? (
        <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
          <Tile label="accuracy" value={pct(m.accuracy)} />
          <Tile label="F1 (macro)" value={num(m.f1_macro)} />
          <Tile
            label="precision / recall"
            value={`${num(m.precision_macro)} / ${num(m.recall_macro)}`}
            hint="macro averages over the classes"
          />
          <Tile
            label="ROC AUC"
            value={num(m.auc)}
            hint={
              m.auc === null
                ? "needs both classes in the split"
                : "mean over the classes (one-vs-rest)"
            }
          />
        </div>
      ) : (
        <div className="grid grid-cols-3 gap-2">
          <Tile label="MSE" value={num(m.mse)} />
          <Tile label="MAE" value={num(m.mae)} />
          <Tile label="R²" value={num(m.r2)} />
        </div>
      )}
      {cm ? (
        <div className="flex flex-col gap-1">
          <span className="text-[11px] text-faint">
            Confusion matrix (rows: true class · columns: predicted)
          </span>
          <table className="w-fit border-separate border-spacing-[2px] font-mono text-[11.5px]">
            <thead>
              <tr>
                <th />
                {cm.labels.map((l) => (
                  <th key={l} className="px-2 font-normal text-faint">
                    {l}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {cm.matrix.map((row, i) => (
                <tr key={cm.labels[i]}>
                  <th className="pr-2 text-right font-normal text-faint">
                    {cm.labels[i]}
                  </th>
                  {row.map((v, j) => (
                    <td
                      key={cm.labels[j]}
                      className={cn(
                        "h-8 min-w-[2.5rem] rounded px-2 text-center",
                        i === j ? "text-foreground" : "text-muted-foreground",
                      )}
                      style={{
                        background: `hsl(var(--port-qubits) / ${0.08 + (v / peak) * 0.55})`,
                      }}
                    >
                      {v}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {m.per_class && m.per_class.length > 1 ? (
        <table className="w-fit font-mono text-[11.5px]">
          <thead>
            <tr className="text-left text-faint">
              <th className="pr-4 font-normal">class</th>
              <th className="pr-4 text-right font-normal">precision</th>
              <th className="pr-4 text-right font-normal">recall</th>
              <th className="pr-4 text-right font-normal">F1</th>
              <th className="text-right font-normal">support</th>
            </tr>
          </thead>
          <tbody>
            {m.per_class.map((r) => (
              <tr key={String(r.class)} className="text-muted-foreground">
                <td className="pr-4 text-foreground">{String(r.class)}</td>
                <td className="pr-4 text-right">{num(r.precision)}</td>
                <td className="pr-4 text-right">{num(r.recall)}</td>
                <td className="pr-4 text-right">{num(r.f1)}</td>
                <td className="text-right">{r.support}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : null}
      <p className="text-[11px] text-faint">
        The ROC curves, confusion matrix plot and (if asked for) decision
        boundary are saved as artifacts.
      </p>
    </div>
  );
}

const MODEL_LABEL: Record<string, string> = {
  vqc: "Variational classifier",
  qnn_regressor: "QNN regressor",
  qsvm: "QSVM (quantum kernel)",
  hybrid_head: "Hybrid head",
  classical_baseline: "Classical baseline",
};

/** A trained model at a glance; the full model is an artifact (reload, export, deploy). */
export function ModelView({ m }: { m: ModelValue }) {
  const params = m.thetas
    ? m.thetas.reduce((a, t) => a + t.length, 0)
    : m.theta?.length;
  return (
    <div className="flex flex-col gap-2">
      <div className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        <Tile label="model" value={MODEL_LABEL[m.type] ?? m.type} />
        <Tile
          label={m.estimator ? "estimator" : "qubits"}
          value={m.estimator ?? String(m.n ?? "–")}
        />
        <Tile
          label={m.classes ? "classes" : "target range"}
          value={
            m.classes
              ? String(m.classes.length)
              : m.target_range
                ? `${num(m.target_range[0])} … ${num(m.target_range[1])}`
                : "–"
          }
        />
        <Tile
          label="trained parameters"
          value={params !== undefined ? String(params) : "–"}
        />
      </div>
      {m.features?.length ? (
        <p className="font-mono text-[11px] text-faint">
          features: {m.features.slice(0, 12).join(", ")}
          {m.features.length > 12 ? ", …" : ""}
        </p>
      ) : null}
      {m.decision ? (
        <p className="text-[11.5px] text-muted-foreground">{m.decision}</p>
      ) : null}
    </div>
  );
}

export function PredictionsView({ p }: { p: Predictions }) {
  const rows = p.labels ?? p.values ?? [];
  return (
    <div className="flex flex-col gap-2">
      <p className="text-[11.5px] text-faint">
        {p.rows} predictions on the {p.split} split
        {rows.length > 50 ? " (first 50 shown)" : ""}
      </p>
      <table className="w-fit font-mono text-[11.5px]">
        <thead>
          <tr className="text-left text-faint">
            <th className="pr-4 font-normal">#</th>
            <th className="pr-4 font-normal">{p.labels ? "label" : "value"}</th>
            {p.classes?.map((c) => (
              <th key={String(c)} className="pr-3 text-right font-normal">
                P({String(c)})
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.slice(0, 50).map((v, i) => (
            // biome-ignore lint/suspicious/noArrayIndexKey: a prediction's key is its row
            <tr key={i} className="text-muted-foreground">
              <td className="pr-4 text-faint">{i}</td>
              <td className="pr-4 text-foreground">
                {typeof v === "number" ? num(v) : String(v)}
              </td>
              {p.scores?.[i]?.map((s, j) => (
                <td key={String(p.classes?.[j])} className="pr-3 text-right">
                  {s.toFixed(3)}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
