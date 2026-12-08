import { type Completion, type CompletionContext, type CompletionSource, snippetCompletion } from "@codemirror/autocomplete";
import type { Diagnostic } from "@codemirror/lint";
import type { EditorView } from "@codemirror/view";
import { type Contribution, extensions } from "@/lib/api/extensions";
import { appendOutput } from "@/lib/output";

/** What editor extensions (snippets, formatters, linters) may contribute, and how the editor uses it. */

export type Lang = "python" | "qasm" | "markdown";
export const MAX_TEXT = 1024 * 1024;
const CHANNEL = "Extensions";

/** Snippets for this language with a usable prefix and body. */
export function snippetsFor(items: Contribution[], language: Lang): Contribution[] {
  return items.filter(
    (c) =>
      c.kind === "snippets" &&
      c.language === language &&
      typeof c.prefix === "string" &&
      c.prefix.length >= 1 &&
      c.prefix.length <= 40 &&
      typeof c.body === "string",
  );
}

/** Snippets whose prefix starts with what is typed (empty typed text matches none: no noise). */
export function matchSnippets(items: Contribution[], language: Lang, typed: string): Contribution[] {
  if (!typed) return [];
  const t = typed.toLowerCase();
  return snippetsFor(items, language).filter((c) => (c.prefix as string).toLowerCase().startsWith(t));
}

export function snippetOptions(snips: Contribution[]): Completion[] {
  return snips.map((c) =>
    snippetCompletion(c.body as string, {
      label: c.prefix as string,
      detail: c.description ?? c.title ?? undefined,
      type: "snippet",
    }),
  );
}

/** A completion source offering the current snippets (read through `get`, so changes apply at once). */
export function snippetSource(get: () => Contribution[], language: () => Lang): CompletionSource {
  return (ctx: CompletionContext) => {
    const word = ctx.matchBefore(/[\w.-]+/);
    if (!word) return null;
    const hits = matchSnippets(get(), language(), word.text);
    if (!hits.length) return null;
    return { from: word.from, options: snippetOptions(hits), validFor: /^[\w.-]*$/ };
  };
}

const SEVERITIES = new Set(["error", "warning", "info"]);

type DocLike = { lines: number; line(n: number): { from: number; to: number } };

/** Map a linter's reply to CodeMirror diagnostics: clamp positions, drop anything malformed, never throw. */
export function mapDiagnostics(doc: DocLike, value: unknown): Diagnostic[] {
  const list = (value as { diagnostics?: unknown } | null)?.diagnostics;
  if (!Array.isArray(list)) return [];
  const out: Diagnostic[] = [];
  const pos = (line: unknown, col: unknown, fallback: "start" | "end") => {
    if (typeof line !== "number" || !Number.isFinite(line)) return null;
    const l = doc.line(Math.min(Math.max(Math.floor(line), 1), doc.lines));
    const c = typeof col === "number" && Number.isFinite(col) ? Math.max(Math.floor(col) - 1, 0) : fallback === "start" ? 0 : l.to - l.from;
    return Math.min(l.from + c, l.to);
  };
  for (const d of list.slice(0, 500)) {
    try {
      if (!d || typeof d !== "object") continue;
      const r = d as Record<string, unknown>;
      if (typeof r.message !== "string" || !r.message || !SEVERITIES.has(r.severity as string)) continue;
      const from = pos(r.line, r.column, "start");
      if (from === null) continue;
      let to = r.endLine !== undefined ? pos(r.endLine, r.endColumn, "end") : null;
      if (to === null) to = pos(r.line, undefined, "end") as number;
      if (to < from) to = from;
      if (to === from) {
        const l = doc.line(Math.min(Math.max(Math.floor(r.line as number), 1), doc.lines));
        to = Math.min(from + 1, l.to);
      }
      out.push({ from, to, severity: r.severity as Diagnostic["severity"], message: r.message });
    } catch {
      // skip a bad entry
    }
  }
  return out;
}

export function toolsFor(items: Contribution[], kind: "formatters" | "linters", language: Lang): Contribution[] {
  return items.filter((c) => c.kind === kind && c.language === language && typeof c.command === "string" && !!c.extension);
}

/** The first enabled formatter for the language (the list order is the server's). */
export function pickFormatter(items: Contribution[], language: Lang): Contribution | null {
  return toolsFor(items, "formatters", language)[0] ?? null;
}

/** The text to put in the editor, or null when the formatter's reply is unusable or changes nothing. */
export function formattedText(current: string, value: unknown): string | null {
  const t = (value as { text?: unknown } | null)?.text;
  if (typeof t !== "string" || t === current || t.length > MAX_TEXT) return null;
  return t;
}

async function call(c: Contribution, text: string, language: Lang): Promise<unknown> {
  if (text.length > MAX_TEXT) throw new Error("the text is too large");
  const out = await extensions.run(c.extension, c.command as string, { text, language }, null);
  for (const l of out.logs ?? []) appendOutput(CHANNEL, `${c.title ?? c.id}: ${l.text}`, l.level);
  return out.value;
}

const reason = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Run every linter for the language; a failing one is reported once and contributes nothing. */
export async function lintText(doc: DocLike & { toString(): string }, items: Contribution[], language: Lang): Promise<Diagnostic[]> {
  const linters = toolsFor(items, "linters", language);
  if (!linters.length) return [];
  const text = doc.toString();
  const results = await Promise.all(
    linters.map(async (c) => {
      try {
        return mapDiagnostics(doc, await call(c, text, language));
      } catch (e) {
        appendOutput(CHANNEL, `${c.title ?? c.id}: ${reason(e)}`, "warn");
        return [];
      }
    }),
  );
  return results.flat();
}

/** Format the whole document with the first enabled formatter; one undo-able transaction. Never throws. */
export async function formatDocument(view: EditorView, language: Lang, items: Contribution[]): Promise<boolean> {
  const f = pickFormatter(items, language);
  if (!f) {
    appendOutput(CHANNEL, `No formatter for ${language}`, "info");
    return false;
  }
  const before = view.state.doc.toString();
  try {
    const next = formattedText(before, await call(f, before, language));
    if (next === null) return false;
    if (view.state.doc.toString() !== before) return false; // typed meanwhile: do not overwrite
    const head = Math.min(view.state.selection.main.head, next.length);
    view.dispatch({
      changes: { from: 0, to: before.length, insert: next },
      selection: { anchor: head },
      userEvent: "input.format",
    });
    return true;
  } catch (e) {
    appendOutput(CHANNEL, `${f.title ?? f.id}: ${reason(e)}`, "warn");
    return false;
  }
}
