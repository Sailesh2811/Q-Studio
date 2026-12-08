import { Loader2 } from "lucide-react";

/** What a pane shows while its code (a lazily loaded chunk) or its first data arrives. */
export function PaneLoading({ what }: { what: string }) {
  return (
    <output className="flex h-full min-h-24 w-full items-center justify-center gap-2 text-caption text-muted-foreground">
      <Loader2
        className="h-3.5 w-3.5 animate-spin motion-reduce:animate-none"
        aria-hidden="true"
      />
      {what}…
    </output>
  );
}
