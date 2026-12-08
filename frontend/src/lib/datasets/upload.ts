import {
  ApiError,
  type UploadResult,
  type UploadSession,
  api,
} from "@/lib/api/client";
import { sha256Blob } from "@/lib/datasets/sha256";

export type UploadPhase = "hashing" | "uploading" | "processing";

/** Real progress: bytes hashed, bytes the server has, then the server's own processing. */
export type UploadProgress = {
  phase: UploadPhase;
  done: number;
  total: number;
};

/** Parts in flight at once. */
const PARALLEL = 3;

const resumeKey = (file: File) =>
  `qstudio.upload:${file.name}:${file.size}:${file.lastModified}`;

function remembered(file: File): { uploadId: string; sha256: string } | null {
  try {
    const raw = localStorage.getItem(resumeKey(file));
    return raw
      ? (JSON.parse(raw) as { uploadId: string; sha256: string })
      : null;
  } catch {
    return null;
  }
}

function remember(
  file: File,
  value: { uploadId: string; sha256: string } | null,
) {
  try {
    if (value) localStorage.setItem(resumeKey(file), JSON.stringify(value));
    else localStorage.removeItem(resumeKey(file));
  } catch {
    // Storage blocked: the upload still works, it just can't resume after a reload.
  }
}

/** Parts the session still needs. */
export function missingParts(session: UploadSession): number[] {
  const have = new Set(session.parts_received);
  return Array.from({ length: session.parts_total }, (_, i) => i).filter(
    (n) => !have.has(n),
  );
}

/**
 * Upload a file as a dataset version, resumably: the session id is remembered
 * per file, so after a dropped connection or a reload the same file continues
 * from the parts the server already has. The server verifies the SHA-256.
 */
export async function uploadDataset(
  file: File,
  target: { dataset_id?: string; name?: string },
  opts: { onProgress?: (p: UploadProgress) => void; signal?: AbortSignal } = {},
): Promise<UploadResult> {
  const { onProgress, signal } = opts;
  let session: UploadSession | null = null;
  const prior = remembered(file);
  if (prior) {
    try {
      session = await api.upload(prior.uploadId);
    } catch (e) {
      if (!(e instanceof ApiError) || e.status !== 404) throw e;
      remember(file, null);
    }
  }
  if (!session) {
    const sha256 = await sha256Blob(file, (done) =>
      onProgress?.({ phase: "hashing", done, total: file.size }),
    );
    signal?.throwIfAborted();
    session = await api.startUpload(file.name, file.size, sha256);
    remember(file, { uploadId: session.upload_id, sha256 });
  }

  const { upload_id: id, chunk_bytes: chunk } = session;
  const todo = missingParts(session);
  let sent =
    file.size -
    todo.reduce((n, p) => n + Math.min(chunk, file.size - p * chunk), 0);
  onProgress?.({ phase: "uploading", done: sent, total: file.size });
  const queue = [...todo];
  const worker = async () => {
    for (let n = queue.shift(); n !== undefined; n = queue.shift()) {
      signal?.throwIfAborted();
      const part = file.slice(n * chunk, (n + 1) * chunk);
      await api.putUploadPart(id, n, part, signal);
      sent += part.size;
      onProgress?.({ phase: "uploading", done: sent, total: file.size });
    }
  };
  await Promise.all(
    Array.from({ length: Math.min(PARALLEL, queue.length) }, worker),
  );

  onProgress?.({ phase: "processing", done: file.size, total: file.size });
  try {
    const result = await api.completeUpload(id, target);
    remember(file, null);
    return result;
  } catch (e) {
    // A checksum mismatch discards the session server-side; start fresh next time.
    if (e instanceof ApiError && e.status !== 409) remember(file, null);
    throw e;
  }
}

/** Formats the server reads (kept in step with datasets/security.py FORMATS). */
export const DATASET_EXTENSIONS = [
  ".csv",
  ".tsv",
  ".json",
  ".jsonl",
  ".ndjson",
  ".parquet",
  ".feather",
  ".arrow",
  ".npy",
  ".npz",
  ".h5",
  ".hdf5",
  ".png",
  ".jpg",
  ".jpeg",
  ".zip",
];

export const isDatasetFile = (name: string) =>
  DATASET_EXTENSIONS.some((ext) => name.toLowerCase().endsWith(ext));

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`;
  if (n < 1024 ** 2) return `${(n / 1024).toFixed(1)} KB`;
  if (n < 1024 ** 3) return `${(n / 1024 ** 2).toFixed(1)} MB`;
  return `${(n / 1024 ** 3).toFixed(2)} GB`;
}
