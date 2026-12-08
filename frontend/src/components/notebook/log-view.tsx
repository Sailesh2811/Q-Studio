import type { RunEvent } from "@/lib/api/client";
import { type AnsiSegment, parseAnsi } from "@/lib/ansi";
import { cn } from "@/lib/cn";
import { AlertTriangle, CircleX, Clock } from "lucide-react";
import { useState } from "react";

/** Lines shown before "Show more" (the rest stay one click away). */
export const LOG_PREVIEW_LINES = 200;

/** An action that fixes what a line reports (e.g. Add secret, Show in Flow). */
export type LogFix = { label: string; run: () => void };

/**
 * A stage's log as it streams: text with its terminal colours (mapped to the
 * theme), optional timestamps, and long logs cut at LOG_PREVIEW_LINES with
 * "Show more". Warnings and errors carry an icon and a word, never colour
 * alone, plus the fix when there is one.
 */
export function LogView({
  messages,
  fixFor,
}: {
  messages: RunEvent[];
  fixFor?: (m: RunEvent) => LogFix | null;
}) {
  const [stamps, setStamps] = useState(false);
  const [all, setAll] = useState(false);
  const lines = messages.flatMap((m) =>
    (m.message ?? "")
      .split("\n")
      .map((text, i) => ({ m, text, first: i === 0 })),
  );
  const shown = all ? lines : lines.slice(0, LOG_PREVIEW_LINES);
  const hidden = lines.length - shown.length;
  if (!lines.length) return null;
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center gap-2">
        <button
          type="button"
          data-control="nb.output.timestamps"
          aria-pressed={stamps}
          onClick={() => setStamps((v) => !v)}
          className={cn(
            "flex items-center gap-1 rounded px-1 text-[11px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
            stamps ? "text-foreground" : "text-faint hover:text-foreground",
          )}
          title="Show the time of each line (seconds since the run started)"
        >
          <Clock className="h-3 w-3" aria-hidden="true" />
          Timestamps
        </button>
      </div>
      <ol className="flex flex-col font-mono text-[11.5px] leading-[1.45]">
        {shown.map(({ m, text, first }, i) => {
          const level =
            m.type === "error"
              ? "error"
              : m.type === "warning"
                ? "warning"
                : "log";
          const fix = first && level !== "log" ? fixFor?.(m) : null;
          return (
            <li
              // biome-ignore lint/suspicious/noArrayIndexKey: log lines have no id
              key={i}
              className={cn(
                "flex items-start gap-1.5 whitespace-pre-wrap break-words",
                level === "error" && "rounded bg-status-error/10 px-1",
                level === "warning" && "rounded bg-status-warn/10 px-1",
              )}
            >
              {stamps ? (
                <span className="w-14 shrink-0 text-right text-faint">
                  {first && m.t != null ? `${m.t.toFixed(2)}s` : ""}
                </span>
              ) : null}
              {first && level === "error" ? (
                <span className="flex shrink-0 items-center gap-1 font-sans font-medium text-status-error">
                  <CircleX className="h-3.5 w-3.5" aria-hidden="true" />
                  Error:
                </span>
              ) : first && level === "warning" ? (
                <span className="flex shrink-0 items-center gap-1 font-sans font-medium text-status-warn">
                  <AlertTriangle className="h-3.5 w-3.5" aria-hidden="true" />
                  Warning:
                </span>
              ) : null}
              <span
                className={cn(
                  "min-w-0",
                  level === "log" ? "text-muted-foreground" : "text-foreground",
                )}
              >
                {parseAnsi(text).map((seg, j) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: segments of one line
                  <Segment key={j} seg={seg} />
                ))}
              </span>
              {fix ? (
                <button
                  type="button"
                  data-control="nb.output.fix"
                  onClick={fix.run}
                  className="ml-auto shrink-0 rounded bg-panel px-1.5 font-sans text-[11px] font-medium text-foreground ring-1 ring-divider hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-ring"
                >
                  {fix.label}
                </button>
              ) : null}
            </li>
          );
        })}
      </ol>
      {hidden > 0 ? (
        <button
          type="button"
          data-control="nb.output.more"
          onClick={() => setAll(true)}
          className="w-fit text-[11.5px] text-faint underline-offset-2 hover:text-foreground hover:underline"
        >
          Show {hidden.toLocaleString()} more line{hidden === 1 ? "" : "s"}
        </button>
      ) : all && lines.length > LOG_PREVIEW_LINES ? (
        <button
          type="button"
          onClick={() => setAll(false)}
          className="w-fit text-[11.5px] text-faint underline-offset-2 hover:text-foreground hover:underline"
        >
          Show less
        </button>
      ) : null}
    </div>
  );
}

function Segment({ seg }: { seg: AnsiSegment }) {
  const style: React.CSSProperties = {};
  if (seg.fg !== undefined) style.color = `hsl(var(--ansi-${seg.fg}))`;
  if (seg.bg !== undefined)
    style.backgroundColor = `hsl(var(--ansi-${seg.bg}) / 0.25)`;
  return (
    <span
      style={style}
      className={cn(
        seg.bold && "font-semibold",
        seg.dim && "opacity-70",
        seg.italic && "italic",
        seg.underline && "underline",
      )}
    >
      {seg.text}
    </span>
  );
}
