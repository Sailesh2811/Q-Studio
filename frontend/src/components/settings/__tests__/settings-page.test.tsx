// @vitest-environment jsdom
import { SettingsPage } from "@/components/settings/settings-page";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

const FIELDS = [
  { key: "network.update_url", type: "url", default: "", title: "Update and extension registry address", description: "d", owner: "core" },
  { key: "network.update_checks", type: "boolean", default: true, title: "Check for updates", description: "d", owner: "core" },
  { key: "updates.channel", type: "enum", default: "stable", title: "Update channel", description: "d", owner: "core", choices: ["stable", "preview"] },
];

function server(values: Record<string, unknown>) {
  const calls: unknown[] = [];
  const state = () => ({ path: "/home/me/.config/qaulium-studio/settings.toml", fields: FIELDS, values: { ...values }, problems: {}, file_error: null });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (_url: string, init?: RequestInit) => {
      if (init?.method === "PUT") {
        const body = JSON.parse(String(init.body)).values;
        calls.push(body);
        if (body["network.update_url"] === "http://example.org")
          return new Response(JSON.stringify({ detail: { code: "invalid_setting", message: "must be an https:// address" } }), { status: 422 });
        Object.assign(values, body);
      }
      return new Response(JSON.stringify(state()), { status: 200 });
    }),
  );
  return calls;
}

describe("Settings", () => {
  it("says the network uses are off without an update address", async () => {
    server({ "network.update_url": "", "network.update_checks": true, "updates.channel": "stable" });
    render(<SettingsPage />);
    expect(await screen.findByText("What goes over the network")).toBeTruthy();
    expect(screen.getAllByText("Off: no update address is set")).toHaveLength(2);
  });

  it("saves a change at once and shows a refusal next to the field", async () => {
    const calls = server({ "network.update_url": "", "network.update_checks": true, "updates.channel": "stable" });
    render(<SettingsPage />);
    fireEvent.change(await screen.findByLabelText("Update channel"), { target: { value: "preview" } });
    await waitFor(() => expect(calls).toEqual([{ "updates.channel": "preview" }]));
    const url = screen.getByLabelText("Update and extension registry address");
    fireEvent.change(url, { target: { value: "http://example.org" } });
    fireEvent.keyDown(url, { key: "Enter" });
    expect((await screen.findByRole("alert")).textContent).toContain("Not saved: must be an https:// address");
    fireEvent.change(url, { target: { value: "" } });
    fireEvent.blur(url);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
  });
});
