import type {
  Completion,
  CompletionContext,
  CompletionResult,
  CompletionSource,
} from "@codemirror/autocomplete";
import { type Diagnostic, linter } from "@codemirror/lint";
import type { EditorView } from "@codemirror/view";
import {
  type HostCompletion,
  type HostDiagnostic,
  type HostEdit,
  type Position,
  vsx,
} from "@/lib/api/vsx";
import type { EditorLang } from "@/lib/vsx-bridge";

/**
 * Language features from enabled VS Code extensions (`/v1/vsx/language/*`) for the editor's languages
 * (python, qasm, markdown): diagnostics, completions and formatting. Every request is debounced by the caller
 * or here, and a newer request cancels the older one (AbortController), so a slow reply can never overwrite a
 * newer one. Positions are 0-based line/character in UTF-16 units, as in VS Code; they are clamped to the
 * document so a stale or wrong range never throws.
 */

type DocLike = {
  length: number;
  lines: number;
  line(n: number): { from: number; to: number; number: number };
  lineAt(pos: number): { from: number; to: number; number: number };
  toString(): string;
};

let active = false;
/** Set by the bridge hook: whether any VS Code extension is enabled (otherwise no request is made). */
export function setVsxLanguageActive(on: boolean) {
  active = on;
}
export const vsxLanguageActive = () => active;

const EXT: Record<EditorLang, string> = { python: "py", qasm: "qasm", markdown: "md" };
let counter = 0;
const uris = new WeakMap<object, string>();
/** A stable in-memory document uri per editor. */
export function uriFor(owner: object, language: EditorLang): string {
  let u = uris.get(owner);
  if (!u) {
    u = `untitled:studio-${++counter}.${EXT[language]}`;
    uris.set(owner, u);
  }
  return u;
}

// ---- positions ----

export function offsetToPosition(doc: DocLike, offset: number): Position {
  const o = Math.min(Math.max(Math.floor(offset), 0), doc.length);
  const line = doc.lineAt(o);
  return { line: line.number - 1, character: o - line.from };
}

/** 0-based line/character -> offset, clamped: a line past the end is the end, a character past the line is its end. */
export function positionToOffset(doc: DocLike, pos: Position): number {
  if (!Number.isFinite(pos.line) || !Number.isFinite(pos.character)) return 0;
  if (pos.line < 0) return 0;
  if (pos.line >= doc.lines) return doc.length;
  const line = doc.line(Math.floor(pos.line) + 1);
  return Math.min(line.from + Math.max(Math.floor(pos.character), 0), line.to);
}

// ---- diagnostics ----

const SEV: Record<string, Diagnostic["severity"]> = {
  error: "error",
  warning: "warning",
  info: "info",
  hint: "info",
};

/** Host diagnostics -> CodeMirror diagnostics; malformed ones are dropped, ranges are clamped and never empty. */
export function mapHostDiagnostics(doc: DocLike, value: unknown): Diagnostic[] {
  const list = (value as { diagnostics?: unknown } | null)?.diagnostics;
  if (!Array.isArray(list)) return [];
  const out: Diagnostic[] = [];
  for (const raw of list.slice(0, 500) as HostDiagnostic[]) {
    if (!raw || typeof raw.message !== "string" || !raw.message) continue;
    const sev = SEV[raw.severity];
    const r = raw.range;
    if (!sev || !r?.start || !r.end) continue;
    const from = positionToOffset(doc, r.start);
    let to = positionToOffset(doc, r.end);
    if (to < from) to = from;
    if (to === from) to = Math.min(from + 1, doc.length);
    const source = [raw.source, raw.code].filter((x) => x !== undefined && x !== "").join(" ");
    out.push({
      from: Math.min(from, doc.length),
      to,
      severity: sev,
      message: raw.message,
      source: source || undefined,
    });
  }
  return out;
}

// ---- completions ----

export function mapHostCompletions(value: unknown): Completion[] {
  const list = (value as { items?: unknown } | null)?.items;
  if (!Array.isArray(list)) return [];
  const out: Completion[] = [];
  for (const raw of list.slice(0, 200) as HostCompletion[]) {
    if (!raw || typeof raw.label !== "string" || !raw.label) continue;
    out.push({
      label: raw.label,
      apply: typeof raw.insertText === "string" && raw.insertText ? raw.insertText : raw.label,
      detail: typeof raw.detail === "string" ? raw.detail : undefined,
      info: typeof raw.documentation === "string" ? raw.documentation : undefined,
      type: typeof raw.kind === "string" ? raw.kind.toLowerCase() : undefined,
    });
  }
  return out;
}

// ---- formatting ----

/** Edits (ranges in the document as it was sent) -> non-overlapping CodeMirror changes; overlaps are dropped. */
export function editsToChanges(
  doc: DocLike,
  value: unknown,
): { from: number; to: number; insert: string }[] {
  const list = (value as { edits?: unknown } | null)?.edits;
  if (!Array.isArray(list)) return [];
  const changes: { from: number; to: number; insert: string }[] = [];
  for (const e of list as HostEdit[]) {
    if (!e || typeof e.newText !== "string" || !e.range?.start || !e.range.end) continue;
    const from = positionToOffset(doc, e.range.start);
    const to = Math.max(positionToOffset(doc, e.range.end), from);
    changes.push({ from, to, insert: e.newText });
  }
  changes.sort((a, b) => a.from - b.from || a.to - b.to);
  const kept: typeof changes = [];
  let end = -1;
  for (const c of changes) {
    if (c.from < end) continue; // overlaps the previous edit
    kept.push(c);
    end = c.to;
  }
  return kept;
}

// ---- cancellation ----

/** Runs one request at a time per key: starting a new one aborts the previous. */
export function latestOnly() {
  let ctl: AbortController | null = null;
  return async <T>(fn: (signal: AbortSignal) => Promise<T>): Promise<T | null> => {
    ctl?.abort();
    const mine = new AbortController();
    ctl = mine;
    try {
      const r = await fn(mine.signal);
      return mine.signal.aborted ? null : r;
    } catch (e) {
      if (mine.signal.aborted || (e as Error).name === "AbortError") return null;
      throw e;
    } finally {
      if (ctl === mine) ctl = null;
    }
  };
}

const sleep = (ms: number, signal: AbortSignal) =>
  new Promise<boolean>((resolve) => {
    const t = setTimeout(() => resolve(true), ms);
    signal.addEventListener("abort", () => {
      clearTimeout(t);
      resolve(false);
    });
  });

export const DIAGNOSTICS_DELAY = 600;
export const COMPLETION_DELAY = 150;

/** A CodeMirror linter backed by the extension host. Quiet (no diagnostics, no request) while nothing is enabled. */
export function vsxLinter(language: () => EditorLang) {
  const latest = latestOnly();
  return linter(
    async (view): Promise<Diagnostic[]> => {
      if (!active) return [];
      const lang = language();
      const doc = view.state.doc;
      const text = doc.toString();
      try {
        const r = await latest((signal) =>
          vsx.language.diagnostics(
            { uri: uriFor(view, lang), languageId: lang, text },
            signal,
          ),
        );
        // a reply for text that has since changed is not shown (the next lint pass replaces it)
        if (!r || view.state.doc.toString() !== text) return [];
        return mapHostDiagnostics(doc, r);
      } catch {
        return [];
      }
    },
    { delay: DIAGNOSTICS_DELAY },
  );
}

/** A completion source backed by the extension host (debounced, cancelled when the context is aborted). */
export function vsxCompletionSource(language: () => EditorLang): CompletionSource {
  const latest = latestOnly();
  return async (ctx: CompletionContext): Promise<CompletionResult | null> => {
    if (!active) return null;
    const word = ctx.matchBefore(/[\w.]*/);
    if (!word || (word.from === word.to && !ctx.explicit)) return null;
    const lang = language();
    const abort = new AbortController();
    ctx.addEventListener("abort", () => abort.abort());
    if (!(await sleep(COMPLETION_DELAY, abort.signal))) return null;
    const doc = ctx.state.doc;
    try {
      const r = await latest((signal) =>
        vsx.language.completions(
          { uri: `untitled:studio.${EXT[lang]}`, languageId: lang, text: doc.toString() },
          offsetToPosition(doc, ctx.pos),
          ctx.explicit ? undefined : "typing",
          AbortSignal.any([signal, abort.signal]),
        ),
      );
      if (!r || abort.signal.aborted) return null;
      const options = mapHostCompletions(r);
      return options.length ? { from: word.from, options, validFor: /^[\w.]*$/ } : null;
    } catch {
      return null;
    }
  };
}

/** Format the document through the host; one undo-able transaction. False when nothing changed or it failed. */
export async function formatWithVsx(view: EditorView, language: EditorLang): Promise<boolean> {
  if (!active) return false;
  const doc = view.state.doc;
  const text = doc.toString();
  try {
    const r = await vsx.language.format(
      { uri: uriFor(view, language), languageId: language, text },
      { tabSize: view.state.tabSize, insertSpaces: true },
    );
    if (view.state.doc.toString() !== text) return false; // typed meanwhile: do not overwrite
    const changes = editsToChanges(doc, r);
    if (!changes.length) return false;
    view.dispatch({ changes, userEvent: "input.format" });
    return true;
  } catch {
    return false;
  }
}
