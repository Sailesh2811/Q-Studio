import { cn } from "@/lib/cn";
import {
  type FindOptions,
  type Match,
  findAll,
  matcher,
  replace,
} from "@/lib/notebook/find";
import { useMemo, useState } from "react";

/** One searchable text: a cell's code, a Text cell, or a cell's output. */
export type Searchable = {
  scope: "code" | "text" | "outputs";
  /** Cell path (Text cells: "text:<id>"). */
  path: string;
  label: string;
  text: string;
};

export type ReplaceResult = {
  applied: number;
  refused: { label: string; reason: string }[];
};

const SCOPES: { id: Searchable["scope"]; label: string }[] = [
  { id: "code", label: "Code" },
  { id: "text", label: "Text" },
  { id: "outputs", label: "Outputs" },
];

/**
 * Find (and replace) across cells. Code and Text are edited through the
 * graph and notebook, as one undo step; a replacement that leaves a cell's
 * code unparsable is refused for that cell with the reason. Outputs are
 * searched, never edited.
 */
export function FindPanel({
  items,
  onJump,
  onReplace,
}: {
  items: Searchable[];
  onJump: (path: string) => void;
  /** Apply new texts (code is parsed back into the node; text is saved as is). */
  onReplace: (
    edits: { path: string; scope: "code" | "text"; text: string }[],
  ) => Promise<ReplaceResult>;
}) {
  const [opts, setOpts] = useState<FindOptions>({
    query: "",
    regex: false,
    matchCase: false,
    wholeWord: false,
  });
  const [scopes, setScopes] = useState<Set<Searchable["scope"]>>(
    () => new Set(["code", "text"]),
  );
  const [replacement, setReplacement] = useState("");
  const [busy, setBusy] = useState(false);
  const [report, setReport] = useState<string | null>(null);

  const re = useMemo(() => matcher(opts), [opts]);
  const results = useMemo(() => {
    if (!re || "error" in re) return [];
    return items
      .filter((it) => scopes.has(it.scope))
      .map((it) => ({ it, matches: findAll(it.text, re) }))
      .filter((r) => r.matches.length);
  }, [items, re, scopes]);
  const count = results.reduce((n, r) => n + r.matches.length, 0);

  const run = async (
    which: { it: Searchable; nth?: number }[],
  ): Promise<void> => {
    if (!re || "error" in re) return;
    const edits = which
      .filter(({ it }) => it.scope !== "outputs")
      .map(({ it, nth }) => ({
        path: it.path,
        scope: it.scope as "code" | "text",
        text: replace(it.text, re, replacement, nth),
      }));
    if (!edits.length) return;
    setBusy(true);
    try {
      const r = await onReplace(edits);
      setReport(
        `Replaced in ${r.applied} cell${r.applied === 1 ? "" : "s"}.${
          r.refused.length
            ? ` Not in ${r.refused.map((x) => `${x.label} (${x.reason})`).join("; ")}.`
            : ""
        }`,
      );
    } finally {
      setBusy(false);
    }
  };

  const toggle = (k: keyof Omit<FindOptions, "query">) =>
    setOpts((o) => ({ ...o, [k]: !o[k] }));

  return (
    <div className="flex flex-col gap-2 text-body-sm">
      <div className="flex flex-col gap-1">
        <input
          data-control="find.query"
          aria-label="Find"
          placeholder="Find"
          value={opts.query}
          onChange={(e) => setOpts((o) => ({ ...o, query: e.target.value }))}
          className="h-7 rounded bg-background px-2 text-foreground ring-1 ring-divider placeholder:text-faint focus-visible:outline-none focus-visible:ring-ring"
        />
        <input
          data-control="find.replacement"
          aria-label="Replace with"
          placeholder="Replace with"
          value={replacement}
          onChange={(e) => setReplacement(e.target.value)}
          className="h-7 rounded bg-background px-2 text-foreground ring-1 ring-divider placeholder:text-faint focus-visible:outline-none focus-visible:ring-ring"
        />
      </div>
      <div className="flex flex-wrap gap-1">
        <Toggle
          on={opts.matchCase}
          onClick={() => toggle("matchCase")}
          control="find.case"
          label="Match case"
          text="Aa"
        />
        <Toggle
          on={opts.wholeWord}
          onClick={() => toggle("wholeWord")}
          control="find.word"
          label="Whole word"
          text="W"
        />
        <Toggle
          on={opts.regex}
          onClick={() => toggle("regex")}
          control="find.regex"
          label="Regular expression"
          text=".*"
        />
        <span className="mx-1 w-px self-stretch bg-divider" />
        {SCOPES.map((s) => (
          <Toggle
            key={s.id}
            on={scopes.has(s.id)}
            control={`find.scope.${s.id}`}
            label={`Search ${s.label.toLowerCase()}`}
            text={s.label}
            onClick={() =>
              setScopes((cur) => {
                const next = new Set(cur);
                if (next.has(s.id)) next.delete(s.id);
                else next.add(s.id);
                return next;
              })
            }
          />
        ))}
      </div>
      {re && "error" in re ? (
        <p role="alert" className="text-caption text-foreground">
          <span className="font-medium text-status-error">Error:</span>{" "}
          {re.error}
        </p>
      ) : null}
      <div className="flex items-center gap-1.5">
        <span className="text-caption text-muted-foreground" aria-live="polite">
          {opts.query
            ? `${count} match${count === 1 ? "" : "es"} in ${results.length} cell${results.length === 1 ? "" : "s"}`
            : "Type to search"}
        </span>
        <span className="ml-auto" />
        <button
          type="button"
          data-control="find.replace-all"
          disabled={
            busy || !count || results.every((r) => r.it.scope === "outputs")
          }
          onClick={() => void run(results.map((r) => ({ it: r.it })))}
          className="rounded bg-panel px-2 py-0.5 text-caption text-foreground ring-1 ring-divider hover:bg-panel-raised disabled:opacity-40 focus-visible:outline-none focus-visible:ring-ring"
        >
          Replace all
        </button>
      </div>
      {report ? (
        <output className="block text-caption text-muted-foreground">
          {report}
        </output>
      ) : null}
      <ul className="flex flex-col gap-1" aria-label="Results">
        {results.map(({ it, matches }) => (
          <li key={`${it.scope}:${it.path}`} className="flex flex-col">
            <span className="truncate text-caption font-medium text-foreground">
              {it.label}{" "}
              <span className="font-normal text-faint">· {it.scope}</span>
            </span>
            {matches.slice(0, 20).map((m, i) => (
              <ResultRow
                key={`${m.index}`}
                m={m}
                onJump={() => onJump(it.path)}
                onReplace={
                  it.scope === "outputs" || busy
                    ? undefined
                    : () => void run([{ it, nth: i }])
                }
              />
            ))}
            {matches.length > 20 ? (
              <span className="pl-2 text-[11px] text-faint">
                and {matches.length - 20} more
              </span>
            ) : null}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ResultRow({
  m,
  onJump,
  onReplace,
}: {
  m: Match;
  onJump: () => void;
  onReplace?: () => void;
}) {
  const start = Math.max(0, m.col - 1 - 24);
  const before = m.preview.slice(start, m.col - 1);
  const hit = m.preview.slice(m.col - 1, m.col - 1 + m.length);
  const after = m.preview.slice(
    m.col - 1 + m.length,
    m.col - 1 + m.length + 40,
  );
  return (
    <div className="group flex items-center gap-1">
      <button
        type="button"
        data-control="find.result"
        onClick={onJump}
        className="min-w-0 flex-1 truncate rounded px-2 py-0.5 text-left font-mono text-[11px] text-muted-foreground hover:bg-panel focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        title={`Line ${m.line}, column ${m.col}`}
      >
        <span className="text-faint">{m.line}:</span> {start > 0 ? "…" : ""}
        {before}
        <mark className="rounded bg-status-warn/30 text-foreground">{hit}</mark>
        {after}
      </button>
      {onReplace ? (
        <button
          type="button"
          data-control="find.replace-one"
          onClick={onReplace}
          className="shrink-0 rounded px-1 text-[11px] text-faint opacity-0 hover:text-foreground focus-visible:opacity-100 group-hover:opacity-100"
        >
          Replace
        </button>
      ) : null}
    </div>
  );
}

function Toggle({
  on,
  onClick,
  label,
  text,
  control,
}: {
  on: boolean;
  onClick: () => void;
  label: string;
  text: string;
  control: string;
}) {
  return (
    <button
      type="button"
      data-control={control}
      aria-pressed={on}
      aria-label={label}
      title={label}
      onClick={onClick}
      className={cn(
        "h-6 rounded px-1.5 font-mono text-[11px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        on
          ? "bg-tab-active text-foreground"
          : "text-muted-foreground hover:bg-panel hover:text-foreground",
      )}
    >
      {text}
    </button>
  );
}
