import { cn } from "@/lib/cn";
import * as React from "react";

export const Input = React.forwardRef<
  HTMLInputElement,
  React.InputHTMLAttributes<HTMLInputElement>
>(({ className, type = "text", ...props }, ref) => (
  <input
    ref={ref}
    type={type}
    className={cn(
      "h-8 w-full rounded-md border border-ink/10 bg-background px-2.5 text-body-sm text-foreground",
      "placeholder:text-muted-foreground",
      "transition-colors hover:border-ink/20",
      "focus-visible:border-ink/20 focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring",
      className,
    )}
    {...props}
  />
));
Input.displayName = "Input";
