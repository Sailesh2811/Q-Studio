import type { Billing } from "@/lib/api/client";
import { cn } from "@/lib/cn";

/**
 * The beta label every price carries (Phase 1.12 decision 1): prices are
 * placeholders, and while the server does not charge, usage is metered only.
 */
export function betaPriceText(billing: Billing | undefined): string | null {
  if (!billing?.beta) return null;
  return billing.charging
    ? "Beta prices"
    : "Beta prices · metered, not charged";
}

export function BetaPriceNote({
  billing,
  className,
}: {
  billing: Billing | undefined;
  className?: string;
}) {
  const text = betaPriceText(billing);
  if (!text) return null;
  return (
    <span
      className={cn(
        "inline-flex w-fit items-center rounded border border-border px-1.5 py-px text-xxs font-medium text-muted-foreground",
        className,
      )}
      title={billing?.note ?? undefined}
      data-testid="beta-price"
    >
      {text}
    </span>
  );
}
