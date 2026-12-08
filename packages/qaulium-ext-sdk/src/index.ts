/**
 * The Qaulium Extension SDK for an extension's user interface (docs/extensions/SDK.md).
 *
 * An extension's views run in a sandboxed frame with no network and no access to the app; they reach
 * Qaulium Studio only through `studio.call(method, params)`, a message to the host frame, which checks
 * the extension's declared permissions before doing anything. The host side arrives with the extension
 * host (M3); until then `call` rejects with "no extension host".
 *
 * Versioning (semver): `VERSION` is the SDK's own version (package.json carries the Studio release, like
 * every package here) and `API_VERSION` the contract an extension
 * declares; within a major version, methods and fields are only added.
 */

export * from "./model";

export const VERSION = "0.2.0";
export const API_VERSION = "0.2";

/** What a view may ask the host for (each gated by a permission in extension.json). */
export type Method =
  | "targets.list"
  | "targets.get"
  | "qeg.observe"
  | "qeg.ofRun"
  | "workflow.active"
  | "compiler.compile"
  | "engine.run"
  | "storage.get"
  | "storage.set"
  | "settings.get"
  | "output.append"
  | "problems.set";

type Pending = { resolve: (v: unknown) => void; reject: (e: Error) => void };

/** A message on the channel (both directions carry `qaulium: 1`). */
export type Envelope =
  | { qaulium: 1; kind: "call"; id: number; method: Method; params: unknown }
  | { qaulium: 1; kind: "result"; id: number; ok: true; value: unknown }
  | { qaulium: 1; kind: "result"; id: number; ok: false; error: string }
  | { qaulium: 1; kind: "event"; name: string; payload: unknown };

export function createClient(target: Pick<Window, "postMessage"> | null = typeof window !== "undefined" && window.parent !== window ? window.parent : null) {
  let next = 1;
  const pending = new Map<number, Pending>();
  const listeners = new Map<string, Set<(payload: unknown) => void>>();
  if (typeof window !== "undefined") {
    window.addEventListener("message", (event: MessageEvent) => {
      const m = event.data as Envelope | undefined;
      if (!m || m.qaulium !== 1 || event.source !== (target as unknown)) return;
      if (m.kind === "result") {
        const p = pending.get(m.id);
        if (!p) return;
        pending.delete(m.id);
        if (m.ok) p.resolve(m.value);
        else p.reject(new Error(m.error));
      } else if (m.kind === "event") {
        for (const l of listeners.get(m.name) ?? []) l(m.payload);
      }
    });
  }
  return {
    call<T = unknown>(method: Method, params: unknown = {}): Promise<T> {
      if (!target) return Promise.reject(new Error("no extension host: this view is not running inside Qaulium Studio"));
      const id = next++;
      const envelope: Envelope = { qaulium: 1, kind: "call", id, method, params };
      return new Promise<T>((resolve, reject) => {
        pending.set(id, { resolve: resolve as (v: unknown) => void, reject });
        // The host frame is the only party; "*" because a sandboxed frame has an opaque origin.
        target.postMessage(envelope, "*");
      });
    },
    on(name: string, listener: (payload: unknown) => void): () => void {
      const set = listeners.get(name) ?? new Set();
      set.add(listener);
      listeners.set(name, set);
      return () => set.delete(listener);
    },
  };
}
