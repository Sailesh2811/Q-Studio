import {
  type CompletionSource,
  autocompletion,
  closeBrackets,
  closeBracketsKeymap,
  completionKeymap,
} from "@codemirror/autocomplete";
import {
  defaultKeymap,
  history,
  historyKeymap,
  indentWithTab,
} from "@codemirror/commands";
import { markdown } from "@codemirror/lang-markdown";
import { python } from "@codemirror/lang-python";
import {
  HighlightStyle,
  StreamLanguage,
  bracketMatching,
  indentOnInput,
  syntaxHighlighting,
} from "@codemirror/language";
import {
  type Diagnostic,
  linter,
  lintGutter,
  setDiagnostics,
} from "@codemirror/lint";
import { highlightSelectionMatches } from "@codemirror/search";
import { Compartment, EditorState, type Extension } from "@codemirror/state";
import {
  EditorView,
  type KeyBinding,
  drawSelection,
  highlightActiveLine,
  highlightActiveLineGutter,
  keymap,
  lineNumbers,
  placeholder as placeholderText,
} from "@codemirror/view";
import { tags } from "@lezer/highlight";
import { useEffect, useMemo, useRef } from "react";
import { useExtensionHost } from "@/lib/extension-host";
import {
  formatDocument,
  lintText,
  snippetSource,
  toolsFor,
} from "@/lib/extension-editor";
import {
  formatWithVsx,
  vsxCompletionSource,
  vsxLinter,
} from "@/lib/vsx-language";

export { formatDocument } from "@/lib/extension-editor";

export type EditorLanguage = "python" | "qasm" | "markdown";

/** A problem in the text, 1-based line and column (as the API returns). */
export type EditorProblem = { line: number; col: number; message: string };

/** Syntax colours: the app's code palette, as Tailwind classes. */
const highlight = HighlightStyle.define([
  {
    tag: [tags.keyword, tags.controlKeyword, tags.definitionKeyword],
    class: "text-code-keyword",
  },
  { tag: [tags.string, tags.special(tags.string)], class: "text-code-string" },
  { tag: [tags.number, tags.bool, tags.null], class: "text-code-number" },
  {
    tag: [tags.function(tags.variableName), tags.function(tags.propertyName)],
    class: "text-code-fn",
  },
  { tag: [tags.className, tags.typeName], class: "text-code-type" },
  { tag: [tags.comment, tags.lineComment], class: "text-code-comment italic" },
  { tag: [tags.variableName, tags.propertyName], class: "text-code-ident" },
  {
    tag: [tags.punctuation, tags.operator, tags.bracket],
    class: "text-code-punct",
  },
  { tag: tags.heading, class: "font-semibold text-foreground" },
  { tag: tags.emphasis, class: "italic" },
  { tag: tags.strong, class: "font-semibold" },
  { tag: tags.link, class: "text-code-fn underline" },
  { tag: tags.monospace, class: "text-code-string" },
]);

/** OpenQASM 3, enough to colour it: keywords, gates, numbers, comments. */
const QASM_KEYWORDS = new Set(
  "OPENQASM include qubit bit qreg creg gate def measure reset barrier if else for while in let const input output float int uint angle bool return ctrl negctrl inv pow box delay".split(
    " ",
  ),
);
const qasm = StreamLanguage.define<{ comment: boolean }>({
  name: "qasm",
  startState: () => ({ comment: false }),
  token(stream, state) {
    if (state.comment) {
      if (stream.skipTo("*/")) {
        stream.match("*/");
        state.comment = false;
      } else stream.skipToEnd();
      return "comment";
    }
    if (stream.eatSpace()) return null;
    if (stream.match("//")) {
      stream.skipToEnd();
      return "comment";
    }
    if (stream.match("/*")) {
      state.comment = true;
      return "comment";
    }
    if (stream.match(/^"[^"]*"/)) return "string";
    if (stream.match(/^\d+(\.\d+)?([eE][+-]?\d+)?/)) return "number";
    if (stream.match(/^[A-Za-z_][\w.]*/)) {
      const word = stream.current();
      if (QASM_KEYWORDS.has(word)) return "keyword";
      return stream.peek() === "(" ||
        /^\s+q/.test(stream.string.slice(stream.pos))
        ? "variableName.function"
        : "variableName";
    }
    if (stream.match(/^[[\](){};,]/)) return "punctuation";
    stream.next();
    return "operator";
  },
  tokenTable: {},
});

const theme = EditorView.theme({
  "&": {
    fontSize: "12.5px",
    backgroundColor: "transparent",
    color: "hsl(var(--foreground))",
  },
  "&.cm-focused": { outline: "none" },
  ".cm-content": {
    fontFamily: "var(--font-mono)",
    lineHeight: "var(--code-line-height)",
    padding: "6px 0",
    caretColor: "hsl(var(--foreground))",
  },
  ".cm-gutters": {
    backgroundColor: "transparent",
    color: "hsl(var(--faint-foreground))",
    border: "none",
    fontFamily: "var(--font-mono)",
  },
  ".cm-activeLine": { backgroundColor: "hsl(var(--panel-raised) / 0.35)" },
  ".cm-activeLineGutter": {
    backgroundColor: "transparent",
    color: "hsl(var(--muted-foreground))",
  },
  "&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection":
    { backgroundColor: "hsl(var(--ring) / 0.3)" },
  ".cm-cursor": { borderLeftColor: "hsl(var(--foreground))" },
  ".cm-matchingBracket": {
    backgroundColor: "hsl(var(--ring) / 0.25)",
    outline: "none",
  },
  ".cm-tooltip": {
    backgroundColor: "hsl(var(--panel))",
    color: "hsl(var(--foreground))",
    border: "none",
    borderRadius: "6px",
    boxShadow: "var(--shadow-overlay)",
  },
  ".cm-tooltip-autocomplete ul li[aria-selected]": {
    backgroundColor: "hsl(var(--tab-active))",
    color: "hsl(var(--foreground))",
  },
  ".cm-diagnostic-error": { borderLeftColor: "hsl(var(--danger))" },
  ".cm-lintRange-error": {
    backgroundImage: "none",
    textDecoration: "underline wavy hsl(var(--danger))",
    textUnderlineOffset: "3px",
  },
  ".cm-placeholder": { color: "hsl(var(--faint-foreground))" },
});

function languageOf(lang: EditorLanguage): Extension {
  if (lang === "python") return python();
  if (lang === "markdown") return markdown();
  return qasm;
}

/** CodeMirror positions from 1-based line/col, clamped into the document. */
function toDiagnostics(
  view: EditorView,
  problems: EditorProblem[],
): Diagnostic[] {
  const doc = view.state.doc;
  return problems.map((p) => {
    const line = doc.line(Math.min(Math.max(p.line, 1), doc.lines));
    const from = Math.min(line.from + Math.max(p.col - 1, 0), line.to);
    const to = from < line.to ? line.to : from;
    return { from, to, severity: "error", message: p.message };
  });
}

/**
 * A CodeMirror 6 editor for one cell. The text it shows follows `value`
 * unless the user is mid-edit (focused and different), so the graph stays
 * the source of truth without moving the cursor under the user's hands.
 */
export function CodeEditor({
  value,
  language,
  onChange,
  readOnly = false,
  problems = [],
  keys = [],
  complete,
  lineNumbers: showLines = true,
  label,
  placeholder,
  autoFocus = false,
  onFocus,
}: {
  value: string;
  language: EditorLanguage;
  onChange?: (text: string) => void;
  readOnly?: boolean;
  problems?: EditorProblem[];
  /** Cell bindings for Mod-Enter, Shift-Enter and Escape; they take precedence. */
  keys?: KeyBinding[];
  complete?: CompletionSource;
  lineNumbers?: boolean;
  label: string;
  placeholder?: string;
  autoFocus?: boolean;
  onFocus?: () => void;
}) {
  const host = useRef<HTMLDivElement>(null);
  const view = useRef<EditorView | null>(null);
  const handlers = useRef({ onChange, onFocus, keys });
  handlers.current = { onChange, onFocus, keys };
  const dynamic = useRef({
    lang: new Compartment(),
    readOnly: new Compartment(),
    complete: new Compartment(),
    ext: new Compartment(),
  });
  const { items } = useExtensionHost();
  const live = useRef({ items, language, problems });
  live.current = { items, language, problems };
  const sourceList = useMemo(() => {
    const snip = snippetSource(
      () => live.current.items,
      () => live.current.language,
    );
    const vsxSource = vsxCompletionSource(() => live.current.language);
    return complete ? [complete, snip, vsxSource] : [snip, vsxSource];
  }, [complete]);
  const hasLinters = toolsFor(items, "linters", language).length > 0;
  const extSupport = useMemo(
    () => [
      keymap.of([
        {
          key: "Shift-Alt-f",
          preventDefault: true,
          run: (v) => {
            void formatDocument(
              v,
              live.current.language,
              live.current.items,
            ).then((done) =>
              done ? undefined : formatWithVsx(v, live.current.language),
            );
            return true;
          },
        },
      ]),
      vsxLinter(() => live.current.language),
      hasLinters
        ? linter(
            async (v) => [
              ...toDiagnostics(v, live.current.problems),
              ...(await lintText(
                v.state.doc,
                live.current.items,
                live.current.language,
              ).catch(() => [])),
            ],
            { delay: 600 },
          )
        : [],
    ],
    [hasLinters],
  );

  // biome-ignore lint/correctness/useExhaustiveDependencies: created once; props flow in below
  useEffect(() => {
    if (!host.current) return;
    const c = dynamic.current;
    const cellKeys: KeyBinding[] = [
      {
        key: "Mod-Enter",
        run: () => run("Mod-Enter"),
      },
      { key: "Shift-Enter", run: () => run("Shift-Enter") },
      { key: "Escape", run: () => run("Escape") },
    ];
    const run = (key: string) => {
      const binding = handlers.current.keys.find((k) => k.key === key);
      return binding?.run ? binding.run(view.current as EditorView) : false;
    };
    const state = EditorState.create({
      doc: value,
      extensions: [
        keymap.of(cellKeys),
        showLines ? [lineNumbers(), highlightActiveLineGutter()] : [],
        history(),
        drawSelection(),
        indentOnInput(),
        bracketMatching(),
        closeBrackets(),
        highlightActiveLine(),
        highlightSelectionMatches(),
        syntaxHighlighting(highlight),
        lintGutter(),
        c.lang.of(languageOf(language)),
        c.readOnly.of([
          EditorState.readOnly.of(readOnly),
          EditorView.editable.of(!readOnly),
        ]),
        // Keyboard-reachable even when read-only or scrolled sideways (axe: scrollable-region-focusable).
        EditorView.contentAttributes.of({ tabindex: "0" }),
        c.complete.of(autocompletion({ override: sourceList })),
        c.ext.of(extSupport),
        keymap.of([
          ...closeBracketsKeymap,
          ...defaultKeymap,
          ...historyKeymap,
          ...completionKeymap,
          indentWithTab,
        ]),
        placeholder ? placeholderText(placeholder) : [],
        EditorView.contentAttributes.of({ "aria-label": label }),
        EditorView.updateListener.of((u) => {
          if (u.docChanged) handlers.current.onChange?.(u.state.doc.toString());
          if (u.focusChanged && u.view.hasFocus) handlers.current.onFocus?.();
        }),
        theme,
      ],
    });
    const v = new EditorView({ state, parent: host.current });
    view.current = v;
    if (autoFocus) v.focus();
    return () => {
      v.destroy();
      view.current = null;
    };
  }, []);

  // The graph changed under the cell (Flow, undo): show it, unless the user
  // is typing something different right now.
  useEffect(() => {
    const v = view.current;
    if (!v) return;
    const current = v.state.doc.toString();
    if (current === value || v.hasFocus) return;
    v.dispatch({ changes: { from: 0, to: current.length, insert: value } });
  }, [value]);

  useEffect(() => {
    view.current?.dispatch({
      effects: dynamic.current.lang.reconfigure(languageOf(language)),
    });
  }, [language]);

  useEffect(() => {
    view.current?.dispatch({
      effects: dynamic.current.readOnly.reconfigure([
        EditorState.readOnly.of(readOnly),
        EditorView.editable.of(!readOnly),
      ]),
    });
  }, [readOnly]);

  useEffect(() => {
    view.current?.dispatch({
      effects: dynamic.current.complete.reconfigure(
        autocompletion({ override: sourceList }),
      ),
    });
  }, [sourceList]);

  useEffect(() => {
    view.current?.dispatch({
      effects: dynamic.current.ext.reconfigure(extSupport),
    });
  }, [extSupport]);

  // Show the server's problems for the current text (set directly: they
  // come from a request, not from a linter run).
  useEffect(() => {
    const v = view.current;
    if (v) v.dispatch(setDiagnostics(v.state, toDiagnostics(v, problems)));
  }, [problems]);

  return <div ref={host} className="qs-code-editor min-w-0" />;
}
