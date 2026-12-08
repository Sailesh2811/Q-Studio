import type { CodeLine, TokenKind } from "@/types";

/**
 * A deliberately small syntax tokenizer for the read-only code views (block
 * code panes and the Files panel). It covers the languages the Studio
 * generates — Python, OpenQASM, JSON — and nothing else.
 */
export type Lang = "python" | "qasm" | "toml" | "json" | "markdown" | "plain";

const KEYWORDS: Record<string, string[]> = {
  python: [
    "def",
    "class",
    "return",
    "import",
    "from",
    "as",
    "if",
    "elif",
    "else",
    "for",
    "while",
    "in",
    "not",
    "and",
    "or",
    "is",
    "None",
    "True",
    "False",
    "with",
    "try",
    "except",
    "raise",
    "yield",
    "lambda",
    "async",
    "await",
    "pass",
    "break",
    "continue",
    "global",
    "assert",
    "del",
  ],
  qasm: [
    "OPENQASM",
    "include",
    "qreg",
    "creg",
    "gate",
    "measure",
    "barrier",
    "reset",
    "if",
    "opaque",
    "qubit",
    "bit",
    "let",
    "const",
  ],
  toml: [],
  json: ["true", "false", "null"],
  markdown: [],
  plain: [],
};

const BUILTINS: Record<string, string[]> = {
  python: [
    "range",
    "len",
    "print",
    "enumerate",
    "zip",
    "sum",
    "min",
    "max",
    "abs",
    "list",
    "dict",
    "set",
    "tuple",
    "int",
    "float",
    "str",
    "bool",
    "super",
  ],
  qasm: ["h", "cx", "rz", "rx", "ry", "x", "y", "z", "u", "cz", "swap"],
  toml: [],
  json: [],
  markdown: [],
  plain: [],
};

const TYPES: Record<string, string[]> = {
  python: [
    "Circuit",
    "Backend",
    "Result",
    "Optimizer",
    "Hamiltonian",
    "np",
    "Sequence",
    "Iterable",
    "Optional",
    "Callable",
    "QAOA",
    "Portfolio",
  ],
  qasm: [],
  toml: [],
  json: [],
  markdown: [],
  plain: [],
};

const COMMENT_PREFIX: Record<string, string | null> = {
  python: "#",
  qasm: "//",
  toml: "#",
  json: null,
  markdown: null,
  plain: null,
};

const WORD = /[A-Za-z_][A-Za-z0-9_]*/y;
const NUMBER = /\d+(?:\.\d+)?(?:e[+-]?\d+)?/iy;
const SPACE = /\s+/y;

function classify(word: string, lang: Lang, nextChar: string): TokenKind {
  if (KEYWORDS[lang]?.includes(word)) return "keyword";
  if (TYPES[lang]?.includes(word)) return "type";
  if (BUILTINS[lang]?.includes(word)) return "fn";
  // A word immediately followed by "(" is being called.
  if (nextChar === "(") return "fn";
  if (/^[A-Z]/.test(word) && lang === "python") return "type";
  return "ident";
}

/** Tokenize one line. Multi-line constructs are not supported by design. */
function tokenizeLine(line: string, lang: Lang): CodeLine {
  const out: CodeLine = [];
  const push = (t: string, k: TokenKind) => {
    if (!t) return;
    const last = out[out.length - 1];
    if (last && last.k === k) last.t += t;
    else out.push({ t, k });
  };

  const commentPrefix = COMMENT_PREFIX[lang];
  if (commentPrefix) {
    const trimmed = line.trimStart();
    if (trimmed.startsWith(commentPrefix)) {
      return [{ t: line, k: "comment" }];
    }
  }
  if (lang === "markdown") {
    if (line.trimStart().startsWith("#")) return [{ t: line, k: "keyword" }];
    return [{ t: line, k: "ident" }];
  }

  let i = 0;
  while (i < line.length) {
    const ch = line[i];

    SPACE.lastIndex = i;
    const ws = SPACE.exec(line);
    if (ws) {
      push(ws[0], "punct");
      i = SPACE.lastIndex;
      continue;
    }

    if (ch === '"' || ch === "'") {
      let j = i + 1;
      while (j < line.length && line[j] !== ch) {
        if (line[j] === "\\") j++;
        j++;
      }
      push(line.slice(i, Math.min(j + 1, line.length)), "string");
      i = j + 1;
      continue;
    }

    if (commentPrefix && line.startsWith(commentPrefix, i)) {
      push(line.slice(i), "comment");
      break;
    }

    NUMBER.lastIndex = i;
    const num = NUMBER.exec(line);
    if (num && /\d/.test(ch)) {
      push(num[0], "number");
      i = NUMBER.lastIndex;
      continue;
    }

    WORD.lastIndex = i;
    const word = WORD.exec(line);
    if (word) {
      i = WORD.lastIndex;
      push(word[0], classify(word[0], lang, line[i] ?? ""));
      continue;
    }

    push(ch, "punct");
    i++;
  }
  return out;
}

export function tokenize(source: string, lang: Lang): CodeLine[] {
  return source.split("\n").map((line) => tokenizeLine(line, lang));
}

export function langFor(path: string): Lang {
  if (path.endsWith(".py")) return "python";
  if (path.endsWith(".qasm")) return "qasm";
  if (path.endsWith(".toml")) return "toml";
  if (path.endsWith(".json")) return "json";
  if (path.endsWith(".md")) return "markdown";
  return "plain";
}
