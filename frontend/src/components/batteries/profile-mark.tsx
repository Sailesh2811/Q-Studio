import { cn } from "@/lib/cn";
import { BadgeCheck } from "lucide-react";

/**
 * A user's initial, with the cosmetic perks they switched on: an animated
 * ring in their plan colour (static under reduced motion) and a badge.
 */
export function ProfileMark({
  name,
  color,
  ring,
  badge,
  size = 18,
}: {
  name: string;
  color: string;
  ring: boolean;
  badge: boolean;
  size?: number;
}) {
  const initial = (name.trim()[0] ?? "?").toUpperCase();
  return (
    <span className="relative inline-flex shrink-0 items-center">
      <span
        className="relative inline-flex items-center justify-center"
        style={{ width: size, height: size }}
      >
        {ring ? (
          <span
            aria-hidden="true"
            className="absolute -inset-[2px] rounded-full motion-safe:animate-ring-spin"
            style={{
              background: `conic-gradient(${color}, transparent 40%, ${color} 70%, transparent, ${color})`,
            }}
          />
        ) : null}
        <span
          className={cn(
            "relative flex h-full w-full items-center justify-center rounded-full bg-panel-raised font-medium text-foreground",
          )}
          style={{ fontSize: size * 0.5 }}
        >
          {initial}
        </span>
      </span>
      {badge ? (
        <BadgeCheck
          aria-label="plan badge"
          className="-ml-1 -mt-2.5 h-3 w-3"
          style={{ color }}
          strokeWidth={2.25}
        />
      ) : null}
    </span>
  );
}
