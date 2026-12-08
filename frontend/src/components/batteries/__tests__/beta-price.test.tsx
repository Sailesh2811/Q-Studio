// @vitest-environment jsdom
import {
  BetaPriceNote,
  betaPriceText,
} from "@/components/batteries/beta-price";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

afterEach(cleanup);

const beta = {
  beta: true,
  charging: false,
  note: "Beta prices: usage is metered, nothing is charged during the beta.",
};

describe("beta prices (Phase 1.12 decision 1)", () => {
  it("labels beta prices and says they are not charged", () => {
    expect(betaPriceText(beta)).toBe("Beta prices · metered, not charged");
    expect(betaPriceText({ ...beta, charging: true })).toBe("Beta prices");
    expect(
      betaPriceText({ beta: false, charging: true, note: null }),
    ).toBeNull();
    expect(betaPriceText(undefined)).toBeNull();
    render(<BetaPriceNote billing={beta} />);
    const el = screen.getByTestId("beta-price");
    expect(el.textContent).toBe("Beta prices · metered, not charged");
    expect(el.getAttribute("title")).toBe(beta.note);
  });

  it("renders nothing without a beta label", () => {
    const { container } = render(<BetaPriceNote billing={undefined} />);
    expect(container.innerHTML).toBe("");
  });
});
