import { type Page, expect } from "@playwright/test";

/** A new account (dev sign-in with a fresh email), then a new, named project. */
export async function freshProject(page: Page, name = "Smoke test") {
  await page.goto("/");
  await page
    .getByLabel("Email")
    .fill(
      `fresh-${Date.now()}-${Math.round(Math.random() * 1e6)}@test.invalid`,
    );
  // Errors count from signing in on (before it, /me answers 401: not signed in yet).
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  page.on("pageerror", (e) => errors.push(String(e)));
  await page.getByRole("button", { name: "Sign in" }).click();
  await page.getByRole("button", { name: /create new project/i }).click();
  await page.getByLabel("Project name").fill(name);
  await expect(page.getByText("This name is free.")).toBeVisible();
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(
    page.getByRole("navigation", { name: "Studio sections" }),
  ).toBeVisible();
  return errors;
}

/** The platform API as the signed-in user (through the preview's /api proxy). */
export async function api<T = unknown>(
  page: Page,
  method: string,
  path: string,
  body?: unknown,
): Promise<T> {
  const auth = await page.evaluate(() => {
    const raw = localStorage.getItem("qstudio.auth.v1");
    return raw ? (JSON.parse(raw) as { token?: string; org?: string }) : {};
  });
  const res = await page.request.fetch(`/api${path}`, {
    method,
    headers: {
      ...(auth.token ? { authorization: `Bearer ${auth.token}` } : {}),
      ...(auth.org ? { "x-qstudio-org": auth.org } : {}),
      ...(body !== undefined ? { "content-type": "application/json" } : {}),
    },
    data: body === undefined ? undefined : JSON.stringify(body),
  });
  if (!res.ok())
    throw new Error(`${method} ${path}: ${res.status()} ${await res.text()}`);
  return (await res.json()) as T;
}

/** Copy a template into the open project from the gallery; returns when its canvas shows. */
export async function useTemplate(page: Page, title: string) {
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await page.getByRole("menuitem", { name: "From a template…" }).click();
  const card = page
    .getByRole("dialog")
    .locator("li", {
      has: page.getByRole("heading", { name: title, exact: true }),
    });
  await card.getByRole("button", { name: /^Use template/ }).click();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
}

/** The open project's only workflow (as the platform stores it). */
export async function storedWorkflow(page: Page) {
  const [project] = await api<{ id: string }[]>(page, "GET", "/v1/projects");
  const [row] = await api<{ id: string }[]>(
    page,
    "GET",
    `/v1/projects/${project.id}/workflows`,
  );
  return api<{
    id: string;
    revision: number;
    doc: {
      graph: {
        nodes: { id: string; type: string; params: Record<string, unknown> }[];
      };
      notebook?: { text?: unknown[] };
    };
  }>(page, "GET", `/v1/projects/${project.id}/workflows/${row.id}`);
}

/** Autosave has reached the platform (the run bar says "saved"). */
export async function saved(page: Page) {
  await expect(
    page
      .getByRole("toolbar", { name: "Run" })
      .getByText("saved", { exact: true }),
  ).toBeVisible({ timeout: 15_000 });
}
