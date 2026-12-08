import { type ProfileSummary, middlewareApi } from "@/lib/api/middleware";
import { useCallback, useEffect, useState } from "react";

/**
 * Device Profiles (Phase 2.3): the calibration snapshots Studio has recorded,
 * where each came from, what the noise model built from it leaves out, and the
 * drift between the last two. Only real snapshots are shown; no comparison of
 * predictions with results is shown until real comparisons exist.
 */
export function DeviceProfiles() {
  const [list, setList] = useState<{
    profiles: ProfileSummary[];
    recordable: string[];
    comparisons: string;
  } | null>(null);
  const [omits, setOmits] = useState<string[]>([]);
  const [drift, setDrift] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(() => {
    middlewareApi
      .profiles()
      .then((r) => {
        setList(r);
        for (const p of r.profiles) {
          middlewareApi
            .profile(p.backend)
            .then((d) => setOmits(d.noise_model.omits))
            .catch(() => undefined);
          middlewareApi
            .profileDrift(p.backend)
            .then((d) =>
              setDrift((x) => ({
                ...x,
                [p.backend]: d.drift
                  ? `${d.drift.flagged.length} field(s) past the drift threshold`
                  : (d.reason ?? ""),
              })),
            )
            .catch(() => undefined);
        }
      })
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(() => {
    load();
  }, [load]);
  const record = (backend: string) =>
    middlewareApi
      .recordProfile(backend)
      .then(load)
      .catch((e: Error) => setError(e.message));

  return (
    <section
      aria-label="Device profiles"
      className="flex flex-col gap-2 text-caption"
      data-device-profiles
    >
      {list === null && !error ? (
        <p className="text-muted-foreground">Loading…</p>
      ) : null}
      {list?.profiles.length === 0 ? (
        <p className="text-muted-foreground">No snapshot recorded yet.</p>
      ) : null}
      {list?.profiles.map((p) => (
        <div
          key={p.backend}
          className="flex flex-col gap-0.5 rounded bg-panel-raised p-2"
          data-profile={p.backend}
        >
          <p className="text-foreground">
            {p.backend} · {p.num_qubits} qubits · calibrated{" "}
            {p.calibration_date ?? "date not reported"}
          </p>
          <p className="text-muted-foreground">
            {p.source} ({p.source_detail})
          </p>
          <p className="text-muted-foreground">
            median readout error {p.median_readout_error ?? "not available"} ·
            median two-qubit error {p.median_two_qubit_error ?? "not available"}{" "}
            · {p.unavailable} value(s) not reported
          </p>
          <p className="text-faint">{drift[p.backend] ?? ""}</p>
          <button
            type="button"
            onClick={() => record(p.backend)}
            className="w-fit rounded px-1 text-[11px] text-muted-foreground underline-offset-2 hover:underline focus-visible:outline focus-visible:outline-2"
          >
            Record again
          </button>
        </div>
      ))}
      {list?.recordable.map((b) => (
        <button
          key={b}
          type="button"
          onClick={() => record(b)}
          className="w-fit rounded bg-panel-raised px-2 py-1 text-foreground focus-visible:outline focus-visible:outline-2"
        >
          Record {b}'s calibration snapshot
        </button>
      ))}
      {omits.length ? (
        <p className="text-[11px] text-muted-foreground">
          The noise model built from a snapshot leaves out: {omits.join("; ")}.
        </p>
      ) : null}
      {list ? (
        <p className="text-[11px] text-faint">{list.comparisons}</p>
      ) : null}
      {error ? <p className="text-status-error">{error}</p> : null}
    </section>
  );
}
