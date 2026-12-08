// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ExtDetails, InstalledExt } from "@/lib/api/vsx";

const api = vi.hoisted(() => ({
  search: vi.fn(),
  details: vi.fn(),
  install: vi.fn(),
  enable: vi.fn(),
  disable: vi.fn(),
  uninstall: vi.fn(),
  update: vi.fn(),
  installVersion: vi.fn(),
  setAutoUpdate: vi.fn(),
  installed: vi.fn(),
  logs: vi.fn(),
  getSettings: vi.fn(),
  putSettings: vi.fn(),
  contributions: vi.fn(),
  categories: vi.fn(),
  recommended: vi.fn(),
  host: vi.fn(),
  exportVsix: vi.fn(),
  installVsix: vi.fn(),
}));

vi.mock("@/lib/api/vsx", async (orig) => ({
  ...(await orig<typeof import("@/lib/api/vsx")>()),
  vsx: api,
}));

import { VsxError } from "@/lib/api/vsx";
import { VsxMarketplace } from "../marketplace";

const summary = (id: string, o: Record<string, unknown> = {}) => ({
  id,
  namespace: id.split(".")[0],
  name: id.split(".")[1],
  displayName: `Ext ${id}`,
  description: `About ${id}`,
  version: "1.0.0",
  publisher: "acme",
  categories: [],
  studioCategories: [],
  tags: [],
  downloads: 12_500,
  rating: 4.5,
  reviewCount: 10,
  installed: false,
  installedVersion: null,
  enabled: false,
  builtin: false,
  compat: { status: "partial", reasons: ["uses workspace.fs"], unsupportedApis: ["vscode.debug"] },
  ...o,
});
const installedExt = (id: string, o: Record<string, unknown> = {}): InstalledExt =>
  ({ ...summary(id, { installed: true, installedVersion: "1.0.0", enabled: true }), state: "enabled", problems: [], ...o }) as InstalledExt;

const details = (id: string, o: Record<string, unknown> = {}): ExtDetails =>
  ({
    ...summary(id),
    readme: "# Readme\n\nhello <script>alert(1)</script>",
    changelog: "## 1.0.0\n- first",
    versions: [{ version: "1.0.0", timestamp: "2026-01-01T00:00:00Z", engines: { vscode: "^1.80.0" } }, { version: "0.9.0" }],
    dependencies: ["dep.one"],
    extensionPack: [],
    activationEvents: ["onLanguage:python"],
    contributes: { commands: 2, views: 1, viewContainers: 1 },
    ...o,
  }) as unknown as ExtDetails;

beforeEach(() => {
  for (const f of Object.values(api)) f.mockReset();
  // The shape the real backend sends (name, no id): a mock with `id` hid a bug where no category chip ever filtered.
  api.categories.mockResolvedValue({
    categories: [
      { name: "Linters", count: 7, installed: 0, countKind: "category" },
      { name: "Themes", count: 3, installed: 0, countKind: "category" },
    ],
  });
  api.installed.mockResolvedValue({ extensions: [] });
  api.contributions.mockResolvedValue({});
  api.host.mockResolvedValue({ state: "running", pid: 1, restarts: 0, memoryMb: 50, loaded: [] });
  api.search.mockResolvedValue({ total: 2, offset: 0, items: [summary("a.one"), summary("b.two")] });
  api.recommended.mockResolvedValue({
    category: null,
    total: 2,
    items: [
      summary("p.todo", { why: "Collects TODO comments into a tree.", recommendedFor: "Productivity" }),
      summary("p.errors", { why: "Shows errors inline.", recommendedFor: "Productivity" }),
    ],
    unavailable: [],
    source: "config/vsx_recommended.yaml",
  });
  api.details.mockImplementation(async (id: string) => details(id));
});
afterEach(cleanup);

describe("marketplace list", () => {
  it("lists the API's results with facts, compatibility and a count in a live region", async () => {
    render(<VsxMarketplace />);
    const list = await screen.findByRole("list", { name: "Browse" });
    const cards = within(list).getAllByRole("listitem");
    expect(cards).toHaveLength(2);
    expect(within(cards[0] as HTMLElement).getByText("Ext a.one")).toBeTruthy();
    expect(within(cards[0] as HTMLElement).getByText("acme")).toBeTruthy();
    expect(within(cards[0] as HTMLElement).getByText("13K downloads")).toBeTruthy();
    expect(within(cards[0] as HTMLElement).getByText(/Rating 4.5/)).toBeTruthy();
    const badge = within(cards[0] as HTMLElement).getByText(/Partly compatible/);
    expect(badge.getAttribute("title")).toContain("uses workspace.fs");
    const live = screen.getByText(/2 extensions found, showing 2/);
    expect(live.getAttribute("aria-live")).toBe("polite");
    expect(api.search).toHaveBeenCalledWith(expect.objectContaining({ offset: 0, size: 20 }), expect.anything());
  });

  it("shows the 20 categories from /categories as toggle chips that filter the search", async () => {
    render(<VsxMarketplace />);
    const chip = await screen.findByRole("button", { name: "Linters (7)" });
    expect(chip.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(chip);
    await waitFor(() => expect(api.search).toHaveBeenLastCalledWith(expect.objectContaining({ category: "Linters" }), expect.anything()));
    expect(chip.getAttribute("aria-pressed")).toBe("true");
  });

  it("loads the next page at the server's offset and appends it", async () => {
    api.search
      .mockResolvedValueOnce({ total: 3, offset: 0, items: [summary("a.one"), summary("b.two")] })
      .mockResolvedValueOnce({ total: 3, offset: 2, items: [summary("c.three")] });
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("button", { name: "Load more" }));
    await screen.findByText("Ext c.three");
    expect(api.search).toHaveBeenLastCalledWith(expect.objectContaining({ offset: 2 }), expect.anything());
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("sort and section change the query", async () => {
    render(<VsxMarketplace />);
    await screen.findByText("Ext a.one");
    fireEvent.change(screen.getByLabelText("Sort by"), { target: { value: "downloads" } });
    await waitFor(() => expect(api.search).toHaveBeenLastCalledWith(expect.objectContaining({ sort: "downloads" }), expect.anything()));
    fireEvent.click(screen.getByRole("tab", { name: "Recently updated" }));
    await waitFor(() => expect(api.search).toHaveBeenLastCalledWith(expect.objectContaining({ sort: "updated" }), expect.anything()));
  });

  it("an error says why and Retry asks again", async () => {
    api.search.mockRejectedValueOnce(new Error("registry unreachable"));
    render(<VsxMarketplace />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("registry unreachable");
    fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    await screen.findByText("Ext a.one");
  });

  it("an empty result explains itself", async () => {
    api.search.mockResolvedValue({ total: 0, offset: 0, items: [] });
    render(<VsxMarketplace />);
    expect(await screen.findByText(/returned no extensions/)).toBeTruthy();
  });

  it("Installed, Disabled and Built-in come from /installed", async () => {
    api.installed.mockResolvedValue({ extensions: [installedExt("i.on"), installedExt("i.off", { enabled: false }), installedExt("core.x", { builtin: true })] });
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("tab", { name: "Installed (2)" }));
    expect(await screen.findByText("Ext i.on")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Disabled (1)" }));
    expect(await screen.findByText("Ext i.off")).toBeTruthy();
    expect(screen.queryByText("Ext i.on")).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Built-in (1)" }));
    expect(await screen.findByText("Ext core.x")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Uninstall/ })).toBeNull();
  });

  it("tabs follow the arrow keys", async () => {
    render(<VsxMarketplace />);
    const first = await screen.findByRole("tab", { name: "Browse" });
    first.focus();
    fireEvent.keyDown(first, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Recommended" }).getAttribute("aria-selected")).toBe("true");
  });
});

describe("install flow", () => {
  async function openConsent() {
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("button", { name: "Install Ext a.one" }));
    return screen.findByRole("dialog");
  }

  it("shows every permission with its meaning, the unsigned warning and the dependency plan", async () => {
    api.details.mockResolvedValue(details("a.one", { permissions: ["network", "process", "workspace.write"] }));
    const dlg = await openConsent();
    await within(dlg).findByText("Network access");
    expect(within(dlg).getByText("Run programs")).toBeTruthy();
    expect(within(dlg).getByText("Change files in the workspace")).toBeTruthy();
    expect(within(dlg).getByText(/Unsigned third-party package/)).toBeTruthy();
    expect(within(dlg).getByText(/could send your files out/)).toBeTruthy();
    expect(within(dlg).getByRole("list", { name: "Also installed" }).textContent).toContain("dep.one");
    expect(api.install).not.toHaveBeenCalled();
  });

  it("Install stays disabled until the unsigned warning is acknowledged, then sends the granted list", async () => {
    api.details.mockResolvedValue(details("a.one", { permissions: ["network"] }));
    api.install.mockResolvedValue({ installed: [{ id: "a.one", version: "1.0.0" }, { id: "dep.one", version: "2.0.0" }], steps: [{ step: "download", ok: true }, { step: "sha256", ok: true, detail: "match" }, { step: "register", ok: true }] });
    const dlg = await openConsent();
    const button = await within(dlg).findByRole("button", { name: "Install" });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(within(dlg).getByRole("checkbox"));
    fireEvent.click(button);
    await within(dlg).findByRole("list", { name: "Installation steps" });
    expect(api.install).toHaveBeenCalledWith({ id: "a.one", version: undefined, granted: ["network"], allowUnsigned: true });
    expect(within(dlg).getByText(/sha256/)).toBeTruthy();
    expect(within(dlg).getByText(/Installed a.one 1.0.0, dep.one 2.0.0/)).toBeTruthy();
  });

  it("the Recommended tab shows the curated list with the curator's reason, not a search", async () => {
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("tab", { name: "Recommended" }));
    expect(await screen.findByText("Ext p.todo")).toBeTruthy();
    expect(screen.getByText(/Collects TODO comments into a tree\./)).toBeTruthy();
    expect(screen.getAllByText("Recommended:").length).toBe(2);
    expect(api.recommended).toHaveBeenCalledWith(undefined, expect.anything());
    // Only Browse's own search ran: nothing asked the registry for a "rating" ordering.
    expect(api.search.mock.calls.some(([p]) => (p as { sort?: string }).sort === "rating")).toBe(false);
  });

  it("choosing a category chip filters Browse by that category (the reply carries a name, not an id)", async () => {
    render(<VsxMarketplace />);
    const chip = await screen.findByRole("button", { name: "Linters (7)" });
    expect(chip.getAttribute("aria-pressed")).toBe("false"); // undefined === undefined once made every chip look pressed
    fireEvent.click(chip);
    await waitFor(() => expect(api.search).toHaveBeenCalledWith(expect.objectContaining({ category: "Linters" }), expect.anything()));
    expect(screen.getByRole("button", { name: "Linters (7)" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "Themes (3)" }).getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(screen.getByRole("button", { name: "Linters (7)" })); // a second click clears it
    await waitFor(() => expect(screen.getByRole("button", { name: "Linters (7)" }).getAttribute("aria-pressed")).toBe("false"));
  });

  it("the Recommended tab follows the chosen category", async () => {
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("tab", { name: "Recommended" }));
    await screen.findByText("Ext p.todo");
    fireEvent.click(await screen.findByRole("button", { name: /Linters/ }));
    await waitFor(() => expect(api.recommended).toHaveBeenLastCalledWith("Linters", expect.anything()));
  });

  it("typing in the Recommended tab searches instead of showing the fixed list", async () => {
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("tab", { name: "Recommended" }));
    await screen.findByText("Ext p.todo");
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "markdown" } });
    await waitFor(() => expect(api.search).toHaveBeenCalledWith(expect.objectContaining({ q: "markdown" }), expect.anything()));
  });

  it("a curated list that cannot be read shows the error with a retry", async () => {
    api.recommended.mockRejectedValueOnce(new Error("registry down"));
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("tab", { name: "Recommended" }));
    expect((await screen.findAllByText(/registry down/))[0]).toBeTruthy();
  });

  it("without a permission list from the server, every permission is shown and said so", async () => {
    const dlg = await openConsent();
    await within(dlg).findByText(/did not list what this package needs/);
    // The backend's vocabulary is network, process and workspace.write: never ask for one it does not know
    // (a "workspace.read" here made every real install fail with "unknown permission").
    const shown = within(dlg).getByRole("list", { name: "Permissions" }).children;
    expect(shown).toHaveLength(3);
    expect(dlg.textContent).not.toContain("workspace.read");
  });

  it("when the server finds, after downloading, that the package needs more than listed, it asks again and shows what", async () => {
    api.details.mockResolvedValue(details("a.one", { permissions: ["network"] }));
    api.install
      .mockRejectedValueOnce(
        new VsxError("a.one needs permission: process", 403, "permission_required", [], [], {}, ["process"]),
      )
      .mockResolvedValueOnce({ installed: [{ id: "a.one", version: "1.0.0" }], steps: [{ step: "register", ok: true, detail: "1 extension(s)" }] });
    const dlg = await openConsent();
    await within(dlg).findByText(/Network access/);
    fireEvent.click(within(dlg).getByRole("checkbox"));
    fireEvent.click(within(dlg).getByRole("button", { name: "Install" }));
    // back on the consent step, with the newly found permission listed and an explanation
    const alert = await within(dlg).findByRole("alert");
    expect(alert.textContent).toContain("needs more than its listing showed: process");
    expect(within(dlg).getByRole("list", { name: "Permissions" }).children).toHaveLength(2);
    expect((within(dlg).getByRole("checkbox") as HTMLInputElement).checked).toBe(false); // consent must be given again
    fireEvent.click(within(dlg).getByRole("checkbox"));
    fireEvent.click(within(dlg).getByRole("button", { name: "Install" }));
    await within(dlg).findByText(/Installed a.one 1.0.0/);
    expect(api.install).toHaveBeenLastCalledWith(expect.objectContaining({ granted: expect.arrayContaining(["network", "process"]) }));
  });

  it("a failed install shows the error and the steps, and Back returns to the consent", async () => {
    api.details.mockResolvedValue(details("a.one", { permissions: [] }));
    api.install.mockRejectedValue(new VsxError("Checksum mismatch", 422, "bad_hash", [], [{ step: "sha256", ok: false, detail: "mismatch" }]));
    const dlg = await openConsent();
    await within(dlg).findByText("It needs no special permissions.");
    fireEvent.click(within(dlg).getByRole("checkbox"));
    fireEvent.click(within(dlg).getByRole("button", { name: "Install" }));
    expect((await within(dlg).findByRole("alert")).textContent).toContain("Checksum mismatch");
    expect(within(dlg).getByRole("list", { name: "Installation steps" }).textContent).toContain("mismatch");
    fireEvent.click(within(dlg).getByRole("button", { name: "Back" }));
    expect(within(dlg).getByRole("checkbox")).toBeTruthy();
  });

  it("a details error in the dialog has a retry", async () => {
    api.details.mockRejectedValueOnce(new Error("not found")).mockResolvedValue(details("a.one", { permissions: [] }));
    const dlg = await openConsent();
    const alert = await within(dlg).findByRole("alert");
    expect(alert.textContent).toContain("not found");
    fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    await within(dlg).findByText("It needs no special permissions.");
  });

  it("importing a .vsix goes through install-vsix after consent", async () => {
    api.installVsix.mockResolvedValue({ installed: [{ id: "x.y", version: "1.0.0" }], steps: [] });
    const { container } = render(<VsxMarketplace />);
    await screen.findByText("Ext a.one");
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(input, { target: { files: [new File(["x"], "x.vsix")] } });
    const dlg = await screen.findByRole("dialog");
    fireEvent.click(within(dlg).getByRole("checkbox"));
    fireEvent.click(within(dlg).getByRole("button", { name: "Import and install" }));
    await waitFor(() => expect(api.installVsix).toHaveBeenCalledWith(expect.any(File), expect.any(Array), true));
  });

  it("refuses a file that is not a .vsix", async () => {
    const { container } = render(<VsxMarketplace />);
    await screen.findByText("Ext a.one");
    fireEvent.change(container.querySelector('input[type="file"]') as HTMLInputElement, { target: { files: [new File(["x"], "x.zip")] } });
    expect((await screen.findByRole("alert")).textContent).toContain("not a .vsix");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});

describe("enable, disable, uninstall and the dependents conflict", () => {
  beforeEach(() => {
    api.installed.mockResolvedValue({ extensions: [installedExt("a.one")] });
    api.search.mockResolvedValue({ total: 1, offset: 0, items: [summary("a.one")] });
  });

  it("disable calls the API and refetches /installed (no optimistic update)", async () => {
    api.disable.mockResolvedValue({ ok: true });
    render(<VsxMarketplace />);
    const btn = await screen.findByRole("button", { name: "Disable Ext a.one" });
    const before = api.installed.mock.calls.length;
    api.installed.mockResolvedValue({ extensions: [installedExt("a.one", { enabled: false })] });
    fireEvent.click(btn);
    await screen.findByRole("button", { name: "Enable Ext a.one" });
    expect(api.disable).toHaveBeenCalledWith("a.one", {});
    expect(api.installed.mock.calls.length).toBeGreaterThan(before);
  });

  it("a 409 shows the dependents and a warned force option; force sends force:true", async () => {
    api.uninstall
      .mockRejectedValueOnce(new VsxError("needed", 409, "dependents", ["x.dependent", "y.other"]))
      .mockResolvedValueOnce({ ok: true });
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("button", { name: "Uninstall Ext a.one" }));
    const dlg = await screen.findByRole("dialog");
    const list = within(dlg).getByRole("list", { name: "Extensions that depend on it" });
    expect(list.textContent).toContain("x.dependent");
    expect(list.textContent).toContain("y.other");
    expect(within(dlg).getByRole("note").textContent).toMatch(/stop working/);
    expect(api.uninstall).toHaveBeenCalledWith("a.one", {});
    fireEvent.click(within(dlg).getByRole("button", { name: "Uninstall anyway" }));
    await waitFor(() => expect(api.uninstall).toHaveBeenLastCalledWith("a.one", { force: true }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("another failure is shown, not swallowed", async () => {
    api.enable.mockRejectedValue(new VsxError("host crashed", 500));
    api.installed.mockResolvedValue({ extensions: [installedExt("a.one", { enabled: false })] });
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("button", { name: "Enable Ext a.one" }));
    expect((await screen.findByRole("alert")).textContent).toContain("host crashed");
  });
});

describe("details view", () => {
  async function open(id = "a.one") {
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("button", { name: `Open details of Ext ${id}` }));
    return screen.findByRole("article");
  }

  it("shows the header and a README rendered without the script", async () => {
    const art = await open();
    expect(await within(art).findByRole("heading", { name: "Ext a.one" })).toBeTruthy();
    expect(within(art).getByText("Readme")).toBeTruthy();
    expect(art.querySelector("script")).toBeNull();
    expect(art.textContent).toContain("version 1.0.0");
    expect(art.textContent).toContain("acme");
  });

  it("Compatibility lists what Studio cannot display, with a count", async () => {
    const art = await open();
    fireEvent.click(within(art).getByRole("tab", { name: "Compatibility" }));
    expect(within(art).getByText("vscode.debug")).toBeTruthy();
    expect(within(art).getByText("uses workspace.fs")).toBeTruthy();
    expect(within(art).getByText(/Contributed but not displayed by this Studio version: 2 items/)).toBeTruthy();
    const hidden = within(art).getByRole("list", { name: "Not displayed" });
    expect(hidden.textContent).toContain("Views: 1");
    expect(hidden.textContent).toContain("View containers (sidebar panels): 1");
    expect(within(art).getByRole("list", { name: "Shown by this Studio version" }).textContent).toContain("Commands");
  });

  it("Dependencies shows install state; Versions offers install of a version for a package not installed", async () => {
    api.installed.mockResolvedValue({ extensions: [installedExt("dep.one")] });
    const art = await open();
    fireEvent.click(within(art).getByRole("tab", { name: "Dependencies" }));
    expect(await within(art).findByText("installed")).toBeTruthy();
    fireEvent.click(within(art).getByRole("tab", { name: "Versions" }));
    const rows = within(art).getAllByRole("button", { name: "Install this version" });
    expect(rows).toHaveLength(2);
  });

  it("an installed extension gets downgrade / pin, Settings, Logs and Runtime", async () => {
    api.installed.mockResolvedValue({ extensions: [installedExt("a.one", { installedVersion: "1.0.0" })] });
    api.installVersion.mockResolvedValue({ installed: [], steps: [] });
    api.getSettings.mockResolvedValue({ values: {}, schema: { properties: { "a.on": { type: "boolean", description: "Turn on" } } } });
    api.logs.mockResolvedValue({ lines: ["started", "ready"] });
    const art = await open();
    await within(art).findByRole("tab", { name: "Settings" });
    fireEvent.click(within(art).getByRole("tab", { name: "Versions" }));
    expect(within(art).getByRole("button", { name: "Pin this version" })).toBeTruthy();
    fireEvent.click(within(art).getByRole("button", { name: "Downgrade to this version" }));
    await waitFor(() => expect(api.installVersion).toHaveBeenCalledWith("a.one", "0.9.0"));
    fireEvent.click(within(art).getByRole("tab", { name: "Settings" }));
    expect(await within(art).findByLabelText("a.on")).toBeTruthy();
    fireEvent.click(within(art).getByRole("tab", { name: "Logs" }));
    await waitFor(() => expect((within(art).getByLabelText("Extension log") as HTMLTextAreaElement).value).toBe("started\nready"));
  });

  it("Settings saves changed values and shows the server's validation error", async () => {
    api.installed.mockResolvedValue({ extensions: [installedExt("a.one")] });
    api.getSettings.mockResolvedValue({ values: { "a.n": 2 }, schema: { properties: { "a.n": { type: "number" } } } });
    api.putSettings.mockRejectedValue(new VsxError("invalid", 422, "invalid", [], [], { "a.n": "must be even" }));
    const art = await open();
    fireEvent.click(await within(art).findByRole("tab", { name: "Settings" }));
    const input = await within(art).findByLabelText("a.n");
    fireEvent.change(input, { target: { value: "3" } });
    fireEvent.click(within(art).getByRole("button", { name: "Save settings" }));
    await waitFor(() => expect(api.putSettings).toHaveBeenCalledWith("a.one", { "a.n": 3 }));
    expect(await within(art).findByText("must be even")).toBeTruthy();
  });

  it("Runtime shows the host state and Report error copies a bundle to the clipboard", async () => {
    api.installed.mockResolvedValue({ extensions: [installedExt("a.one", { problems: ["activation failed"] })] });
    api.logs.mockResolvedValue({ lines: ["l1", "l2"] });
    const write = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText: write }, configurable: true });
    const art = await open();
    fireEvent.click(await within(art).findByRole("tab", { name: "Runtime" }));
    expect(await within(art).findByText("running")).toBeTruthy();
    expect(within(art).getByText("activation failed")).toBeTruthy();
    fireEvent.click(within(art).getByRole("button", { name: "Report error" }));
    await waitFor(() => expect(write).toHaveBeenCalled());
    const text = write.mock.calls[0]?.[0] as string;
    expect(text).toContain("a.one@1.0.0");
    expect(text).toContain("Host state: running");
    expect(text).toContain("l2");
  });

  it("a details error has a reason and retry; Back returns to the list", async () => {
    api.details.mockRejectedValueOnce(new Error("gone")).mockResolvedValue(details("a.one"));
    render(<VsxMarketplace />);
    fireEvent.click(await screen.findByRole("button", { name: "Open details of Ext a.one" }));
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("gone");
    fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    await screen.findByRole("heading", { name: "Ext a.one" });
    fireEvent.click(screen.getByRole("button", { name: "Back to the list" }));
    await screen.findByRole("list", { name: "Browse" });
  });
});
