import { FrameError, errorMessage } from "@/lib/simulation";

export type Loaded = {
  buffer: ArrayBuffer;
  header: Record<string, unknown> | null;
};

type Reply = {
  id: number;
  ok: boolean;
  status: number;
  buffer?: ArrayBuffer;
  header?: string | null;
  error?: string;
};

const parse = (h: string | null | undefined) => {
  if (!h) return null;
  try {
    return JSON.parse(h) as Record<string, unknown>;
  } catch {
    return null;
  }
};

/**
 * Binary frame requests through a Web Worker (fetch and buffer off the main
 * thread), or on the main thread where workers are not available (tests).
 */
export class FrameLoader {
  private worker: Worker | null = null;
  private next = 1;
  private pending = new Map<
    number,
    { resolve: (l: Loaded) => void; reject: (e: Error) => void }
  >();

  constructor(useWorker = typeof Worker !== "undefined") {
    if (!useWorker) return;
    try {
      this.worker = new Worker(new URL("./frame-worker.ts", import.meta.url), {
        type: "module",
      });
      this.worker.onmessage = (e: MessageEvent<Reply>) => {
        const p = this.pending.get(e.data.id);
        if (!p) return;
        this.pending.delete(e.data.id);
        if (e.data.ok && e.data.buffer)
          p.resolve({ buffer: e.data.buffer, header: parse(e.data.header) });
        else
          p.reject(
            new FrameError(e.data.error ?? "Request failed", e.data.status),
          );
      };
      this.worker.onerror = () => {
        // A worker that cannot start (blocked, old browser): fetch on the main thread instead.
        this.worker?.terminate();
        this.worker = null;
        const waiting = [...this.pending.values()];
        this.pending.clear();
        for (const p of waiting)
          p.reject(new FrameError("The frame worker stopped; try again.", 0));
      };
    } catch {
      this.worker = null;
    }
  }

  get usesWorker(): boolean {
    return this.worker !== null;
  }

  get(url: string): Promise<Loaded> {
    const w = this.worker;
    if (!w) return direct(url);
    const id = this.next++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      w.postMessage({ id, url, headers: {} });
    });
  }

  dispose(): void {
    this.worker?.terminate();
    this.worker = null;
    this.pending.clear();
  }
}

async function direct(url: string): Promise<Loaded> {
  let res: Response;
  try {
    res = await fetch(url);
  } catch (e) {
    throw new FrameError(
      `The Qaulium Studio server is not reachable (${(e as Error).message}).`,
      0,
    );
  }
  if (!res.ok) throw new FrameError(await errorMessage(res), res.status);
  const header =
    res.headers.get("x-qstudio-frame") ?? res.headers.get("x-qstudio-frames");
  return { buffer: await res.arrayBuffer(), header: parse(header) };
}
