import { request } from "@/lib/api/client";
import { appendOutput } from "@/lib/output";

/** The server's own log (GET /v1/log), copied into the Output tab's "Server" channel. */

type Line = { seq: number; t: number; level: "info" | "warn" | "error"; logger: string; text: string };

let last = 0;

/** Fetch the lines since the last one seen; returns how many were added. */
export async function pullServerLog(): Promise<number> {
  const res = await request<{ lines: Line[]; last: number }>(`/v1/log?after=${last}`);
  for (const l of res.lines) {
    appendOutput("Server", `${l.logger.replace(/^qstudio\./, "")}: ${l.text}`, l.level, l.t * 1000);
    last = Math.max(last, l.seq);
  }
  // The server restarted (its numbering began again): read from its start next time.
  if (res.last < last) last = 0;
  return res.lines.length;
}

/** Poll while `active()` says the Output tab is visible. Returns a stop function. */
export function followServerLog(intervalMs = 2000): () => void {
  let stopped = false;
  let timer: number | undefined;
  const tick = async () => {
    try {
      await pullServerLog();
    } catch (e) {
      appendOutput("Server", `the server log could not be read: ${(e as Error).message}`, "warn");
    }
    if (!stopped) timer = window.setTimeout(tick, intervalMs);
  };
  void tick();
  return () => {
    stopped = true;
    window.clearTimeout(timer);
  };
}
