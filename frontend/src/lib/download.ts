import { responseText } from "@/lib/errors";
import type { Progress } from "@/lib/progress";

/**
 * Download a (signed) URL as a file, reporting real progress: bytes as they
 * arrive, of the Content-Length when the server sends one (indeterminate
 * otherwise), and the measured speed.
 */
export async function downloadWithProgress(
  url: string,
  filename: string,
  onProgress: (p: Progress) => void,
  signal?: AbortSignal,
): Promise<void> {
  const res = await fetch(url, { signal });
  if (!res.ok) throw new Error(`Download failed: ${await responseText(res)}`);
  const total = Number(res.headers.get("content-length")) || null;
  const started = performance.now();
  const chunks: Uint8Array[] = [];
  let done = 0;
  const report = (final: boolean) => {
    const secs = (performance.now() - started) / 1000;
    onProgress({
      name: filename,
      done,
      total,
      unit: "bytes",
      rate: secs > 0.05 && done > 0 ? done / secs : null,
      final,
    });
  };
  report(false);
  const reader = res.body?.getReader();
  if (reader) {
    for (;;) {
      const { done: end, value } = await reader.read();
      if (end) break;
      chunks.push(value);
      done += value.length;
      report(false);
    }
  } else {
    const buf = new Uint8Array(await res.arrayBuffer());
    chunks.push(buf);
    done = buf.length;
  }
  report(true);
  const blob = new Blob(chunks as BlobPart[], {
    type: res.headers.get("content-type") ?? "application/octet-stream",
  });
  const href = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = href;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(href);
}
