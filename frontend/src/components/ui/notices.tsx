import { cn } from "@/lib/cn";
import { X } from "lucide-react";
import {
  type ReactNode,
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";

/** A short message at the bottom of the window, with at most one action (e.g. Undo). */
export type Notice = {
  message: string;
  tone?: "info" | "error";
  action?: { label: string; run: () => void | Promise<void> };
  /** ms before it goes; errors stay until dismissed. */
  timeout?: number;
};

type Live = Notice & { id: number };

const Ctx = createContext<(n: Notice) => void>(() => {});

/** Show a notice from anywhere under <NoticeHost>. */
export const useNotice = () => useContext(Ctx);

export function NoticeHost({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Live[]>([]);
  const next = useRef(1);
  const push = useCallback((n: Notice) => {
    const id = next.current++;
    setItems((current) => [...current.slice(-2), { ...n, id }]);
  }, []);
  const dismiss = useCallback(
    (id: number) => setItems((current) => current.filter((x) => x.id !== id)),
    [],
  );
  const value = useMemo(() => push, [push]);
  return (
    <Ctx.Provider value={value}>
      {children}
      <ol
        aria-live="polite"
        className="pointer-events-none fixed inset-x-0 bottom-4 z-[60] flex flex-col items-center gap-2 px-4"
      >
        {items.map((n) => (
          <NoticeItem key={n.id} notice={n} onDone={() => dismiss(n.id)} />
        ))}
      </ol>
    </Ctx.Provider>
  );
}

function NoticeItem({ notice, onDone }: { notice: Live; onDone: () => void }) {
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    if (notice.tone === "error") return;
    const t = window.setTimeout(onDone, notice.timeout ?? 8000);
    return () => window.clearTimeout(t);
  }, [notice, onDone]);
  return (
    <li
      role={notice.tone === "error" ? "alert" : "status"}
      className={cn(
        "pointer-events-auto flex max-w-lg items-center gap-3 rounded-lg bg-panel-raised px-3 py-2 text-body-sm text-foreground shadow-overlay ring-1 ring-divider motion-safe:animate-rise-in",
      )}
    >
      {notice.tone === "error" ? (
        <span className="font-medium text-status-error">Error:</span>
      ) : null}
      <span className="min-w-0">{notice.message}</span>
      {notice.action ? (
        <button
          type="button"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            try {
              await notice.action?.run();
            } finally {
              onDone();
            }
          }}
          className="shrink-0 rounded px-1.5 py-0.5 font-medium underline underline-offset-2 hover:bg-panel focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring disabled:opacity-50"
        >
          {notice.action.label}
        </button>
      ) : null}
      <button
        type="button"
        aria-label="Dismiss"
        onClick={onDone}
        className="shrink-0 rounded p-0.5 text-faint hover:text-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
      >
        <X className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </li>
  );
}
