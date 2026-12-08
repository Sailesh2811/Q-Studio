// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import {
  activeExtensionTheme,
  clearExtensionTheme,
  contrastRatio,
  hexToHslTriplet,
  hexToRgbTriplet,
  resetExtensionThemes,
  setExtensionTheme,
  themesFrom,
  validateTheme,
} from "../extension-themes";
import { applyTheme } from "../theme";

const good = {
  id: "acme.night",
  title: "Night",
  extension: "acme",
  uiTheme: "dark",
  colors: {
    background: "#101010",
    foreground: "#f0f0f0",
    codeKeyword: "#ff8040",
    bogus: "zzz",
  },
};

function reset() {
  window.localStorage.clear();
  resetExtensionThemes();
  const root = document.documentElement;
  root.removeAttribute("style");
  root.removeAttribute("data-theme");
}
beforeEach(reset);
afterEach(reset);

describe("conversion", () => {
  it("hex to hsl and rgb triplets", () => {
    expect(hexToHslTriplet("#242424")).toBe("0 0% 14.1%");
    expect(hexToHslTriplet("#f00")).toBe("0 100% 50%");
    expect(hexToRgbTriplet("#cf8e6d")).toBe("207 142 109");
    expect(hexToRgbTriplet("red")).toBeNull();
  });
});

describe("validateTheme", () => {
  it("accepts, maps css variables and ignores unknown tokens", () => {
    const r = validateTheme(good);
    expect(r.ok).toBe(true);
    if (r.ok) {
      expect(r.theme.vars["--code-keyword"]).toBe("255 128 64");
      expect(r.theme.vars["--background"]).toMatch(/%$/);
      expect(Object.keys(r.theme.vars)).toHaveLength(3);
    }
  });
  it("refuses low contrast", () => {
    expect(contrastRatio("#000", "#fff")).toBeCloseTo(21);
    const r = validateTheme({
      ...good,
      colors: { background: "#777", foreground: "#888" },
    });
    expect(r.ok).toBe(false);
  });
  it("refuses non-hex colours and bad base", () => {
    expect(validateTheme({ ...good, colors: { foreground: "red" } }).ok).toBe(
      false,
    );
    expect(
      validateTheme({ ...good, colors: { foreground: "url(x)" } }).ok,
    ).toBe(false);
    expect(validateTheme({ ...good, uiTheme: "x" }).ok).toBe(false);
    expect(validateTheme({ ...good, colors: { nope: "#fff" } }).ok).toBe(false);
  });
});

describe("apply and clear", () => {
  it("sets overrides and the base, then removes every one", () => {
    const r = validateTheme(good);
    if (!r.ok) throw new Error("x");
    setExtensionTheme(r.theme);
    const root = document.documentElement;
    expect(root.style.getPropertyValue("--code-keyword")).toBe("255 128 64");
    expect(root.dataset.theme).toBe("dark");
    clearExtensionTheme();
    expect(root.getAttribute("style") ?? "").not.toContain("--");
    expect(window.localStorage.getItem("qstudio.extensionTheme")).toBeNull();
  });
  it("first paint re-validates stored data", () => {
    window.localStorage.setItem(
      "qstudio.extensionTheme",
      JSON.stringify({ ...good, colors: { foreground: "red" } }),
    );
    applyTheme("light");
    expect(activeExtensionTheme()).toBeNull();
    expect(document.documentElement.getAttribute("style") ?? "").not.toContain(
      "--",
    );
  });
  it("first paint applies a valid stored theme", () => {
    window.localStorage.setItem("qstudio.extensionTheme", JSON.stringify(good));
    applyTheme("light");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(
      document.documentElement.style.getPropertyValue("--code-keyword"),
    ).toBe("255 128 64");
  });
  it("themesFrom drops refused themes", () => {
    const items = [
      { kind: "themes", ...good },
      {
        kind: "themes",
        ...good,
        id: "acme.bad",
        colors: { foreground: "#111", background: "#121212" },
      },
      { kind: "commands" },
    ];
    expect(themesFrom(items).map((t) => t.id)).toEqual(["acme.night"]);
  });
});
