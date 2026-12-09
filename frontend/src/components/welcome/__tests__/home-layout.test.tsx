// @vitest-environment jsdom
import { WelcomeScreen } from "@/components/welcome/welcome-screen";
import type { Account } from "@/hooks/use-account";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

// Phase 2.5 (answer Q4): Start is the only home layout; Classic and its switch are closed.

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

const account = {
  status: "signed-in",
  mode: "off",
  config: null,
  blocked: null,
  blockedDetail: null,
  me: null,
  error: null,
} as unknown as Account;

describe("the home screen", () => {
  it("opens on working examples and offers no layout choice", () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => new Response("[]", { status: 200 })),
    );
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
      (() => null) as never,
    );
    localStorage.setItem("qstudio.home-layout", "classic"); // an old stored choice changes nothing
    render(
      <WelcomeScreen
        projects={[]}
        status={{ state: "ready" }}
        account={account}
        onCreateProject={() => {}}
        onOpenProject={() => {}}
        onRetry={() => {}}
        onRestored={() => {}}
        onUseTemplate={async () => {}}
        theme={{ choice: "system", choose: () => {} }}
        leaving={false}
      />,
    );
    expect(screen.queryByRole("group", { name: "Home layout" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Classic" })).toBeNull();
    expect(screen.getByText(/working example/i)).toBeTruthy();
  });
});
