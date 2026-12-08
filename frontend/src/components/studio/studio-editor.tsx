import { langFor, tokenize } from "@/lib/tokenize";
import type { TokenKind } from "@/types";
import { useMemo } from "react";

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

/** Minimum lines rendered, so a short file still fills the gutter. */
const MIN_LINES = 34;

/**
 * A read-only code view: line-number gutter plus tokenised source. Not an
 * editor — files are views of workflows, which are edited on the canvas.
 */
export function StudioEditor({
  path,
  source,
}: {
  path: string;
  source: string;
}) {
  const lines = useMemo(
    () => tokenize(source.replace(/\n$/, ""), langFor(path)),
    [path, source],
  );

  const gutterCount = Math.max(lines.length, MIN_LINES);

  return (
    <div className="custom-scroll h-full w-full overflow-auto bg-background">
      <div className="flex min-h-full min-w-max">
        <div
          aria-hidden="true"
          className="sticky left-0 z-10 w-14 shrink-0 select-none bg-background pr-3 pt-2 text-right font-mono text-[13px] leading-code-line text-faint"
        >
          {Array.from({ length: gutterCount }, (_, i) => i + 1).map((n) => (
            <div key={n}>{n}</div>
          ))}
        </div>

        <pre className="flex-1 pb-24 pl-3 pr-8 pt-2 font-mono text-[13px] leading-code-line">
          <code>
            {lines.map((line, index) => (
              // Source lines are static and never reorder.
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
    </div>
  );
}
