import { cn } from "@/lib/cn";
import type { Cell } from "@/lib/notebook/cells";
import { headings } from "@/lib/notebook/markdown";

type Entry = {
  key: string;
  path: string;
  label: string;
  depth: number;
  section: boolean;
};

/** Table of contents: composite sections and Text-cell headings, nested. */
export function outlineEntries(cells: Cell[]): Entry[] {
  const out: Entry[] = [];
  const walk = (list: Cell[]) => {
    for (const c of list) {
      if (c.kind === "section") {
        out.push({
          key: c.path,
          path: c.path,
          label: c.label,
          depth: c.depth,
          section: true,
        });
        walk(c.children);
      } else if (c.kind === "text") {
        for (const [i, h] of headings(c.markdown).entries())
          out.push({
            key: `${c.path}#${i}`,
            path: c.path,
            label: h.text,
            depth: c.depth + h.level - 1,
            section: false,
          });
      }
    }
  };
  walk(cells);
  return out;
}

export function Outline({
  cells,
  focusPath,
  onJump,
}: {
  cells: Cell[];
  focusPath: string | null;
  onJump: (path: string) => void;
}) {
  const entries = outlineEntries(cells);
  return (
    <nav aria-label="Notebook outline" className="flex flex-col gap-0.5 p-2">
      <h2 className="px-2 pb-1 text-[11px] font-medium uppercase tracking-wide text-faint">
        Outline
      </h2>
      {entries.length === 0 ? (
        <p className="px-2 text-caption text-faint">
          Headings in Text cells and composite sections appear here.
        </p>
      ) : (
        entries.map((e) => (
          <button
            key={e.key}
            type="button"
            onClick={() => onJump(e.path)}
            style={{ paddingLeft: 8 + e.depth * 12 }}
            className={cn(
              "truncate rounded py-0.5 pr-2 text-left text-[12.5px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
              focusPath === e.path
                ? "bg-tab-active text-foreground"
                : "text-muted-foreground hover:bg-panel-raised hover:text-foreground",
              e.section && "font-medium",
            )}
          >
            {e.label}
          </button>
        ))
      )}
    </nav>
  );
}
