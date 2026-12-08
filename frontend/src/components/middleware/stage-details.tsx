import { OBSERVE_ONLY } from "@/components/workflow/stage-stepper";
import type { CheckItem, RunRecord } from "@/lib/api/client";
import { StageIcon } from "@/components/workflow/checks-report";

/**
 * What each stage found (Phase 2.3): tiers 1–4 with the exact node, field,
 * expected and actual value; the error-control recipe; the predicted fidelity
 * with its band and assumption; and, after the run, raw vs readout-mitigated
 * distributions. Nothing here is a claim the server did not make.
 */

type Item = CheckItem & {
  tier?: number;
  field?: string;
  expected?: unknown;
  actual?: unknown;
  table?: Record<string, unknown>[];
  raw?: Record<string, number>;
  mitigated?: Record<string, number>;
  stddev?: Record<string, number> | null;
  interval?: { low: number | null; high: number | null; method: string };
  estimate?: { p_hat: number; assumption: string };
};

const STATE = {
  passed: "passed",
  warning: "warning",
  error: "failed",
  info: "skipped",
} as const;

function show(v: unknown): string {
  if (v === null || v === undefined) return "–";
  if (typeof v === "number")
    return Number.isInteger(v) ? String(v) : v.toPrecision(6);
  return typeof v === "string" ? v : JSON.stringify(v);
}

function ItemRow({
  item,
  onShowNode,
}: {
  item: Item;
  onShowNode?: (node: string) => void;
}) {
  const state = STATE[item.status as keyof typeof STATE] ?? "skipped";
  return (
    <li className="flex flex-col gap-1 text-caption" data-check={item.check}>
      <div className="flex items-start gap-2">
        <StageIcon state={state} className="mt-0.5" />
        {item.tier ? (
          <span className="shrink-0 rounded bg-muted px-1 font-mono text-[10px] text-muted-foreground">
            tier {item.tier}
          </span>
        ) : null}
        <span className="text-foreground">{item.message}</span>
        {item.node && onShowNode ? (
          <button
            type="button"
            className="ml-auto shrink-0 rounded px-1 text-[11px] text-muted-foreground underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2"
            onClick={() => onShowNode(String(item.node))}
          >
            Show {item.node}
          </button>
        ) : null}
      </div>
      {item.field && item.expected !== undefined ? (
        <p className="pl-6 font-mono text-[11px] text-muted-foreground">
          {item.field}: expected {show(item.expected)}, actual{" "}
          {show(item.actual)}
        </p>
      ) : null}
      {item.interval?.low != null ? (
        <p className="pl-6 text-[11px] text-muted-foreground" data-band>
          Estimated P̂ {item.estimate?.p_hat.toFixed(4)} (conservative); the
          exact fidelity on the calibration corpus lay in [
          {item.interval.low.toFixed(3)}, {item.interval.high?.toFixed(3)}]:{" "}
          {item.interval.method}. Assumption: {item.estimate?.assumption}.
        </p>
      ) : null}
      {item.raw && item.mitigated ? (
        <table className="ml-6 w-fit text-[11px]" data-mitigation>
          <caption className="sr-only">
            Raw and readout-mitigated probabilities
          </caption>
          <thead>
            <tr className="text-faint">
              <th className="pr-3 text-left font-normal">outcome</th>
              <th className="pr-3 text-right font-normal">raw</th>
              <th className="pr-3 text-right font-normal">mitigated</th>
              <th className="text-right font-normal">± (1σ)</th>
            </tr>
          </thead>
          <tbody className="font-mono">
            {Object.keys({ ...item.mitigated, ...item.raw })
              .slice(0, 8)
              .map((k) => (
                <tr key={k}>
                  <td className="pr-3">{k}</td>
                  <td className="pr-3 text-right">
                    {(item.raw?.[k] ?? 0).toFixed(4)}
                  </td>
                  <td className="pr-3 text-right">
                    {(item.mitigated?.[k] ?? 0).toFixed(4)}
                  </td>
                  <td className="text-right">
                    {item.stddev?.[k] != null ? item.stddev[k].toFixed(4) : "–"}
                  </td>
                </tr>
              ))}
          </tbody>
        </table>
      ) : null}
    </li>
  );
}

export function StageDetails({
  record,
  onShowNode,
}: {
  record: Pick<RunRecord, "middleware" | "middleware_post">;
  onShowNode?: (node: string) => void;
}) {
  const report = record.middleware;
  if (!report) return null;
  const post = record.middleware_post;
  const rows = report.stages
    .map((s) => ({
      ...s,
      items: (s.id === "s8_post" && post?.items
        ? post.items
        : s.items) as Item[],
      reason:
        s.id === "s8_post" && post?.status ? (post.reason ?? null) : s.reason,
    }))
    .filter((s) => s.items.length || s.summary || s.status !== "skipped");
  return (
    <div className="flex flex-col gap-2" data-stage-details>
      <p className="text-[11px] text-faint">
        {report.kind === "checked"
          ? "Checks on"
          : report.kind === "rerun"
            ? "Re-run of a recorded run"
            : "Checks off (skipped by user setting)"}
        {report.hardware ? " · real hardware" : ""} · policy{" "}
        <span className="font-mono">{report.policy.slice(0, 12)}</span>
      </p>
      {rows.map((s) => (
        <details
          key={s.id}
          className="rounded bg-panel-raised px-2 py-1"
          open={s.status === "failed"}
          data-stage-detail={s.id}
        >
          <summary className="cursor-pointer text-caption text-foreground focus-visible:outline focus-visible:outline-2">
            {s.title}
            <span className="ml-2 text-muted-foreground">
              {s.summary ?? s.reason ?? s.status}
            </span>
          </summary>
          {OBSERVE_ONLY[s.id] ? (
            <p
              className="mt-1 text-[11px] text-muted-foreground"
              data-observe-only
            >
              {OBSERVE_ONLY[s.id]}
            </p>
          ) : null}
          {s.reason && s.status !== "passed" ? (
            <p className="mt-1 text-[11px] text-muted-foreground">{s.reason}</p>
          ) : null}
          <ul className="mt-1 flex flex-col gap-1.5">
            {s.items.map((it, i) => (
              <ItemRow
                key={`${it.check}-${i}`}
                item={it}
                onShowNode={onShowNode}
              />
            ))}
          </ul>
        </details>
      ))}
    </div>
  );
}
