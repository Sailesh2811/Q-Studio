/**
 * The docs' connection to a running Qaulium Studio API.
 *
 * Default: `/api` on the docs' own origin. `npm run dev` / `npm run serve`
 * proxy it to QSTUDIO_API_URL (default http://localhost:8000), and the
 * platform serves the docs at /docs/ next to its /api — so the widgets talk
 * to a real backend with no CORS setup. Readers can point them elsewhere
 * (stored in this browser only).
 */
import { reactive } from "vue";

const KEY = "qstudio.docs.server";

type Saved = { base: string; token: string | null; email: string | null };

function load(): Saved {
  try {
    const raw = localStorage.getItem(KEY);
    if (raw) return { base: "/api", token: null, email: null, ...JSON.parse(raw) };
  } catch {
    /* storage unavailable: defaults */
  }
  return { base: "/api", token: null, email: null };
}

export const server = reactive({
  ...load(),
  /** null until checked; then the API's /health and /auth/config. */
  health: null as null | { ok: boolean; auth: string; store?: string; jobs?: string; build_factory?: string },
  error: null as string | null,
});

export function save() {
  try {
    localStorage.setItem(KEY, JSON.stringify({ base: server.base, token: server.token, email: server.email }));
  } catch {
    /* not persisted; still works for this page */
  }
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly body: unknown,
  ) {
    super(message);
  }
}

export async function call<T>(method: string, path: string, body?: unknown): Promise<{ data: T; status: number; headers: Headers; ms: number }> {
  const t0 = performance.now();
  const res = await fetch(`${server.base}${path}`, {
    method,
    headers: {
      "content-type": "application/json",
      ...(server.token ? { Authorization: `Bearer ${server.token}` } : {}),
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const ms = performance.now() - t0;
  const text = await res.text();
  let data: unknown = text;
  try {
    data = JSON.parse(text);
  } catch {
    /* not JSON */
  }
  if (!res.ok) {
    const detail = (data as { detail?: unknown })?.detail;
    const msg =
      typeof detail === "string"
        ? detail
        : (detail as { message?: string; errors?: { message: string }[] })?.message ??
          (detail as { errors?: { message: string }[] })?.errors?.map((e) => e.message).join("; ") ??
          `HTTP ${res.status}`;
    throw new ApiError(msg, res.status, data);
  }
  return { data: data as T, status: res.status, headers: res.headers, ms };
}

export async function check(): Promise<void> {
  server.error = null;
  try {
    const h = await call<{ ok: boolean; auth: string; store?: string; jobs?: string; build_factory?: string }>("GET", "/health");
    server.health = h.data;
  } catch (e) {
    server.health = null;
    server.error = `No Qaulium Studio API at ${server.base}: ${(e as Error).message}. Start one (uv run uvicorn qstudio_api.main:app --port 8000) or set the address below.`;
  }
}

export async function devLogin(email: string): Promise<void> {
  const r = await call<{ token: string }>("POST", "/auth/dev/login", { email });
  server.token = r.data.token;
  server.email = email;
  save();
}

/** Follow a run's log over the WebSocket the canvas uses. */
export function followRun(runId: string, onEvent: (e: Record<string, unknown>) => void): () => void {
  const base = new URL(server.base, window.location.href);
  base.protocol = base.protocol === "https:" ? "wss:" : "ws:";
  const url = new URL(`${base.pathname.replace(/\/$/, "")}/runs/${runId}/log`, base);
  if (server.token) url.searchParams.set("token", server.token);
  const ws = new WebSocket(url);
  ws.onmessage = (m) => onEvent(JSON.parse(String(m.data)));
  ws.onerror = () => onEvent({ type: "error", message: "Lost the run log connection." });
  return () => ws.close();
}
