import { NODE_CATALOG } from "@/data/node-catalog";
import type {
  Completion,
  CompletionContext,
  CompletionResult,
} from "@codemirror/autocomplete";

/** Words written in capitals in class names (as qstudio.nodes.class_name). */
const ACRONYMS = new Set(["vqc", "vqe", "qaoa", "qft", "iqft", "qpe"]);

/** The SDK class for a node type: grover → Grover, vqc → VQC. */
export function className(nodeType: string): string {
  return nodeType
    .split("_")
    .map((p) =>
      ACRONYMS.has(p)
        ? p.toUpperCase()
        : p.charAt(0).toUpperCase() + p.slice(1),
    )
    .join("");
}

type Arg = { name: string; detail?: string; info?: string };

const NODES = NODE_CATALOG.filter((d) => d.backendType !== "composite");

const CLASSES: Completion[] = NODES.map((d) => ({
  label: className(d.backendType),
  type: "class",
  detail: d.label,
  info: d.description,
  apply: `${className(d.backendType)}(`,
}));

const ARGS = new Map<string, Arg[]>(
  NODES.map((d) => {
    const props = (d.params?.properties ?? {}) as Record<
      string,
      { type?: unknown; description?: string; default?: unknown }
    >;
    return [
      className(d.backendType),
      Object.entries(props).map(([name, p]) => ({
        name,
        detail: Array.isArray(p.type)
          ? p.type.join(" | ")
          : typeof p.type === "string"
            ? p.type
            : undefined,
        info: [
          p.description,
          p.default !== undefined ? `default ${JSON.stringify(p.default)}` : "",
        ]
          .filter(Boolean)
          .join(" · "),
      })),
    ];
  }),
);

/**
 * Completions for a cell's SDK call: node classes at the start, and the
 * node's own parameters (from its manifest) inside the call's parentheses.
 */
export function sdkCompletions() {
  return (context: CompletionContext): CompletionResult | null => {
    const word = context.matchBefore(/\w*/);
    if (!word || (word.from === word.to && !context.explicit)) return null;
    const before = context.state.doc.sliceString(0, word.from);
    const open = before.lastIndexOf("(");
    const close = before.lastIndexOf(")");
    if (open > close) {
      const name = /(\w+)\s*$/.exec(before.slice(0, open))?.[1];
      const args = name ? ARGS.get(name) : undefined;
      if (!args) return null;
      // After `=` we are in a value, not a name.
      if (/=\s*[^,(]*$/.test(before.slice(open + 1))) return null;
      return {
        from: word.from,
        options: args.map((a) => ({
          label: `${a.name}=`,
          type: "property",
          detail: a.detail,
          info: a.info || undefined,
        })),
        validFor: /^\w*$/,
      };
    }
    return { from: word.from, options: CLASSES, validFor: /^\w*$/ };
  };
}
