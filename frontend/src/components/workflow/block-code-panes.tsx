import { NodeGlyph } from "@/components/flow/node-glyphs";
import { nodeDefinition } from "@/data/node-catalog";
import { type NodeCodeResponse, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import type { QStudioGraph } from "@/lib/qstudio-graph";
import { tokenize } from "@/lib/tokenize";
import type { FlowNodeData, TokenKind } from "@/types";
import type { Node } from "@xyflow/react";
import { Loader2, X } from "lucide-react";
import {
  Component,
  type ErrorInfo,
  type ReactNode,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

/** Most panes open at once; opening another replaces the oldest. */
export const MAX_CODE_PANES = 4;
const MIN_PANE_PX = 96;

const TOKEN_CLASS: Record<TokenKind, string> = {
  keyword: "text-code-keyword",
  string: "text-code-string",
  number: "text-code-number",
  fn: "text-code-fn",
  type: "text-code-type",
  comment: "text-code-comment",
  ident: "text-code-ident",
  punct: "text-code-punct",
};

/**
 * Per-block code, stacked beside the canvas. Each pane shows only its own
 * block — expanded with that block's params, widths and slots — as OpenQASM 3
 * or Qiskit Python, and refreshes when the graph changes. Panes share the
 * height; the dividers between them can be dragged.
 */
export function BlockCodePanes({
  ids,
  resolve,
  graph,
  onClose,
}: {
  /** Block paths: `node`, or `composite/…/node` for blocks inside composites. */
  ids: string[];
  resolve: (id: string) => Node | undefined;
  graph: QStudioGraph;
  onClose: (id: string) => void;
}) {
  // Relative heights per pane id; new panes take an equal share.
  const [weights, setWeights] = useState<Record<string, number>>({});
  const column = useRef<HTMLDivElement>(null);
  const weightOf = useCallback((id: string) => weights[id] ?? 1, [weights]);

  const startResize = (index: number) => (event: React.PointerEvent) => {
    event.preventDefault();
    const box = column.current?.getBoundingClientRect();
    if (!box) return;
    const a = ids[index];
    const b = ids[index + 1];
    const total = ids.reduce((sum, id) => sum + weightOf(id), 0);
    const pxPerWeight = box.height / total;
    const pair = weightOf(a) + weightOf(b);
    const startY = event.clientY;
    const startA = weightOf(a);
    const minW = MIN_PANE_PX / pxPerWeight;
    const move = (e: PointerEvent) => {
      const next = Math.min(
        pair - minW,
        Math.max(minW, startA + (e.clientY - startY) / pxPerWeight),
      );
      setWeights((w) => ({ ...w, [a]: next, [b]: pair - next }));
    };
    const up = () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
    };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };

  return (
    <div
      ref={column}
      className="flex h-full min-h-0 w-full flex-col bg-background"
    >
      {ids.map((id, i) => (
        <div
          key={id}
          className="flex min-h-0 flex-col"
          style={{ flex: `${weightOf(id)} 1 0`, minHeight: MIN_PANE_PX }}
        >
          <PaneBoundary onClose={() => onClose(id)}>
            <CodePane
              id={id}
              node={resolve(id)}
              graph={graph}
              onClose={() => onClose(id)}
            />
          </PaneBoundary>
          {i < ids.length - 1 ? (
            <div
              role="separator"
              aria-orientation="horizontal"
              tabIndex={-1}
              onPointerDown={startResize(i)}
              className="h-1.5 shrink-0 cursor-row-resize bg-ink/[0.04] transition-colors hover:bg-ink/[0.12]"
            />
          ) : null}
        </div>
      ))}
    </div>
  );
}

function CodePane({
  id,
  node,
  graph,
  onClose,
}: {
  id: string;
  node: Node | undefined;
  graph: QStudioGraph;
  onClose: () => void;
}) {
  const [lang, setLang] = useState<"qasm" | "python">("qasm");
  const [data, setData] = useState<NodeCodeResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const def = node
    ? nodeDefinition((node.data as FlowNodeData).definition)
    : undefined;
  const graphKey = JSON.stringify(graph);
  const exists = !!node;

  // Debounced, abortable refresh: rapid edits never pile up requests.
  useEffect(() => {
    if (!exists) return;
    const controller = new AbortController();
    setLoading(true);
    const timer = window.setTimeout(() => {
      api
        .nodeCode(JSON.parse(graphKey) as QStudioGraph, id, controller.signal)
        .then((res) => {
          setData(res);
          setError(null);
          // A block with no circuit anywhere (a classical node) has only Python to show.
          if (
            res.sections.length &&
            res.sections.every((s) => !s.qasm3 && s.python)
          )
            setLang("python");
        })
        .catch((e: Error) => {
          if (e.name !== "AbortError") setError(e.message);
        })
        .finally(() => {
          if (!controller.signal.aborted) setLoading(false);
        });
    }, 250);
    return () => {
      window.clearTimeout(timer);
      controller.abort();
    };
  }, [graphKey, id, exists]);

  const source = useMemo(() => {
    if (!data) return "";
    const comment = lang === "qasm" ? "//" : "#";
    const parts: string[] = [];
    if (data.isolated) {
      parts.push(
        `${comment} The full graph does not build; showing this block on its own.`,
      );
      for (const e of data.errors) parts.push(`${comment}  · ${e.message}`);
    }
    for (const s of data.sections) {
      const head =
        data.sections.length > 1 || s.path !== id
          ? `${comment} ── ${s.path} (${s.type})`
          : null;
      if (head) parts.push(head);
      if (s.note) {
        parts.push(`${comment} ${s.note}`);
        if (lang === "python" && s.python) {
          parts.push("", s.python.replace(/\n$/, ""));
          if (s.implementation) {
            parts.push(
              "",
              `# What Studio runs for it (${s.implementation.module}.${s.implementation.name}, read-only):`,
              s.implementation.source.replace(/\n$/, ""),
            );
          }
        } else if (lang === "qasm" && s.python) {
          parts.push(`${comment} Switch to Python to see its code.`);
        }
        continue;
      }
      parts.push(
        `${comment} ${s.num_qubits} qubits (local) · depth ${s.depth}`,
      );
      if (s.note_inline) parts.push(`${comment} ${s.note_inline}`);
      if (s.note_dynamic) parts.push(`${comment} ${s.note_dynamic}`);
      parts.push(
        ((lang === "qasm" ? s.qasm3 : s.python) ?? "").replace(/\n$/, ""),
      );
    }
    if (!data.sections.length)
      for (const e of data.errors) parts.push(`${comment} ${e.message}`);
    return parts.join("\n");
  }, [data, lang, id]);

  const lines = useMemo(() => tokenize(source, lang), [source, lang]);

  return (
    <section
      aria-label={`Code for ${id}`}
      className="flex min-h-0 flex-1 flex-col"
    >
      <header className="flex h-8 shrink-0 items-center gap-2 bg-panel px-2.5">
        {def ? (
          <NodeGlyph
            def={def}
            className="h-3.5 w-3.5 shrink-0 text-muted-foreground"
          />
        ) : null}
        <span className="min-w-0 truncate text-[12px] font-medium text-foreground">
          {def?.label ?? "Block"}
        </span>
        <span className="min-w-0 truncate font-mono text-xxs text-faint">
          {id}
        </span>
        {loading ? (
          <Loader2
            className="h-3 w-3 shrink-0 animate-spin text-faint"
            aria-label="refreshing"
          />
        ) : null}
        <div className="ml-auto flex items-center gap-0.5 rounded-md bg-background p-0.5">
          {(["qasm", "python"] as const).map((l) => (
            <button
              key={l}
              type="button"
              aria-pressed={lang === l}
              onClick={() => setLang(l)}
              className={cn(
                "rounded px-1.5 py-0.5 text-xxs transition-colors",
                lang === l
                  ? "bg-tab-active text-foreground"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {l === "qasm" ? "QASM 3" : "Python"}
            </button>
          ))}
        </div>
        <button
          type="button"
          aria-label={`Close code for ${id}`}
          onClick={onClose}
          className="flex h-5 w-5 items-center justify-center rounded text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </header>

      <div className="custom-scroll min-h-0 flex-1 overflow-auto">
        {!node ? (
          <p className="p-3 text-caption text-faint">
            This block was removed from the canvas.
          </p>
        ) : error ? (
          <p className="p-3 text-caption text-port-params">{error}</p>
        ) : !data ? (
          <p className="p-3 text-caption text-faint">Generating…</p>
        ) : (
          <div className="flex min-w-max">
            <div
              aria-hidden="true"
              className="sticky left-0 w-10 shrink-0 select-none bg-background pr-2 pt-1.5 text-right font-mono text-[12px] leading-code-line text-faint"
            >
              {lines.map((_, i) => (
                // biome-ignore lint/suspicious/noArrayIndexKey: line numbers
                <div key={i}>{i + 1}</div>
              ))}
            </div>
            <pre className="flex-1 pb-6 pl-2 pr-6 pt-1.5 font-mono text-[12px] leading-code-line">
              <code>
                {lines.map((line, index) => (
                  // biome-ignore lint/suspicious/noArrayIndexKey: fixed source order
                  <div key={index} className="whitespace-pre">
                    {line.length === 0
                      ? " "
                      : line.map((token, ti) => (
                          // biome-ignore lint/suspicious/noArrayIndexKey: fixed token order
                          <span key={ti} className={TOKEN_CLASS[token.k]}>
                            {token.t}
                          </span>
                        ))}
                  </div>
                ))}
              </code>
            </pre>
          </div>
        )}
      </div>
    </section>
  );
}

/** A failing pane shows an error in place instead of taking the editor down. */
class PaneBoundary extends Component<
  { children: ReactNode; onClose: () => void },
  { error: Error | null }
> {
  state = { error: null as Error | null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("code pane crashed", error, info.componentStack);
  }

  render() {
    if (this.state.error) {
      return (
        <div className="flex flex-1 flex-col items-start gap-2 p-3 text-caption text-muted-foreground">
          <span>This code pane hit an error: {this.state.error.message}</span>
          <button
            type="button"
            onClick={this.props.onClose}
            className="underline underline-offset-2 hover:text-foreground"
          >
            Close pane
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
