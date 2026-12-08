import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { CATEGORIES, TEMPLATES, type TemplateCategory } from "@/data/templates";
import { cn } from "@/lib/cn";
import { type TemplateInfo, templateInfo } from "@/lib/templates";
import { Search } from "lucide-react";
import { useMemo, useState } from "react";

/**
 * The Templates gallery: read-only workflows shipped with this release.
 * "Use template" copies one into the project as the user's own workflow
 * (with a "Created from template" note); later releases never touch copies.
 */
export function TemplatesGallery({
  open,
  onOpenChange,
  onUse,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onUse: (templateId: string) => void;
}) {
  const [q, setQ] = useState("");
  const [cat, setCat] = useState<TemplateCategory | null>(null);
  const all = useMemo(
    () => TEMPLATES.map((t) => templateInfo(t.id, t.doc)),
    [],
  );
  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const inCat = cat ? all.filter((t) => t.category === cat) : all;
    if (!needle) return inCat;
    return inCat.filter((t) =>
      [t.title, t.description, t.demonstrates, ...t.tags]
        .join(" ")
        .toLowerCase()
        .includes(needle),
    );
  }, [all, q, cat]);
  const counts = useMemo(() => {
    const c = new Map<TemplateCategory, number>();
    for (const t of all) c.set(t.category, (c.get(t.category) ?? 0) + 1);
    return c;
  }, [all]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="h-[min(44rem,90vh)] w-[min(60rem,94vw)] gap-3 p-5">
        <DialogTitle className="text-heading-3">Templates</DialogTitle>
        <p className="text-body-sm text-muted-foreground">
          Workflows that ship with this release. Using one copies it into this
          project as your own workflow.
        </p>
        <label className="flex items-center gap-2 rounded-md bg-background px-2 ring-1 ring-divider focus-within:ring-ring">
          <Search className="h-3.5 w-3.5 text-faint" aria-hidden="true" />
          <input
            aria-label="Search templates"
            placeholder="Search templates"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            className="h-8 min-w-0 flex-1 bg-transparent text-body-sm text-foreground placeholder:text-muted-foreground focus:outline-none"
          />
        </label>
        <fieldset
          aria-label="Filter by category"
          className="flex flex-wrap gap-1.5"
        >
          {[null, ...CATEGORIES].map((c) => (
            <button
              key={c ?? "all"}
              type="button"
              aria-pressed={cat === c}
              onClick={() => setCat(c)}
              className={cn(
                "rounded-full px-2.5 py-0.5 text-caption ring-1 ring-divider",
                "focus-visible:outline-none focus-visible:ring-ring",
                cat === c
                  ? "bg-foreground text-background"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {c ?? "All"}{" "}
              {/* No opacity: a dimmed count failed contrast (3.2:1 to 3.8:1, axe). */}
              <span>{c ? (counts.get(c) ?? 0) : all.length}</span>
            </button>
          ))}
        </fieldset>
        <ul className="grid min-h-0 flex-1 auto-rows-min grid-cols-1 gap-3 overflow-y-auto pr-1 sm:grid-cols-2 lg:grid-cols-3">
          {shown.map((t) => (
            <TemplateCard
              key={t.id}
              t={t}
              onUse={() => {
                onUse(t.id);
                onOpenChange(false);
              }}
            />
          ))}
          {shown.length === 0 ? (
            <li className="col-span-full py-8 text-center text-body-sm text-muted-foreground">
              No template matches “{q}”{cat ? ` in ${cat}` : ""}.
            </li>
          ) : null}
        </ul>
      </DialogContent>
    </Dialog>
  );
}

function TemplateCard({ t, onUse }: { t: TemplateInfo; onUse: () => void }) {
  return (
    <li className="flex flex-col gap-2 rounded-lg bg-background p-3 ring-1 ring-divider">
      <div className="flex items-start justify-between gap-2">
        <h3 className="min-w-0 text-title text-foreground" title={t.title}>
          {t.title}
        </h3>
        {t.verified ? (
          <span
            className="shrink-0 rounded bg-status-ok/15 px-1.5 py-0.5 text-caption text-status-ok"
            title={`Its CI test passed on ${t.verified.date} (run ${t.verified.run}, ${t.verified.sha.slice(0, 7)})`}
          >
            ✓ Verified {t.verified.date}
          </span>
        ) : t.experimental ? (
          <span
            className="shrink-0 rounded bg-status-warn/15 px-1.5 py-0.5 text-caption text-status-warn"
            title={t.experimental}
          >
            Experimental
          </span>
        ) : null}
      </div>
      <p className="line-clamp-3 text-body-sm text-muted-foreground">
        {t.description}
      </p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3 gap-y-0.5 text-caption">
        {t.demonstrates ? (
          <>
            <dt className="text-faint">Shows</dt>
            <dd className="text-foreground">{t.demonstrates}</dd>
          </>
        ) : null}
        <dt className="text-faint">Qubits</dt>
        <dd className="text-foreground">{t.qubits ?? "—"}</dd>
        <dt className="text-faint">Backends</dt>
        <dd className="text-foreground">
          {t.backends.length ? t.backends.join(", ") : "any"}
        </dd>
        <dt className="text-faint">Version</dt>
        <dd className="text-foreground">{t.version}</dd>
        {t.experimental ? (
          <>
            <dt className="text-faint">Status</dt>
            <dd className="text-foreground">Experimental: {t.experimental}</dd>
          </>
        ) : null}
      </dl>
      {t.tags.length ? (
        <ul className="flex flex-wrap gap-1">
          {t.tags.map((tag) => (
            <li
              key={tag}
              className="rounded bg-panel px-1.5 py-0.5 text-caption text-muted-foreground"
            >
              {tag}
            </li>
          ))}
        </ul>
      ) : null}
      <button
        type="button"
        onClick={onUse}
        className={cn(
          "mt-auto self-start rounded-md bg-foreground px-3 py-1 text-body-sm font-medium text-background hover:bg-foreground/90",
          "focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
        )}
      >
        Use template
      </button>
    </li>
  );
}
