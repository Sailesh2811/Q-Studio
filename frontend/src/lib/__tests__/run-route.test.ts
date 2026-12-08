// @vitest-environment jsdom
import {
  currentRunId,
  leaveRun,
  pushRun,
  runLinkTarget,
  runIdFromPath,
  runPath,
} from "@/lib/run-route";
import { afterEach, describe, expect, it } from "vitest";

describe("the Run page's address", () => {
  afterEach(() => window.history.replaceState({}, "", "/"));

  it("reads and writes /runs/<id>", () => {
    expect(runPath("run 1/x")).toBe("/runs/run%201%2Fx");
    expect(runIdFromPath("/runs/run%201%2Fx")).toBe("run 1/x");
    expect(runIdFromPath("/runs/abc/")).toBe("abc");
    expect(runIdFromPath("/runs/")).toBeNull();
    expect(runIdFromPath("/projects/abc")).toBeNull();
  });

  it("pushes a history entry once and leaves without one", () => {
    window.history.replaceState({}, "", "/?tab=x");
    const before = window.history.length;
    pushRun("r1");
    expect(window.location.pathname).toBe("/runs/r1");
    expect(window.location.search).toBe("?tab=x");
    pushRun("r1"); // already there: no second entry
    expect(window.history.length).toBe(before + 1);
    expect(currentRunId()).toBe("r1");
    leaveRun();
    expect(window.location.pathname).toBe("/");
    expect(window.history.length).toBe(before + 1);
    expect(currentRunId()).toBeNull();
  });
});

describe("runLinkTarget", () => {
  const here = { projectId: "p-1", workflowIds: ["w-a", "w-b"] };

  it("opens a project workflow of this project, never the synced-workflow store", () => {
    expect(
      runLinkTarget({ workflow_id: "w-b", project_id: "p-1" }, here),
    ).toEqual({ kind: "project", id: "w-b" });
  });

  it("names a run of another project instead of looking it up as synced", () => {
    expect(
      runLinkTarget({ workflow_id: "w-z", project_id: "p-2" }, here),
    ).toEqual({ kind: "other-project" });
  });

  it("falls back to a synced workflow (qstudio sync) only when nothing here matches", () => {
    expect(
      runLinkTarget({ workflow_id: "s-9", project_id: null }, here),
    ).toEqual({ kind: "synced", id: "s-9" });
    // A run of this project whose workflow is gone was deleted, not synced.
    expect(
      runLinkTarget({ workflow_id: "s-9", project_id: "p-1" }, here),
    ).toEqual({ kind: "deleted" });
  });

  it("says when the run has no workflow", () => {
    expect(runLinkTarget({ workflow_id: null }, here)).toEqual({
      kind: "none",
    });
  });
});
