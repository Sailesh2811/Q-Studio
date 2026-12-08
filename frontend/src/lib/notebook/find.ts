/**
 * Find and replace across the notebook: pure, so the panel and tests share it.
 * Options: regular expression, match case, whole word. A bad regular
 * expression is reported, never thrown.
 */

export type FindOptions = {
  query: string;
  regex: boolean;
  matchCase: boolean;
  wholeWord: boolean;
};

export type Match = {
  /** Offset in the text. */
  index: number;
  length: number;
  /** 1-based line and column. */
  line: number;
  col: number;
  /** The line it is on, for the result list. */
  preview: string;
};

const escapeRe = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

export function matcher(o: FindOptions): RegExp | { error: string } | null {
  if (!o.query) return null;
  let source = o.regex ? o.query : escapeRe(o.query);
  if (o.wholeWord) source = `\\b(?:${source})\\b`;
  try {
    const re = new RegExp(source, o.matchCase ? "gu" : "giu");
    // A pattern that matches the empty string would never advance.
    if (re.test("")) return { error: "This pattern matches empty text." };
    re.lastIndex = 0;
    return re;
  } catch (e) {
    return {
      error: (e as Error).message.replace(/^Invalid regular expression: /, ""),
    };
  }
}

export function findAll(text: string, re: RegExp): Match[] {
  const out: Match[] = [];
  const starts = [0];
  for (let i = 0; i < text.length; i++)
    if (text[i] === "\n") starts.push(i + 1);
  re.lastIndex = 0;
  for (const m of text.matchAll(re)) {
    const index = m.index ?? 0;
    let line = 0;
    while (line + 1 < starts.length && starts[line + 1] <= index) line++;
    const end = text.indexOf("\n", starts[line]);
    out.push({
      index,
      length: m[0].length,
      line: line + 1,
      col: index - starts[line] + 1,
      preview: text.slice(starts[line], end === -1 ? undefined : end),
    });
  }
  return out;
}

/** Replace every match, or only the `nth` one. `$1`… work with regular expressions. */
export function replace(
  text: string,
  re: RegExp,
  replacement: string,
  nth?: number,
): string {
  let i = -1;
  re.lastIndex = 0;
  return text.replace(re, (...args) => {
    i++;
    if (nth !== undefined && i !== nth) return args[0] as string;
    const groups = args.slice(1, -2) as string[];
    return replacement.replace(
      /\$(\d)/g,
      (_, d: string) => groups[Number(d) - 1] ?? "",
    );
  });
}
