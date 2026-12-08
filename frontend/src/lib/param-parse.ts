import { type Param, isSym, paramText } from "@/lib/circuit-model";

/**
 * Parse a gate-parameter field: numbers, `pi`, + − × ÷, parentheses, and at
 * most one symbol reference `name[i]` used affinely (e.g. `2*theta[0] + pi/4`).
 * A tiny recursive-descent parser — nothing is evaluated as code.
 */

type Affine = { k: number; c: number; sym?: { name: string; i: number } };

class ParseError extends Error {}

export function parseParam(text: string): Param {
  const src = text.replace(/π/g, "pi").replace(/θ/g, "theta").trim();
  if (!src) throw new ParseError("empty");
  let pos = 0;
  const peek = () => src[pos];
  const skip = () => {
    while (src[pos] === " ") pos++;
  };

  const combine = (a: Affine, b: Affine, op: string): Affine => {
    if (op === "+" || op === "-") {
      const s = op === "-" ? -1 : 1;
      if (
        a.sym &&
        b.sym &&
        (a.sym.name !== b.sym.name || a.sym.i !== b.sym.i)
      ) {
        throw new ParseError("only one symbol per parameter");
      }
      return { k: a.k + s * b.k, c: a.c + s * b.c, sym: a.sym ?? b.sym };
    }
    if (op === "*") {
      if (a.sym && b.sym)
        throw new ParseError("symbols cannot be multiplied together");
      if (a.sym) return { k: a.k * b.c, c: a.c * b.c, sym: a.sym };
      return { k: b.k * a.c, c: b.c * a.c, sym: b.sym };
    }
    if (b.sym) throw new ParseError("cannot divide by a symbol");
    if (b.c === 0) throw new ParseError("division by zero");
    return { k: a.k / b.c, c: a.c / b.c, sym: a.sym };
  };

  function expr(): Affine {
    let left = term();
    skip();
    while (peek() === "+" || peek() === "-") {
      const op = src[pos++];
      left = combine(left, term(), op);
      skip();
    }
    return left;
  }
  function term(): Affine {
    let left = unary();
    skip();
    while (peek() === "*" || peek() === "/") {
      const op = src[pos++];
      left = combine(left, unary(), op);
      skip();
    }
    return left;
  }
  function unary(): Affine {
    skip();
    if (peek() === "-") {
      pos++;
      const v = unary();
      return { k: -v.k, c: -v.c, sym: v.sym };
    }
    if (peek() === "+") {
      pos++;
      return unary();
    }
    return atom();
  }
  function atom(): Affine {
    skip();
    if (peek() === "(") {
      pos++;
      const v = expr();
      skip();
      if (src[pos++] !== ")") throw new ParseError("missing )");
      return v;
    }
    const num = /^\d*\.?\d+(?:e[+-]?\d+)?/i.exec(src.slice(pos));
    if (num) {
      pos += num[0].length;
      return { k: 0, c: Number(num[0]) };
    }
    const id = /^[A-Za-z_][A-Za-z0-9_]*/.exec(src.slice(pos));
    if (id) {
      pos += id[0].length;
      if (id[0] === "pi") return { k: 0, c: Math.PI };
      skip();
      let i = 0;
      if (peek() === "[") {
        const m = /^\[\s*(\d+)\s*\]/.exec(src.slice(pos));
        if (!m) throw new ParseError("expected [index]");
        pos += m[0].length;
        i = Number(m[1]);
      }
      return { k: 1, c: 0, sym: { name: id[0], i } };
    }
    throw new ParseError(`unexpected "${src.slice(pos, pos + 6)}"`);
  }

  const v = expr();
  skip();
  if (pos < src.length)
    throw new ParseError(`unexpected "${src.slice(pos, pos + 6)}"`);
  if (!Number.isFinite(v.c) || !Number.isFinite(v.k))
    throw new ParseError("not a finite number");
  if (!v.sym || v.k === 0) return v.c;
  return { sym: v.sym.name, i: v.sym.i, mul: v.k, add: v.c };
}

/** Text shown in a parameter field (symbols as `name[i]`). */
export function paramField(p: Param): string {
  if (!isSym(p)) return paramText(p).replace(/\.0$/, "");
  return paramText(p).replace(/(\w+)_(\d+)/, "$1[$2]");
}
