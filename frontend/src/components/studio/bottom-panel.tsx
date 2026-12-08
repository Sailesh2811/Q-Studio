import { useContributions } from "@/lib/contributions";
import { clearOutput, useOutput } from "@/lib/output";
import { followServerLog } from "@/lib/server-log";
import { useProblems } from "@/lib/problems";
import { cn } from "@/lib/cn";
import { X } from "lucide-react";
import { type ReactNode, useEffect, useLayoutEffect, useRef, useState } from "react";

/**
 * The bottom panel (View → Bottom panel, Ctrl+J): hidden until asked for. Its tabs are contributions to the
 * "panel" slot; the core adds Output. Extensions add theirs from M3 (a Problems tab among them).
 */
export function BottomPanel({ onClose }: { onClose: () => void }) {
  const tabs = useContributions("panel");
  const [active, setActive] = useState<string | null>(null);
  const current = tabs.find((t) => t.id === active) ?? tabs[0];
  useEffect(() => {
    if (active && !tabs.some((t) => t.id === active)) setActive(null);
  }, [tabs, active]);
  return (
    <section
      aria-label="Bottom panel"
      className="flex h-[220px] shrink-0 flex-col border-t border-divider bg-background"
    >
      <div role="tablist" className="flex h-8 items-center gap-1 px-2">
        {tabs.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            aria-selected={t === current}
            onClick={() => setActive(t.id)}
            className={cn(
              "h-6 rounded-md px-2 text-[12px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
              t === current
                ? "bg-tab-active text-foreground"
                : "text-muted-foreground hover:text-foreground",
            )}
          >
            {t.label}
          </button>
        ))}
        <button
          type="button"
          aria-label="Close the bottom panel"
          onClick={onClose}
          className="ml-auto flex h-6 w-6 items-center justify-center rounded text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      <div role="tabpanel" className="min-h-0 flex-1 overflow-auto px-3 pb-2">
        {current?.render ? (current.render() as ReactNode) : null}
      </div>
    </section>
  );
}

/** The Output tab: every channel's lines, the newest at the bottom. */
export function OutputView() {
  const { channels, version } = useOutput();
  const [channel, setChannel] = useState<string | null>(null);
  const box = useRef<HTMLPreElement>(null);
  const pinned = useRef(true);
  // Follow new lines while the view is at the bottom; scrolling up stops following until back down.
  // biome-ignore lint/correctness/useExhaustiveDependencies: version says a line arrived
  useLayoutEffect(() => {
    const el = box.current;
    if (el && pinned.current) el.scrollTop = el.scrollHeight;
  }, [version, channel]);
  // The server's lines arrive while this tab is shown (the server keeps its last 2000 in the meantime).
  useEffect(() => followServerLog(), []);
  const names = [...channels.keys()].sort();
  const shown = channel && channels.has(channel) ? channel : (names[0] ?? null);
  if (!shown)
    return (
      <p className="pt-2 text-[12px] text-muted-foreground">
        Reading the server's log…
      </p>
    );
  return (
    <div className="flex h-full flex-col gap-1">
      <div className="flex items-center gap-2 pt-1">
        <label className="sr-only" htmlFor="output-channel">
          Channel
        </label>
        <select
          id="output-channel"
          value={shown}
          onChange={(e) => setChannel(e.target.value)}
          className="h-6 rounded bg-panel px-1.5 text-[12px] text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          {names.map((n) => (
            <option key={n} value={n}>
              {n}
            </option>
          ))}
        </select>
        <button
          type="button"
          onClick={() => clearOutput(shown)}
          className="text-[12px] text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          Clear
        </button>
      </div>
      <pre
        ref={box}
        onScroll={(e) => {
          const el = e.currentTarget;
          pinned.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
        }}
        aria-live="polite"
        className="min-h-0 flex-1 overflow-auto whitespace-pre-wrap font-mono text-[12px] leading-[18px] text-muted-foreground"
      >
        {(channels.get(shown) ?? []).map((l, i) => (
          <span
            // biome-ignore lint/suspicious/noArrayIndexKey: lines are append-only
            key={i}
            className={cn(
              "block",
              l.level === "error" && "text-status-error",
              l.level === "warn" && "text-status-warn",
            )}
          >
            {new Date(l.t).toLocaleTimeString()} {l.text}
          </span>
        ))}
      </pre>
    </div>
  );
}

/** The Problems tab: what extensions reported (problems.set), newest set per extension. */
export function ProblemsView() {
  const problems = useProblems();
  if (!problems.length)
    return <p className="pt-2 text-[12px] text-muted-foreground">No problems reported.</p>;
  return (
    <ul className="flex flex-col gap-0.5 pt-1 text-[12px]">
      {problems.map((p, i) => (
        // biome-ignore lint/suspicious/noArrayIndexKey: replaced as a whole per extension
        <li key={i} className="flex gap-2">
          <span
            className={cn(
              "w-14 shrink-0",
              p.severity === "error" ? "text-status-error" : p.severity === "warning" ? "text-status-warn" : "text-muted-foreground",
            )}
          >
            {p.severity}
          </span>
          <span className="min-w-0 flex-1 text-foreground">{p.message}</span>
          <span className="shrink-0 text-faint">
            {p.source ? `${p.source} · ` : ""}
            {p.extension}
          </span>
        </li>
      ))}
    </ul>
  );
}
