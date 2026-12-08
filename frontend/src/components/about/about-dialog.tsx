import emblem from "@/assets/brand/qaulium-q-256.png";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { type About, appSettings, desktop } from "@/lib/api/app-settings";
import { useEffect, useState } from "react";

/**
 * About Qaulium Studio: the emblem (the company's Q mark, the app icon), the version, what this copy runs
 * on, where its settings and data live, and the licence texts. Everything shown comes from the running
 * server or the desktop shell; nothing is typed in here.
 */
export function AboutDialog({
  open,
  onOpenChange,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
}) {
  const [about, setAbout] = useState<About | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [shell, setShell] = useState<{
    version: string;
    platform: string;
    arch: string;
    safeMode: boolean;
  } | null>(null);
  const [showLicence, setShowLicence] = useState(false);

  useEffect(() => {
    if (!open) return;
    setError(null);
    appSettings
      .about()
      .then(setAbout)
      .catch((e: Error) => setError(e.message));
    desktop()
      ?.info()
      .then(setShell)
      .catch(() => setShell(null));
  }, [open]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="h-fit max-h-[86vh] w-[min(560px,94vw)] overflow-hidden">
        <div className="flex items-center gap-5 px-6 pb-4 pt-6">
          <img
            src={emblem}
            alt=""
            width={72}
            height={72}
            className="h-[72px] w-[72px] shrink-0 rounded-[16px]"
          />
          <div className="flex min-w-0 flex-col">
            <DialogTitle className="text-[22px] font-semibold tracking-tight text-foreground">
              Qaulium Studio
            </DialogTitle>
            <DialogDescription className="text-[13px] text-muted-foreground">
              {about ? `Version ${about.version}` : error ? "" : "Reading…"}
              {shell?.safeMode ? " · Safe Mode (extensions off)" : ""}
            </DialogDescription>
          </div>
        </div>
        <div className="flex min-h-0 flex-col gap-4 overflow-y-auto px-6 pb-6">
          {error ? (
            <p role="alert" className="text-[13px] text-status-error">
              The server did not answer: {error}
            </p>
          ) : null}
          {about ? (
            <>
              <dl className="grid grid-cols-[9rem_1fr] gap-x-4 gap-y-1 text-[13px]">
                <dt className="text-muted-foreground">System</dt>
                <dd className="text-foreground">
                  {about.os}
                  {shell ? ` · desktop shell ${shell.version}` : ""}
                </dd>
                <dt className="text-muted-foreground">Python</dt>
                <dd className="font-mono text-[12px] text-foreground">
                  {about.python}
                </dd>
                {Object.entries(about.components).map(([name, v]) => (
                  <div key={name} className="contents">
                    <dt className="text-muted-foreground">{name}</dt>
                    <dd className="font-mono text-[12px] text-foreground">
                      {v}
                    </dd>
                  </div>
                ))}
                <dt className="text-muted-foreground">Settings</dt>
                <dd className="break-all font-mono text-[12px] text-foreground">
                  {about.settings_file}
                </dd>
                <dt className="text-muted-foreground">Data</dt>
                <dd className="break-all font-mono text-[12px] text-foreground">
                  {about.data_folder}
                </dd>
              </dl>
              {about.licence || about.notice ? (
                <div className="flex flex-col gap-2">
                  <button
                    type="button"
                    aria-expanded={showLicence}
                    onClick={() => setShowLicence((s) => !s)}
                    className="self-start text-[13px] text-muted-foreground underline-offset-2 hover:text-foreground hover:underline focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
                  >
                    {showLicence ? "Hide licences" : "Show licences"}
                  </button>
                  {showLicence ? (
                    <pre className="max-h-64 overflow-auto whitespace-pre-wrap rounded-md bg-background p-3 font-mono text-[11px] leading-[1.5] text-muted-foreground">
                      {[about.licence, about.notice].filter(Boolean).join("\n\n")}
                    </pre>
                  ) : null}
                </div>
              ) : (
                <p className="text-[13px] text-muted-foreground">
                  No licence file was found next to this installation.
                </p>
              )}
            </>
          ) : null}
        </div>
      </DialogContent>
    </Dialog>
  );
}
