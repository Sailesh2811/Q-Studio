import { cn } from "@/lib/cn";

/**
 * The product wordmark, set in type: "Qaulium Studio" (one name in the app and the docs).
 *
 * There is no logo file yet (the fork's leftover Langflow marks were
 * removed). If a real Qaulium wordmark turns up, it belongs here.
 */
export function QauliumLogo({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        "shrink-0 select-none text-[13px] font-semibold tracking-tight text-foreground",
        className,
      )}
    >
      Qaulium Studio
    </span>
  );
}
