// @vitest-environment jsdom
import { RegistryTab } from "@/components/extensions/extensions-page";
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const ver = (version: string, permissions: string[]) => ({
  version,
  size: 2048,
  engines: ">=0.9",
  permissions,
});
const row = (id: string, name: string, o: Record<string, unknown> = {}) => ({
  id,
  displayName: name,
  description: `${name} text`,
  publisher: "Acme",
  categories: [],
  contributes: [],
  versions: [ver("1.0.0", [])],
  latest: ver("1.0.0", []),
  installed: null,
  ...o,
});
const body = {
  off: null,
  channel: "stable",
  extensions: [
    row("a.dark", "Dark Pack", {
      categories: ["Themes"],
      contributes: ["themes"],
      latest: ver("1.0.0", ["workflow.read"]),
    }),
    row("b.fmt", "Formatter", {
      categories: ["Tools"],
      contributes: ["formatters"],
      installed: "0.9.0",
      latest: ver("1.0.0", []),
    }),
    row("c.done", "Done", { categories: ["Tools"], installed: "1.0.0" }),
  ],
};

describe("RegistryTab", () => {
  it("filters with chips, announces counts and shows install state", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json(body)),
    );
    const onGet = vi.fn();
    render(<RegistryTab busy={null} onGet={onGet} />);
    await screen.findByText("Dark Pack");
    expect(screen.getByRole("status").textContent).toBe(
      "3 of 3 extensions shown",
    );
    expect(screen.getByText("Asks for: workflow.read")).toBeTruthy();
    expect(screen.getByText("Update to 1.0.0")).toBeTruthy();
    expect(screen.getByText("Installed")).toBeTruthy();
    const tools = screen.getByRole("button", { name: "Tools (2)" });
    expect(tools.getAttribute("aria-pressed")).toBe("false");
    fireEvent.click(tools);
    expect(tools.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("status").textContent).toBe(
      "2 of 3 extensions shown",
    );
    expect(screen.queryByText("Dark Pack")).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: "Themes (1)" })[1]);
    expect(
      screen.getByText(
        /No extension matches the category Tools with the themes filter/,
      ),
    ).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Clear filters" }));
    fireEvent.click(screen.getByRole("button", { name: "Install Dark Pack" }));
    expect(onGet).toHaveBeenCalledWith("a.dark");
  });

  it("searches publisher text and reports a failed read with a retry", async () => {
    const f = vi
      .fn()
      .mockRejectedValueOnce(new Error("boom"))
      .mockImplementation(async () => Response.json(body));
    vi.stubGlobal("fetch", f);
    render(<RegistryTab busy={null} onGet={() => {}} />);
    await screen.findByText(/could not be read/);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByText("Dark Pack");
    fireEvent.change(screen.getByLabelText("Search extensions"), {
      target: { value: "zzz" },
    });
    await waitFor(() =>
      expect(
        screen.getByText(/No extension matches the search "zzz"/),
      ).toBeTruthy(),
    );
  });
});
