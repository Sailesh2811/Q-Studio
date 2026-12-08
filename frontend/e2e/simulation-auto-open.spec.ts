import { type Page, type WebSocketRoute, expect, test } from "@playwright/test";
import { fakeProjectApi } from "./fake-api";

/**
 * A simulation workflow's finished run opens its results by itself (Phase 2.0):
 * the Simulation window when frames were stored, Results (with the error) when
 * the run failed without frames, and only a notice ("Open results") when the
 * person moved to another view while it ran. A stand-in project store and a
 * stand-in run API (POST /runs, the run log over WebSocket, GET /runs/{id}); no
 * backend, no Docker.
 */
const RUN = "run-auto-e2e";
const TEMPLATE = "mp-lid-driven-cavity";
const NAME = "Physics · Lid-driven cavity";

type Outcome = {
  status: "succeeded" | "failed";
  frames: boolean;
  error?: string;
};

async function fakeRunApi(page: Page) {
  let outcome: Outcome = { status: "succeeded", frames: true };
  let log: WebSocketRoute | null = null;
  // Every WebSocket stays in the page: the run log is answered here, the rest stay silent.
  await page.routeWebSocket(
    (url) => url.pathname.startsWith("/api/"),
    (ws) => {
      if (ws.url().includes(`/runs/${RUN}/log`)) {
        log = ws;
        ws.send(JSON.stringify({ type: "running", t: 0 }));
      }
    },
  );
  const json = (body: unknown, status = 200) => ({
    status,
    contentType: "application/json",
    body: JSON.stringify(body),
  });
  await page.route(
    (url) =>
      url.pathname === "/api/backends" ||
      url.pathname === "/api/runs" ||
      url.pathname === `/api/runs/${RUN}`,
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
      if (path === "/api/runs")
        return route.fulfill(json({ run_id: RUN, checking: true }));
      const outputs = outcome.frames
        ? {
            "metrics.field_ref": {
              kind: "qstudio.field-ref/v1",
              stored: true,
              frames: 12,
              fields: ["ux", "uy"],
              grid: { nx: 32, ny: 32, nz: 1 },
              module: "flow",
            },
          }
        : {};
      return route.fulfill(
        json({
          id: RUN,
          ir_hash: "sha256:e2e",
          status: outcome.status,
          error: outcome.error ?? null,
          events: [],
          result: outcome.frames
            ? {
                ir_hash: "sha256:e2e",
                routes: {},
                stages: [
                  {
                    id: "s0",
                    engine: "classical",
                    elapsed_ms: 12,
                    outputs,
                  },
                ],
                results: [],
              }
            : null,
        }),
      );
    },
  );
  return {
    /** Finish the run (the log's status event), with this outcome. */
    async finish(o: Outcome) {
      outcome = o;
      await expect.poll(() => log !== null).toBe(true);
      log?.send(JSON.stringify({ type: "status", status: o.status }));
    },
  };
}

async function openWorkflow(page: Page) {
  await fakeProjectApi(page, [TEMPLATE]);
  const run = await fakeRunApi(page);
  await page.goto("/");
  await page.evaluate(() => localStorage.clear());
  await page.reload();
  await page.getByText("E2E", { exact: true }).first().click();
  await page.getByText(NAME, { exact: true }).first().click();
  await expect(page.locator(".react-flow__node").first()).toBeVisible();
  return run;
}

const runButton = (page: Page) => page.locator('[data-control="runbar.run"]');

test("a finished run with frames opens the Simulation window, said politely", async ({
  page,
}) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  const run = await openWorkflow(page);
  await runButton(page).click();
  await expect(runButton(page)).toHaveAttribute("aria-label", "Stop the run");
  await run.finish({ status: "succeeded", frames: true });
  const dialog = page.getByRole("dialog");
  await expect(dialog).toBeVisible();
  await expect(dialog.getByText("metrics · simulation")).toBeVisible();
  const note = page.getByTestId("simulation-window-note");
  await expect(note).toHaveText("Simulation finished: its frames are open");
  await expect(note).toHaveAttribute("aria-live", "polite");
  // reduced motion: the window does not animate in
  const animation = await dialog.evaluate(
    (el) => getComputedStyle(el).animationName,
  );
  expect(animation).toBe("none");
});

test("a failed run without frames opens Results with the error", async ({
  page,
}) => {
  const run = await openWorkflow(page);
  await runButton(page).click();
  await expect(runButton(page)).toHaveAttribute("aria-label", "Stop the run");
  await run.finish({
    status: "failed",
    frames: false,
    error: "the solver ran out of memory",
  });
  await expect(page.getByTestId("run-failed")).toContainText(
    "the solver ran out of memory",
  );
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("after moving to another view, a notice offers the results instead", async ({
  page,
}) => {
  const run = await openWorkflow(page);
  await runButton(page).click();
  await expect(runButton(page)).toHaveAttribute("aria-label", "Stop the run");
  // the person moves to Results while it runs
  await page.getByRole("button", { name: "Results" }).first().click();
  await run.finish({ status: "succeeded", frames: true });
  const open = page.getByRole("button", { name: "Open results" });
  await expect(open).toBeVisible();
  await expect(page.getByRole("dialog")).toHaveCount(0);
  await expect(
    page.locator('[aria-live="polite"]', { hasText: "Simulation finished" }),
  ).toBeVisible();
  await open.click();
  await expect(page.getByRole("dialog")).toBeVisible();
  await expect(page.getByTestId("simulation-window-note")).toHaveCount(0);
});
