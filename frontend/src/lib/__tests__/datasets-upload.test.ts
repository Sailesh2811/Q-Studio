// @vitest-environment jsdom
import { type UploadSession, api } from "@/lib/api/client";
import { Sha256, sha256Blob } from "@/lib/datasets/sha256";
import { missingParts, uploadDataset } from "@/lib/datasets/upload";
import { afterEach, describe, expect, it, vi } from "vitest";

const bytes = (n: number, seed = 1) => {
  const out = new Uint8Array(new ArrayBuffer(n));
  let x = seed;
  for (let i = 0; i < n; i++) {
    x = (x * 1103515245 + 12345) >>> 0;
    out[i] = x >>> 24;
  }
  return out;
};

/** WebCrypto's one-shot digest, the reference for the incremental one. */
const reference = async (data: Uint8Array<ArrayBuffer>) =>
  Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", data)), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");

describe("incremental SHA-256", () => {
  it("matches the platform digest at every padding boundary", async () => {
    for (const n of [
      0, 1, 3, 55, 56, 57, 63, 64, 65, 119, 120, 128, 1000, 100_003,
    ]) {
      const data = bytes(n, n + 7);
      expect(new Sha256().update(data).hex(), `length ${n}`).toBe(
        await reference(data),
      );
    }
  });

  it("gives the same digest however the input is split", async () => {
    const data = bytes(10_000, 3);
    const h = new Sha256();
    let at = 0;
    for (const step of [1, 63, 64, 65, 7, 500, 2048, 1]) {
      h.update(data.subarray(at, at + step));
      at += step;
    }
    h.update(data.subarray(at));
    expect(h.hex()).toBe(await reference(data));
  });

  it("hashes a Blob in slices and reports progress", async () => {
    const data = bytes(70_000, 9);
    const seen: number[] = [];
    const digest = await sha256Blob(
      new Blob([data]),
      (d) => seen.push(d),
      16_384,
    );
    expect(digest).toBe(await reference(data));
    expect(seen.at(-1)).toBe(70_000);
    expect(seen).toEqual([...seen].sort((a, b) => a - b));
  });
});

const session = (over: Partial<UploadSession> = {}): UploadSession => ({
  upload_id: "up_1",
  filename: "d.csv",
  size: 2500,
  sha256: "x",
  chunk_bytes: 1000,
  parts_total: 3,
  parts_received: [],
  expires: 0,
  ...over,
});

describe("resumable uploads", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    localStorage.clear();
  });

  it("lists the parts the server still needs", () => {
    expect(missingParts(session({ parts_received: [2, 0] }))).toEqual([1]);
    expect(missingParts(session({ parts_total: 1 }))).toEqual([0]);
  });

  it("sends every part of a new upload, with the file's real checksum", async () => {
    const data = bytes(2500, 4);
    const file = new File([data], "d.csv", { lastModified: 1 });
    const start = vi.spyOn(api, "startUpload").mockResolvedValue(session());
    const put = vi.spyOn(api, "putUploadPart").mockResolvedValue(session());
    const done = vi.spyOn(api, "completeUpload").mockResolvedValue({} as never);
    await uploadDataset(file, { name: "d" });
    expect(start).toHaveBeenCalledWith("d.csv", 2500, await reference(data));
    expect(
      put.mock.calls.map((c) => [c[1], (c[2] as Blob).size]).sort(),
    ).toEqual([
      [0, 1000],
      [1, 1000],
      [2, 500],
    ]);
    expect(done).toHaveBeenCalledWith("up_1", { name: "d" });
  });

  it("resumes a remembered upload from the parts already received", async () => {
    const file = new File([bytes(2500, 5)], "d.csv", { lastModified: 2 });
    localStorage.setItem(
      "qstudio.upload:d.csv:2500:2",
      JSON.stringify({ uploadId: "up_1", sha256: "x" }),
    );
    vi.spyOn(api, "upload").mockResolvedValue(
      session({ parts_received: [0, 2] }),
    );
    const start = vi.spyOn(api, "startUpload");
    const put = vi.spyOn(api, "putUploadPart").mockResolvedValue(session());
    vi.spyOn(api, "completeUpload").mockResolvedValue({} as never);
    const progress: number[] = [];
    await uploadDataset(
      file,
      { name: "d" },
      { onProgress: (p) => progress.push(p.done) },
    );
    expect(start).not.toHaveBeenCalled();
    expect(put.mock.calls.map((c) => c[1])).toEqual([1]);
    expect(progress[0]).toBe(1500);
    expect(localStorage.getItem("qstudio.upload:d.csv:2500:2")).toBeNull();
  });
});
