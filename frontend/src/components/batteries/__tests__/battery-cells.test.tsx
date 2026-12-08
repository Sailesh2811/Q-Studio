// @vitest-environment jsdom
import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { BatteryCells } from "../battery-cells";

const fills = (el: HTMLElement) =>
  [...el.querySelectorAll<HTMLElement>("span[style]")].map((s) =>
    Number(s.style.getPropertyValue("--fill")),
  );

describe("BatteryCells with a plan capacity", () => {
  it("shows the share of the plan's recharge, so using batteries drains the cells", () => {
    expect(
      fills(render(<BatteryCells level={100} capacity={100} />).container),
    ).toEqual([1, 1, 1, 1, 1]);
    expect(
      fills(render(<BatteryCells level={30} capacity={100} />).container),
    ).toEqual([1, 0.5, 0, 0, 0]);
    expect(
      fills(render(<BatteryCells level={821} capacity={100} />).container),
    ).toEqual([1, 1, 1, 1, 1]);
  });
  it("without a capacity keeps one cell per battery", () => {
    expect(fills(render(<BatteryCells level={2.5} />).container)).toEqual([
      1, 1, 0.5,
    ]);
  });
});
