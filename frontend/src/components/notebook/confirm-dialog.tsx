import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import type { ReactNode } from "react";

/** A yes/no question before something is deleted. */
export function ConfirmDialog({
  open,
  title,
  children,
  confirm,
  onConfirm,
  onCancel,
}: {
  open: boolean;
  title: string;
  children: ReactNode;
  confirm: string;
  onConfirm: () => void;
  onCancel: () => void;
}) {
  return (
    <Dialog open={open} onOpenChange={(o) => !o && onCancel()}>
      <DialogContent className="h-fit w-[28rem] gap-3 p-4">
        <DialogTitle className="text-title">{title}</DialogTitle>
        <DialogDescription asChild>
          <div className="text-body-sm text-muted-foreground">{children}</div>
        </DialogDescription>
        <div className="flex justify-end gap-2">
          <button
            type="button"
            onClick={onCancel}
            className="rounded-md px-3 py-1.5 text-body-sm text-muted-foreground hover:bg-panel-raised hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={onConfirm}
            className="rounded-md bg-[hsl(var(--danger)/0.15)] px-3 py-1.5 text-body-sm font-medium text-[hsl(var(--danger))] hover:bg-[hsl(var(--danger)/0.25)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
          >
            {confirm}
          </button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
