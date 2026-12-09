// @vitest-environment jsdom
import {
  LOCAL_CHOICE_KEY,
  clearLocalChoice,
  hasLocalChoice,
  rememberLocalChoice,
} from "@/lib/sign-in-choice";
import { beforeEach, describe, expect, it } from "vitest";

beforeEach(() => {
  clearLocalChoice();
  localStorage.clear();
});

describe("the local sign-in choice", () => {
  it("is not made until Continue on this computer", () => {
    expect(hasLocalChoice()).toBe(false);
  });

  it("is kept in this browser once made, and forgotten on sign-out", () => {
    rememberLocalChoice();
    expect(hasLocalChoice()).toBe(true);
    expect(localStorage.getItem(LOCAL_CHOICE_KEY)).toBe("1");
    clearLocalChoice();
    expect(hasLocalChoice()).toBe(false);
    expect(localStorage.getItem(LOCAL_CHOICE_KEY)).toBeNull();
  });

  it("reads a choice an earlier visit stored", () => {
    localStorage.setItem(LOCAL_CHOICE_KEY, "1");
    expect(hasLocalChoice()).toBe(true);
  });
});
