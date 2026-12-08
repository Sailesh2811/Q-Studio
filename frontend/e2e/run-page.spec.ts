import { type Page, type WebSocketRoute, expect, test } from "@playwright/test";
import { fakeProjectApi } from "./fake-api";

/**
 * The Run page (Phase 2.1 M5): Run opens it at /runs/<id> as soon as the run
 * exists, with no dialog first; Back returns to the canvas; a reload of the
 * address opens the workflow again and re-attaches to the run; the Backend
 * panel lists only configured real quantum computers and says what is missing.
 * A stand-in project store and run API; no backend.
 */
const RUN = "run-page-e2e";
const WF = "bernstein-vazirani";
const NAME = "Bernstein–Vazirani";

async function fakeRunApi(
  page: Page,
  status: { value: string },
  finish = false,
) {
  await page.routeWebSocket(
    (url) => url.pathname.startsWith("/api/"),
    (ws: WebSocketRoute) => {
      if (ws.url().includes(`/runs/${RUN}/log`))
        ws.send(JSON.stringify({ type: "running", t: 0 }));
      if (finish)
        ws.send(JSON.stringify({ type: "status", status: "succeeded" }));
    },
  );
  const json = (body: unknown) => ({
    status: 200,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
  await page.route(
    (url) =>
      [
        "/api/backends",
        "/api/runs",
        `/api/runs/${RUN}`,
        "/api/v1/backends/available",
      ].includes(url.pathname),
    async (route) => {
      const path = new URL(route.request().url()).pathname;
      if (path === "/api/backends")
        return route.fulfill(
          json([
            {
              name: "menos",
              kind: "simulator",
              sdk: "qstudio",
              available: true,
              unavailable_reason: null,
              max_qubits: 24,
              statevector: true,
              conditions: { shots: 1024 },
            },
          ]),
        );
      if (path === "/api/v1/backends/available")
        return route.fulfill(
          json({
            backends: [],
            not_configured: [
              {
                name: "ibm_runtime",
                needs: ["QISKIT_IBM_TOKEN"],
                reason: null,
              },
            ],
          }),
        );
      if (path === "/api/runs")
        return route.fulfill(json({ run_id: RUN, checking: true }));
      return route.fulfill(
        json({
          id: RUN,
          ir_hash: "sha256:e2e",
          status: status.value,
          error: null,
          events: [],
          result: null,
          workflow_id: WF,
          workflow_name: NAME,
          project_id: "e2e",
          backends: ["menos"],
        }),
      );
    },
  );
}

async function openWorkflow(page: Page, status: { value: string }) {
  await fakeProjectApi(page, [WF]);
  await fakeRunApi(page, status);
  await page.goto("/");
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await page.getByText("E2E", { exact: true }).first().click();
  await page.getByText(NAME, { exact: true }).first().click();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
}

test("Run opens the Run page at /runs/<id>; Back returns; a reload re-attaches", async ({
  page,
}) => {
  const status = { value: "running" };
  await openWorkflow(page, status);
  await page.locator('[data-control="runbar.run"]').click();
  await expect(page).toHaveURL(new RegExp(`/runs/${RUN}$`));
  await expect(
    page.getByRole("region", { name: "Real quantum computers" }),
  ).toBeVisible();
  await expect(
    page.getByText("No real quantum computer is configured"),
  ).toBeVisible();
  await expect(
    page.getByText(/QISKIT_IBM_TOKEN \(ibm_runtime\) in Secrets/),
  ).toBeVisible();
  // Back: the address and the view return to the canvas.
  await page.goBack();
  await expect(page).not.toHaveURL(/\/runs\//);
  await expect(
    page.getByRole("region", { name: "Real quantum computers" }),
  ).toHaveCount(0);
  // Forward, then a reload of the run's address: the run's page again, re-attached.
  await page.goForward();
  await expect(page).toHaveURL(new RegExp(`/runs/${RUN}$`));
  status.value = "succeeded";
  await page.reload();
  await expect(page).toHaveURL(new RegExp(`/runs/${RUN}$`));
  await expect(
    page.getByRole("region", { name: "Real quantum computers" }),
  ).toBeVisible();
});
