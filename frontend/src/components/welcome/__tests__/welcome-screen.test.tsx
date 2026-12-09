// @vitest-environment jsdom
import { WelcomeScreen } from "@/components/welcome/welcome-screen";
import type { Account } from "@/hooks/use-account";
import { appSettings } from "@/lib/api/app-settings";
import { api } from "@/lib/api/client";
import { projectsApi } from "@/lib/api/projects";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  within,
} from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const local = {
  user: { id: "local", email: null, name: null },
  org_id: "o",
  orgs: [],
  auth: "off",
  provider: "local",
} as never;

function account(over: Partial<Account> = {}): Account {
  return {
    status: "signed-in",
    mode: "off",
    config: { mode: "off", github: true },
    blocked: null,
    blockedDetail: null,
    me: local,
    error: null,
    signInDev: async () => {},
    signInWithToken: async () => {},
    signInLocal: vi.fn(async () => {}),
    signInWithGitHub: vi.fn(),
    signOut: vi.fn(async () => {}),
    switchOrg: () => {},
    refresh: vi.fn(),
    ...over,
  };
}

function props() {
  return {
    projects: [],
    status: { state: "ready" as const },
    theme: { choice: "system" as const, choose: vi.fn() },
    onCreateProject: vi.fn(),
    onOpenProject: vi.fn(),
    onRetry: vi.fn(),
    onRestored: vi.fn(),
    onUseTemplate: vi.fn(async () => {}),
    onOpenFile: vi.fn(),
    leaving: false,
  };
}

beforeEach(() => {
  // jsdom draws no canvas: the interference field behind the greeting stays blank.
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(
    (() => null) as never,
  );
  vi.spyOn(projectsApi, "list").mockResolvedValue([]);
  vi.spyOn(appSettings, "about").mockResolvedValue({
    product: "Qaulium Studio",
    version: "0.9.0-beta.1",
    python: "",
    os: "",
    components: {},
    settings_file: "",
    data_folder: "",
    licence: null,
    notice: null,
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe("the start screen", () => {
  it("greets from the clock, by first name once GitHub gave one", () => {
    const p = props();
    const { unmount } = render(<WelcomeScreen {...p} account={account()} />);
    expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(
      /^Good (morning|afternoon|evening)\.$/,
    );
    unmount();
    render(
      <WelcomeScreen
        {...p}
        account={account({
          me: {
            user: { id: "g", email: null, name: "Ada Lovelace" },
            org_id: "o",
            orgs: [],
            auth: "off",
            provider: "github",
          } as never,
        })}
      />,
    );
    expect(screen.getByRole("heading", { level: 1 }).textContent).toMatch(
      /^Good (morning|afternoon|evening), Ada\.$/,
    );
    expect(screen.getByText("Signed in with GitHub")).toBeTruthy();
  });

  it("asks who is working before it offers Start, and opens an example picked first after the choice", async () => {
    const p = props();
    const acc = account({ status: "signed-out" });
    const { rerender } = render(<WelcomeScreen {...p} account={acc} />);
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "Start" })).toBeNull();
    expect(
      screen.getByRole("button", { name: /^Sign in with GitHub/ }),
    ).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: /^Open Grover Search/ }),
    );
    expect(p.onUseTemplate).not.toHaveBeenCalled();
    expect(
      screen.getByText(/Grover Search opens as soon as you choose/),
    ).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: /^Continue on this computer/ }),
    );
    expect(acc.signInLocal).toHaveBeenCalledOnce();

    rerender(<WelcomeScreen {...p} account={account()} />);
    await act(async () => {});
    expect(p.onUseTemplate).toHaveBeenCalledOnce();
    expect(screen.getByRole("heading", { name: "Start" })).toBeTruthy();
  });

  it("opens an example picked while the projects are still being read once they are", async () => {
    const p = props();
    const { rerender } = render(
      <WelcomeScreen
        {...p}
        account={account()}
        status={{ state: "loading" }}
      />,
    );
    fireEvent.click(
      screen.getByRole("button", { name: /^Open Grover Search/ }),
    );
    expect(p.onUseTemplate).not.toHaveBeenCalled();
    expect(screen.getByText("Opening…")).toBeTruthy();
    rerender(
      <WelcomeScreen {...p} account={account()} status={{ state: "ready" }} />,
    );
    await act(async () => {});
    expect(p.onUseTemplate).toHaveBeenCalledOnce();
  });

  it("offers a new project, Resume for the latest project and the recent list", async () => {
    const p = props();
    const now = new Date().toISOString();
    render(
      <WelcomeScreen
        {...p}
        account={account()}
        projects={[
          { id: "p1", name: "Flux", updatedAt: now, workflows: 2 },
          { id: "p2", name: "Older", updatedAt: new Date(0).toISOString() },
        ]}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: /^Resume Flux/ }));
    expect(p.onOpenProject).toHaveBeenCalledWith("p1");
    fireEvent.click(screen.getByRole("button", { name: /^New project/ }));
    expect(p.onCreateProject).toHaveBeenCalledOnce();
    const recent = screen.getByRole("navigation", { name: "Recent projects" });
    expect(recent.textContent).toContain("Older");
    expect(recent.textContent).toContain("2 workflows");
    expect(await screen.findByText("Version 0.9.0-beta.1")).toBeTruthy();
    expect(screen.getByText("Server reachable")).toBeTruthy();
  });

  it("says when the server cannot be reached, offers Retry, and takes no choice", () => {
    const p = props();
    const acc = account({
      status: "offline",
      me: null,
      config: { mode: "off" },
    });
    render(<WelcomeScreen {...p} account={acc} />);
    expect(screen.getByRole("alert").textContent).toMatch(/did not answer/);
    const local = screen.getByRole("button", {
      name: /^Continue on this computer/,
    }) as HTMLButtonElement;
    expect(local.disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Retry" }));
    expect(acc.refresh).toHaveBeenCalledOnce();
    expect(screen.getAllByText("Server not reachable").length).toBeGreaterThan(
      0,
    );
  });

  it("says when GitHub sign-in is not set up instead of offering it", () => {
    const p = props();
    render(
      <WelcomeScreen
        {...p}
        account={account({ status: "signed-out", config: { mode: "off" } })}
      />,
    );
    expect(
      screen.queryByRole("button", { name: /^Sign in with GitHub/ }),
    ).toBeNull();
    expect(screen.getByText(/not set up on this server/)).toBeTruthy();
  });

  it("refuses a file that is not a workflow, in words", async () => {
    const p = props();
    render(<WelcomeScreen {...p} account={account()} />);
    const input = screen.getByLabelText("Workflow file") as HTMLInputElement;
    const file = new File(["not json"], "x.qstudio.json", {
      type: "application/json",
    });
    await act(async () => {
      fireEvent.change(input, { target: { files: [file] } });
    });
    expect((await screen.findByRole("alert")).textContent).toMatch(
      /Could not open x\.qstudio\.json: The file is not valid JSON/,
    );
    expect(p.onOpenFile).not.toHaveBeenCalled();
  });

  it("signs out from the sidebar", () => {
    const p = props();
    const acc = account();
    render(<WelcomeScreen {...p} account={acc} />);
    fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
    expect(acc.signOut).toHaveBeenCalledOnce();
  });

  it("the side bar lists what lives in a project, the tools and the guide, each going somewhere real", async () => {
    render(<WelcomeScreen {...props()} account={account()} />);
    await act(async () => {});
    const bar = screen.getByRole("complementary", {
      name: "Account and settings",
    });
    const link = (name: string) =>
      within(bar).getByRole("link", { name }).getAttribute("href");
    expect(link("Datasets")).toBe("/docs/guide/datasets");
    expect(link("Marketplace")).toBe("/docs/guide/marketplace");
    expect(link("Artifacts")).toBe("/docs/guide/artifacts");
    expect(link("Run history")).toBe("/docs/guide/history");
    expect(link("Take the tour")).toBe("/docs/guide/tour");
    expect(screen.queryByRole("navigation", { name: "Learn" })).toBeNull();
    fireEvent.click(
      within(bar).getByRole("button", { name: "Keyboard shortcuts" }),
    );
    expect(
      screen.getByRole("dialog", { name: "Keyboard shortcuts" }),
    ).toBeTruthy();
  });

  it("copies the CLI command from the side bar", async () => {
    const writeText = vi.fn(async () => {});
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    render(<WelcomeScreen {...props()} account={account()} />);
    fireEvent.click(screen.getByRole("button", { name: "Command-line tool" }));
    await act(async () => {});
    expect(writeText).toHaveBeenCalledWith("uv run qstudio --help");
    expect(screen.getByRole("button", { name: "Command copied" })).toBeTruthy();
  });

  it("shows the battery level when the server meters runs", async () => {
    vi.spyOn(api, "batteries").mockResolvedValue({
      enabled: true,
      level: 412.7,
      low: false,
      plan: {
        key: "team",
        name: "Team",
        color: "",
        recharge: 500,
        rollover_cap: 0,
        storage_quota_gb: 0,
      },
    } as never);
    render(
      <WelcomeScreen
        {...props()}
        account={account({
          me: { ...(local as object), batteries: true } as never,
        })}
      />,
    );
    await act(async () => {});
    const meter = screen.getByRole("meter", { name: "Battery level" });
    expect(meter.getAttribute("aria-valuenow")).toBe("412");
    expect(screen.getByText("Team plan, 500 a period")).toBeTruthy();
  });
});
