import { Button } from "@/components/ui/button";
import { type AvailableBackends, api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { Cpu, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";

/**
 * The Run page's Backend panel (Phase 2.1): the real quantum computers this
 * organization has credentials for, each with its provider's own status, queue
 * and calibration date and the configured price. Choosing one starts the run
 * there; the cost gate then shows the estimate and nothing runs on hardware
 * until the person confirms it. With no provider configured, it says which
 * secret is missing.
 */
export function BackendPanel({
  onChoose,
  disabled,
}: {
  onChoose: (backend: string) => void;
  disabled?: boolean;
}) {
  const [data, setData] = useState<AvailableBackends | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    setError(null);
    api
      .availableBackends()
      .then(setData)
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(() => {
    load();
  }, [load]);

  return (
    <section
      aria-label="Real quantum computers"
      className="flex flex-col gap-2 rounded-lg bg-panel px-3 py-2.5"
    >
      <div className="flex items-center gap-2">
        <h3 className="text-body-sm font-medium text-foreground">
          Real quantum computers
        </h3>
        <button
          type="button"
          onClick={load}
          aria-label="Refresh the providers' status"
          className="ml-auto rounded p-1 text-faint hover:text-foreground"
        >
          <RefreshCw className="h-3.5 w-3.5" aria-hidden="true" />
        </button>
      </div>
      {error ? (
        <p role="alert" className="text-caption text-status-error">
          The providers could not be listed: {error}
        </p>
      ) : data === null ? (
        <p className="text-caption text-faint">Asking the providers…</p>
      ) : data.backends.length === 0 ? (
        <p className="text-caption text-muted-foreground">
          No real quantum computer is configured for this organization.
          {data.not_configured.length
            ? ` To add one, put ${data.not_configured
                .map(
                  (m) =>
                    `${m.needs.join(" and ") || "its credentials"} (${m.name})`,
                )
                .join(", ")} in Secrets.`
            : ""}{" "}
          Runs stay on the simulator until then.
        </p>
      ) : (
        <ul className="flex flex-col gap-2">
          {data.backends.map((b) => {
            const st = b.status;
            return (
              <li key={b.name} className="flex items-start gap-2 text-caption">
                <Cpu
                  className={cn(
                    "mt-0.5 h-3.5 w-3.5 shrink-0",
                    st?.operational ? "text-port-qubits" : "text-faint",
                  )}
                  aria-hidden="true"
                />
                <div className="min-w-0 flex-1">
                  <p className="text-foreground">
                    <span className="font-mono">{st?.device ?? b.name}</span>
                    <span className="text-faint"> · {b.name}</span>
                  </p>
                  <p className="text-muted-foreground">
                    {st
                      ? `${st.operational ? "operational" : "not operational"} · ${st.pending_jobs} job${st.pending_jobs === 1 ? "" : "s"} queued${st.calibrated ? ` · calibrated ${new Date(st.calibrated).toLocaleString()}` : ""}${st.status_msg ? ` · ${st.status_msg}` : ""}`
                      : (b.status_error ?? "no status")}
                  </p>
                  <p className="text-faint">
                    {b.price?.batteries_per_second
                      ? `${b.price.batteries_per_second} batteries per QPU second; queue times are the provider's, not a promise`
                      : b.price
                        ? `priced ${b.price.basis}`
                        : "not priced: runs are refused until a price is set"}
                  </p>
                </div>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={disabled || !st?.operational}
                  onClick={() => onChoose(b.name)}
                >
                  Run here
                </Button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
