import type { ReactNode } from "react";

/**
 * A section heading on the start screen: the name of the list beneath it, set a size up and a
 * weight down from the shell's titles, and when the list needs one, a sentence under it.
 */
export function Heading({
  id,
  detail,
  children,
}: {
  id: string;
  detail?: string;
  children: ReactNode;
}) {
  return (
    <div className="px-2">
      <h2
        id={id}
        className="m-0 text-[17px] font-medium leading-tight tracking-[-0.01em] text-foreground"
      >
        {children}
      </h2>
      {detail ? (
        <p className="m-0 mt-1 text-body-sm text-muted-foreground">{detail}</p>
      ) : null}
    </div>
  );
}
