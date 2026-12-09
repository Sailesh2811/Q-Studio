// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const vsxApi = vi.hoisted(() => ({
  installed: vi.fn(),
  recommended: vi.fn(),
  details: vi.fn(),
  install: vi.fn(),
  contributions: vi.fn(),
  logs: vi.fn(),
  getSettings: vi.fn(),
  search: vi.fn(),
  categories: vi.fn(),
  host: vi.fn(),
}));
const extApi = vi.hoisted(() => ({ list: vi.fn(), details: vi.fn() }));

vi.mock("@/lib/api/vsx", async (orig) => ({ ...(await orig<typeof import("@/lib/api/vsx")>()), vsx: vsxApi }));
vi.mock("@/lib/api/extensions", async (orig) => ({ ...(await orig<typeof import("@/lib/api/extensions")>()), extensions: { ...extApi } }));
vi.mock("@/lib/api/updates", () => ({ updates: { status: vi.fn().mockResolvedValue({ last: null }), fetch: vi.fn() } }));
vi.mock("@/lib/extension-host", () => ({ invalidateExtensions: vi.fn() }));

import { ExtensionsPage } from "../extensions-page";

const qext = {
  id: "qaulium.git",
  displayName: "Qaulium Git",
  version: "1.0.0",
  description: "x",
  publisher: "Qaulium AI",
  categories: [],
  permissions: [],
  contributes: {},
  state: { enabled: true, signed_by: "Qaulium AI", granted: [], source: "bundled", status: "ok" },
  running: false,
};
const vscodeExt = (id: string, o: Record<string, unknown> = {}) => ({
  id,
  namespace: id.split(".")[0],
  name: id.split(".")[1],
  displayName: `VS ${id}`,
  description: `About ${id}`,
  version: "2.0.0",
  installedVersion: "2.0.0",
  publisher: "acme",
  categories: [],
  studioCategories: [],
  tags: [],
  downloads: 1,
  rating: null,
  reviewCount: 0,
  installed: true,
  enabled: true,
  builtin: false,
  compat: { status: "unknown", reasons: [], unsupportedApis: [] },
  state: "enabled",
  problems: [],
  ...o,
});

beforeEach(() => {
  for (const f of [...Object.values(vsxApi), ...Object.values(extApi)]) f.mockReset();
  extApi.list.mockResolvedValue({ safe_mode: false, developer_mode: false, extensions: [qext], recovered: [], bisect: null });
  vsxApi.installed.mockResolvedValue({ extensions: [vscodeExt("acme.todo"), vscodeExt("acme.errors", { enabled: false, state: "disabled" })] });
  vsxApi.recommended.mockResolvedValue({ category: null, total: 0, items: [], unavailable: [], source: "x" });
  vsxApi.contributions.mockResolvedValue({});
  vsxApi.categories.mockResolvedValue({ categories: [] });
  vsxApi.host.mockResolvedValue({ state: "stopped", pid: null, restarts: 0, memoryMb: null, loaded: [] });
  vsxApi.search.mockResolvedValue({ total: 0, offset: 0, items: [] });
  vsxApi.details.mockImplementation(async (id: string) => ({ ...vscodeExt(id), readme: "# hi", permissions: [], versions: [], compat: { status: "unknown", reasons: [], unsupportedApis: [] } }));
  vsxApi.logs.mockResolvedValue({ lines: [] });
  vsxApi.getSettings.mockResolvedValue({ values: {}, schema: [] });
});
afterEach(cleanup);

describe("VS Code extensions live in the Extensions page itself, not only under Marketplace", () => {
  it("the Installed list shows the Qaulium and the VS Code extensions together", async () => {
    render(<ExtensionsPage projectId={null} initialTab="installed" />);
    const list = await screen.findByRole("list", { name: "Installed extensions" });
    expect(await within(list).findByText("Qaulium Git")).toBeTruthy();
    expect(await within(list).findByText("VS acme.todo")).toBeTruthy();
    expect(within(list).getByText("VS acme.errors")).toBeTruthy();
    expect(within(list).getByText(/VS Code extensions \(2\)/)).toBeTruthy();
    expect(within(list).getByText("Disabled")).toBeTruthy(); // the disabled one says so
  });

  it("the Installed tab count adds both kinds", async () => {
    render(<ExtensionsPage projectId={null} initialTab="installed" />);
    expect(await screen.findByRole("tab", { name: "Installed (3)" })).toBeTruthy();
  });

  it("selecting a VS Code extension opens its details with the real controls", async () => {
    render(<ExtensionsPage projectId={null} initialTab="installed" />);
    fireEvent.click(await screen.findByRole("button", { name: /VS acme\.todo/ }));
    expect(await screen.findByRole("heading", { name: /VS acme\.todo/ })).toBeTruthy();
    await waitFor(() => expect(vsxApi.details).toHaveBeenCalledWith("acme.todo", undefined, expect.anything()));
  });

  it("with none installed the group says so, and the page offers 'Install all recommended'", async () => {
    vsxApi.installed.mockResolvedValue({ extensions: [] });
    render(<ExtensionsPage projectId={null} initialTab="installed" />);
    expect(await screen.findByText("None installed yet.")).toBeTruthy();
    const prompt = screen.getByRole("region", { name: "Recommended extensions" });
    expect(within(prompt).getByRole("button", { name: "Install all recommended…" })).toBeTruthy();
  });

  it("the prompt opens the install dialog, which reads the curated list", async () => {
    vsxApi.installed.mockResolvedValue({ extensions: [] });
    render(<ExtensionsPage projectId={null} initialTab="installed" />);
    fireEvent.click(await screen.findByRole("button", { name: "Install all recommended…" }));
    expect(await screen.findByRole("dialog")).toBeTruthy();
    await waitFor(() => expect(vsxApi.recommended).toHaveBeenCalledWith(undefined, expect.anything()));
  });

  it("an unreadable VS Code list is reported, and the Qaulium list still works", async () => {
    vsxApi.installed.mockRejectedValue(new Error("vsx offline"));
    render(<ExtensionsPage projectId={null} initialTab="installed" />);
    const list = await screen.findByRole("list", { name: "Installed extensions" });
    expect(await within(list).findByText("Qaulium Git")).toBeTruthy();
    expect((await within(list).findByRole("alert")).textContent).toContain("vsx offline");
  });
});
