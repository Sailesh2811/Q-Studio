import { StudioFlowCanvas } from "@/components/flow/studio-flow-canvas";
import { WorkflowLiveResultsView } from "@/components/workflow/workflow-live-results-view";
import type { Account } from "@/hooks/use-account";
import { type RunRecord, type SharedWorkflow, api } from "@/lib/api/client";
import { type WorkflowDoc, fromWorkflowDoc } from "@/lib/workflow-file";
import { GitFork, Loader2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";

/**
 * A shared link, read-only: the workflow as it was shared, and the results
 * of the run that came with it. Fork copies it into your own account.
 */
export function ShareScreen({
  token,
  account,
  onForked,
  onClose,
}: {
  token: string;
  account: Account;
  onForked: (doc: WorkflowDoc) => void;
  onClose: () => void;
}) {
  const [shared, setShared] = useState<SharedWorkflow | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [forking, setForking] = useState(false);
  const [tab, setTab] = useState<"graph" | "results">("graph");

  useEffect(() => {
    api
      .shared(token)
      .then(setShared)
      .catch((e: Error) => setError(e.message));
  }, [token]);

  const flow = useMemo(() => {
    if (!shared) return null;
    try {
      return fromWorkflowDoc(shared.doc).state;
    } catch (e) {
      setError(
        `This build cannot open the shared graph: ${(e as Error).message}`,
      );
      return null;
    }
  }, [shared]);

  const signedIn = account.status === "signed-in";
  const fork = async () => {
    setForking(true);
    setError(null);
    try {
      const res = await api.fork(token);
      onForked(res.doc);
    } catch (e) {
      setError((e as Error).message);
      setForking(false);
    }
  };

  return (
    <div className="flex h-full w-full flex-col bg-background">
      <header className="flex h-12 shrink-0 items-center gap-3 border-b border-ink/[0.06] px-4">
        <span className="text-[13px] font-semibold text-foreground">
          {shared?.name ?? "Shared workflow"}
        </span>
        {shared ? (
          <span className="text-caption text-faint">
            shared by {shared.shared_by ?? "someone"} ·{" "}
            {new Date(shared.created * 1000).toLocaleDateString()} · read-only
            {shared.forks ? ` · forked ${shared.forks}×` : ""}
          </span>
        ) : null}
        <div className="ml-auto flex items-center gap-2">
          {shared?.run?.result ? (
            <div className="flex rounded-lg bg-panel p-0.5 text-[12px]">
              {(["graph", "results"] as const).map((t) => (
                <button
                  key={t}
                  type="button"
                  onClick={() => setTab(t)}
                  className={
                    tab === t
                      ? "rounded-md bg-tab-active px-2.5 py-1 text-foreground"
                      : "rounded-md px-2.5 py-1 text-muted-foreground hover:text-foreground"
                  }
                >
                  {t === "graph" ? "Graph" : "Results"}
                </button>
              ))}
            </div>
          ) : null}
          <button
            type="button"
            disabled={!shared || !signedIn || forking}
            onClick={fork}
            className="flex h-8 items-center gap-1.5 rounded-lg bg-foreground px-3 text-[13px] font-medium text-background disabled:opacity-40"
          >
            {forking ? (
              <Loader2 className="h-3.5 w-3.5 animate-spin" />
            ) : (
              <GitFork className="h-3.5 w-3.5" />
            )}
            Fork into my project
          </button>
          <button
            type="button"
            onClick={onClose}
            className="h-8 rounded-lg bg-panel px-3 text-[13px] text-foreground hover:bg-panel-raised"
          >
            Close
          </button>
        </div>
      </header>

      {error ? (
        <p className="px-4 py-2 text-caption text-port-params">{error}</p>
      ) : null}
      <div className="relative min-h-0 flex-1">
        {!shared && !error ? (
          <p className="flex items-center gap-2 p-6 text-caption text-faint">
            <Loader2 className="h-3.5 w-3.5 animate-spin" /> Loading…
          </p>
        ) : tab === "results" && shared?.run?.result ? (
          <WorkflowLiveResultsView record={shared.run as RunRecord} />
        ) : flow ? (
          <StudioFlowCanvas
            path={`share:${token}`}
            state={flow}
            onChange={() => {}}
            readOnly
          />
        ) : null}
      </div>
    </div>
  );
}
