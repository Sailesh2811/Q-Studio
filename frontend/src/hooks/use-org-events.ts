import { api } from "@/lib/api/client";
import { useEffect, useRef } from "react";

export type OrgTopic = "instances" | "usage" | "batteries";

/**
 * Calls a handler when the server says something of the org changed
 * (`GET /events`, server-sent). Pages refetch on these instead of polling;
 * the stream reconnects after a drop (1 s, then up to 30 s apart).
 */
export function useOrgEvents(
  handlers: Partial<Record<OrgTopic, () => void>>,
): void {
  const ref = useRef(handlers);
  ref.current = handlers;
  useEffect(() => {
    const ctrl = new AbortController();
    let delay = 1000;
    let timer: number | undefined;
    const connect = () => {
      api
        .sse(
          "/events",
          (event) => {
            delay = 1000;
            ref.current[event as OrgTopic]?.();
          },
          ctrl.signal,
        )
        .catch(() => undefined)
        .finally(() => {
          if (ctrl.signal.aborted) return;
          timer = window.setTimeout(connect, delay);
          delay = Math.min(30_000, delay * 2);
        });
    };
    connect();
    return () => {
      ctrl.abort();
      window.clearTimeout(timer);
    };
  }, []);
}
