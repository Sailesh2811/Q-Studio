import { request } from "@/lib/api/client";
import { type Contribution, viewUrl } from "@/lib/api/extensions";
import { appSettings } from "@/lib/api/app-settings";
import {
  VIEW_EVENT,
  channelOf,
  grantedTo,
  runCommand,
  setPanelRenderer,
  takePending,
  useExtensionHost,
} from "@/lib/extension-host";
import { appendOutput } from "@/lib/output";
import { setExtensionProblems } from "@/lib/problems";
import { useCallback, useEffect, useRef } from "react";

/**
 * One extension view or panel: its entry file in a sandboxed frame (`allow-scripts` only: an opaque
 * origin, so it cannot read the app, its storage or its cookies; its own content policy forbids every
 * network connection). It reaches Studio only by messages, answered here after checking the permission
 * the method needs against what the person granted.
 */

type Call = {
  qaulium: 1;
  kind: "call";
  id: number;
  method: string;
  params: Record<string, unknown>;
};

/** Method → the permission it needs (null: none). */
const NEEDS: Record<string, string | null> = {
  "targets.list": null,
  "targets.get": null,
  "workflow.active": "workflow.read",
  "qeg.observe": "compiler.compile",
  "qeg.ofRun": "runs.read",
  "settings.get": null,
  "output.append": null,
  "problems.set": null,
  "storage.get": null,
  "storage.set": null,
  "command.run": null,
  "service.call": null,
  "runs.list": "runs.read",
};

export type ShellAccess = {
  activeWorkflow: () => { id: string; name: string; graph: unknown } | null;
};

let shellAccess: ShellAccess | null = null;
export function setShellAccess(a: ShellAccess | null) {
  shellAccess = a;
}

export async function answer(
  ext: string,
  method: string,
  params: Record<string, unknown>,
): Promise<unknown> {
  if (!(method in NEEDS)) {
    if (method === "compiler.compile" || method === "engine.run")
      throw new Error(
        `${method} is available to an extension's service code (Python) in this version: declare a service command and call it`,
      );
    throw new Error(`unknown method ${method}`);
  }
  const need = NEEDS[method];
  if (need && !grantedTo(ext).includes(need))
    throw new Error(
      `${method} needs the permission ${need}, which was not granted to ${ext}`,
    );
  switch (method) {
    case "targets.list":
      return request("/v1/targets");
    case "targets.get":
      return request(
        `/v1/targets/${encodeURIComponent(String(params.id ?? ""))}`,
      );
    case "workflow.active":
      return shellAccess?.activeWorkflow() ?? null;
    case "qeg.observe": {
      let graph = params.graph;
      if (!graph) {
        if (!grantedTo(ext).includes("workflow.read"))
          throw new Error(
            "qeg.observe of the open workflow needs workflow.read",
          );
        graph = shellAccess?.activeWorkflow()?.graph;
        if (!graph) throw new Error("no workflow is open");
      }
      return request("/v1/qeg/observe", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({
          graph,
          target: params.target ?? "backend:menos",
          optimization_level: params.optimization_level ?? null,
          snapshots: params.snapshots ?? true,
        }),
      });
    }
    case "qeg.ofRun":
      return request(
        `/v1/runs/${encodeURIComponent(String(params.runId ?? ""))}/qeg`,
      );
    case "settings.get": {
      const s = await appSettings.read();
      return Object.fromEntries(
        Object.entries(s.values).filter(([k]) => k.startsWith(`${ext}.`)),
      );
    }
    case "output.append":
      appendOutput(
        channelOf(ext),
        String(params.text ?? ""),
        params.level === "error"
          ? "error"
          : params.level === "warn"
            ? "warn"
            : "info",
      );
      return null;
    case "problems.set":
      setExtensionProblems(
        ext,
        Array.isArray(params.items)
          ? (params.items as {
              message: string;
              severity?: string;
              source?: string;
            }[])
          : [],
      );
      return null;
    case "storage.get":
    case "storage.set": {
      const key = `qauliumExt:${ext}:${String(params.key ?? "")}`;
      try {
        if (method === "storage.set") {
          localStorage.setItem(key, JSON.stringify(params.value ?? null));
          return null;
        }
        const raw = localStorage.getItem(key);
        return raw === null ? null : JSON.parse(raw);
      } catch {
        return null; // storage unavailable (private window): nothing kept
      }
    }
    case "service.call": {
      // One of this extension's own service commands, with the view's inputs; the open workflow is added
      // when the command takes it (the server checks workflow.read).
      const id = String(params.command ?? "");
      if (!id.startsWith(`${ext}.`))
        throw new Error("a view can call only its own extension's commands");
      const { items } = (await import("@/lib/extension-host")).currentItems();
      const cmd = items.find((c) => c.kind === "commands" && c.id === id);
      if (!cmd || cmd.run?.kind !== "service")
        throw new Error(`no service command ${id}`);
      const input = (
        params.payload && typeof params.payload === "object"
          ? params.payload
          : {}
      ) as Record<string, unknown>;
      const wf =
        cmd.input === "workflow" ? shellAccess?.activeWorkflow() : null;
      if (cmd.input === "workflow" && !wf)
        throw new Error("open a workflow first");
      const { extensions: api } = await import("@/lib/api/extensions");
      const out = await api.run(
        ext,
        id,
        wf ? { ...input, workflow: wf } : input,
        null,
      );
      for (const l of out.logs)
        appendOutput(channelOf(ext), l.text, l.level, l.t * 1000);
      return out.value;
    }
    case "runs.list": {
      const wf = shellAccess?.activeWorkflow();
      const q = new URLSearchParams({
        limit: String(Math.min(Number(params.limit ?? 50), 200)),
      });
      if (params.workflowId ?? wf?.id)
        q.set("workflow_id", String(params.workflowId ?? wf?.id));
      return request(`/runs?${q}`);
    }
    case "command.run": {
      const id = String(params.command ?? "");
      if (!id.startsWith(`${ext}.`))
        throw new Error("a view can run only its own extension's commands");
      const { items } = (await import("@/lib/extension-host")).currentItems();
      const cmd = items.find((c) => c.kind === "commands" && c.id === id);
      if (!cmd) throw new Error(`no command ${id}`);
      await runCommand(cmd);
      return null;
    }
  }
  return null;
}

export function ExtensionFrame({
  view,
  className,
}: { view: Contribution; className?: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const ready = useRef(false);
  const ext = view.extension;
  const viewId = view.id ?? "";

  const post = useCallback((message: unknown) => {
    frame.current?.contentWindow?.postMessage(message, "*");
  }, []);

  const flush = useCallback(() => {
    if (!ready.current) return;
    for (const e of takePending(viewId))
      post({ qaulium: 1, kind: "event", name: e.name, payload: e.payload });
  }, [post, viewId]);

  useEffect(() => {
    const onMessage = (event: MessageEvent) => {
      if (!frame.current || event.source !== frame.current.contentWindow)
        return; // only this frame
      const m = event.data as Call | undefined;
      if (
        !m ||
        m.qaulium !== 1 ||
        m.kind !== "call" ||
        typeof m.method !== "string"
      )
        return;
      answer(
        ext,
        m.method,
        m.params && typeof m.params === "object" ? m.params : {},
      ).then(
        (value) =>
          post({ qaulium: 1, kind: "result", id: m.id, ok: true, value }),
        (e: Error) =>
          post({
            qaulium: 1,
            kind: "result",
            id: m.id,
            ok: false,
            error: e.message,
          }),
      );
    };
    const onEvent = (e: Event) => {
      if ((e as CustomEvent).detail === viewId) flush();
    };
    window.addEventListener("message", onMessage);
    window.addEventListener(VIEW_EVENT, onEvent);
    return () => {
      window.removeEventListener("message", onMessage);
      window.removeEventListener(VIEW_EVENT, onEvent);
    };
  }, [ext, post, flush, viewId]);

  return (
    <iframe
      ref={frame}
      title={`${view.title ?? viewId} (extension ${ext})`}
      src={viewUrl(ext, view.entry ?? "")}
      sandbox="allow-scripts"
      referrerPolicy="no-referrer"
      onLoad={() => {
        ready.current = true;
        flush();
      }}
      className={className ?? "h-full w-full border-0 bg-background"}
    />
  );
}

/** A page tab showing a view by id (page:ext:<view id>). */
export function ExtensionView({ viewId }: { viewId: string }) {
  const host = useExtensionHost();
  const view = host.items.find((c) => c.kind === "views" && c.id === viewId);
  if (host.safeMode)
    return (
      <p className="p-8 text-[13px] text-muted-foreground">
        Safe Mode: extensions are off, so this view is not shown.
      </p>
    );
  if (!view)
    return (
      <p className="p-8 text-[13px] text-muted-foreground">
        This view belongs to an extension that is not active now (disabled,
        removed or updated without it).
      </p>
    );
  return (
    <ExtensionFrame key={`${view.extension}@${view.version}`} view={view} />
  );
}

setPanelRenderer((c) => (
  <ExtensionFrame
    key={`${c.extension}@${c.version}`}
    view={c}
    className="h-full w-full border-0 bg-background"
  />
));
