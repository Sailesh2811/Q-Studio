import { cn } from "@/lib/cn";
import * as DialogPrimitive from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import * as React from "react";

/** Radix Dialog with the Studio's surface treatment. */
export const Dialog = DialogPrimitive.Root;
export const DialogTitle = DialogPrimitive.Title;
export const DialogDescription = DialogPrimitive.Description;
export const DialogClose = DialogPrimitive.Close;

export const DialogContent = React.forwardRef<
  React.ElementRef<typeof DialogPrimitive.Content>,
  React.ComponentPropsWithoutRef<typeof DialogPrimitive.Content> & {
    hideClose?: boolean;
  }
>(({ className, children, hideClose, onCloseAutoFocus, ...props }, ref) => {
  // A dialog opened from code (the Simulation window, the scenario builder) has no Radix Trigger, so Radix
  // returns focus to <body> when it closes (WCAG 2.4.3; found in Phase 2.0 M9). Return it to whatever had
  // focus when the dialog opened, if that is still on the page; a caller's own onCloseAutoFocus wins.
  const [opener] = React.useState(() =>
    typeof document === "undefined"
      ? null
      : (document.activeElement as HTMLElement | null),
  );
  return (
    <DialogPrimitive.Portal>
      <DialogPrimitive.Overlay className="fixed inset-0 z-50 bg-black/60 data-[state=open]:animate-fade-in data-[state=open]:motion-reduce:animate-none" />
      <DialogPrimitive.Content
        ref={ref}
        className={cn(
          "fixed inset-0 z-50 m-auto flex flex-col rounded-xl bg-panel text-foreground shadow-overlay ring-1 ring-ink/[0.08] focus:outline-none data-[state=open]:animate-rise-in data-[state=open]:motion-reduce:animate-none",
          className,
        )}
        {...props}
        onCloseAutoFocus={(event) => {
          onCloseAutoFocus?.(event);
          if (event.defaultPrevented) return;
          if (opener && opener !== document.body && opener.isConnected) {
            event.preventDefault();
            opener.focus();
          }
        }}
      >
        {children}
        {hideClose ? null : (
          <DialogPrimitive.Close
            aria-label="Close"
            className="absolute right-3 top-3 flex h-6 w-6 items-center justify-center rounded text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
          >
            <X className="h-4 w-4" />
          </DialogPrimitive.Close>
        )}
      </DialogPrimitive.Content>
    </DialogPrimitive.Portal>
  );
});
DialogContent.displayName = "DialogContent";
