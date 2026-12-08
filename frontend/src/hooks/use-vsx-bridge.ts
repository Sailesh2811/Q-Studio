import { useEffect, useMemo, useState } from "react";
import { type AppCommand, useCommands } from "@/lib/commands";
import { contribute, withdrawOwner } from "@/lib/contributions";
import { setExternalItems } from "@/lib/extension-host";
import { vsx } from "@/lib/api/vsx";
import { appendOutput } from "@/lib/output";
import { type Bridged, bridge } from "@/lib/vsx-bridge";
import { setVsxLanguageActive } from "@/lib/vsx-language";

/** Fired by the Marketplace after an install, update, enable, disable or uninstall, so the bridges refresh at once. */
export const VSX_CHANGED = "qaulium:vsx-changed";
export const notifyVsxChanged = () => window.dispatchEvent(new Event(VSX_CHANGED));

const CHANNEL = "VS Code extensions";
const POLL_MS = 10_000;
const BACKOFF_MS = 60_000;

const STATUS_OWNER = "vsx";

/**
 * Keeps Studio's own slots in step with what enabled VS Code extensions contribute: commands (command
 * palette and keybindings), status-bar items, and themes and snippets (merged into the existing extension
 * item list). While the backend has none (or is not reachable) nothing is registered and nothing is shown.
 */
export function useVsxBridge(): void {
  const [bridged, setBridged] = useState<Bridged | null>(null);

  useEffect(() => {
    let stop = false;
    let timer: number | undefined;
    let ctl: AbortController | null = null;
    const tick = async () => {
      ctl?.abort();
      ctl = new AbortController();
      let wait = POLL_MS;
      try {
        const [c, host] = await Promise.all([
          vsx.contributions(ctl.signal),
          vsx.host(ctl.signal).catch(() => null),
        ]);
        if (stop) return;
        setBridged(bridge(c));
        setVsxLanguageActive((host?.loaded.length ?? 0) > 0);
      } catch (e) {
        if ((e as Error).name === "AbortError") return;
        if (stop) return;
        setBridged(null);
        setVsxLanguageActive(false);
        wait = BACKOFF_MS;
      }
      if (!stop) timer = window.setTimeout(tick, wait);
    };
    const refresh = () => {
      window.clearTimeout(timer);
      void tick();
    };
    void tick();
    window.addEventListener(VSX_CHANGED, refresh);
    return () => {
      stop = true;
      window.clearTimeout(timer);
      ctl?.abort();
      window.removeEventListener(VSX_CHANGED, refresh);
    };
  }, []);

  useEffect(() => {
    setExternalItems(bridged?.hostItems ?? []);
    return () => setExternalItems([]);
  }, [bridged]);

  const commands = useMemo<AppCommand[]>(
    () =>
      (bridged?.commands ?? []).map((c) => ({
        id: `vsx:${c.id}`,
        group: c.category ?? c.extension,
        label: c.title,
        keybinding: c.keybinding,
        keywords: `${c.extension} vs code extension`,
        run: () => {
          appendOutput(CHANNEL, `${c.title}: running…`);
          vsx
            .runCommand(c.id)
            .then((r) => {
              appendOutput(
                CHANNEL,
                r.value === undefined || r.value === null
                  ? `${c.title}: done`
                  : `${c.title}: ${JSON.stringify(r.value)}`,
              );
            })
            .catch((e: Error) =>
              appendOutput(CHANNEL, `${c.title}: ${e.message}`, "error"),
            );
        },
      })),
    [bridged],
  );
  useCommands("vsx", commands);

  useEffect(() => {
    withdrawOwner(STATUS_OWNER);
    for (const s of bridged?.status ?? []) {
      const cmd = s.command;
      contribute("statusbar", {
        id: `vsx:${s.id}`,
        owner: STATUS_OWNER,
        label: s.text,
        title: s.tooltip,
        run: cmd
          ? () => {
              vsx
                .runCommand(cmd)
                .catch((e: Error) =>
                  appendOutput(CHANNEL, `${s.text}: ${e.message}`, "error"),
                );
            }
          : undefined,
      });
    }
    return () => withdrawOwner(STATUS_OWNER);
  }, [bridged]);
}
