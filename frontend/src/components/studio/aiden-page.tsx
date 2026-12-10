import { AidenBody } from "@/components/studio/aiden-panel";

/**
 * Aiden's page: the same message as the panel at the right, for a tab that
 * was opened before Aiden moved there. Aiden is not in this release.
 */
export function AidenPage() {
  return (
    <div className="flex h-full items-center justify-center bg-background p-8">
      <AidenBody wide />
    </div>
  );
}
