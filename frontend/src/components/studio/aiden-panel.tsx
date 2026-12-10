import { cn } from "@/lib/cn";
import { SendHorizontal, X } from "lucide-react";

export const AIDEN_TITLE = "Aiden";

/**
 * Aiden's mark: three rings turning at their own pace around a core that
 * breathes, in the accent (styles/index.css, `.qs-aiden-mark`). Decorative:
 * it carries no state, and it costs the CPU nothing (transforms only).
 */
export function AidenMark({
  size = 96,
  className,
}: {
  size?: number;
  className?: string;
}) {
  return (
    <span
      className={cn("qs-aiden-mark", className)}
      style={{ width: size, height: size }}
      aria-hidden="true"
    >
      <span className="qs-aiden-ring" />
      <span className="qs-aiden-ring" />
      <span className="qs-aiden-ring" />
      <span className="qs-aiden-core" />
    </span>
  );
}

/**
 * What Aiden's panel says while Aiden is not in this release: who it is,
 * that it is coming, and that it is in pilot trials. Large enough to read
 * from across the workspace.
 */
export function AidenBody({ wide = false }: { wide?: boolean }) {
  return (
    <div
      className={cn(
        "flex flex-col items-center gap-5 text-center",
        wide ? "max-w-lg" : "max-w-xs",
      )}
      data-aiden-body
    >
      <AidenMark size={wide ? 128 : 104} />
      <h3 className="m-0 text-heading-2 text-foreground">
        Aiden, Qaulium's own AI, is ready to assist you.
      </h3>
      <div className="flex flex-col items-center gap-2">
        <span className="rounded-full bg-accent/15 px-3 py-1 text-title text-accent">
          Coming soon
        </span>
        <p className="m-0 text-title font-medium text-foreground">
          In pilot trials now.
        </p>
      </div>
      <p className="m-0 text-body-sm text-muted-foreground">
        Aiden is Qaulium Studio's assistant. It will build, explain and change
        workflows from a conversation, and run them for you. This copy of Studio
        does not include it yet.
      </p>
      <p className="m-0 text-caption text-faint">
        Until then: the Components panel at the left, the examples on the start
        screen, and the documentation.
      </p>
    </div>
  );
}

/**
 * Aiden's panel at the far right of the workspace, opened by the Aiden button
 * in the top bar (or the rail, or View › Appearance). While Aiden is not in
 * this release it shows what is coming; the message box is there, off, so the
 * panel already has the shape the conversation will take.
 */
export function AidenPanel({ onClose }: { onClose: () => void }) {
  return (
    <aside
      data-studio-area="aiden"
      aria-label={AIDEN_TITLE}
      className="flex w-[22rem] shrink-0 flex-col overflow-hidden rounded-lg bg-panel motion-safe:animate-fade-in"
    >
      <div className="flex h-[34px] shrink-0 items-center gap-1 pl-3 pr-1.5">
        <h2 className="m-0 min-w-0 truncate text-mmd font-semibold text-foreground">
          {AIDEN_TITLE}
        </h2>
        <button
          type="button"
          aria-label="Close Aiden"
          onClick={onClose}
          className="ml-auto flex h-6 w-6 items-center justify-center rounded text-faint transition-colors hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
        >
          <X className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>

      <div className="custom-scroll flex min-h-0 flex-1 flex-col items-center overflow-y-auto px-5 pb-6 pt-8">
        <AidenBody />
      </div>

      <div className="shrink-0 px-3 pb-3">
        <div
          className="flex items-end gap-2 rounded-lg bg-background px-3 py-2 opacity-60"
          aria-disabled="true"
        >
          <span className="min-w-0 flex-1 text-body-sm text-faint">
            Ask Aiden about this workflow
          </span>
          <button
            type="button"
            disabled
            aria-label="Send to Aiden (not in this release)"
            className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-faint"
          >
            <SendHorizontal className="h-4 w-4" aria-hidden="true" />
          </button>
        </div>
        <p className="m-0 mt-1.5 px-1 text-[11px] text-faint">
          Messages are off until Aiden is in your copy of Studio.
        </p>
      </div>
    </aside>
  );
}
