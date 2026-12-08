import { expect, test } from "@playwright/test";
import { listed } from "./controls";
import {
  api,
  freshProject,
  saved,
  storedWorkflow,
  useTemplate,
} from "./helpers";

/**
 * The Code view's controls on the real platform. First, the inventory: every
 * control the view renders (toolbar, every menu, every rail panel, the run
 * bar) is listed in controls.ts, so a new control fails here until it has a
 * test. Then each control's real effect, checked through the API.
 */
test("every rendered control is in the inventory", async ({ page }) => {
  await freshProject(page, "Inventory");
  await useTemplate(page, "Grover Search");
  await page.getByRole("button", { name: "Code", exact: true }).click();
  await expect(
    page.getByRole("toolbar", { name: "Notebook" }).first(),
  ).toBeVisible();
  const seen = new Set<string>();
  // The editor column (run bar, notebook), the shell's sidebar (notebook tools and panels), and the menus they open.
  const editor = page.getByRole("toolbar", { name: "Run" }).locator("xpath=..");
  const sidebar = page.locator('[data-studio-area="sidebar"]');
  const collect = async () => {
    const ids = [
      ...(await editor
        .locator("[data-control]")
        .evaluateAll((els) =>
          els.map((e) => e.getAttribute("data-control") ?? ""),
        )),
      ...(await sidebar
        .locator("[data-control]")
        .evaluateAll((els) =>
          els.map((e) => e.getAttribute("data-control") ?? ""),
        )),
      ...(await page
        .locator('[role="menu"] [data-control]')
        .evaluateAll((els) =>
          els.map((e) => e.getAttribute("data-control") ?? ""),
        )),
    ];
    for (const id of ids) seen.add(id);
  };
  await collect();
  for (const menu of [
    "Code cell type",
    "Run options",
    "Save a copy or export",
  ]) {
    const trigger = page.getByRole("button", { name: menu });
    if (await trigger.count()) {
      await trigger.first().click();
      await collect();
      await page.keyboard.press("Escape");
    }
  }
  for (const panel of [
    "Contents",
    "Find and replace",
    "Snippets",
    "Variables",
    "Secrets",
    "Files",
    "Data",
  ]) {
    await page
      .getByRole("toolbar", { name: "Notebook tools" })
      .getByRole("button", { name: panel, exact: true })
      .click();
    await collect();
  }
  const unlisted = [...seen].filter((id) => id && !listed(id));
  expect(
    unlisted,
    "controls without a matrix entry (add them to controls.ts with a test)",
  ).toEqual([]);
  expect(seen.size).toBeGreaterThan(30);
});

async function codeView(
  page: import("@playwright/test").Page,
  template = "Grover Search",
) {
  await freshProject(page, `Matrix ${Date.now()}`);
  await useTemplate(page, template);
  await page.getByRole("button", { name: "Code", exact: true }).click();
  await expect(
    page.getByRole("toolbar", { name: "Notebook" }).first(),
  ).toBeVisible();
}

const railButton = (page: import("@playwright/test").Page, panel: string) =>
  page
    .getByRole("toolbar", { name: "Notebook tools" })
    .getByRole("button", { name: panel, exact: true });
const rail = (page: import("@playwright/test").Page, panel: string) =>
  railButton(page, panel).click();

test("+ Text adds a text cell to the stored workflow", async ({ page }) => {
  await codeView(page);
  await saved(page);
  const before = (await storedWorkflow(page)).doc.notebook?.text?.length ?? 0;
  await page.locator('[data-control="nb.toolbar.text"]').click();
  await saved(page);
  await expect
    .poll(
      async () => (await storedWorkflow(page)).doc.notebook?.text?.length ?? 0,
    )
    .toBe(before + 1);
});

test("find and replace edits the node, mirrors to Flow, and one undo restores it", async ({
  page,
}) => {
  await codeView(page);
  await rail(page, "Find and replace");
  await page.locator('[data-control="find.query"]').fill("101");
  await expect(
    page.locator('[data-control="find.result"]').first(),
  ).toBeVisible();
  await page.locator('[data-control="find.replacement"]').fill("110");
  await page.locator('[data-control="find.replace-all"]').click();
  await saved(page);
  const marked = async () =>
    (await storedWorkflow(page)).doc.graph.nodes.find(
      (n) => n.type === "grover",
    )?.params.marked;
  await expect.poll(marked).toEqual(["110"]);
  // The Flow view shows the same graph.
  await page.getByRole("button", { name: "Flow", exact: true }).click();
  await expect(
    page.locator(".react-flow__node").filter({ hasText: "110" }).first(),
  ).toBeVisible();
  // One undo (shared by both views) puts it back.
  await page.locator(".react-flow__pane").click();
  await page.keyboard.press("Control+z");
  await saved(page);
  await expect.poll(marked).toEqual(["101"]);
});

test("a snippet inserts real nodes", async ({ page }) => {
  await codeView(page);
  await saved(page);
  const count = async () => (await storedWorkflow(page)).doc.graph.nodes.length;
  const before = await count();
  await rail(page, "Snippets");
  await page.locator('[data-control="snippets.search"]').fill("QFT");
  await page.locator('[data-control="snippets.insert"]').first().click();
  await saved(page);
  await expect.poll(count).toBeGreaterThan(before);
});

test("a secret is stored but never shown again", async ({ page }) => {
  await codeView(page);
  await rail(page, "Secrets");
  await page.locator('[data-control="secrets.name"]').fill("MATRIX_TOKEN");
  await page.locator('[data-control="secrets.value"]').fill("s3cr3t-value-123");
  await page.locator('[data-control="secrets.save"]').click();
  await expect(
    page.getByRole("list", { name: "Secrets" }).getByText("MATRIX_TOKEN"),
  ).toBeVisible();
  await expect(page.getByText("s3cr3t-value-123")).toHaveCount(0);
  const [project] = await api<{ id: string }[]>(page, "GET", "/v1/projects");
  const listedSecrets = await api<Record<string, unknown>[]>(
    page,
    "GET",
    `/v1/projects/${project.id}/secrets`,
  );
  expect(listedSecrets.map((s) => s.name)).toContain("MATRIX_TOKEN");
  expect(JSON.stringify(listedSecrets)).not.toContain("s3cr3t-value-123");
});

/**
 * Run all is a whole-workflow run, so it opens the Run page (/runs/<id>, Phase 2.1) instead of staying in the
 * Code view. The run is checked there: its status, then its values in Results; then back in the Code view, an
 * output is saved as an artifact.
 */
const runPage = async (page: import("@playwright/test").Page) => {
  await expect(page).toHaveURL(/\/runs\/[^/?#]+$/, { timeout: 30_000 });
  return decodeURIComponent(new URL(page.url()).pathname.split("/").pop() ?? "");
};

test("run all opens the Run page; the run succeeds, Results shows its counts; save as artifact lists it", async ({
  page,
}) => {
  await codeView(page);
  await page.locator('[data-control="nb.toolbar.run"]').click();
  const runId = await runPage(page);
  await expect(
    page
      .getByRole("region", { name: "Run status" })
      .getByText("Done: Run succeeded"),
  ).toBeVisible({ timeout: 60_000 });
  const run = await api<{ status: string }>(page, "GET", `/runs/${runId}`);
  expect(run.status).toBe("succeeded");
  // The run's values: Grover Search marks 101, which comes out on top of the counts.
  await page
    .getByRole("toolbar", { name: "Run" })
    .getByRole("button", { name: "Results", exact: true })
    .click();
  await expect(
    page.getByRole("heading", { name: "Measurement distribution" }),
  ).toBeVisible();
  await expect(page.getByText(/readout\.counts/).first()).toBeVisible();
  await expect(page.locator('[data-studio-area="content"]')).toContainText(
    /101\s*\d+(\.\d+)?%/,
  );
  // Back in the Code view, the run's outputs are on the cells: save the first as an artifact.
  await page.locator('[data-control="runbar.view"]').click();
  await page.getByRole("menuitem", { name: "Canvas / notebook" }).click();
  await page
    .getByRole("group", { name: "Workflow view: Flow or Code" })
    .getByRole("button", { name: "Code", exact: true })
    .click();
  await rail(page, "Variables");
  await expect(page.getByText(/counts/i).first()).toBeVisible();
  await page.locator('[data-control="nb.output.menu"]').first().click();
  await page.locator('[data-control="nb.output.save"]').click();
  await expect
    .poll(
      async () => {
        const arts = await api<
          { items?: { tags?: string[] }[] } | { tags?: string[] }[]
        >(page, "GET", "/v1/artifacts?limit=50");
        const items = Array.isArray(arts) ? arts : (arts.items ?? []);
        return items.some((a) => (a.tags ?? []).includes("saved"));
      },
      { timeout: 20_000 },
    )
    .toBe(true);
});

test("a file uploaded in Files is stored with its checksum, and the Data panel sorts on the server", async ({
  page,
}) => {
  await codeView(page);
  await rail(page, "Files");
  const csv = "x,y\n3,c\n1,a\n2,b\n";
  await page
    .locator('input[type="file"][aria-label="Upload files"]')
    .setInputFiles({
      name: "matrix.csv",
      mimeType: "text/csv",
      buffer: Buffer.from(csv),
    });
  const digest = await page.evaluate(async (text) => {
    const buf = await crypto.subtle.digest(
      "SHA-256",
      new TextEncoder().encode(text),
    );
    return [...new Uint8Array(buf)]
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  }, csv);
  await expect
    .poll(
      async () => {
        const ds = await api<{ id: string; name: string }[]>(
          page,
          "GET",
          "/v1/datasets",
        );
        const d = ds.find((x) => x.name.startsWith("matrix"));
        if (!d) return null;
        const versions = await api<{ sha256: string }[]>(
          page,
          "GET",
          `/v1/datasets/${d.id}/versions`,
        );
        return versions[0]?.sha256;
      },
      { timeout: 30_000 },
    )
    .toBe(digest);
  await rail(page, "Data");
  const pick = page.locator('[data-control="data.dataset"]');
  const value = await pick
    .locator("option", { hasText: "matrix" })
    .first()
    .getAttribute("value");
  await pick.selectOption(value ?? "");
  await page.getByRole("columnheader", { name: /^x/ }).first().click();
  await expect(page.getByRole("cell").first()).toHaveText("1");
});

test("interrupt: a running Run all is stopped from the Run page", async ({
  page,
}) => {
  await codeView(page, "VQE · H₂ molecule");
  await page.locator('[data-control="nb.toolbar.run"]').click();
  const runId = await runPage(page);
  // While it runs, the run bar's Run button is the Stop button.
  const stop = page
    .getByRole("toolbar", { name: "Run" })
    .getByRole("button", { name: "Stop the run" });
  await expect(stop).toBeVisible({ timeout: 30_000 });
  await stop.click();
  await expect
    .poll(
      async () =>
        (await api<{ status: string }>(page, "GET", `/runs/${runId}`)).status,
      { timeout: 30_000 },
    )
    .toBe("cancelled");
});

test("keyboard only: every rail panel opens with Enter and closes with Escape", async ({
  page,
}) => {
  await codeView(page);
  const button = (name: string) => railButton(page, name);
  const panels = [
    "Contents",
    "Find and replace",
    "Snippets",
    "Variables",
    "Secrets",
    "Files",
    "Data",
  ];
  // Start with every panel closed.
  if ((await button("Contents").getAttribute("aria-pressed")) === "true") {
    await button("Contents").focus();
    await page.keyboard.press("Escape");
  }
  await button("Contents").focus();
  for (const [i, panel] of panels.entries()) {
    await expect(button(panel)).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(page.getByRole("region", { name: panel })).toBeVisible();
    await button(panel).focus();
    await page.keyboard.press("Escape");
    await expect(page.getByRole("region", { name: panel })).toHaveCount(0);
    if (i < panels.length - 1) await page.keyboard.press("ArrowDown");
  }
});
