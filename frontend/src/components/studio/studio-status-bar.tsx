import { FileIcon } from "@/components/studio/file-icon";
import { useContributions } from "@/lib/contributions";
import { PanelLeft } from "lucide-react";

/** 30px status bar: the sidebar toggle and a ">"-separated breadcrumb. */
export function StudioStatusBar({
  projectName,
  breadcrumb,
  onToggleSidebar,
}: {
  projectName: string;
  breadcrumb: string[];
  onToggleSidebar: () => void;
}) {
  const leaf = breadcrumb[breadcrumb.length - 1];
  const items = useContributions("statusbar");

  return (
    <footer className="flex h-statusbar shrink-0 items-center gap-1 bg-background pl-1 pr-3 text-[12px] text-muted-foreground">
      <button
        type="button"
        aria-label="Toggle sidebar"
        onClick={onToggleSidebar}
        className="flex h-6 w-6 items-center justify-center rounded text-faint transition-colors hover:bg-panel hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        <PanelLeft
          className="h-3.5 w-3.5"
          strokeWidth={1.5}
          aria-hidden="true"
        />
      </button>

      <nav
        aria-label="Location"
        className="ml-2 flex min-w-0 items-center gap-1.5"
      >
        <span className="flex h-3.5 w-3.5 shrink-0 items-center justify-center rounded-[3px] bg-[#6A4AF0] text-[7px] font-bold text-white">
          QS
        </span>
        <span className="shrink-0 text-foreground">{projectName}</span>
        {breadcrumb.map((crumb, index) => (
          <span key={crumb} className="flex min-w-0 items-center gap-1.5">
            <ChevronRightGlyph />
            {index === breadcrumb.length - 1 ? (
              <span className="flex min-w-0 items-center gap-1">
                <FileIcon name={leaf} kind="file" />
                <span className="truncate text-foreground">{crumb}</span>
              </span>
            ) : (
              <span className="truncate">{crumb}</span>
            )}
          </span>
        ))}
      </nav>
      {items.length ? (
        <div className="ml-auto flex shrink-0 items-center gap-3">
          {items.map((item) =>
            item.run ? (
              <button
                key={item.id}
                type="button"
                title={item.title}
                onClick={item.run}
                className="truncate text-muted-foreground hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
              >
                {item.label}
              </button>
            ) : (
              <span key={item.id} title={item.title} className="truncate">
                {item.label}
              </span>
            ),
          )}
        </div>
      ) : null}
    </footer>
  );
}

function ChevronRightGlyph() {
  return (
    <span className="shrink-0 text-faint" aria-hidden="true">
      &gt;
    </span>
  );
}
