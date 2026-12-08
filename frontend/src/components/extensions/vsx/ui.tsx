import { type KeyboardEvent, type ReactNode, useId, useRef } from "react";
import type { Compat, CompatStatus } from "@/lib/api/vsx";
import { cn } from "@/lib/cn";
import { compatLabel } from "./model";

export const btn = (kind: "primary" | "plain" | "danger" = "plain") =>
  cn(
    "h-7 rounded-md px-3 text-[13px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-60",
    kind === "primary" && "bg-foreground text-background hover:bg-foreground/90",
    kind === "plain" && "bg-background text-foreground ring-1 ring-ink/10 hover:bg-panel-raised",
    kind === "danger" && "bg-background text-status-error ring-1 ring-status-error/40 hover:bg-panel-raised",
  );

export const field =
  "h-8 rounded-md bg-background px-2 text-[13px] text-foreground ring-1 ring-ink/10 focus-visible:outline-none focus-visible:ring-ring";

const TONE: Record<CompatStatus, string> = {
  supported: "text-status-ok ring-status-ok/40",
  partial: "text-status-warn ring-status-warn/40",
  unsupported: "text-status-error ring-status-error/40",
  unknown: "text-muted-foreground ring-ink/10",
};

/** The compatibility badge; the reasons are in its tooltip and, for screen readers, its accessible description. */
export function CompatBadge({ compat }: { compat: Compat }) {
  const id = useId();
  const reasons = compat.reasons.length ? compat.reasons.join("\n") : "";
  return (
    <span
      title={reasons || compatLabel(compat.status)}
      aria-describedby={reasons ? id : undefined}
      className={cn("inline-flex items-center rounded-full px-2 py-0.5 text-[11px] ring-1", TONE[compat.status])}
      data-compat={compat.status}
    >
      {compatLabel(compat.status)}
      {reasons ? (
        <span id={id} className="sr-only">
          {`: ${compat.reasons.join("; ")}`}
        </span>
      ) : null}
    </span>
  );
}

export type TabDef<T extends string> = { id: T; label: string };

/** Tabs with roving focus: Left/Right/Home/End move between tabs. */
export function Tabs<T extends string>({
  label,
  tabs,
  value,
  onChange,
  idPrefix,
  className,
}: {
  label: string;
  tabs: TabDef<T>[];
  value: T;
  onChange: (t: T) => void;
  idPrefix: string;
  className?: string;
}) {
  const refs = useRef(new Map<T, HTMLButtonElement>());
  const onKey = (e: KeyboardEvent) => {
    const i = tabs.findIndex((t) => t.id === value);
    let next = -1;
    if (e.key === "ArrowRight") next = (i + 1) % tabs.length;
    else if (e.key === "ArrowLeft") next = (i - 1 + tabs.length) % tabs.length;
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = tabs.length - 1;
    if (next < 0) return;
    e.preventDefault();
    const t = tabs[next];
    onChange(t.id);
    refs.current.get(t.id)?.focus();
  };
  return (
    <div role="tablist" aria-label={label} onKeyDown={onKey} className={cn("flex flex-wrap items-center gap-1", className)}>
      {tabs.map((t) => (
        <button
          key={t.id}
          ref={(el) => {
            if (el) refs.current.set(t.id, el);
          }}
          id={`${idPrefix}-tab-${t.id}`}
          type="button"
          role="tab"
          aria-selected={value === t.id}
          aria-controls={`${idPrefix}-panel`}
          tabIndex={value === t.id ? 0 : -1}
          onClick={() => onChange(t.id)}
          className={cn(
            "h-7 rounded-md px-2.5 text-[13px] focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
            value === t.id ? "bg-tab-active text-foreground" : "text-muted-foreground hover:text-foreground",
          )}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

export function Panel<T extends string>({
  idPrefix,
  tab,
  children,
  className,
}: {
  idPrefix: string;
  tab: T;
  children: ReactNode;
  className?: string;
}) {
  return (
    <div role="tabpanel" id={`${idPrefix}-panel`} aria-labelledby={`${idPrefix}-tab-${tab}`} className={className}>
      {children}
    </div>
  );
}

/** A loading / error / empty block with a reason and a retry. */
export function StateBlock({
  kind,
  children,
  onRetry,
}: {
  kind: "loading" | "error" | "empty";
  children: ReactNode;
  onRetry?: () => void;
}) {
  return (
    <div
      role={kind === "error" ? "alert" : "status"}
      className={cn("flex flex-wrap items-center gap-3 px-1 py-3 text-[13px]", kind === "error" ? "text-status-error" : "text-muted-foreground")}
    >
      <span>{children}</span>
      {onRetry ? (
        <button type="button" onClick={onRetry} className={btn()}>
          Retry
        </button>
      ) : null}
    </div>
  );
}

export function ExtIcon({ url, name }: { url?: string | null; name: string }) {
  const https = url && /^https:\/\//i.test(url) ? url : null;
  return https ? (
    <img src={https} alt="" loading="lazy" referrerPolicy="no-referrer" className="h-10 w-10 shrink-0 rounded-md bg-panel object-contain" />
  ) : (
    <span aria-hidden="true" className="flex h-10 w-10 shrink-0 items-center justify-center rounded-md bg-panel text-[15px] font-semibold text-muted-foreground">
      {name.slice(0, 1).toUpperCase()}
    </span>
  );
}
