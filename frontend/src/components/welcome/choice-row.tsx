import { cn } from "@/lib/cn";
import type { LucideIcon } from "lucide-react";
import type { ButtonHTMLAttributes, HTMLAttributes } from "react";

/**
 * One row of a choice list on the start screen (the sign-in choices, Start): an icon, what it is
 * and what happens. Rows sit on one panel surface separated by window-tone hairlines (the divider
 * tone equals the panel's in dark mode, so it would vanish there; docs/DESIGN.md, rule 4);
 * the sign-in rows and the Start rows share this surface, so one becomes the other in place.
 */
export function ChoiceRow({
  icon: Icon,
  label,
  detail,
  trailing,
  className,
  ...rest
}: {
  icon: LucideIcon;
  label: string;
  detail?: string;
  /** A short value at the right edge (a time), when there is one. */
  trailing?: string;
} & ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      type="button"
      {...rest}
      className={cn(
        "group flex w-full items-center gap-3 px-4 py-3 text-left transition-colors",
        "hover:bg-panel-raised focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring",
        "disabled:cursor-not-allowed disabled:opacity-60 disabled:hover:bg-transparent",
        className,
      )}
    >
      <Icon
        className="h-4 w-4 shrink-0 text-accent transition-colors group-disabled:text-muted-foreground"
        strokeWidth={1.5}
        aria-hidden="true"
      />
      <span className="flex min-w-0 flex-1 flex-col">
        <span className="truncate text-body font-medium text-foreground">
          {label}
        </span>
        {detail ? (
          <span className="text-caption text-muted-foreground">{detail}</span>
        ) : null}
      </span>
      {trailing ? (
        <span className="shrink-0 text-caption text-faint">{trailing}</span>
      ) : null}
    </button>
  );
}

/** The surface the rows sit on. */
export function ChoiceList({
  className,
  children,
  ...rest
}: HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      {...rest}
      className={cn(
        "flex flex-col divide-y divide-background overflow-hidden rounded-lg bg-panel",
        className,
      )}
    >
      {children}
    </div>
  );
}
