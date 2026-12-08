import {
  DONE_STATUSES,
  RUN_EVENT_TYPES,
  type RunEvent,
} from "@/lib/api/client";
import {
  ORB_FOR_EVENT,
  orbForPhase,
  runOrb,
} from "@/lib/orb-state";
import { ORB_STATES } from "@qstudio/q-orbs";
import { describe, expect, it } from "vitest";

describe("platform events → Q-Orb states", () => {
  it("decides every run event type explicitly (a state, a phase, an outcome, or none)", () => {
    expect(Object.keys(ORB_FOR_EVENT).sort()).toEqual(
      [...RUN_EVENT_TYPES].sort(),
    );
    for (const v of Object.values(ORB_FOR_EVENT))
      if (v && v !== "phase" && v !== "outcome" && v !== "pipeline")
        expect(ORB_STATES).toContain(v);
  });

  it("maps every phase to exactly one orb state", () => {
    for (const phase of [
      "compiling",
      "routing",
      "simulating",
      "measuring",
      "verifying",
    ] as const)
      expect(ORB_STATES).toContain(orbForPhase(phase));
    expect(orbForPhase("simulating", ["grover", "measure"], 2)).toBe(
      "interfering",
    );
    expect(orbForPhase("simulating", ["circuit_block", "state_prep"], 2)).toBe(
      "entangling",
    );
    expect(orbForPhase("simulating", ["vqe"], 1)).toBe("superposing");
  });

  it("shows no orb without a live job", () => {
    expect(runOrb("idle", [])).toBeNull();
  });

  it("says when no worker is running instead of counting the queue", () => {
    expect(
      runOrb("queued", [{ type: "queued", position: 3, no_worker: true }]),
    ).toMatchObject({ state: "queued", label: "Waiting for a worker" });
  });

  it("follows a run through its real events", () => {
    const ev: RunEvent[] = [{ type: "queued", position: 3 }];
    expect(runOrb("queued", ev)).toMatchObject({
      state: "queued",
      label: "Queued: 3 ahead",
      outcome: null,
    });
    ev.push(
      { type: "running" },
      { type: "phase", phase: "compiling", stage: "s0" },
    );
    expect(runOrb("running", ev)?.state).toBe("compiling");
    ev.push({
      type: "phase",
      phase: "simulating",
      stage: "s0",
      node_types: ["qft"],
      nodes: ["f"],
    });
    expect(runOrb("running", ev)?.state).toBe("interfering");
    ev.push({ type: "phase", phase: "measuring", stage: "s0" });
    expect(runOrb("running", ev)?.state).toBe("measuring");
  });

  it("a sweep fills the orb with real points done", () => {
    const orb = runOrb("running", [
      { type: "sweep_point", stage: "s0", done: 12, total: 30, cached: 5 },
    ]);
    expect(orb).toMatchObject({
      state: "sweeping",
      progress: { done: 12, total: 30 },
      label: "Sweeping: 12 of 30 points (5 from the cache)",
    });
  });

  it("ends on a final frame with a text label, never colour alone", () => {
    for (const status of DONE_STATUSES) {
      const orb = runOrb(status, [{ type: "queued" }]);
      expect(orb?.outcome).not.toBeNull();
      expect(orb?.label).toMatch(
        /succeeded|failed|cancelled|cache|Stopped by the checks/,
      );
    }
    expect(runOrb("succeeded", [{ type: "cache_hit" }])?.state).toBe("cached");
  });
});

describe("run checks", () => {
  it("shows each check stage's real activity, and a blocked run as stopped", () => {
    expect(
      runOrb("checking", [
        { type: "pipeline", stage: "build", status: "running" },
        { type: "pipeline", stage: "build", status: "passed" },
        { type: "pipeline", stage: "checks", status: "running" },
      ])?.state,
    ).toBe("verifying");
    expect(
      runOrb("checking", [
        { type: "pipeline", stage: "compile", status: "running" },
      ])?.state,
    ).toBe("compiling");
    const blocked = runOrb("blocked", [
      { type: "pipeline", stage: "checks", status: "failed" },
    ]);
    expect(blocked?.outcome).toBe("failure");
    expect(blocked?.label).toBe("Stopped by the checks");
  });
});
