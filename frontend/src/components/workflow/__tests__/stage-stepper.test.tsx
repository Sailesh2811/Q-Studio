// @vitest-environment jsdom
import {
  MIDDLEWARE_STAGES,
  StageStepper,
  middlewareStates,
} from "@/components/workflow/stage-stepper";
import type { MiddlewareReport, RunEvent } from "@/lib/api/client";
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

afterEach(cleanup);

function report(
  over: Partial<
    Record<string, Partial<MiddlewareReport["stages"][number]>>
  > = {},
): MiddlewareReport {
  return {
    version: 1,
    kind: "checked",
    hardware: false,
    policy: "p".repeat(64),
    blocked: null,
    route: null,
    stages: MIDDLEWARE_STAGES.map((s) => ({
      id: s.id,
      group: s.group,
      title: s.label,
      status: [
        "s2_load",
        "s3_compress",
        "s5_suppress",
        "s8_post",
        "s9_provenance",
      ].includes(s.id)
        ? "skipped"
        : "passed",
      reason: [
        "s2_load",
        "s3_compress",
        "s5_suppress",
        "s8_post",
        "s9_provenance",
      ].includes(s.id)
        ? "Not available yet."
        : null,
      mode: "observe",
      ms: 3,
      cached: false,
      blocking: false,
      items: [],
      ...over[s.id],
    })) as MiddlewareReport["stages"],
  };
}

const ev = (stage: string, status: string): RunEvent =>
  ({ type: "pipeline", stage, status }) as RunEvent;

describe("middlewareStates", () => {
  it("uses the stage report and keeps every skip's reason", () => {
    const s = middlewareStates([], null, report(), "succeeded");
    expect(s.s0_spec.state).toBe("passed");
    expect(s.s2_load).toMatchObject({
      state: "skipped",
      reason: "Not available yet.",
    });
    expect(s.s7_execute.state).toBe("passed");
  });

  it("shows Execute as running until the run finishes, and failed if it did not succeed", () => {
    expect(
      middlewareStates([], null, report(), "running").s7_execute.state,
    ).toBe("running");
    const failed = middlewareStates([], null, report(), "failed").s7_execute;
    expect(failed.state).toBe("failed");
    expect(failed.reason).toMatch(/did not finish/);
  });

  it("never shows a stage done before it ran (live events, no report yet)", () => {
    const s = middlewareStates(
      [
        ev("build", "passed"),
        ev("validate", "passed"),
        ev("checks", "running"),
      ],
      null,
      null,
      "checking",
    );
    expect(s.s0_spec.state).toBe("passed");
    expect(s.s1_gates.state).toBe("running");
    expect(s.s4_compile.state).toBe("pending");
    expect(s.s2_load.state).toBe("pending");
    expect(s.s9_provenance.state).toBe("pending");
  });

  it("marks stages an old run never had as not recorded", () => {
    const s = middlewareStates(
      [ev("build", "passed")],
      null,
      null,
      "succeeded",
    );
    expect(s.s2_load.state).toBe("unrecorded");
    expect(s.s2_load.reason).toMatch(/before the stages were recorded/);
  });

  it("says when a failure was only observed", () => {
    const s = middlewareStates(
      [],
      null,
      report({
        s4_compile: {
          status: "failed",
          reason: "x",
          mode: "observe",
          blocking: false,
        },
      }),
      "succeeded",
    );
    render(<StageStepper states={s} compact={false} />);
    expect(
      screen.getByText(/failed · observe only, not blocking/),
    ).toBeTruthy();
  });
});

describe("StageStepper", () => {
  it("shows four groups and ten stages, with the reasons of skipped ones", () => {
    const { container } = render(
      <StageStepper
        states={middlewareStates([], null, report(), "succeeded")}
        compact={false}
      />,
    );
    expect(
      [...container.querySelectorAll("[data-group]")].map((g) =>
        g.getAttribute("data-group"),
      ),
    ).toEqual(["prepare", "optimize", "execute", "record"]);
    expect(container.querySelectorAll("[data-stage]")).toHaveLength(10);
    expect(
      container
        .querySelector('[data-stage="s5_suppress"]')
        ?.getAttribute("data-state"),
    ).toBe("skipped");
    expect(screen.getAllByText("Not available yet.")).toHaveLength(5);
    expect(screen.getByText(/Optimize/).parentElement?.textContent).toMatch(
      /2 of 5 ran/,
    );
  });

  it("folds into expandable groups on narrow screens", () => {
    const { container } = render(
      <StageStepper
        states={middlewareStates([], null, report(), "succeeded")}
        compact
      />,
    );
    const groups = container.querySelectorAll("details[data-group]");
    expect(groups).toHaveLength(4);
    expect(container.querySelectorAll("details summary")).toHaveLength(4);
  });
});

describe("observe-only stages (FEATURE_DISPOSITION §6)", () => {
  it("labels S2, S3 and S5 observe only, with why, and no other stage", () => {
    const { container } = render(
      <StageStepper
        states={middlewareStates([], null, report(), "succeeded")}
        compact={false}
      />,
    );
    const marked = [...container.querySelectorAll("[data-observe-only]")].map(
      (n) => n.closest("[data-stage]")?.getAttribute("data-stage"),
    );
    expect(marked).toEqual(["s2_load", "s3_compress", "s5_suppress"]);
    for (const n of container.querySelectorAll("[data-observe-only]"))
      expect(n.textContent).toMatch(/never changes/);
  });
});
