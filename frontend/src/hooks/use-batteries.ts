import { useOrgEvents } from "@/hooks/use-org-events";
import { type BatteryConfig, type BatteryStatus, api } from "@/lib/api/client";
import { useCallback, useEffect, useState } from "react";

const CHANGED = "qstudio:batteries-changed";

/** Tell every battery view to re-read the ledger (a run ended, a gift was sent…). */
export function batteriesChanged() {
  window.dispatchEvent(new Event(CHANGED));
}

export type Batteries = {
  status: BatteryStatus | null;
  config: BatteryConfig | null;
  error: string | null;
  refresh: () => void;
};

/**
 * The active org's battery, read from the server (which derives it from the
 * ledger). Re-read when the server pushes a ledger change (``/events``) or
 * this page changes it, and every minute as a fallback; never polled in a tight loop.
 */
export function useBatteries(orgKey: string | null): Batteries {
  const [status, setStatus] = useState<BatteryStatus | null>(null);
  const [config, setConfig] = useState<BatteryConfig | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => setVersion((v) => v + 1), []);

  useOrgEvents({ batteries: refresh });
  useEffect(() => {
    window.addEventListener(CHANGED, refresh);
    const timer = window.setInterval(refresh, 60_000);
    return () => {
      window.removeEventListener(CHANGED, refresh);
      window.clearInterval(timer);
    };
  }, [refresh]);

  // biome-ignore lint/correctness/useExhaustiveDependencies: re-read on version or org change
  useEffect(() => {
    if (orgKey === null) return;
    let live = true;
    api
      .batteries()
      .then((s) => {
        if (!live) return;
        setStatus(s);
        setError(null);
      })
      .catch((e: Error) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [version, orgKey]);

  useEffect(() => {
    if (orgKey === null || config) return;
    api
      .batteryConfig()
      .then(setConfig)
      .catch(() => undefined);
  }, [orgKey, config]);

  return { status, config, error, refresh };
}

/** "3 d 4 h", "5 h 12 min", "8 min": time until a real timestamp. */
export function untilLabel(ts: number, now = Date.now()): string {
  const s = Math.max(0, Math.round(ts - now / 1000));
  const d = Math.floor(s / 86400);
  const h = Math.floor((s % 86400) / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (d) return `${d} d ${h} h`;
  if (h) return `${h} h ${m} min`;
  return `${m} min`;
}

/** Batteries with up to 4 decimals, trailing zeros dropped. */
export function fmtBatteries(b: number): string {
  if (b === 0) return "0";
  const abs = Math.abs(b);
  const digits = abs >= 100 ? 1 : abs >= 1 ? 2 : abs >= 0.01 ? 4 : 6;
  return Number(b.toFixed(digits)).toString();
}
