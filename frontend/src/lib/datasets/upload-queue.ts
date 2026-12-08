import type { UploadResult } from "@/lib/api/client";
import { type UploadProgress, uploadDataset } from "@/lib/datasets/upload";
import { useSyncExternalStore } from "react";

/**
 * Uploads in flight, shared by everything that starts one (the Datasets
 * panel, a drop on the canvas) so they keep going when the panel closes.
 */
export type QueuedUpload = {
  id: string;
  file: File;
  name: string;
  progress: UploadProgress;
  status: "active" | "done" | "failed" | "cancelled";
  result?: UploadResult;
  error?: string;
  controller: AbortController;
};

let uploads: QueuedUpload[] = [];
const listeners = new Set<() => void>();

const emit = () => {
  uploads = [...uploads];
  for (const l of listeners) l();
};

const patch = (id: string, next: Partial<QueuedUpload>) => {
  const u = uploads.find((x) => x.id === id);
  if (u) Object.assign(u, next);
  emit();
};

/** Ask the shell to show the Datasets panel (where upload progress is). */
export const SHOW_DATASETS = "qstudio:show-datasets";

/** Fired after an upload lands, so dataset lists refresh. */
export const DATASETS_CHANGED = "qstudio:datasets-changed";

export function enqueueUpload(
  file: File,
  target: { dataset_id?: string; name?: string } = {},
): Promise<UploadResult> {
  const id = `${file.name}:${file.size}:${file.lastModified}:${Date.now()}`;
  const controller = new AbortController();
  uploads.push({
    id,
    file,
    name: target.name ?? file.name,
    progress: { phase: "hashing", done: 0, total: file.size },
    status: "active",
    controller,
  });
  emit();
  return uploadDataset(
    file,
    target.dataset_id
      ? target
      : { name: target.name ?? file.name.replace(/\.[^.]+$/, "") },
    {
      onProgress: (progress) => patch(id, { progress }),
      signal: controller.signal,
    },
  ).then(
    (result) => {
      patch(id, { status: "done", result });
      window.dispatchEvent(new CustomEvent(DATASETS_CHANGED));
      return result;
    },
    (e: Error) => {
      patch(id, {
        status: controller.signal.aborted ? "cancelled" : "failed",
        error: e.message,
      });
      throw e;
    },
  );
}

export function dismissUpload(id: string) {
  const u = uploads.find((x) => x.id === id);
  if (u?.status === "active") u.controller.abort();
  uploads = uploads.filter((x) => x.id !== id || x.status === "active");
  emit();
}

const subscribe = (l: () => void) => {
  listeners.add(l);
  return () => listeners.delete(l);
};

export function useUploads(): QueuedUpload[] {
  return useSyncExternalStore(subscribe, () => uploads);
}
