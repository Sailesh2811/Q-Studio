// Relative: the worker bundle does not resolve the @/ alias.
import { responseText } from "../../lib/errors";

/**
 * Fetches frame bytes off the main thread (PLAN.md §13: frame streaming never
 * blocks the UI). The CSP allows same-origin workers (worker-src 'self').
 * Message in: { id, url, headers }. Out: { id, ok, status, buffer?, header?, error? };
 * the buffer is transferred, not copied.
 */

type FrameRequest = {
  id: number;
  url: string;
  headers: Record<string, string>;
};

const post = (
  self as unknown as {
    postMessage(message: unknown, transfer?: Transferable[]): void;
  }
).postMessage.bind(self);

async function message(res: Response): Promise<string> {
  return responseText(res);
}

self.onmessage = async (e: MessageEvent<FrameRequest>) => {
  const { id, url, headers } = e.data;
  try {
    const res = await fetch(url, { headers });
    if (!res.ok) {
      post({ id, ok: false, status: res.status, error: await message(res) });
      return;
    }
    const header =
      res.headers.get("x-qstudio-frame") ?? res.headers.get("x-qstudio-frames");
    const buffer = await res.arrayBuffer();
    post({ id, ok: true, status: res.status, buffer, header }, [buffer]);
  } catch (err) {
    post({
      id,
      ok: false,
      status: 0,
      error: `The Qaulium Studio server is not reachable (${(err as Error).message}).`,
    });
  }
};
