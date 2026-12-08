import { BatteryCells } from "@/components/batteries/battery-cells";
import {
  type Batteries,
  batteriesChanged,
  fmtBatteries,
} from "@/hooks/use-batteries";
import { api } from "@/lib/api/client";
import { Gift } from "lucide-react";

/**
 * A gift arriving: a card that rises in (no motion under reduced motion)
 * with who sent it, how much and their note. It never blocks the page;
 * "Thanks" marks it seen so it is shown once.
 */
export function GiftCard({ batteries }: { batteries: Batteries }) {
  const s = batteries.status;
  const gift = s?.enabled ? s.gifts[0] : undefined;
  if (!gift) return null;
  return (
    <output className="pointer-events-auto fixed bottom-14 right-6 z-50 w-72 rounded-xl bg-panel p-4 shadow-overlay ring-1 ring-ink/10 motion-safe:animate-gift-in">
      <div className="flex items-start gap-3">
        <span className="relative flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#7B5CFA]/20">
          <Gift className="h-4.5 w-4.5 text-[#B5A6FF]" aria-hidden="true" />
          <span
            className="absolute -right-1 -top-1 h-2.5 w-2.5 rounded-full bg-[#E0A33B] motion-safe:animate-spark"
            aria-hidden="true"
          />
        </span>
        <div className="flex min-w-0 flex-1 flex-col gap-1">
          <span className="text-[13px] font-medium text-foreground">
            {fmtBatteries(gift.batteries)} batteries from{" "}
            {gift.from ?? "someone"}
          </span>
          {gift.note ? (
            <span className="text-caption text-muted-foreground">
              “{gift.note}”
            </span>
          ) : null}
          <BatteryCells level={gift.batteries} />
        </div>
      </div>
      <div className="mt-3 flex justify-end">
        <button
          type="button"
          onClick={() =>
            api
              .giftSeen(gift.id)
              .catch(() => undefined)
              .finally(batteriesChanged)
          }
          className="h-7 rounded-lg bg-foreground px-3 text-[12px] font-medium text-background hover:bg-ink/90"
        >
          Thanks
        </button>
      </div>
    </output>
  );
}
