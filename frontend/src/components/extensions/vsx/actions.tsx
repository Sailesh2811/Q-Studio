import { useCallback, useRef, useState } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { notifyVsxChanged } from "@/hooks/use-vsx-bridge";
import { VsxError, toVsxError, vsx } from "@/lib/api/vsx";
import { btn } from "./ui";

export type ManageAction = "enable" | "disable" | "uninstall" | "update";

export type Conflict = {
  id: string;
  action: "disable" | "uninstall";
  dependents: string[];
};

const PAST: Record<ManageAction, string> = {
  enable: "enabled",
  disable: "disabled",
  uninstall: "uninstalled",
  update: "updated",
};

/**
 * Install-state changes of one extension: enable, disable, uninstall, update. No optimistic updates: the
 * caller refetches (`onChanged`) after the server confirms. A 409 `dependents` reply opens the conflict
 * dialog, which offers the forced action.
 */
export function useVsxActions(onChanged: () => void) {
  const [busy, setBusy] = useState<Record<string, ManageAction>>({});
  const [error, setError] = useState<{ id: string; message: string } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [conflict, setConflict] = useState<Conflict | null>(null);
  const changed = useRef(onChanged);
  changed.current = onChanged;

  const run = useCallback(async (id: string, action: ManageAction, force = false) => {
    setError(null);
    setNotice(null);
    setBusy((b) => ({ ...b, [id]: action }));
    try {
      if (action === "update") await vsx.update(id);
      else await vsx[action](id, force ? { force: true } : {});
      setConflict(null);
      setNotice(`${id} ${PAST[action]}.`);
      notifyVsxChanged();
      changed.current();
    } catch (e) {
      const err = toVsxError(e);
      if (err instanceof VsxError && err.isDependents && (action === "disable" || action === "uninstall"))
        setConflict({ id, action, dependents: err.dependents });
      else setError({ id, message: err.message });
    } finally {
      setBusy((b) => {
        const { [id]: _gone, ...rest } = b;
        return rest;
      });
    }
  }, []);

  return { busy, error, notice, conflict, setConflict, run, clearError: () => setError(null) };
}

/** The 409 case: other installed extensions need this one. Forcing is possible and says what it breaks. */
export function DependentsDialog({
  conflict,
  busy,
  onForce,
  onClose,
}: {
  conflict: Conflict | null;
  busy: boolean;
  onForce: () => void;
  onClose: () => void;
}) {
  return (
    <Dialog open={conflict !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="max-h-[80vh] w-[480px] max-w-[92vw] gap-3 overflow-y-auto p-5">
        {conflict ? (
          <>
            <DialogTitle className="text-[15px] font-semibold">
              {conflict.id} is needed by other extensions
            </DialogTitle>
            <DialogDescription className="text-[13px] text-muted-foreground">
              These installed extensions depend on it:
            </DialogDescription>
            <ul aria-label="Extensions that depend on it" className="list-disc pl-5 text-[13px]">
              {conflict.dependents.map((d) => (
                <li key={d} className="font-mono">
                  {d}
                </li>
              ))}
            </ul>
            <p role="note" className="rounded-md bg-panel px-3 py-2 text-[12px] text-status-warn">
              Forcing {conflict.action === "uninstall" ? "the uninstall" : "it off"} leaves them without something they
              need. They may stop working or fail to start until you reinstall or enable {conflict.id}.
            </p>
            <div className="flex justify-end gap-2">
              <button type="button" onClick={onClose} className={btn()}>
                Cancel
              </button>
              <button type="button" disabled={busy} onClick={onForce} className={btn("danger")}>
                {conflict.action === "uninstall" ? "Uninstall anyway" : "Disable anyway"}
              </button>
            </div>
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}
