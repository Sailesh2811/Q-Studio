import { ApiError } from "@/lib/api/client";
import {
  type Invalidation,
  type SpecDoc,
  type SpecVersion,
  middlewareApi,
} from "@/lib/api/middleware";
import { useCallback, useEffect, useState } from "react";

/**
 * A workflow's scientific spec (Phase 2.3, S0): its version history, the
 * locked fields, and a JSON editor. A draft is derived from the workflow, never
 * typed from scratch. Changing a locked field shows what becomes stale (the
 * invalidation tree) and needs an explicit approval; saving makes a new version.
 */
export function SpecPanel({
  workflowId,
  graph,
}: {
  workflowId: string;
  graph: unknown;
}) {
  const [current, setCurrent] = useState<SpecVersion | null>(null);
  const [history, setHistory] = useState<SpecVersion[]>([]);
  const [text, setText] = useState("");
  const [preview, setPreview] = useState<Invalidation | null>(null);
  const [approve, setApprove] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);

  const load = useCallback(() => {
    middlewareApi
      .spec(workflowId)
      .then((r) => {
        if (!r.current) {
          setMissing(true);
          return;
        }
        setCurrent(r.current);
        setHistory(r.history);
        setText(JSON.stringify(r.current.doc, null, 2));
        setMissing(false);
      })
      .catch((e: Error) => {
        if (e instanceof ApiError && e.status === 404) setMissing(true);
        else setMessage(e.message);
      });
  }, [workflowId]);
  useEffect(() => {
    load();
  }, [load]);

  const parsed = (): SpecDoc | null => {
    try {
      return JSON.parse(text) as SpecDoc;
    } catch {
      setMessage("The spec is not valid JSON.");
      return null;
    }
  };
  const draft = () =>
    middlewareApi
      .draftSpec(workflowId, graph)
      .then((d) => {
        setText(JSON.stringify(d.draft, null, 2));
        setMessage(
          "A draft from this workflow: review it, then save it to lock its fields.",
        );
      })
      .catch((e: Error) => setMessage(e.message));
  const check = () => {
    const doc = parsed();
    if (doc)
      middlewareApi
        .invalidation(workflowId, doc)
        .then(setPreview)
        .catch((e: Error) => setMessage(e.message));
  };
  const save = () => {
    const doc = parsed();
    if (!doc) return;
    middlewareApi
      .saveSpec(workflowId, doc, approve)
      .then((v) => {
        setMessage(`Saved as version ${v.version}.`);
        setPreview(null);
        setApprove(false);
        load();
      })
      .catch((e: Error) => setMessage(e.message));
  };
  const locked = (current?.doc.locked as string[] | undefined) ?? [];

  return (
    <section
      aria-label="Scientific spec"
      className="flex flex-col gap-2 text-caption"
      data-spec-panel
    >
      {missing && !text ? (
        <div className="flex items-center gap-2">
          <span className="text-muted-foreground">
            This workflow has no spec yet.
          </span>
          <button
            type="button"
            onClick={draft}
            className="rounded bg-panel-raised px-2 py-1 text-foreground focus-visible:outline focus-visible:outline-2"
          >
            Draft from this workflow
          </button>
        </div>
      ) : null}
      {current ? (
        <p className="text-muted-foreground">
          Version {current.version} · pack {current.doc.pack} · {locked.length}{" "}
          locked field(s):{" "}
          <span className="font-mono text-[11px]">{locked.join(", ")}</span>
        </p>
      ) : null}
      {text ? (
        <>
          <label className="flex flex-col gap-1">
            <span className="text-faint">Spec (JSON)</span>
            <textarea
              value={text}
              onChange={(e) => {
                setText(e.target.value);
                setPreview(null);
              }}
              rows={12}
              spellCheck={false}
              className="rounded bg-panel-raised p-2 font-mono text-[11px] text-foreground focus-visible:outline focus-visible:outline-2"
            />
          </label>
          <div className="flex flex-wrap items-center gap-2">
            {current ? (
              <button
                type="button"
                onClick={check}
                className="rounded bg-panel-raised px-2 py-1 text-foreground focus-visible:outline focus-visible:outline-2"
              >
                Preview the change
              </button>
            ) : null}
            <button
              type="button"
              onClick={save}
              disabled={!!preview?.locked_changes.length && !approve}
              className="rounded bg-accent-run px-2 py-1 text-accent-run-foreground focus-visible:outline focus-visible:outline-2 disabled:opacity-50"
            >
              {current ? "Save as a new version" : "Save and lock"}
            </button>
          </div>
        </>
      ) : null}
      {preview ? (
        <div
          className="flex flex-col gap-1 rounded bg-panel-raised p-2"
          data-invalidation
        >
          <p className="text-foreground">
            {preview.changes.length} change(s); {preview.locked_changes.length}{" "}
            to locked fields
            {preview.locked_changes.length
              ? `: ${preview.locked_changes.join(", ")}`
              : ""}
            .
          </p>
          {preview.locked_changes.length ? (
            <>
              <p className="text-muted-foreground">
                Approving marks {preview.runs} run(s), their check reports and{" "}
                {preview.artifacts} artifact(s) stale.
              </p>
              <label className="flex items-center gap-2">
                <input
                  type="checkbox"
                  checked={approve}
                  onChange={(e) => setApprove(e.target.checked)}
                />
                I approve changing these locked fields
              </label>
            </>
          ) : null}
        </div>
      ) : null}
      {history.length > 1 ? (
        <ol className="flex flex-col gap-0.5 text-[11px] text-muted-foreground">
          {history.map((h) => (
            <li key={h.version}>
              v{h.version} · {new Date(h.created * 1000).toLocaleString()} ·{" "}
              {h.actor}
              {h.locked_changes.length
                ? ` · locked changes approved: ${h.locked_changes.join(", ")}`
                : ""}
            </li>
          ))}
        </ol>
      ) : null}
      {message ? (
        <output className="block text-muted-foreground">{message}</output>
      ) : null}
    </section>
  );
}
