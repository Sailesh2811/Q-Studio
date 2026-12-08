import {
  type RefObject,
  useCallback,
  useEffect,
  useRef,
  useState,
} from "react";

export type OverlayOffset = { x: number; y: number };

const ZERO: OverlayOffset = { x: 0, y: 0 };
const DRAG_THRESHOLD_PX = 4;
const EDGE_PADDING_PX = 4;

function readOffset(key: string): OverlayOffset {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return ZERO;
    const parsed = JSON.parse(raw) as { x?: unknown; y?: unknown };
    if (
      typeof parsed.x === "number" &&
      Number.isFinite(parsed.x) &&
      typeof parsed.y === "number" &&
      Number.isFinite(parsed.y)
    ) {
      return { x: parsed.x, y: parsed.y };
    }
  } catch {
    // Storage unavailable or malformed: start at the default spot.
  }
  return ZERO;
}

function writeOffset(key: string, offset: OverlayOffset): void {
  try {
    if (offset.x === 0 && offset.y === 0) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, JSON.stringify(offset));
  } catch {
    // Private window or quota: position lasts for this session.
  }
}

/**
 * Makes a floating overlay pill draggable by pointer within `boundsRef` (falling
 * back to no clamping when layout boxes are 0x0, e.g. in jsdom), remembering
 * its offset in `localStorage` and suppressing synthetic clicks after a drag.
 */
export function useDraggableOverlay({
  storageKey,
  boundsRef,
}: {
  storageKey: string;
  boundsRef: RefObject<HTMLElement | null>;
}) {
  const elRef = useRef<HTMLElement | null>(null);
  const [offset, setOffsetState] = useState<OverlayOffset>(() =>
    readOffset(storageKey),
  );
  const offsetRef = useRef(offset);
  offsetRef.current = offset;
  const [dragging, setDragging] = useState(false);

  const setOffset = useCallback((next: OverlayOffset) => {
    offsetRef.current = next;
    setOffsetState(next);
  }, []);

  const clampOffset = useCallback(
    (rawX: number, rawY: number): OverlayOffset => {
      const el = elRef.current;
      const boundsEl = boundsRef.current;
      if (!el || !boundsEl) return { x: rawX, y: rawY };
      const bounds = boundsEl.getBoundingClientRect();
      const rect = el.getBoundingClientRect();
      if (
        bounds.width <= 0 ||
        bounds.height <= 0 ||
        rect.width <= 0 ||
        rect.height <= 0
      ) {
        return { x: rawX, y: rawY };
      }
      const current = offsetRef.current;
      const naturalLeft = rect.left - current.x;
      const naturalTop = rect.top - current.y;
      const minX = bounds.left + EDGE_PADDING_PX - naturalLeft;
      const maxX = bounds.right - EDGE_PADDING_PX - (naturalLeft + rect.width);
      const minY = bounds.top + EDGE_PADDING_PX - naturalTop;
      const maxY =
        bounds.bottom - EDGE_PADDING_PX - (naturalTop + rect.height);
      return {
        x: maxX >= minX ? Math.min(maxX, Math.max(minX, rawX)) : 0,
        y: maxY >= minY ? Math.min(maxY, Math.max(minY, rawY)) : 0,
      };
    },
    [boundsRef],
  );

  // Re-clamp if the enclosing canvas area shrinks while an offset is active.
  useEffect(() => {
    const boundsEl = boundsRef.current;
    if (!boundsEl || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(() => {
      const cur = offsetRef.current;
      if (cur.x === 0 && cur.y === 0) return;
      const clamped = clampOffset(cur.x, cur.y);
      if (clamped.x !== cur.x || clamped.y !== cur.y) {
        setOffset(clamped);
        writeOffset(storageKey, clamped);
      }
    });
    ro.observe(boundsEl);
    return () => ro.disconnect();
  }, [boundsRef, clampOffset, setOffset, storageKey]);

  const reset = useCallback(() => {
    setOffset(ZERO);
    writeOffset(storageKey, ZERO);
  }, [setOffset, storageKey]);

  const nudge = useCallback(
    (dx: number, dy: number) => {
      const next = clampOffset(
        offsetRef.current.x + dx,
        offsetRef.current.y + dy,
      );
      setOffset(next);
      writeOffset(storageKey, next);
    },
    [clampOffset, setOffset, storageKey],
  );

  const onPointerDown = useCallback(
    (e: React.PointerEvent) => {
      if (e.button !== 0) return;
      e.stopPropagation();

      const startX = e.clientX;
      const startY = e.clientY;
      const origin = offsetRef.current;
      let moved = false;

      const onMove = (ev: PointerEvent) => {
        const dx = ev.clientX - startX;
        const dy = ev.clientY - startY;
        if (!moved && Math.hypot(dx, dy) <= DRAG_THRESHOLD_PX) return;
        if (!moved) {
          moved = true;
          setDragging(true);
        }
        ev.preventDefault();
        setOffset(clampOffset(origin.x + dx, origin.y + dy));
      };

      const onUp = () => {
        window.removeEventListener("pointermove", onMove);
        window.removeEventListener("pointerup", onUp);
        window.removeEventListener("pointercancel", onUp);
        if (!moved) return;
        setDragging(false);
        writeOffset(storageKey, offsetRef.current);
        const suppress = (clickEv: MouseEvent) => {
          clickEv.preventDefault();
          clickEv.stopPropagation();
        };
        window.addEventListener("click", suppress, {
          capture: true,
          once: true,
        });
        window.setTimeout(
          () => window.removeEventListener("click", suppress, { capture: true }),
          0,
        );
      };

      window.addEventListener("pointermove", onMove);
      window.addEventListener("pointerup", onUp);
      window.addEventListener("pointercancel", onUp);
    },
    [clampOffset, setOffset, storageKey],
  );

  const onMouseDown = useCallback((e: React.MouseEvent) => {
    e.stopPropagation();
  }, []);

  return {
    elRef,
    offset,
    dragging,
    reset,
    nudge,
    bind: {
      onPointerDown,
      onMouseDown,
      style:
        offset.x === 0 && offset.y === 0
          ? undefined
          : { transform: `translate3d(${offset.x}px, ${offset.y}px, 0)` },
    },
  };
}
