import { cn } from "@/lib/cn";
import type { LucideIcon } from "lucide-react";
import type { ButtonHTMLAttributes } from "react";

/**
 * One row of a list on the start screen (the sign-in choice, Start): an icon in the accent, what it
 * is, and when a sentence is needed, what happens. Plain rows on the window's own ground, lit on
 * hover; the icon and the words carry the row, nothing is boxed.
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
        "group flex w-full items-center gap-3 rounded-md px-2 py-1.5 text-left transition-colors",
        "hover:bg-panel focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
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
        <span className="truncate text-body text-foreground">{label}</span>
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

/** A list of rows. */
export function ChoiceList({
  className,
  children,
}: {
  className?: string;
  children: React.ReactNode;
}) {
  return (
    <div className={cn("qs-stagger flex flex-col", className)}>{children}</div>
  );
}
