/**
 * ANSI SGR colour codes in log text (what a library prints to a terminal),
 * as styled segments. Colours map to the 16 theme tokens `--ansi-0…15`
 * (index.css has a set per theme), never to raw colours: 256-colour and
 * true-colour codes snap to the nearest of the 16. Other escape sequences
 * are dropped, so they never show up as garbage.
 */

export type AnsiStyle = {
  fg?: number;
  bg?: number;
  bold?: boolean;
  dim?: boolean;
  italic?: boolean;
  underline?: boolean;
};

export type AnsiSegment = AnsiStyle & { text: string };

// xterm's default 16 colours: the reference for snapping 256/true colour.
const BASE: [number, number, number][] = [
  [0, 0, 0],
  [205, 0, 0],
  [0, 205, 0],
  [205, 205, 0],
  [0, 0, 238],
  [205, 0, 205],
  [0, 205, 205],
  [229, 229, 229],
  [127, 127, 127],
  [255, 0, 0],
  [0, 255, 0],
  [255, 255, 0],
  [92, 92, 255],
  [255, 0, 255],
  [0, 255, 255],
  [255, 255, 255],
];

function nearest([r, g, b]: [number, number, number]): number {
  let best = 0;
  let dist = Number.POSITIVE_INFINITY;
  BASE.forEach(([R, G, B], i) => {
    const d = (r - R) ** 2 + (g - G) ** 2 + (b - B) ** 2;
    if (d < dist) {
      dist = d;
      best = i;
    }
  });
  return best;
}

/** One of the 256 xterm colours, as one of the 16 tokens. */
export function from256(n: number): number {
  if (n < 16) return n;
  if (n >= 232) {
    const v = 8 + (n - 232) * 10;
    return nearest([v, v, v]);
  }
  const i = n - 16;
  const step = (x: number) => (x === 0 ? 0 : 55 + x * 40);
  return nearest([
    step(Math.floor(i / 36)),
    step(Math.floor(i / 6) % 6),
    step(i % 6),
  ]);
}

// CSI ... m (colours) and any other CSI / OSC sequence (dropped).
// biome-ignore lint/suspicious/noControlCharactersInRegex: ANSI escapes are control characters
const ESCAPE = /\u001b\[([0-9;]*)([A-Za-z])|\u001b\][^\u0007]*\u0007|\u001b[()][0-9A-Za-z]/g;

export function parseAnsi(text: string): AnsiSegment[] {
  const out: AnsiSegment[] = [];
  let style: AnsiStyle = {};
  let last = 0;
  const push = (t: string) => {
    if (!t) return;
    const prev = out[out.length - 1];
    if (prev && sameStyle(prev, style)) prev.text += t;
    else out.push({ ...style, text: t });
  };
  for (const m of text.matchAll(ESCAPE)) {
    push(text.slice(last, m.index));
    last = (m.index ?? 0) + m[0].length;
    if (m[2] !== "m") continue; // cursor moves, clears…: not text
    style = apply(style, (m[1] || "0").split(";").map((x) => Number(x) || 0));
  }
  push(text.slice(last));
  return out;
}

function apply(style: AnsiStyle, codes: number[]): AnsiStyle {
  const s = { ...style };
  for (let i = 0; i < codes.length; i++) {
    const c = codes[i];
    if (c === 0) {
      for (const k of Object.keys(s)) delete s[k as keyof AnsiStyle];
    } else if (c === 1) s.bold = true;
    else if (c === 2) s.dim = true;
    else if (c === 3) s.italic = true;
    else if (c === 4) s.underline = true;
    else if (c === 22) {
      s.bold = undefined;
      s.dim = undefined;
    } else if (c === 23) s.italic = undefined;
    else if (c === 24) s.underline = undefined;
    else if (c >= 30 && c <= 37) s.fg = c - 30;
    else if (c >= 90 && c <= 97) s.fg = c - 90 + 8;
    else if (c === 39) s.fg = undefined;
    else if (c >= 40 && c <= 47) s.bg = c - 40;
    else if (c >= 100 && c <= 107) s.bg = c - 100 + 8;
    else if (c === 49) s.bg = undefined;
    else if (c === 38 || c === 48) {
      const key = c === 38 ? "fg" : "bg";
      if (codes[i + 1] === 5 && codes[i + 2] !== undefined) {
        s[key] = from256(codes[i + 2]);
        i += 2;
      } else if (codes[i + 1] === 2 && codes[i + 4] !== undefined) {
        s[key] = nearest([codes[i + 2], codes[i + 3], codes[i + 4]]);
        i += 4;
      }
    }
  }
  for (const k of Object.keys(s) as (keyof AnsiStyle)[])
    if (s[k] === undefined) delete s[k];
  return s;
}

function sameStyle(a: AnsiStyle, b: AnsiStyle): boolean {
  return (
    a.fg === b.fg &&
    a.bg === b.bg &&
    !!a.bold === !!b.bold &&
    !!a.dim === !!b.dim &&
    !!a.italic === !!b.italic &&
    !!a.underline === !!b.underline
  );
}

/** Text without any escape sequences (for Copy). */
export const stripAnsi = (text: string) => text.replace(ESCAPE, "");
