import { VsxError } from "@/lib/api/vsx";
import { describe, expect, it, vi } from "vitest";
import {
  type Outcome,
  installOne,
  installSequence,
  notInstalled,
  reviewPlan,
  summarise,
} from "../install-all";

const ext = (id: string, displayName = `Ext ${id}`) => ({ id, name: id.split(".")[1] ?? id, displayName });
const ok = (id: string, version = "1.0.0") => ({ installed: [{ id, version }], steps: [] });
const needs = (id: string, missing: string[]) =>
  new VsxError(`${id} needs permission: ${missing.join(", ")}`, 403, "permission_required", [], [], {}, missing);

describe("which recommended extensions are offered", () => {
  it("leaves out the ones already installed, comparing ids case-insensitively", () => {
    const rec = [
      { id: "Acme.One", displayName: "One", name: "One" },
      { id: "acme.two", displayName: "Two", name: "two" },
    ] as never[];
    expect(notInstalled(rec, ["acme.one"]).map((e: { id: string }) => e.id)).toEqual(["acme.two"]);
    expect(notInstalled(rec, [])).toHaveLength(2);
  });
});

describe("installing one extension", () => {
  it("reports the installed version", async () => {
    const out = await installOne(ext("a.one"), [], async (id) => ok(id, "2.3.4"));
    expect(out).toEqual({ id: "a.one", name: "Ext a.one", status: "installed", version: "2.3.4" });
  });

  it("turns permission_required into 'needs' carrying exactly what the server named", async () => {
    const out = await installOne(ext("a.one"), [], async () => {
      throw needs("a.one", ["process", "network"]);
    });
    expect(out).toEqual({ id: "a.one", name: "Ext a.one", status: "needs", missing: ["process", "network"] });
  });

  it("reports every other failure with its message, never throwing", async () => {
    const hash = await installOne(ext("a.one"), [], async () => {
      throw new VsxError("Checksum mismatch", 502, "hash_mismatch");
    });
    expect(hash).toMatchObject({ status: "failed", message: "Checksum mismatch" });
    const plain = await installOne(ext("a.two"), [], async () => {
      throw new Error("network down");
    });
    expect(plain).toMatchObject({ status: "failed", message: "network down" });
  });

  it("a permission_required with nothing named is a failure, not a request for permissions", async () => {
    const out = await installOne(ext("a.one"), [], async () => {
      throw new VsxError("needs permission", 403, "permission_required", [], [], {}, []);
    });
    expect(out.status).toBe("failed");
  });
});

describe("installing a list", () => {
  it("installs in order, one at a time, and reports progress", async () => {
    const order: string[] = [];
    let running = 0;
    let overlap = false;
    const install = vi.fn(async (id: string) => {
      running += 1;
      overlap ||= running > 1;
      order.push(id);
      await new Promise((r) => setTimeout(r, 2));
      running -= 1;
      return ok(id);
    });
    const progress: [number, number, string][] = [];
    const out = await installSequence(
      [ext("a.one"), ext("a.two"), ext("a.three")].map((e) => ({ ext: e, granted: [] })),
      install,
      (done, total, current) => progress.push([done, total, current]),
    );
    expect(order).toEqual(["a.one", "a.two", "a.three"]);
    expect(overlap).toBe(false);
    expect(out.map((o) => o.status)).toEqual(["installed", "installed", "installed"]);
    expect(progress[0]).toEqual([0, 3, "Ext a.one"]);
    expect(progress.at(-1)).toEqual([3, 3, "Ext a.three"]);
  });

  it("one failure does not stop the rest", async () => {
    const install = vi.fn(async (id: string) => {
      if (id === "a.two") throw new Error("boom");
      return ok(id);
    });
    const out = await installSequence([ext("a.one"), ext("a.two"), ext("a.three")].map((e) => ({ ext: e, granted: [] })), install, () => {});
    expect(out.map((o) => o.status)).toEqual(["installed", "failed", "installed"]);
  });

  it("passes the granted permissions it is given and nothing else", async () => {
    const install = vi.fn(async (id: string, _granted: string[]) => ok(id));
    await installSequence([{ ext: ext("a.one"), granted: [] }, { ext: ext("a.two"), granted: ["network"] }], install, () => {});
    expect(install.mock.calls).toEqual([
      ["a.one", []],
      ["a.two", ["network"]],
    ]);
  });
});

describe("the review step never widens consent", () => {
  const n = (id: string, missing: string[]): Extract<Outcome, { status: "needs" }> => ({ id, name: id, status: "needs", missing });

  it("retries only the ones the person allowed, with exactly what they asked for", () => {
    const plan = reviewPlan([n("a.one", ["process"]), n("a.two", ["network", "process"]), n("a.three", ["workspace.write"])], new Set(["a.two"]));
    expect(plan.retry).toEqual([{ id: "a.two", name: "a.two", granted: ["network", "process"] }]);
    expect(plan.skipped.map((s) => [s.id, s.status])).toEqual([
      ["a.one", "skipped"],
      ["a.three", "skipped"],
    ]);
  });

  it("with nothing allowed, nothing is retried and everything is skipped", () => {
    const plan = reviewPlan([n("a.one", ["process"])], new Set());
    expect(plan.retry).toEqual([]);
    expect(plan.skipped).toHaveLength(1);
  });

  it("an id that was never asking cannot be allowed by accident", () => {
    expect(reviewPlan([n("a.one", ["process"])], new Set(["z.unknown"])).retry).toEqual([]);
  });

  it("the retry's permission list is a copy, so later edits cannot change what was shown", () => {
    const need = n("a.one", ["process"]);
    const plan = reviewPlan([need], new Set(["a.one"]));
    plan.retry[0]?.granted.push("network");
    expect(need.missing).toEqual(["process"]);
  });
});

describe("the summary", () => {
  it("counts each kind", () => {
    const outs: Outcome[] = [
      { id: "a", name: "a", status: "installed", version: "1" },
      { id: "b", name: "b", status: "installed", version: "1" },
      { id: "c", name: "c", status: "skipped", missing: ["process"] },
      { id: "d", name: "d", status: "failed", message: "x" },
    ];
    expect(summarise(outs)).toEqual({ installed: 2, skipped: 1, failed: 1 });
  });
});
