import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { SHORTCUTS } from "@/lib/notebook/shortcuts";

/** Every notebook shortcut (Ctrl/⌘+M H, or the keyboard button). */
export function ShortcutsDialog({
  open,
  onClose,
}: { open: boolean; onClose: () => void }) {
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="h-fit w-[32rem] gap-3 p-4">
        <DialogTitle className="text-title">Keyboard shortcuts</DialogTitle>
        <DialogDescription className="text-caption text-muted-foreground">
          Ctrl/⌘+M starts a two-key shortcut: press M with Ctrl or ⌘, release,
          then the letter.
        </DialogDescription>
        <table className="w-full text-body-sm">
          <tbody>
            {SHORTCUTS.map((s) => (
              <tr key={s.what} className="align-top">
                <td className="whitespace-nowrap py-1 pr-4">
                  {s.keys.map((k, i) => (
                    <span key={k}>
                      {i > 0 ? (
                        <span className="px-0.5 text-faint">+</span>
                      ) : null}
                      <kbd className="rounded bg-panel px-1.5 py-0.5 font-mono text-[11.5px] text-foreground ring-1 ring-window-rim">
                        {k}
                      </kbd>
                    </span>
                  ))}
                </td>
                <td className="py-1 text-muted-foreground">
                  {s.what}
                  {s.mode === "command" ? (
                    <span className="text-faint">
                      {" "}
                      · when not typing in a cell
                    </span>
                  ) : null}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </DialogContent>
    </Dialog>
  );
}
