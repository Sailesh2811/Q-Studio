// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  VsxError,
  categoryList,
  depIds,
  logLines,
  searchQuery,
  vsx,
} from "@/lib/api/vsx";

type Call = { url: string; init?: RequestInit };
const calls: Call[] = [];

function reply(status: number, body: unknown) {
  return {
    ok: status >= 200 && status < 300,
    status,
    headers: new Headers(),
    json: async () => body,
    blob: async () => new Blob(["vsix"]),
  };
}
function mock(status: number, body: unknown) {
  calls.length = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      calls.push({ url, init });
      return reply(status, body);
    }),
  );
}
afterEach(() => vi.unstubAllGlobals());

describe("searchQuery", () => {
  it("leaves out empty values and clamps paging", () => {
    expect(searchQuery({})).toBe("offset=0&size=20");
    expect(
      searchQuery({ q: "  py ", category: "Linters", sort: "downloads", offset: 40, size: 500 }),
    ).toBe("q=py&category=Linters&sort=downloads&offset=40&size=100");
    expect(searchQuery({ sort: "relevance", offset: -3, size: 0 })).toBe("offset=0&size=1");
  });
});

describe("vsx client", () => {
  it("search calls GET /v1/vsx/search with the server's offset and size", async () => {
    mock(200, { total: 1, offset: 20, items: [] });
    const r = await vsx.search({ q: "python", offset: 20 });
    expect(calls[0]?.url).toBe("/api/v1/vsx/search?q=python&offset=20&size=20");
    expect(r.total).toBe(1);
  });

  it("details encodes the id and version", async () => {
    mock(200, {});
    await vsx.details("ms-python.python", "1.0.0");
    expect(calls[0]?.url).toBe("/api/v1/vsx/extensions/ms-python.python?version=1.0.0");
  });

  it("install POSTs the contract body", async () => {
    mock(200, { installed: [{ id: "a.b", version: "1.0.0" }], steps: [{ step: "download", ok: true }] });
    const r = await vsx.install({ id: "a.b", granted: ["network"], allowUnsigned: true });
    expect(calls[0]?.url).toBe("/api/v1/vsx/install");
    expect(calls[0]?.init?.method).toBe("POST");
    expect(JSON.parse(calls[0]?.init?.body as string)).toEqual({ id: "a.b", granted: ["network"], allowUnsigned: true });
    expect(r.steps[0]?.step).toBe("download");
  });

  it("install-vsix sends multipart with file and granted, and no JSON content-type", async () => {
    mock(200, { installed: [], steps: [] });
    await vsx.installVsix(new File(["x"], "a.vsix"), ["process"], true);
    const init = calls[0]?.init;
    expect(calls[0]?.url).toBe("/api/v1/vsx/install-vsix");
    expect(init?.body).toBeInstanceOf(FormData);
    const form = init?.body as FormData;
    expect((form.get("file") as File).name).toBe("a.vsix");
    expect(JSON.parse(form.get("granted") as string)).toEqual(["process"]);
    expect(init?.headers).toBeUndefined();
  });

  it.each([
    ["enable", "/api/v1/vsx/extensions/a.b/enable"],
    ["disable", "/api/v1/vsx/extensions/a.b/disable"],
    ["uninstall", "/api/v1/vsx/extensions/a.b/uninstall"],
  ] as const)("%s POSTs to its endpoint; force is sent in the body", async (name, url) => {
    mock(200, { ok: true });
    await vsx[name]("a.b", { force: true });
    expect(calls[0]?.url).toBe(url);
    expect(JSON.parse(calls[0]?.init?.body as string)).toEqual({ force: true });
  });

  it("update, install-version, auto-update, installed, logs, settings, commands, contributions, categories, host", async () => {
    mock(200, {});
    await vsx.update("a.b");
    await vsx.installVersion("a.b", "1.2.3");
    await vsx.setAutoUpdate("a.b", true);
    await vsx.installed();
    await vsx.logs("a.b", 50);
    await vsx.getSettings("a.b");
    await vsx.putSettings("a.b", { k: 1 });
    await vsx.runCommand("a.run", [1]);
    await vsx.contributions();
    await vsx.categories();
    await vsx.host();
    const seen = calls.map((c) => `${c.init?.method ?? "GET"} ${c.url.replace("/api/v1/vsx", "")}`);
    expect(seen).toEqual([
      "POST /extensions/a.b/update",
      "POST /extensions/a.b/install-version",
      "PUT /extensions/a.b/auto-update",
      "GET /installed",
      "GET /extensions/a.b/logs?tail=50",
      "GET /extensions/a.b/settings",
      "PUT /extensions/a.b/settings",
      "POST /commands/a.run/run",
      "GET /contributions",
      "GET /categories",
      "GET /host",
    ]);
    expect(JSON.parse(calls[1]?.init?.body as string)).toEqual({ version: "1.2.3" });
    expect(JSON.parse(calls[2]?.init?.body as string)).toEqual({ enabled: true });
    expect(JSON.parse(calls[6]?.init?.body as string)).toEqual({ values: { k: 1 } });
    expect(JSON.parse(calls[7]?.init?.body as string)).toEqual({ args: [1] });
  });

  it("export returns the VSIX blob", async () => {
    mock(200, null);
    const blob = await vsx.exportVsix("a.b");
    expect(calls[0]?.init?.method).toBe("POST");
    expect(await blob.text()).toBe("vsix");
  });

  it("language endpoints post the document with the extra fields", async () => {
    mock(200, { diagnostics: [] });
    const doc = { uri: "u", languageId: "python", text: "x" };
    await vsx.language.diagnostics(doc);
    await vsx.language.completions(doc, { line: 0, character: 1 }, "typing");
    await vsx.language.format(doc, { tabSize: 4, insertSpaces: true });
    await vsx.language.codeActions(doc, { start: { line: 0, character: 0 }, end: { line: 0, character: 1 } }, []);
    expect(calls.map((c) => c.url.replace("/api/v1/vsx/language/", ""))).toEqual(["diagnostics", "completions", "format", "code-actions"]);
    expect(JSON.parse(calls[1]?.init?.body as string)).toMatchObject({ uri: "u", line: 0, character: 1, trigger: "typing" });
  });
});

describe("typed errors", () => {
  it("a 409 dependents reply becomes a VsxError with the dependents list", async () => {
    mock(409, { detail: { code: "dependents", message: "Needed by others", dependents: ["x.y", { id: "z.w" }] } });
    const err = await vsx.uninstall("a.b").catch((e) => e);
    expect(err).toBeInstanceOf(VsxError);
    expect(err.isDependents).toBe(true);
    expect(err.dependents).toEqual(["x.y", "z.w"]);
    expect(err.status).toBe(409);
  });

  it("keeps install steps and field errors from the detail", async () => {
    mock(422, { detail: { code: "invalid", message: "bad", steps: [{ step: "sha256", ok: false, detail: "mismatch" }], errors: [{ key: "a.size", message: "must be >= 1" }] } });
    const err = await vsx.putSettings("a.b", {}).catch((e) => e);
    expect(err.steps).toEqual([{ step: "sha256", ok: false, detail: "mismatch" }]);
    expect(err.fieldErrors).toEqual({ "a.size": "must be >= 1" });
  });

  it("non-JSON blob failure and network failure are VsxErrors", async () => {
    mock(500, { detail: "boom" });
    expect(await vsx.exportVsix("a.b").catch((e) => e)).toMatchObject({ status: 500, message: "boom" });
    vi.stubGlobal("fetch", vi.fn(async () => { throw new TypeError("fail"); }));
    expect(await vsx.host().catch((e) => e)).toBeInstanceOf(VsxError);
  });

  it("an aborted request stays an AbortError", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => { throw Object.assign(new Error("a"), { name: "AbortError" }); }));
    await expect(vsx.host()).rejects.toMatchObject({ name: "AbortError" });
  });
});

describe("helpers", () => {
  it("normalise wrapped shapes", () => {
    expect(categoryList([{ id: "a", count: 1 }])).toHaveLength(1);
    expect(categoryList({ categories: [{ id: "a", count: 1 }] })).toHaveLength(1);
    expect(depIds(["a.b", { id: "c.d" }])).toEqual(["a.b", "c.d"]);
    expect(logLines({ lines: ["x"] })).toEqual(["x"]);
    expect(logLines(["y"])).toEqual(["y"]);
  });
});
