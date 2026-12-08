// @vitest-environment jsdom
import { describe, expect, it } from "vitest";
import { createClient, type Envelope, VERSION } from "../../../../packages/qaulium-ext-sdk/src/index";

describe("extension SDK message channel", () => {
  it("sends a call and resolves with the host's answer, only from the host", async () => {
    const sent: Envelope[] = [];
    const host = { postMessage: (m: Envelope) => sent.push(m) };
    const client = createClient(host as unknown as Window);
    const p = client.call<{ id: string }>("targets.get", { id: "backend:menos" });
    expect(sent[0]).toMatchObject({ qaulium: 1, kind: "call", method: "targets.get", params: { id: "backend:menos" } });
    const id = (sent[0] as { id: number }).id;
    // From anyone else: ignored.
    window.dispatchEvent(new MessageEvent("message", { data: { qaulium: 1, kind: "result", id, ok: true, value: { id: "forged" } } }));
    window.dispatchEvent(
      new MessageEvent("message", { data: { qaulium: 1, kind: "result", id, ok: true, value: { id: "backend:menos" } }, source: host as unknown as MessageEventSource }),
    );
    await expect(p).resolves.toEqual({ id: "backend:menos" });
  });

  it("rejects with the host's reason, and without a host says so", async () => {
    const host = { postMessage: () => {} };
    const client = createClient(host as unknown as Window);
    const p = client.call("engine.run", {});
    window.dispatchEvent(
      new MessageEvent("message", { data: { qaulium: 1, kind: "result", id: 1, ok: false, error: "permission engine.run not granted" }, source: host as unknown as MessageEventSource }),
    );
    await expect(p).rejects.toThrow("permission engine.run not granted");
    await expect(createClient(null).call("targets.list")).rejects.toThrow("no extension host");
    expect(VERSION).toBe("0.2.0");
  });
});
