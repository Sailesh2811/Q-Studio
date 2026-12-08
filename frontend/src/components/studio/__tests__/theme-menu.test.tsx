// @vitest-environment jsdom
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { resetExtensionHost, syncExtensions } from "@/lib/extension-host";
import { resetExtensionThemes } from "@/lib/extension-themes";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ThemeMenuItems } from "../studio-top-bar";

const night = {
  kind: "themes",
  extension: "a",
  version: "1",
  id: "a.night",
  title: "Night Owl",
  uiTheme: "dark",
  colors: { background: "#101010", foreground: "#f0f0f0" },
};
const bad = {
  ...night,
  id: "a.bad",
  title: "Murky",
  colors: { background: "#777777", foreground: "#888888" },
};

vi.mock("@/lib/api/extensions", () => ({
  extensions: {
    contributions: vi.fn(async () => ({ revision: "r1", items: [night, bad] })),
    list: vi.fn(async () => ({ extensions: [] })),
  },
}));

afterEach(() => {
  cleanup();
  resetExtensionHost();
  resetExtensionThemes();
  window.localStorage.clear();
  document.documentElement.removeAttribute("style");
});

describe("ThemeMenuItems", () => {
  it("lists built-ins, valid extension themes, and not refused ones", async () => {
    await syncExtensions();
    render(
      <DropdownMenu open>
        <DropdownMenuTrigger>t</DropdownMenuTrigger>
        <DropdownMenuContent>
          <ThemeMenuItems theme={{ choice: "system", choose: () => {} }} />
        </DropdownMenuContent>
      </DropdownMenu>,
    );
    for (const n of ["System", "Light", "Dark"])
      expect(screen.getByText(n)).toBeTruthy();
    await waitFor(() => expect(screen.getByText("Night Owl")).toBeTruthy());
    expect(screen.queryByText("Murky")).toBeNull();
  });

  it("drops a stored theme the extensions no longer offer", async () => {
    window.localStorage.setItem(
      "qstudio.extensionTheme",
      JSON.stringify({
        id: "gone.x",
        uiTheme: "dark",
        colors: { background: "#101010", foreground: "#f0f0f0" },
      }),
    );
    await syncExtensions();
    render(
      <DropdownMenu open>
        <DropdownMenuTrigger>t</DropdownMenuTrigger>
        <DropdownMenuContent>
          <ThemeMenuItems theme={{ choice: "system", choose: () => {} }} />
        </DropdownMenuContent>
      </DropdownMenu>,
    );
    await waitFor(() =>
      expect(window.localStorage.getItem("qstudio.extensionTheme")).toBeNull(),
    );
    expect(document.documentElement.getAttribute("style") ?? "").not.toContain(
      "--background",
    );
  });
});
