// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const vsxApi = vi.hoisted(() => ({ installed: vi.fn() }));
const extApi = vi.hoisted(() => ({ list: vi.fn() }));

vi.mock("@/lib/api/vsx", async (orig) => ({ ...(await orig<typeof import("@/lib/api/vsx")>()), vsx: vsxApi }));
vi.mock("@/lib/api/extensions", async (orig) => ({ ...(await orig<typeof import("@/lib/api/extensions")>()), extensions: { ...extApi } }));
vi.mock("@/lib/api/updates", () => ({
  updates: { status: vi.fn().mockResolvedValue({ last: { extensions: [{ id: "qaulium.git", installed: "1.0.0", update: { version: "1.1.0" } }] } }), fetch: vi.fn() },
}));
vi.mock("@/lib/extension-host", () => ({ invalidateExtensions: vi.fn(), useExtensionHost: () => ({ revision: null }) }));

import { ExtensionsPanel } from "../extensions-panel";

const qext = {
  id: "qaulium.git",
  displayName: "Qaulium Git",
  version: "1.0.0",
  description: "x",
  publisher: "Qaulium AI",
  categories: [],
  permissions: [],
  contributes: {},
  state: { enabled: true, signed_by: "Qaulium AI", granted: [], source: "bundled", status: "ok", disabled_in: [] },
  running: false,
};
const vscodeExt = {
  id: "acme.todo",
  namespace: "acme",
  name: "todo",
  displayName: "VS acme.todo",
  description: "About",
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
};

beforeEach(() => {
  extApi.list.mockReset();
  vsxApi.installed.mockReset();
  extApi.list.mockResolvedValue({ safe_mode: false, developer_mode: false, extensions: [qext], recovered: [], bisect: null });
  vsxApi.installed.mockResolvedValue({ extensions: [vscodeExt] });
});
afterEach(cleanup);

describe("the Extensions view of the left panel", () => {
  it("lists both kinds of installed extension and opens one's details in the middle", async () => {
    const onOpen = vi.fn();
    const onBrowse = vi.fn();
    render(<ExtensionsPanel projectId={null} selectedKey={null} onOpen={onOpen} onBrowse={onBrowse} />);
    const list = await screen.findByRole("list", { name: "Installed extensions" });
    fireEvent.click(await within(list).findByText("Qaulium Git"));
    expect(onOpen).toHaveBeenCalledWith("qaulium.git", "Qaulium Git");
    fireEvent.click(await within(list).findByText("VS acme.todo"));
    expect(onOpen).toHaveBeenCalledWith("vsx:acme.todo", "VS acme.todo");
    expect(within(list).getByText("Enabled")).toBeTruthy();
  });

  it("the browsing views open in the middle, and Updates counts them", async () => {
    const onBrowse = vi.fn();
    render(<ExtensionsPanel projectId={null} selectedKey={null} onOpen={vi.fn()} onBrowse={onBrowse} />);
    fireEvent.click(await screen.findByRole("button", { name: "Updates (1)" }));
    expect(onBrowse).toHaveBeenCalledWith("updates", expect.any(String));
    fireEvent.click(screen.getByRole("button", { name: "Marketplace (VS Code)" }));
    expect(onBrowse).toHaveBeenCalledWith("marketplace", expect.any(String));
  });

  it("the search narrows the list and the open one is marked", async () => {
    render(<ExtensionsPanel projectId={null} selectedKey="vsx:acme.todo" onOpen={vi.fn()} onBrowse={vi.fn()} />);
    const list = await screen.findByRole("list", { name: "Installed extensions" });
    await within(list).findByText("Qaulium Git");
    expect((await within(list).findByText("VS acme.todo")).closest("button")?.getAttribute("aria-current")).toBe("true");
    fireEvent.change(screen.getByRole("searchbox", { name: "Search installed extensions" }), { target: { value: "todo" } });
    await waitFor(() => expect(within(list).queryByText("Qaulium Git")).toBeNull());
    expect(within(list).getByText("VS acme.todo")).toBeTruthy();
  });
});
