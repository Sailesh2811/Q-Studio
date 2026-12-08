// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const api = vi.hoisted(() => ({ recommended: vi.fn(), install: vi.fn() }));
vi.mock("@/lib/api/vsx", async (orig) => ({ ...(await orig<typeof import("@/lib/api/vsx")>()), vsx: api }));

import { VsxError } from "@/lib/api/vsx";
import { InstallAllDialog } from "../install-all-dialog";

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
  downloads: 1,
  rating: null,
  reviewCount: 0,
  installed: false,
  enabled: false,
  builtin: false,
  compat: { status: "unknown", reasons: [], unsupportedApis: [] },
  why: `Why ${id}`,
  ...o,
});
const ok = (id: string) => ({ installed: [{ id, version: "1.0.0" }], steps: [] });
const needs = (id: string, missing: string[]) => new VsxError(`${id} needs ${missing.join(",")}`, 403, "permission_required", [], [], {}, missing);

const onClose = vi.fn();
const onChanged = vi.fn();
const open = async (installedIds: string[] = []) => {
  render(<InstallAllDialog open installedIds={installedIds} onClose={onClose} onChanged={onChanged} />);
  return screen.findByRole("dialog");
};
const acknowledge = (dlg: HTMLElement) => fireEvent.click(within(dlg).getByLabelText(/I understand/));

beforeEach(() => {
  for (const f of Object.values(api)) f.mockReset();
  onClose.mockReset();
  onChanged.mockReset();
  api.recommended.mockResolvedValue({
    category: null,
    total: 3,
    items: [summary("a.one"), summary("a.two"), summary("a.three")],
    unavailable: [{ id: "a.gone", reason: "not on Open VSX" }],
    source: "config/vsx_recommended.yaml",
  });
  api.install.mockImplementation(async ({ id }: { id: string }) => ok(id));
});
afterEach(cleanup);

describe("choosing", () => {
  it("lists what would be installed with the curator's reason, every one ticked, and says what is not offered", async () => {
    const dlg = await open();
    const list = await within(dlg).findByRole("list", { name: "Extensions to install" });
    expect(list.children).toHaveLength(3);
    expect(within(dlg).getByText("Why a.one")).toBeTruthy();
    for (const box of within(list).getAllByRole("checkbox")) expect((box as HTMLInputElement).checked).toBe(true);
    expect(within(dlg).getByText(/Not on Open VSX right now, so not offered: a\.gone/)).toBeTruthy();
    expect(within(dlg).getByRole("button", { name: "Install 3" })).toBeTruthy();
  });

  it("will not start until the unsigned-package notice is acknowledged", async () => {
    const dlg = await open();
    const go = await within(dlg).findByRole("button", { name: "Install 3" });
    expect((go as HTMLButtonElement).disabled).toBe(true);
    acknowledge(dlg);
    expect((go as HTMLButtonElement).disabled).toBe(false);
    expect(api.install).not.toHaveBeenCalled(); // nothing is requested before the click
  });

  it("leaves out extensions the person unticks, and ones already installed", async () => {
    const dlg = await open(["a.three"]);
    await within(dlg).findByRole("list", { name: "Extensions to install" });
    expect(within(dlg).queryByText("Ext a.three")).toBeNull(); // already installed: not offered
    fireEvent.click(within(dlg).getByRole("checkbox", { name: /Ext a\.two/ }));
    expect(within(dlg).getByRole("button", { name: "Install 1" })).toBeTruthy();
    acknowledge(dlg);
    fireEvent.click(within(dlg).getByRole("button", { name: "Install 1" }));
    await within(dlg).findByText(/1 installed/);
    expect(api.install.mock.calls.map(([a]) => (a as { id: string }).id)).toEqual(["a.one"]);
  });

  it("says so when everything is already installed", async () => {
    const dlg = await open(["a.one", "a.two", "a.three"]);
    expect(await within(dlg).findByText("Every recommended extension is already installed.")).toBeTruthy();
  });

  it("shows a read error with a retry", async () => {
    api.recommended.mockRejectedValueOnce(new Error("registry down"));
    const dlg = await open();
    const alert = await within(dlg).findByRole("alert");
    expect(alert.textContent).toContain("registry down");
    fireEvent.click(within(alert).getByRole("button", { name: "Retry" }));
    await within(dlg).findByRole("list", { name: "Extensions to install" });
  });
});

describe("installing without handing out permissions", () => {
  it("installs every extension with NO permissions first, and finishes when none asked for any", async () => {
    const dlg = await open();
    await within(dlg).findByRole("list", { name: "Extensions to install" });
    acknowledge(dlg);
    fireEvent.click(within(dlg).getByRole("button", { name: "Install 3" }));
    await within(dlg).findByText(/3 installed/);
    expect(api.install).toHaveBeenCalledTimes(3);
    for (const [arg] of api.install.mock.calls) expect(arg).toMatchObject({ granted: [], allowUnsigned: true });
    expect(onChanged).toHaveBeenCalled(); // the Installed list refreshes
  });

  it("an extension that asks for permissions is reviewed: shown with what it wants, NOTHING ticked", async () => {
    api.install.mockImplementation(async ({ id, granted }: { id: string; granted: string[] }) => {
      if (id === "a.two" && granted.length === 0) throw needs("a.two", ["process", "network"]);
      return ok(id);
    });
    const dlg = await open();
    await within(dlg).findByRole("list", { name: "Extensions to install" });
    acknowledge(dlg);
    fireEvent.click(within(dlg).getByRole("button", { name: "Install 3" }));
    const review = await within(dlg).findByRole("list", { name: "Extensions asking for permissions" });
    expect(within(dlg).getByText(/2 installed without permissions\. 1 ask for permissions/)).toBeTruthy();
    expect(within(review).getByText(/Run programs/)).toBeTruthy();
    expect(within(review).getByText(/Network access/)).toBeTruthy();
    expect((within(dlg).getByLabelText("Allow Ext a.two") as HTMLInputElement).checked).toBe(false);
    expect(within(dlg).getByRole("button", { name: "Skip these" })).toBeTruthy();
  });

  it("skipping leaves the asking extension out and never retries it", async () => {
    api.install.mockImplementation(async ({ id, granted }: { id: string; granted: string[] }) => {
      if (id === "a.two" && granted.length === 0) throw needs("a.two", ["process"]);
      return ok(id);
    });
    const dlg = await open();
    await within(dlg).findByRole("list", { name: "Extensions to install" });
    acknowledge(dlg);
    fireEvent.click(within(dlg).getByRole("button", { name: "Install 3" }));
    fireEvent.click(await within(dlg).findByRole("button", { name: "Skip these" }));
    await within(dlg).findByText(/2 installed, 1 skipped \(permissions not allowed\)/);
    expect(api.install.mock.calls.filter(([a]) => (a as { id: string }).id === "a.two")).toHaveLength(1); // only the first, empty attempt
    expect(within(dlg).getByText(/Skipped: Ext a\.two/)).toBeTruthy();
  });

  it("an allowed extension is retried with exactly the permissions it asked for, and no other one gets any", async () => {
    api.install.mockImplementation(async ({ id, granted }: { id: string; granted: string[] }) => {
      if (id === "a.two" && !granted.includes("process")) throw needs("a.two", ["process"]);
      if (id === "a.three" && !granted.includes("network")) throw needs("a.three", ["network"]);
      return ok(id);
    });
    const dlg = await open();
    await within(dlg).findByRole("list", { name: "Extensions to install" });
    acknowledge(dlg);
    fireEvent.click(within(dlg).getByRole("button", { name: "Install 3" }));
    await within(dlg).findByRole("list", { name: "Extensions asking for permissions" });
    fireEvent.click(within(dlg).getByLabelText("Allow Ext a.two")); // allow ONE of the two
    fireEvent.click(within(dlg).getByRole("button", { name: "Install 1 with these permissions" }));
    await within(dlg).findByText(/2 installed, 1 skipped/);
    const grants = api.install.mock.calls.map(([a]) => a as { id: string; granted: string[] });
    expect(grants.filter((g) => g.id === "a.two").map((g) => g.granted)).toEqual([[], ["process"]]);
    expect(grants.filter((g) => g.id === "a.three").map((g) => g.granted)).toEqual([[]]); // never granted anything
  });

  it("a failed install is shown by name with its reason, and the others still install", async () => {
    api.install.mockImplementation(async ({ id }: { id: string }) => {
      if (id === "a.one") throw new VsxError("Checksum mismatch", 502, "hash_mismatch");
      return ok(id);
    });
    const dlg = await open();
    await within(dlg).findByRole("list", { name: "Extensions to install" });
    acknowledge(dlg);
    fireEvent.click(within(dlg).getByRole("button", { name: "Install 3" }));
    const failed = await within(dlg).findByRole("list", { name: "Failed installs" });
    expect(failed.textContent).toContain("Ext a.one: Checksum mismatch");
    expect(within(dlg).getByText(/2 installed, 1 failed/)).toBeTruthy();
    await waitFor(() => expect(api.install).toHaveBeenCalledTimes(3));
  });

  it("Done closes the dialog", async () => {
    const dlg = await open();
    await within(dlg).findByRole("list", { name: "Extensions to install" });
    acknowledge(dlg);
    fireEvent.click(within(dlg).getByRole("button", { name: "Install 3" }));
    fireEvent.click(await within(dlg).findByRole("button", { name: "Done" }));
    expect(onClose).toHaveBeenCalled();
  });
});
