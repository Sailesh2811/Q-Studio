import { Sparkles } from "lucide-react";

/**
 * Aiden's place in the shell. Aiden, Studio's assistant, is not in this
 * release: the page says so, and what it is for, so the rail button is honest.
 */
export function AidenPage() {
  return (
    <div className="flex h-full items-center justify-center bg-background p-8">
      <div className="flex max-w-md flex-col items-center gap-3 text-center">
        <Sparkles
          className="h-6 w-6 text-accent"
          strokeWidth={1.25}
          aria-hidden="true"
        />
        <h1 className="m-0 text-heading-3 text-foreground">
          Aiden is not in this release
        </h1>
        <p className="m-0 text-body-sm text-muted-foreground">
          Aiden is Qaulium Studio's assistant. It will build, explain and change
          workflows from a conversation, and run them for you. This copy of
          Studio does not include it.
        </p>
        <p className="m-0 text-caption text-faint">
          Until then: the Components panel at the left, the examples on the
          start screen, and the documentation.
        </p>
      </div>
    </div>
  );
}
