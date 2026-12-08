import { useSyncExternalStore } from "react";

/**
 * The places the shell lets others add to: menu items, status-bar items, bottom-panel tabs. The core adds
 * its own entries the same way extensions will (M3), so a slot lists what is registered right now and
 * nothing else: removing a contribution removes it everywhere at once, with no stale or duplicate entry.
 *
 * An id is unique within its slot. Registering an id that is taken is refused (the result says by whom);
 * replacing one's own entry is an explicit `replace`.
 */

export type Slot = "menu:view" | "menu:sendTo" | "statusbar" | "panel";

export type Contribution = {
  id: string;
  /** "core" or an extension id. */
  owner: string;
  label: string;
  /** Lower first; ties keep registration order. */
  order?: number;
  /** menu items and status items: what a click does. */
  run?: () => void;
  /** status items: a tooltip. */
  title?: string;
  /** panel tabs: what the tab shows. */
  render?: () => unknown;
};

type Listener = () => void;

const slots = new Map<Slot, Contribution[]>();
const listeners = new Set<Listener>();
const snapshots = new Map<Slot, Contribution[]>();

function emit(slot: Slot) {
  snapshots.delete(slot);
  for (const l of listeners) l();
}

export type Registration =
  | { ok: true; dispose: () => void }
  | { ok: false; reason: string };

export function contribute(
  slot: Slot,
  item: Contribution,
  options: { replace?: boolean } = {},
): Registration {
  const list = slots.get(slot) ?? [];
  const taken = list.find((c) => c.id === item.id);
  if (taken && !(options.replace && taken.owner === item.owner)) {
    return {
      ok: false,
      reason: `${slot}: "${item.id}" is already registered by ${taken.owner}`,
    };
  }
  const next = list.filter((c) => c.id !== item.id);
  next.push(item);
  slots.set(slot, next);
  emit(slot);
  let disposed = false;
  return {
    ok: true,
    dispose: () => {
      if (disposed) return;
      disposed = true;
      const now = slots.get(slot) ?? [];
      // Only this registration: a later `replace` by the same owner is not undone by an old dispose.
      slots.set(
        slot,
        now.filter((c) => c !== item),
      );
      emit(slot);
    },
  };
}

/** Remove everything one owner registered (an extension being disabled or removed). */
export function withdrawOwner(owner: string) {
  for (const [slot, list] of slots) {
    const next = list.filter((c) => c.owner !== owner);
    if (next.length !== list.length) {
      slots.set(slot, next);
      emit(slot);
    }
  }
}

export function contributions(slot: Slot): Contribution[] {
  let snap = snapshots.get(slot);
  if (!snap) {
    snap = (slots.get(slot) ?? [])
      .map((c, i) => ({ c, i }))
      .sort((a, b) => (a.c.order ?? 0) - (b.c.order ?? 0) || a.i - b.i)
      .map(({ c }) => c);
    snapshots.set(slot, snap);
  }
  return snap;
}

function subscribe(l: Listener) {
  listeners.add(l);
  return () => listeners.delete(l);
}

export function useContributions(slot: Slot): Contribution[] {
  return useSyncExternalStore(
    subscribe,
    () => contributions(slot),
    () => contributions(slot),
  );
}

/** Tests only. */
export function resetContributions() {
  slots.clear();
  snapshots.clear();
  for (const l of listeners) l();
}
