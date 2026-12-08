import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  useState,
} from "react";

/**
 * How canvas nodes are drawn. Both styles expose the same handles, so swapping
 * never changes the graph — only its rendering. A per-viewer preference, kept
 * in localStorage (and working without it).
 */
export type NodeStyle = "compact" | "circuit";

const KEY = "qstudio.nodeStyle";

function read(): NodeStyle {
  try {
    const v = window.localStorage.getItem(KEY);
    return v === "circuit" ? "circuit" : "compact";
  } catch {
    return "compact";
  }
}

const Ctx = createContext<{
  style: NodeStyle;
  setStyle: (s: NodeStyle) => void;
}>({ style: "compact", setStyle: () => {} });

export function NodeStyleProvider({ children }: { children: React.ReactNode }) {
  const [style, set] = useState<NodeStyle>(read);
  const setStyle = useCallback((s: NodeStyle) => {
    set(s);
    try {
      window.localStorage.setItem(KEY, s);
    } catch {
      /* preference just won't persist */
    }
  }, []);
  const value = useMemo(() => ({ style, setStyle }), [style, setStyle]);
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export const useNodeStyle = () => useContext(Ctx);

/** Segmented Compact | Circuit switch, used on the canvas and in Settings. */
export function NodeStyleSwitch({ className }: { className?: string }) {
  const { style, setStyle } = useNodeStyle();
  return (
    <fieldset
      aria-label="Node style"
      className={`m-0 flex items-center gap-0.5 rounded-md border-0 bg-background p-0.5 ${className ?? ""}`}
    >
      {(["compact", "circuit"] as const).map((s) => (
        <button
          key={s}
          type="button"
          aria-pressed={style === s}
          onClick={() => setStyle(s)}
          className={
            style === s
              ? "rounded px-2 py-0.5 text-xxs font-medium capitalize text-foreground bg-tab-active"
              : "rounded px-2 py-0.5 text-xxs capitalize text-muted-foreground hover:text-foreground"
          }
        >
          {s}
        </button>
      ))}
    </fieldset>
  );
}
