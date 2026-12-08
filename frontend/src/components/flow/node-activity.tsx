import type { VerifyStatus } from "@/lib/api/client";
import type { RunOrb } from "@/lib/orb-state";
import { QOrb } from "@qstudio/q-orbs/react";
import { createContext, useContext } from "react";

/** Which canvas nodes are executing right now, and what they are doing. */
export type NodeActivity = { orb: RunOrb; nodes: Set<string> } | null;

export const NodeActivityContext = createContext<NodeActivity>(null);

/** A 40 px orb on a node while its stage runs; nothing otherwise. */
export function NodeActivityBadge({ id }: { id: string }) {
  const activity = useContext(NodeActivityContext);
  if (!activity?.nodes.has(id) || activity.orb.outcome) return null;
  return (
    <div
      className="pointer-events-none absolute -right-5 -top-5 z-10 rounded-full bg-background/80"
      data-testid="node-activity"
    >
      <QOrb state={activity.orb.state} size={40} label={activity.orb.label} />
    </div>
  );
}

/** Verification badges by canvas node id (only for the graph's top level). */
export const VerificationContext = createContext<
  Record<string, VerifyStatus["status"]>
>({});

const BADGE: Record<
  Exclude<VerifyStatus["status"], "unchecked">,
  { label: string; mark: string; className: string }
> = {
  verified: { label: "verified", mark: "✓", className: "text-accent-run" },
  failed: {
    label: "verification failed",
    mark: "✗",
    className: "text-port-params",
  },
  none: { label: "not verified", mark: "–", className: "text-faint" },
};

/** "verified", "failed" or "not verified" on a block that can be verified. */
export function VerificationBadge({ id }: { id: string }) {
  const status = useContext(VerificationContext)[id];
  if (!status || status === "unchecked") return null;
  const b = BADGE[status];
  return (
    <span
      className={`pointer-events-none absolute -bottom-2 right-2 z-10 rounded-full bg-background px-1.5 font-mono text-[10px] ring-1 ring-ink/10 ${b.className}`}
      title={b.label}
      data-testid="verification-badge"
    >
      {b.mark} {b.label}
    </span>
  );
}
